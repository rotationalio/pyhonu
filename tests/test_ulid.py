"""
Test generating ULIDs.
"""

import re
import time

import pytest

from honu.ulid import ENCODING, MAX_TIMESTAMP, new_ulid

# cspell:disable-next-line
ULID_PATTERN = re.compile(r"[0-7][0-9A-HJKMNP-TV-Z]{25}")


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
