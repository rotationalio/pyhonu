"""
Test the lani decoder with the examples of the specification
(https://honudb.dev/architecture/lani/), the limits of each type, and data that is
not valid.
"""

from typing import Any

import pytest

from honu.lani import Decoder, Encoder
from honu.lani.exceptions import (
    LaniError,
    LaniTruncated,
    LaniInvalidString,
    LaniInvalidVarint,
    LaniInvalidBoolean,
)

MAX_UINT32 = 2**32 - 1
MAX_UINT64 = 2**64 - 1
MIN_INT64 = -(2**63)
MAX_INT64 = 2**63 - 1


def decode(name: str, data: str) -> Any:  # noqa: ANN401 (any decoded value)
    """
    Decodes one value from the hex data with the decoder method, and checks that it
    used all of the data.
    """
    decoder = Decoder(bytes.fromhex(data))
    value = getattr(decoder, name)()
    assert decoder.remaining == 0
    assert decoder.offset == len(data) // 2
    return value


@pytest.mark.parametrize(
    "data,expected",
    [
        pytest.param("00", 0, id="zero"),
        pytest.param("7f", 127, id="127"),
        pytest.param("8001", 128, id="128"),
        pytest.param("ac02", 300, id="300"),
        pytest.param("808001", 16384, id="16384"),
        pytest.param("ffffffff0f", MAX_UINT32, id="max-uint32"),
        pytest.param("ffffffffffffffffff01", MAX_UINT64, id="max-uint64"),
        pytest.param("8000", 0, id="padded-zero"),
    ],
)
def test_decode_uvarint(data: str, expected: int):
    assert decode("decode_uvarint", data) == expected
    assert decode("decode_uint64", data) == expected


@pytest.mark.parametrize(
    "data,expected",
    [
        pytest.param("00", 0, id="zero"),
        pytest.param("01", -1, id="negative-one"),
        pytest.param("02", 1, id="one"),
        pytest.param("03", -2, id="negative-two"),
        pytest.param("7f", -64, id="negative-64"),
        pytest.param("8001", 64, id="64"),
        pytest.param("ffffffffffffffffff01", MIN_INT64, id="min"),
        pytest.param("feffffffffffffffff01", MAX_INT64, id="max"),
    ],
)
def test_decode_int64(data: str, expected: int):
    assert decode("decode_int64", data) == expected
    assert decode("decode_varint", data) == expected


@pytest.mark.parametrize(
    "data,expected",
    [
        pytest.param("00", 0, id="zero"),
        pytest.param("8001", 128, id="128"),
        pytest.param("ffffffff0f", MAX_UINT32, id="max"),
    ],
)
def test_decode_uint32(data: str, expected: int):
    assert decode("decode_uint32", data) == expected


def test_decode_uint32_overflow():
    """
    A uint32 that holds more than 32 bits is an error, not truncated, as in Go; the
    offset is left where it was.
    """
    decoder = Decoder(bytes.fromhex("8080808010"))
    with pytest.raises(LaniInvalidVarint, match="more than 32 bits"):
        decoder.decode_uint32()
    assert decoder.offset == 0


@pytest.mark.parametrize(
    "data,message",
    [
        pytest.param("ffffffffffffffffff02", "more than 64 bits", id="tenth-byte-2"),
        pytest.param("ffffffffffffffffff81", "more than 64 bits", id="eleven-bytes"),
        pytest.param("80808080808080808080", "more than 64 bits", id="ten-continues"),
    ],
)
def test_decode_varint_overflow(data: str, message: str):
    decoder = Decoder(bytes.fromhex(data))
    with pytest.raises(LaniInvalidVarint, match=message):
        decoder.decode_uvarint()
    assert decoder.offset == 0


@pytest.mark.parametrize(
    "data,expected",
    [
        pytest.param("00", 0, id="zero"),
        pytest.param("80", 128, id="high-bit-is-data"),
        pytest.param("ff", 255, id="max"),
    ],
)
def test_decode_uint8(data: str, expected: int):
    assert decode("decode_uint8", data) == expected


@pytest.mark.parametrize(
    "data,expected",
    [
        pytest.param("00", False, id="false"),
        pytest.param("01", True, id="true"),
    ],
)
def test_decode_bool(data: str, expected: bool):
    assert decode("decode_bool", data) is expected


@pytest.mark.parametrize("data", ["02", "ff"])
def test_decode_bool_invalid(data: str):
    decoder = Decoder(bytes.fromhex(data))
    with pytest.raises(LaniInvalidBoolean, match=f"not {data}"):
        decoder.decode_bool()
    assert decoder.offset == 0


