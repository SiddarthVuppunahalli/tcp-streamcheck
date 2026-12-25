import pytest

from streamcheck.checks import CHECKS, ChunkSource, check_close
from streamcheck.protocol import HEADER, MAX_PAYLOAD, FrameError, encode, read_frame, read_frame_buggy


@pytest.mark.parametrize("check", CHECKS, ids=lambda check: check.name)
def test_network(check):
    check.run(read_frame)


@pytest.mark.parametrize("check", CHECKS[:2], ids=lambda check: check.name)
def test_demo_exposes_single_recv_bug(check):
    with pytest.raises(FrameError, match="single recv"):
        check.run(read_frame_buggy)


def test_partial_header():
    with pytest.raises(FrameError, match="EOF in header: got 2 of 4 bytes"):
        read_frame(ChunkSource(b"\x00\x00").recv)


def test_maximum_payload():
    body = b"{}" + b" " * (MAX_PAYLOAD - 2)
    source = ChunkSource(HEADER.pack(len(body)) + body)
    assert read_frame(source.recv) == {}


@pytest.mark.parametrize("data", [
    HEADER.pack(0),
    HEADER.pack(1) + b"\xff",
    HEADER.pack(3) + b"NaN",
    encode({"id": 1}),
    encode({"id": True, "value": 0}),
])
def test_bad_requests_close_without_ack(data):
    check_close(read_frame, data)
