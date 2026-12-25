"""Hand-written checks used by pytest and the demo."""

import socket
from collections.abc import Callable
from dataclasses import dataclass

from .protocol import HEADER, MAX_PAYLOAD, FrameError, encode
from .service import receive_ack, service


class ChunkSource:
    """A recv substitute that respects both scripted boundaries and the byte limit."""

    def __init__(self, *chunks: bytes):
        self.chunks = iter(chunks)
        self.pending = b""

    def recv(self, limit: int) -> bytes:
        if not self.pending:
            self.pending = next(self.chunks, b"")
        result, self.pending = self.pending[:limit], self.pending[limit:]
        return result


FIRST = {"id": 1, "value": "21°C"}
SECOND = {"id": 2, "value": 42}


def expect(actual, expected):
    if actual != expected:
        raise AssertionError(f"expected {expected!r}, got {actual!r}")


def split_frame(parser):
    frame = encode(FIRST)
    # Split the header, then split inside the two-byte degree symbol.
    cut = frame.index("°".encode()) + 1
    source = ChunkSource(frame[:2], frame[2:cut], frame[cut:])
    expect(parser(source.recv), FIRST)
    expect(parser(source.recv), None)


def joined_frames(parser):
    source = ChunkSource(encode(FIRST) + encode(SECOND))
    expect(parser(source.recv), FIRST)
    expect(parser(source.recv), SECOND)
    expect(parser(source.recv), None)


def incomplete_frame(parser):
    source = ChunkSource(HEADER.pack(10) + b"{}")
    try:
        parser(source.recv)
    except FrameError as exc:
        expect(str(exc), "EOF in payload: got 2 of 10 bytes")
        return
    raise AssertionError("incomplete payload was accepted")


def check_close(parser, data: bytes, *, eof=False):
    with service(parser) as address, socket.create_connection(address, timeout=1) as client:
        client.sendall(data)
        if eof:
            client.shutdown(socket.SHUT_WR)
        expect(client.recv(1), b"")


def partial_eof(parser):
    check_close(parser, HEADER.pack(10) + b"{}", eof=True)


def invalid_length(parser):
    check_close(parser, HEADER.pack(MAX_PAYLOAD + 1))


def invalid_json(parser):
    check_close(parser, HEADER.pack(1) + b"{")


def exchange(client, message):
    client.sendall(encode(message))
    expect(receive_ack(client), {"id": message["id"], "status": "ok"})


def reconnect(parser):
    with service(parser) as address:
        for message in (FIRST, SECOND):
            with socket.create_connection(address, timeout=1) as client:
                exchange(client, message)
                client.shutdown(socket.SHUT_WR)
                expect(client.recv(1), b"")


def multiple_requests(parser):
    with service(parser) as address, socket.create_connection(address, timeout=1) as client:
        client.sendall(encode(FIRST) + encode(SECOND))
        expect(receive_ack(client), {"id": 1, "status": "ok"})
        expect(receive_ack(client), {"id": 2, "status": "ok"})


def missing_response(_parser):
    # Keep the peer open and silent until the client has timed out.
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        with socket.create_connection(listener.getsockname(), timeout=1) as client:
            peer, _ = listener.accept()
            with peer:
                client.sendall(encode(FIRST))
                client.settimeout(0.05)
                try:
                    receive_ack(client)
                except TimeoutError as exc:
                    expect(str(exc), "timed out waiting for acknowledgment")
                    return
                raise AssertionError("silent peer did not cause a timeout")


@dataclass(frozen=True)
class Check:
    name: str
    coverage: str
    run: Callable


CHECKS = (
    Check("Split frame", "Scripted reads across header and UTF-8 boundaries", split_frame),
    Check("Joined frames", "Two frames in one scripted chunk", joined_frames),
    Check("Truncated body", "Scripted EOF reports byte counts", incomplete_frame),
    Check("Half-close", "Localhost EOF mid-body closes without ACK", partial_eof),
    Check("Oversized length", "Localhost length 4097 closes without ACK", invalid_length),
    Check("Invalid JSON", "Localhost malformed JSON closes without ACK", invalid_json),
    Check("Reconnect", "Localhost clean EOF then a new connection", reconnect),
    Check("Two requests", "Localhost pipelined requests receive ordered ACKs", multiple_requests),
    Check("Silent peer", "Localhost client raises an ACK timeout", missing_response),
)
