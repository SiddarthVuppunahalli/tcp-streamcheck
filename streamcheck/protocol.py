"""Wire format shared by the sample server and test client."""

import json
import struct
from collections.abc import Callable

MAX_PAYLOAD = 4096
HEADER = struct.Struct("!I")
Receive = Callable[[int], bytes]


class FrameError(ValueError):
    """The connection cannot safely continue."""


def encode(message: dict) -> bytes:
    body = json.dumps(message, allow_nan=False, ensure_ascii=False).encode("utf-8")
    return HEADER.pack(len(body)) + body


def read_exactly(recv: Receive, size: int, part: str) -> bytes | None:
    data = bytearray()
    while len(data) < size:
        chunk = recv(size - len(data))
        if not chunk:
            if part == "header" and not data:
                return None
            raise FrameError(f"EOF in {part}: got {len(data)} of {size} bytes")
        data.extend(chunk)
    return bytes(data)


def payload_size(header: bytes) -> int:
    size = HEADER.unpack(header)[0]
    if not 1 <= size <= MAX_PAYLOAD:
        raise FrameError(f"invalid length {size}")
    return size


def reject_constant(value: str):
    raise ValueError(f"invalid JSON number {value}")


def decode(body: bytes) -> dict:
    try:
        message = json.loads(body.decode("utf-8"), parse_constant=reject_constant)
    except (ValueError, RecursionError) as exc:
        raise FrameError("invalid UTF-8 or JSON") from exc
    if not isinstance(message, dict):
        raise FrameError("expected a JSON object")
    return message


def read_frame(recv: Receive) -> dict | None:
    header = read_exactly(recv, HEADER.size, "header")
    if header is None:
        return None
    body = read_exactly(recv, payload_size(header), "payload")
    return decode(body)


def read_frame_buggy(recv: Receive) -> dict | None:
    """Deliberate demo bug: assume one recv contains exactly one frame."""
    data = recv(HEADER.size + MAX_PAYLOAD)
    if not data:
        return None
    if len(data) < HEADER.size:
        raise FrameError(f"single recv returned {len(data)} of 4 header bytes")
    size = payload_size(data[:HEADER.size])
    body = data[HEADER.size:]
    if len(body) != size:
        raise FrameError(f"single recv returned {len(body)} payload bytes, expected {size}")
    return decode(body)


def acknowledge(message: dict) -> dict:
    if type(message.get("id")) is not int or "value" not in message:
        raise FrameError("expected integer id and a value")
    return {"id": message["id"], "status": "ok"}
