"""
Test the lani encoder with the examples of the specification
(https://honudb.dev/architecture/lani/) and the limits of each type.
"""

from collections.abc import Callable

import pytest

from honu.lani import Encoder
from honu.lani.exceptions import LaniError, LaniOutOfRange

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
