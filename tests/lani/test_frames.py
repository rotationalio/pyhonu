"""
Test marshaling values to frames, unmarshaling them, and reading frames from a
stream.
"""

import pytest

from honu.lani import (
    Decoder,
    Encoder,
    FrameReader,
    decode,
    marshal,
    unmarshal,
)
from honu.metadata import Scalar
from honu.lani.exceptions import (
    LaniError,
    LaniTruncated,
    LaniTrailingData,
    LaniInvalidVarint,
)

MAX_UINT32 = 2**32 - 1
MAX_UINT64 = 2**64 - 1


@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param(Scalar(0, 0), "020000", id="zero"),
        pytest.param(Scalar(8, 12), "02080c", id="value"),
        pytest.param(
            Scalar(MAX_UINT32, MAX_UINT64), "0fffffffff0fffffffffffffffffff01", id="max"
        ),
    ],
)
def test_marshal(value: Scalar, expected: str):
    assert marshal(value).hex() == expected
    assert unmarshal(bytes.fromhex(expected), Scalar) == value


@pytest.mark.parametrize(
    "data,error,message",
    [
        pytest.param("", LaniTruncated, "ends before", id="empty"),
        pytest.param("04080c", LaniTruncated, "ends before", id="frame-short"),
        pytest.param("0108", LaniTruncated, "ends before", id="value-short"),
        pytest.param(
            "02080c00", LaniTrailingData, "1 bytes follow the frame", id="follows"
        ),
        pytest.param(
            "02080c0102080c", LaniTrailingData, "4 bytes follow", id="two-frames"
        ),
        pytest.param(
            "04080c0000",
            LaniTrailingData,
            "2 bytes remain after the lani Scalar",
            id="frame-longer-than-value",
        ),
        pytest.param(
            "0680808080100c", LaniInvalidVarint, "32 bits", id="invalid-value"
        ),
    ],
)
def test_unmarshal_invalid(data: str, error: type[LaniError], message: str):
    with pytest.raises(error, match=message):
        unmarshal(bytes.fromhex(data), Scalar)


def test_frames_in_order():
    """
    Frames are written and read one after another, after other values, as an object
    stream writes a kind byte before each frame.
    """
    encoder = Encoder()
    for scalar in (Scalar(1, 2), Scalar(8, 12)):
        encoder.encode_uint8(1)
        encoder.encode_frame(scalar)
    assert encoder.getvalue().hex() == "0102010201" + "02080c"

    decoder = Decoder(encoder.getvalue())
    assert decoder.decode_uint8() == 1
    assert decoder.decode_frame(Scalar) == Scalar(1, 2)
    assert decoder.decode_uint8() == 1
    assert decoder.decode_frame(Scalar) == Scalar(8, 12)
    assert decoder.remaining == 0


@pytest.mark.parametrize(
    "data,error",
    [
        pytest.param("04080c", LaniTruncated, id="frame-short"),
        pytest.param("0108", LaniTruncated, id="value-short"),
        pytest.param("04080c0000", LaniTrailingData, id="frame-longer-than-value"),
    ],
)
def test_decode_frame_invalid(data: str, error: type[LaniError]):
    """
    A frame that cannot be decoded leaves the offset before its size.
    """
    decoder = Decoder(bytes.fromhex(data))
    with pytest.raises(error):
        decoder.decode_frame(Scalar)
    assert decoder.offset == 0


def test_decode():
    assert decode(bytes.fromhex("080c"), Scalar) == Scalar(8, 12)
    with pytest.raises(LaniTruncated):
        decode(bytes.fromhex("08"), Scalar)
    with pytest.raises(LaniTrailingData, match="1 bytes remain"):
        decode(bytes.fromhex("080c00"), Scalar)


STREAM = "02010202080c00020000"
FRAMES = [bytes.fromhex("0102"), bytes.fromhex("080c"), b"", bytes.fromhex("0000")]


@pytest.mark.parametrize(
    "size",
    [
        pytest.param(len(STREAM) // 2, id="one-chunk"),
        pytest.param(1, id="one-byte-chunks"),
        pytest.param(3, id="three-byte-chunks"),
    ],
)
def test_frame_reader(size: int):
    """
    Frames are returned in order however the stream is split into chunks, including
    an empty frame.
    """
    data = bytes.fromhex(STREAM)
    reader = FrameReader()
    frames: list[bytes] = []
    for start in range(0, len(data), size):
        reader.feed(data[start : start + size])
        frames.extend(reader)
    reader.close()
    assert frames == FRAMES
    assert reader.pending == 0


def test_frame_reader_decode():
    reader = FrameReader()
    reader.feed(marshal(Scalar(1, 2)) + marshal(Scalar(8, 12)))
    assert [decode(frame, Scalar) for frame in reader] == [Scalar(1, 2), Scalar(8, 12)]


def test_frame_reader_long_size():
    """
    A frame whose size takes two bytes is read when its size is split across chunks.
    """
    payload = bytes(range(200))
    data = marshal_bytes(payload)
    assert data[:2].hex() == "c801"

    reader = FrameReader()
    reader.feed(data[:1])
    assert reader.read_frame() is None
    reader.feed(data[1:100])
    assert reader.read_frame() is None
    assert reader.pending == 100
    reader.feed(data[100:])
    assert reader.read_frame() == payload
    assert reader.read_frame() is None


def test_frame_reader_untrusted_size():
    """
    A frame that claims to be larger than the data waits for more data, and holds
    only the bytes that it was fed.
    """
    reader = FrameReader()
    reader.feed(bytes.fromhex("ffffffffffffffff7f00"))
    assert reader.read_frame() is None
    assert reader.pending == 10
    with pytest.raises(LaniTruncated, match="ends with 10 bytes of an incomplete"):
        reader.close()


def test_frame_reader_invalid_size():
    reader = FrameReader()
    reader.feed(bytes.fromhex("ff" * 10))
    with pytest.raises(LaniInvalidVarint, match="more than 64 bits"):
        reader.read_frame()


def marshal_bytes(payload: bytes) -> bytes:
    """
    Returns a frame of raw bytes, which is the same as their lani byte slice.
    """
    encoder = Encoder()
    encoder.encode_bytes(payload)
    return encoder.getvalue()


def test_frame_reader_kind_frames():
    """
    A kind byte and its frame are returned together, only once both have been fed.
    """
    data = bytes.fromhex("0102080c" + "0200")
    reader = FrameReader()
    reader.feed(data[:1])
    assert reader.read_kind_frame() is None
    reader.feed(data[1:3])
    assert reader.read_kind_frame() is None
    assert reader.pending == 3
    reader.feed(data[3:])
    assert reader.read_kind_frame() == (1, bytes.fromhex("080c"))
    assert reader.read_kind_frame() == (2, b"")
    assert reader.read_kind_frame() is None
    reader.close()
