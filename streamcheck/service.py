"""Loopback-only demo service with a bounded lifetime for each test."""

import socket
import socketserver
from contextlib import contextmanager
from threading import Thread

from .protocol import FrameError, acknowledge, encode, read_frame


class TelemetryHandler(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(2)
        try:
            while (message := self.server.parser(self.request.recv)) is not None:
                self.request.sendall(encode(acknowledge(message)))
        except (FrameError, OSError):
            # Invalid input, a stalled peer, or a disconnect ends this session.
            return


@contextmanager
def service(parser=read_frame):
    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), TelemetryHandler) as server:
        server.parser = parser
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        try:
            yield server.server_address
        finally:
            server.shutdown()
            thread.join()


def receive_ack(client: socket.socket) -> dict:
    try:
        message = read_frame(client.recv)
    except socket.timeout as exc:
        raise TimeoutError("timed out waiting for acknowledgment") from exc
    if message is None:
        raise FrameError("connection closed before acknowledgment")
    return message
