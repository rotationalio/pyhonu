"""
Test generating ULIDs.
"""

import re
import time

import pytest

from honu.ulid import (
    ENCODING,
    MAX_TIMESTAMP,
    is_ulid,
    new_ulid,
    ulid_to_bytes,
    ulid_from_bytes,
)

# cspell:disable-next-line
ULID_PATTERN = re.compile(r"[0-7][0-9A-HJKMNP-TV-Z]{25}")

# A ULID that a v0.8.0 replica assigned to an object.
ULID = "01KCDH9B8XQ0A1N7V5JZQ2R3T0"


def decode_timestamp(ulid: str) -> int:
    """
    Returns the timestamp in milliseconds of a ULID, from its first 10 characters.
    """
    value = 0
    for char in ulid[:10]:
        value = value * 32 + ENCODING.index(char)
    return value


def test_new_ulid():
    before = time.time_ns() // 1_000_000
    ulid = new_ulid()
    after = time.time_ns() // 1_000_000

    assert ULID_PATTERN.fullmatch(ulid)
    assert before <= decode_timestamp(ulid) <= after


@pytest.mark.parametrize(
    "timestamp,prefix",
    [
        # The example in the ULID specification.
        # cspell:disable-next-line
        pytest.param(1469922850259, "01ARZ3NDEK", id="spec-example"),
        pytest.param(0, "0000000000", id="epoch"),
        pytest.param(MAX_TIMESTAMP, "7ZZZZZZZZZ", id="max"),
    ],
)
def test_new_ulid_timestamp(timestamp: int, prefix: str):
    ulid = new_ulid(timestamp)
    assert ULID_PATTERN.fullmatch(ulid)
    assert ulid.startswith(prefix)
    assert decode_timestamp(ulid) == timestamp


@pytest.mark.parametrize(
    "timestamp",
    [
        pytest.param(-1, id="negative"),
        pytest.param(MAX_TIMESTAMP + 1, id="too-large"),
    ],
)
def test_new_ulid_invalid_timestamp(timestamp: int):
    with pytest.raises(ValueError, match="timestamp must be between"):
        new_ulid(timestamp)


def test_new_ulid_unique_and_sortable():
    ulids = [new_ulid(1_000_000 + i) for i in range(1000)]
    assert len(set(ulids)) == len(ulids)
    assert sorted(ulids) == ulids

    # The random part makes ULIDs from the same millisecond unique.
    assert len({new_ulid(1_000_000) for _ in range(1000)}) == 1000


@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param(ULID, True, id="ulid"),
        pytest.param(ULID.lower(), True, id="lower-case"),
        pytest.param("00000000000000000000000000", True, id="zero"),
        pytest.param("7ZZZZZZZZZZZZZZZZZZZZZZZZZ", True, id="max"),
        pytest.param("8ZZZZZZZZZZZZZZZZZZZZZZZZZ", False, id="overflow"),
        pytest.param("", False, id="empty"),
        pytest.param(ULID[:-1], False, id="too-short"),
        pytest.param(ULID + "0", False, id="too-long"),
        pytest.param(ULID[:-1] + "U", False, id="letter-u"),
        pytest.param(ULID[:-1] + "!", False, id="punctuation"),
        pytest.param(ULID[:-1] + "\u0660", False, id="non-ascii-digit"),
    ],
)
def test_is_ulid(value: str, expected: bool):
    assert is_ulid(value) is expected


def test_new_ulid_is_ulid():
    assert is_ulid(new_ulid())
    assert is_ulid(new_ulid(MAX_TIMESTAMP))


@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param("00000000000000000000000000", "00" * 16, id="zero"),
        # The ulid-value vector of the lani golden vectors.
        pytest.param(
            "01JZ8V4X3B5N8R9T2K7M6P4Q1S",
            "0197d1b2746b2d5184e8533d0d625c39",
            id="value",
        ),
        pytest.param("7ZZZZZZZZZZZZZZZZZZZZZZZZZ", "ff" * 16, id="max"),
    ],
)
def test_ulid_bytes(value: str, expected: str):
    assert ulid_to_bytes(value).hex() == expected
    assert ulid_to_bytes(value.lower()).hex() == expected
    assert ulid_from_bytes(bytes.fromhex(expected)) == value


def test_ulid_bytes_round_trip():
    ulid = new_ulid()
    assert ulid_from_bytes(ulid_to_bytes(ulid)) == ulid


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("", id="empty"),
        pytest.param(ULID[:-1], id="too-short"),
        pytest.param("8ZZZZZZZZZZZZZZZZZZZZZZZZZ", id="overflow"),
    ],
)
def test_ulid_to_bytes_invalid(value: str):
    with pytest.raises(ValueError, match="is not a ULID"):
        ulid_to_bytes(value)


@pytest.mark.parametrize(
    "length", [pytest.param(15, id="short"), pytest.param(17, id="long")]
)
def test_ulid_from_bytes_invalid(length: int):
    with pytest.raises(ValueError, match=f"a ULID is 16 bytes, not {length}"):
        ulid_from_bytes(bytes(length))