@pytest.mark.parametrize(
    "data,expected",
    [
        pytest.param("00", b"", id="empty"),
        pytest.param("04686f6e75", b"honu", id="short"),
        pytest.param("8001" + bytes(range(128)).hex(), bytes(range(128)), id="128"),
    ],
)
def test_decode_bytes(data: str, expected: bytes):
    assert decode("decode_bytes", data) == expected


@pytest.mark.parametrize(
    "data,expected",
    [
        pytest.param("00", "", id="empty"),
        pytest.param("04686f6e75", "honu", id="ascii"),
        pytest.param("0e686f6e7520f09f90a2206c616e69", "honu 🐢 lani", id="utf8"),
    ],
)
def test_decode_string(data: str, expected: str):
    assert decode("decode_string", data) == expected


def test_decode_string_invalid_utf8():
    decoder = Decoder(bytes.fromhex("02c328"))
    with pytest.raises(LaniInvalidString, match="UTF-8"):
        decoder.decode_string()
    assert decoder.offset == 0


@pytest.mark.parametrize(
    "data,expected",
    [
        pytest.param("00", (), id="empty"),
        pytest.param("0104686f6e75", ("honu",), id="one"),
        pytest.param(
            "0304686f6e7500046c616e69", ("honu", "", "lani"), id="empty-strings"
        ),
    ],
)
def test_decode_string_slice(data: str, expected: tuple[str, ...]):
    assert decode("decode_string_slice", data) == expected


@pytest.mark.parametrize(
    "name,data",
    [
        pytest.param("decode_uvarint", "", id="uvarint-empty"),
        pytest.param("decode_uvarint", "80", id="uvarint-cut"),
        pytest.param("decode_int64", "ffff", id="int64-cut"),
        pytest.param("decode_uint32", "", id="uint32-empty"),
        pytest.param("decode_uint8", "", id="uint8-empty"),
        pytest.param("decode_bool", "", id="bool-empty"),
        pytest.param("decode_bytes", "", id="bytes-empty"),
        pytest.param("decode_bytes", "0468", id="bytes-short"),
        pytest.param("decode_bytes", "ffffffff0f68", id="bytes-huge-length"),
        pytest.param("decode_string", "0568656c6c", id="string-short"),
        pytest.param("decode_string_slice", "", id="slice-empty"),
        pytest.param("decode_string_slice", "0204686f6e75", id="slice-missing"),
        pytest.param("decode_string_slice", "ffffffff0f00", id="slice-huge-count"),
        pytest.param("decode_string_slice", "020468", id="slice-cut-string"),
    ],
)
def test_decode_truncated(name: str, data: str):
    """
    Data that ends before the value does raises LaniTruncated, without reading past
    the data for an untrusted length or count, and leaves the offset where it was.
    """
    decoder = Decoder(bytes.fromhex(data))
    with pytest.raises(LaniTruncated) as info:
        getattr(decoder, name)()
    assert isinstance(info.value, LaniError)
    assert decoder.offset == 0


def test_decode_in_order():
    """
    Values are read one after another from the offset, as the fields of a type are.
    """
    decoder = Decoder(bytes.fromhex("ff080c04686f6e7501"), offset=1)
    assert decoder.decode_uint32() == 8
    assert decoder.decode_uint64() == 12
    assert decoder.decode_string() == "honu"
    assert decoder.decode_bool() is True
    assert decoder.remaining == 0


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(b"honu", id="bytes"),
        pytest.param(bytearray(b"honu"), id="bytearray"),
        pytest.param(memoryview(b"honu"), id="memoryview"),
    ],
)
def test_decode_bytes_like(data: bytes | bytearray | memoryview):
    decoder = Decoder(data)
    assert decoder.decode_uint8() == ord("h")
    assert decoder.remaining == 3


@pytest.mark.parametrize(
    "name,value",
    [
        pytest.param("uvarint", MAX_UINT64, id="uvarint"),
        pytest.param("int64", MIN_INT64, id="int64"),
        pytest.param("uint32", MAX_UINT32, id="uint32"),
        pytest.param("uint8", 200, id="uint8"),
        pytest.param("bool", True, id="bool"),
        pytest.param("bytes", b"\x00\xff", id="bytes"),
        pytest.param("string", "honu 🐢", id="string"),
        pytest.param("string_slice", ("a", "", "🐢"), id="string-slice"),
    ],
)
def test_round_trip(name: str, value: Any):  # noqa: ANN401 (any lani value)
    encoder = Encoder()
    getattr(encoder, f"encode_{name}")(value)
    decoder = Decoder(encoder.getvalue())
    assert getattr(decoder, f"decode_{name}")() == value
    assert decoder.remaining == 0
