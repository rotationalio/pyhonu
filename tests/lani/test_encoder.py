"""
Test the lani encoder with the examples of the specification
(https://honudb.dev/architecture/lani/) and the limits of each type.
"""

from uuid import UUID
from datetime import UTC, datetime, timezone, timedelta
from collections.abc import Callable

import pytest

from honu.lani import Encoder, Timestamp
from honu.metadata import Scalar
from honu.lani.exceptions import (
    LaniError,
    LaniOutOfRange,
    LaniInvalidULID,
    LaniInvalidString,
    LaniUnrepresentableTime,
)

MAX_UINT32 = 2**32 - 1
MAX_UINT64 = 2**64 - 1
MIN_INT64 = -(2**63)
MAX_INT64 = 2**63 - 1


def encode(method: Callable[[Encoder], None]) -> str:
    """
    Returns the hex of the bytes that the method writes to a new encoder.
    """
    encoder = Encoder()
    method(encoder)
    assert len(encoder) == len(encoder.getvalue())
    return encoder.getvalue().hex()


@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param(0, "00", id="zero"),
        pytest.param(127, "7f", id="127"),
        pytest.param(128, "8001", id="128"),
        pytest.param(300, "ac02", id="300"),
        pytest.param(16384, "808001", id="16384"),
        pytest.param(MAX_UINT32, "ffffffff0f", id="max-uint32"),
        pytest.param(MAX_UINT64, "ffffffffffffffffff01", id="max-uint64"),
    ],
)
def test_encode_uvarint(value: int, expected: str):
    assert encode(lambda e: e.encode_uvarint(value)) == expected
    assert encode(lambda e: e.encode_uint64(value)) == expected


@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param(0, "00", id="zero"),
        pytest.param(-1, "01", id="negative-one"),
        pytest.param(1, "02", id="one"),
        pytest.param(-2, "03", id="negative-two"),
        pytest.param(-64, "7f", id="negative-64"),
        pytest.param(64, "8001", id="64"),
        pytest.param(MIN_INT64, "ffffffffffffffffff01", id="min"),
        pytest.param(MAX_INT64, "feffffffffffffffff01", id="max"),
    ],
)
def test_encode_int64(value: int, expected: str):
    assert encode(lambda e: e.encode_int64(value)) == expected
    assert encode(lambda e: e.encode_varint(value)) == expected


@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param(0, "00", id="zero"),
        pytest.param(127, "7f", id="127"),
        pytest.param(128, "8001", id="128"),
        pytest.param(MAX_UINT32, "ffffffff0f", id="max"),
    ],
)
def test_encode_uint32(value: int, expected: str):
    assert encode(lambda e: e.encode_uint32(value)) == expected


@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param(0, "00", id="zero"),
        pytest.param(0o64, "34", id="permissions"),
        pytest.param(255, "ff", id="max-is-one-byte"),
    ],
)
def test_encode_uint8(value: int, expected: str):
    assert encode(lambda e: e.encode_uint8(value)) == expected


@pytest.mark.parametrize(
    "name,value,message",
    [
        pytest.param(
            "encode_uint8",
            -1,
            "-1 is out of the range of a lani uint8",
            id="uint8-negative",
        ),
        pytest.param("encode_uint8", 256, "from 0 to 255", id="uint8-over"),
        pytest.param("encode_uint32", -1, "lani uint32", id="uint32-negative"),
        pytest.param("encode_uint32", MAX_UINT32 + 1, "lani uint32", id="uint32-over"),
        pytest.param("encode_uint64", -1, "lani uint64", id="uint64-negative"),
        pytest.param("encode_uint64", MAX_UINT64 + 1, "lani uint64", id="uint64-over"),
        pytest.param("encode_uvarint", -1, "lani uvarint", id="uvarint-negative"),
        pytest.param("encode_int64", MIN_INT64 - 1, "lani int64", id="int64-under"),
        pytest.param("encode_int64", MAX_INT64 + 1, "lani int64", id="int64-over"),
    ],
)
def test_encode_out_of_range(name: str, value: int, message: str):
    """
    A value outside the range of its type raises LaniOutOfRange, and nothing is
    written.
    """
    encoder = Encoder()
    with pytest.raises(LaniOutOfRange, match=message) as info:
        getattr(encoder, name)(value)
    assert isinstance(info.value, LaniError)
    assert isinstance(info.value, ValueError)
    assert encoder.getvalue() == b""


