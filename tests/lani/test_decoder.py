"""
Test the lani decoder with the examples of the specification
(https://honudb.dev/architecture/lani/), the limits of each type, and data that is
not valid.
"""

from uuid import UUID
from typing import Any

import pytest

from honu.lani import Decoder, Encoder, Timestamp
from honu.metadata import Scalar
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
        pytest.param("decode_ulid", "0197d1b2746b2d5184e8533d0d625c", id="ulid-short"),
        pytest.param("decode_uuid", "", id="uuid-empty"),
        pytest.param("decode_time", "8080e4", id="time-cut"),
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
        pytest.param("ulid", "01JZ8V4X3B5N8R9T2K7M6P4Q1S", id="ulid"),
        pytest.param("uuid", UUID("f47ac10b-58cc-4372-a567-0e02b2c3d479"), id="uuid"),
        pytest.param("time", Timestamp(1758024000_123456789), id="time"),
        pytest.param("time", None, id="zero-time"),
    ],
)
def test_round_trip(name: str, value: Any):  # noqa: ANN401 (any lani value)
    encoder = Encoder()
    getattr(encoder, f"encode_{name}")(value)
    decoder = Decoder(encoder.getvalue())
    assert getattr(decoder, f"decode_{name}")() == value
    assert decoder.remaining == 0


@pytest.mark.parametrize(
    "data,expected",
    [
        pytest.param("00" * 16, "00000000000000000000000000", id="zero"),
        pytest.param(
            "0197d1b2746b2d5184e8533d0d625c39",
            "01JZ8V4X3B5N8R9T2K7M6P4Q1S",
            id="value",
        ),
        pytest.param("ff" * 16, "7ZZZZZZZZZZZZZZZZZZZZZZZZZ", id="max"),
    ],
)
def test_decode_ulid(data: str, expected: str):
    assert decode("decode_ulid", data) == expected


@pytest.mark.parametrize(
    "data,expected",
    [
        pytest.param("00" * 16, UUID(int=0), id="nil"),
        pytest.param(
            "f47ac10b58cc4372a5670e02b2c3d479",
            UUID("f47ac10b-58cc-4372-a567-0e02b2c3d479"),
            id="value",
        ),
        pytest.param("ff" * 16, UUID(int=2**128 - 1), id="max"),
    ],
)
def test_decode_uuid(data: str, expected: UUID):
    assert decode("decode_uuid", data) == expected


@pytest.mark.parametrize(
    "data,expected",
    [
        pytest.param("00", None, id="zero-time"),
        pytest.param("02", Timestamp(1), id="after-epoch"),
        pytest.param(
            "ffdf90c9e1d3b132", Timestamp(-14182940_000000000), id="before-epoch"
        ),
        pytest.param(
            "8080e4a9efe0e0e530", Timestamp(1758024000_000000000), id="seconds"
        ),
        pytest.param(
            "aab4c29ff0e0e0e530", Timestamp(1758024000_123456789), id="nanoseconds"
        ),
        pytest.param("ffffffffffffffffff01", Timestamp.min, id="min"),
        pytest.param("feffffffffffffffff01", Timestamp.max, id="max"),
    ],
)
def test_decode_time(data: str, expected: Timestamp | None):
    assert decode("decode_time", data) == expected


@pytest.mark.parametrize(
    "data,expected",
    [
        pytest.param("00", None, id="nil"),
        pytest.param("010000", Scalar(0, 0), id="zero"),
        pytest.param("01080c", Scalar(8, 12), id="value"),
        pytest.param(
            "01ffffffff0fffffffffffffffffff01",
            Scalar(MAX_UINT32, MAX_UINT64),
            id="max",
        ),
    ],
)
def test_decode_struct(data: str, expected: Scalar | None):
    decoder = Decoder(bytes.fromhex(data))
    assert decoder.decode_struct(Scalar) == expected
    assert decoder.remaining == 0


@pytest.mark.parametrize(
    "data,expected",
    [
        pytest.param("00", (), id="empty"),
        pytest.param("0101080c", (Scalar(8, 12),), id="one"),
        pytest.param(
            "0301010200010000",
            (Scalar(1, 2), None, Scalar(0, 0)),
            id="nil-item",
        ),
    ],
)
def test_decode_struct_list(data: str, expected: tuple[Scalar | None, ...]):
    decoder = Decoder(bytes.fromhex(data))
    assert decoder.decode_struct_list(Scalar) == expected
    assert decoder.remaining == 0


@pytest.mark.parametrize(
    "name,data,error",
    [
        pytest.param("decode_struct", "", LaniTruncated, id="struct-empty"),
        pytest.param("decode_struct", "02080c", LaniInvalidBoolean, id="struct-flag"),
        pytest.param("decode_struct", "0108", LaniTruncated, id="struct-cut-field"),
        pytest.param(
            "decode_struct",
            "0180808080100c",
            LaniInvalidVarint,
            id="struct-invalid-field",
        ),
        pytest.param("decode_struct_list", "", LaniTruncated, id="list-empty"),
        pytest.param(
            "decode_struct_list", "0201080c", LaniTruncated, id="list-missing"
        ),
        pytest.param(
            "decode_struct_list", "ffffffff0f00", LaniTruncated, id="list-huge-count"
        ),
        pytest.param(
            "decode_struct_list", "0201080c0108", LaniTruncated, id="list-cut-item"
        ),
    ],
)
def test_decode_struct_invalid(name: str, data: str, error: type[LaniError]):
    """
    A struct that cannot be decoded raises the error of the field that failed, and
    leaves the offset before its flag, or before the count of a list.
    """
    decoder = Decoder(bytes.fromhex(data))
    with pytest.raises(error):
        getattr(decoder, name)(Scalar)
    assert decoder.offset == 0


def test_struct_round_trip():
    scalars = [Scalar(1, 2), None, Scalar(MAX_UINT32, MAX_UINT64)]
    encoder = Encoder()
    encoder.encode_struct(Scalar(8, 12))
    encoder.encode_struct_list(scalars)
    decoder = Decoder(encoder.getvalue())
    assert decoder.decode_struct(Scalar) == Scalar(8, 12)
    assert decoder.decode_struct_list(Scalar) == tuple(scalars)
    assert decoder.remaining == 0