@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param(False, "00", id="false"),
        pytest.param(True, "01", id="true"),
    ],
)
def test_encode_bool(value: bool, expected: str):
    assert encode(lambda e: e.encode_bool(value)) == expected


@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param(None, "00", id="nil"),
        pytest.param(b"", "00", id="empty"),
        pytest.param(b"honu", "04686f6e75", id="short"),
        pytest.param(bytearray(b"honu"), "04686f6e75", id="bytearray"),
        pytest.param(memoryview(b"honu"), "04686f6e75", id="memoryview"),
        pytest.param(bytes(range(128)), "8001" + bytes(range(128)).hex(), id="128"),
    ],
)
def test_encode_bytes(value: bytes | None, expected: str):
    assert encode(lambda e: e.encode_bytes(value)) == expected


@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param("", "00", id="empty"),
        pytest.param("honu", "04686f6e75", id="ascii"),
        pytest.param(
            "honu 🐢 lani", "0e686f6e7520f09f90a2206c616e69", id="utf8-counts-bytes"
        ),
        pytest.param("abc" * 100, "ac02" + ("abc" * 100).encode().hex(), id="300"),
    ],
)
def test_encode_string(value: str, expected: str):
    assert encode(lambda e: e.encode_string(value)) == expected


@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param(None, "00", id="nil"),
        pytest.param([], "00", id="empty"),
        pytest.param(["honu"], "0104686f6e75", id="one"),
        pytest.param(
            ("honu", "", "lani"), "0304686f6e7500046c616e69", id="empty-strings"
        ),
        pytest.param(iter(["a", "b"]), "02016101" + "62", id="iterable"),
    ],
)
def test_encode_string_slice(value: list[str] | None, expected: str):
    assert encode(lambda e: e.encode_string_slice(value)) == expected


def test_encode_in_order():
    """
    Values are written one after another, in the order they are encoded, as the
    fields of a type are.
    """
    encoder = Encoder()
    encoder.encode_uint32(8)
    encoder.encode_uint64(12)
    encoder.encode_string("honu")
    encoder.encode_bool(True)
    assert encoder.getvalue().hex() == "080c04686f6e7501"
    assert len(encoder) == 8


class Failing:
    """
    A struct that writes one field and then fails, to check that a failed encode
    writes nothing.
    """

    def encode_lani(self, encoder: Encoder) -> None:
        encoder.encode_uint32(8)
        encoder.encode_uint32(-1)


def test_encode_string_lone_surrogate():
    encoder = Encoder()
    with pytest.raises(LaniInvalidString):
        encoder.encode_string("honu \ud800")
    with pytest.raises(LaniInvalidString):
        encoder.encode_string_slice(["honu", "\ud800"])
    assert encoder.getvalue() == b""


@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param("00000000000000000000000000", "00" * 16, id="zero"),
        pytest.param(
            "01JZ8V4X3B5N8R9T2K7M6P4Q1S",
            "0197d1b2746b2d5184e8533d0d625c39",
            id="value",
        ),
        pytest.param(
            "01jz8v4x3b5n8r9t2k7m6p4q1s",
            "0197d1b2746b2d5184e8533d0d625c39",
            id="lower-case",
        ),
        pytest.param("7ZZZZZZZZZZZZZZZZZZZZZZZZZ", "ff" * 16, id="max"),
    ],
)
def test_encode_ulid(value: str, expected: str):
    assert encode(lambda e: e.encode_ulid(value)) == expected


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("", id="empty"),
        pytest.param("01JZ8V4X3B5N8R9T2K7M6P4Q1", id="too-short"),
        pytest.param("8ZZZZZZZZZZZZZZZZZZZZZZZZZ", id="overflow"),
    ],
)
def test_encode_ulid_invalid(value: str):
    encoder = Encoder()
    with pytest.raises(LaniInvalidULID, match="Crockford's base32, not"):
        encoder.encode_ulid(value)
    assert encoder.getvalue() == b""


@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param(UUID(int=0), "00" * 16, id="nil"),
        pytest.param(
            UUID("f47ac10b-58cc-4372-a567-0e02b2c3d479"),
            "f47ac10b58cc4372a5670e02b2c3d479",
            id="value",
        ),
        pytest.param(UUID(int=2**128 - 1), "ff" * 16, id="max"),
    ],
)
def test_encode_uuid(value: UUID, expected: str):
    assert encode(lambda e: e.encode_uuid(value)) == expected


@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param(None, "00", id="zero-time"),
        pytest.param(Timestamp(1), "02", id="after-epoch"),
        pytest.param(Timestamp(-1), "01", id="before-epoch"),
        pytest.param(
            Timestamp(1758024000_000000000), "8080e4a9efe0e0e530", id="seconds"
        ),
        pytest.param(
            Timestamp(1758024000_123456789), "aab4c29ff0e0e0e530", id="nanoseconds"
        ),
        pytest.param(Timestamp.min, "ffffffffffffffffff01", id="min"),
        pytest.param(Timestamp.max, "feffffffffffffffff01", id="max"),
    ],
)
def test_encode_time(value: Timestamp | None, expected: str):
    assert encode(lambda e: e.encode_time(value)) == expected


@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param(1758024000_123456789, "aab4c29ff0e0e0e530", id="int"),
        pytest.param(-1, "01", id="int-before-epoch"),
        pytest.param(MIN_INT64, "ffffffffffffffffff01", id="int-min"),
        pytest.param(
            datetime(2025, 9, 16, 12, tzinfo=UTC), "8080e4a9efe0e0e530", id="datetime"
        ),
        pytest.param(
            datetime(2025, 9, 16, 8, tzinfo=timezone(timedelta(hours=-4))),
            "8080e4a9efe0e0e530",
            id="datetime-offset",
        ),
    ],
)
def test_encode_time_int_or_datetime(value: int | datetime, expected: str):
    """
    A time can also be an int of nanoseconds since the epoch or a datetime with a
    time zone, which encode as their Timestamp does.
    """
    assert encode(lambda e: e.encode_time(value)) == expected


@pytest.mark.parametrize(
    "value,message",
    [
        pytest.param(Timestamp(0), "cannot encode the Unix epoch", id="epoch"),
        pytest.param(0, "cannot encode the Unix epoch", id="int-epoch"),
        pytest.param(
            datetime(1970, 1, 1, tzinfo=UTC),
            "cannot encode the Unix epoch",
            id="datetime-epoch",
        ),
        pytest.param(MIN_INT64 - 1, "out of the range", id="int-before-min"),
        pytest.param(MAX_INT64 + 1, "out of the range", id="int-after-max"),
        pytest.param(
            datetime(2262, 4, 12, tzinfo=UTC),
            "out of the range",
            id="datetime-after-max",
        ),
        pytest.param(datetime(2025, 9, 16, 12), "has no time zone", id="naive"),
    ],
)
def test_encode_time_unrepresentable(value: Timestamp | datetime | int, message: str):
    """
    The epoch itself cannot be encoded, since 0 is the zero time, nor can a time
    outside the range of an int64 or a datetime without a time zone.
    """
    encoder = Encoder()
    with pytest.raises(LaniUnrepresentableTime, match=message):
        encoder.encode_time(value)
    assert encoder.getvalue() == b""


@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param(None, "00", id="nil"),
        pytest.param(Scalar(0, 0), "010000", id="zero"),
        pytest.param(Scalar(8, 12), "01080c", id="value"),
        pytest.param(
            Scalar(MAX_UINT32, MAX_UINT64),
            "01ffffffff0fffffffffffffffffff01",
            id="max",
        ),
    ],
)
def test_encode_struct(value: Scalar | None, expected: str):
    assert encode(lambda e: e.encode_struct(value)) == expected


@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param(None, "00", id="nil"),
        pytest.param([], "00", id="empty"),
        pytest.param([Scalar(8, 12)], "0101080c", id="one"),
        pytest.param(
            [Scalar(1, 2), None, Scalar(0, 0)], "0301010200010000", id="nil-item"
        ),
    ],
)
def test_encode_struct_list(value: list[Scalar | None] | None, expected: str):
    assert encode(lambda e: e.encode_struct_list(value)) == expected


def test_encode_struct_failure():
    """
    A struct that fails to encode leaves nothing written, not even its flag or the
    fields it wrote before it failed.
    """
    encoder = Encoder()
    encoder.encode_uint8(1)
    with pytest.raises(LaniOutOfRange):
        encoder.encode_struct(Failing())
    with pytest.raises(LaniOutOfRange):
        encoder.encode_struct_list([Scalar(8, 12), Failing()])
    assert encoder.getvalue().hex() == "01"
