"""
Test Timestamp, the int64 nanoseconds since the Unix epoch that lani encodes times
as, and its conversions to and from datetimes and RFC 3339 strings.
"""

import dataclasses

from datetime import UTC, datetime, timezone, timedelta

import pytest

from honu.lani import Decoder, Encoder, Timestamp
from honu.lani.exceptions import LaniUnrepresentableTime

MIN_INT64 = -(2**63)
MAX_INT64 = 2**63 - 1
EDT = timezone(timedelta(hours=-4))

# 2025-09-16T12:00:00.123456789Z, in nanoseconds.
NOON = 1758024000_123456789


@pytest.mark.parametrize(
    "value",
    [
        pytest.param(MIN_INT64 - 1, id="before-min"),
        pytest.param(MAX_INT64 + 1, id="after-max"),
    ],
)
def test_timestamp_out_of_range(value: int):
    with pytest.raises(LaniUnrepresentableTime, match="out of the range"):
        Timestamp(value)


def test_timestamp_limits():
    assert Timestamp.min == Timestamp(MIN_INT64)
    assert Timestamp.max == Timestamp(MAX_INT64)
    assert str(Timestamp.min) == "1677-09-21T00:12:43.145224192Z"
    assert str(Timestamp.max) == "2262-04-11T23:47:16.854775807Z"


def test_timestamp_value():
    """
    Timestamps are immutable, hashable, and ordered, like datetimes.
    """
    ts = Timestamp(NOON)
    assert ts.nanoseconds == NOON
    assert repr(ts) == f"Timestamp(nanoseconds={NOON})"
    assert Timestamp(-1) < Timestamp(0) < ts <= Timestamp(NOON) < Timestamp.max
    assert {ts, Timestamp(NOON)} == {ts}
    with pytest.raises(dataclasses.FrozenInstanceError):
        ts.nanoseconds = 1  # pyright: ignore[reportAttributeAccessIssue]


def test_timestamp_now():
    before = datetime.now(UTC)
    now = Timestamp.now()
    after = datetime.now(UTC)
    assert Timestamp.from_datetime(before) <= now
    assert now.to_datetime() <= after


@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param(datetime(1970, 1, 1, tzinfo=UTC), 0, id="epoch"),
        pytest.param(
            datetime(2025, 9, 16, 12, tzinfo=UTC), 1758024000_000000000, id="seconds"
        ),
        pytest.param(
            datetime(2025, 9, 16, 12, 0, 0, 123456, tzinfo=UTC),
            1758024000_123456000,
            id="microseconds",
        ),
        pytest.param(
            datetime(2025, 9, 16, 8, tzinfo=EDT), 1758024000_000000000, id="offset"
        ),
        pytest.param(
            datetime(1969, 7, 20, 20, 17, 40, tzinfo=UTC),
            -14182940_000000000,
            id="before-epoch",
        ),
        pytest.param(
            Timestamp.min.to_datetime(), MIN_INT64 + 808, id="min-microsecond"
        ),
        pytest.param(
            Timestamp.max.to_datetime(), MAX_INT64 - 807, id="max-microsecond"
        ),
    ],
)
def test_from_datetime(value: datetime, expected: int):
    assert Timestamp.from_datetime(value) == Timestamp(expected)


@pytest.mark.parametrize(
    "value,message",
    [
        pytest.param(datetime(2025, 9, 16, 12), "has no time zone", id="naive"),
        pytest.param(
            datetime(1677, 9, 21, tzinfo=UTC), "out of the range", id="before-min"
        ),
        pytest.param(
            datetime(2262, 4, 12, tzinfo=UTC), "out of the range", id="after-max"
        ),
    ],
)
def test_from_datetime_unrepresentable(value: datetime, message: str):
    with pytest.raises(LaniUnrepresentableTime, match=message):
        Timestamp.from_datetime(value)


@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param(1, datetime(1970, 1, 1, tzinfo=UTC), id="nanosecond"),
        pytest.param(
            NOON, datetime(2025, 9, 16, 12, 0, 0, 123456, tzinfo=UTC), id="noon"
        ),
        pytest.param(
            -NOON,
            datetime(1914, 4, 17, 11, 59, 59, 876544, tzinfo=UTC),
            id="before-epoch",
        ),
        pytest.param(
            MIN_INT64,
            datetime(1677, 9, 21, 0, 12, 43, 145225, tzinfo=UTC),
            id="min",
        ),
        pytest.param(
            MAX_INT64,
            datetime(2262, 4, 11, 23, 47, 16, 854775, tzinfo=UTC),
            id="max",
        ),
    ],
)
def test_to_datetime(value: int, expected: datetime):
    """
    Timestamps become datetimes in UTC, with their nanoseconds rounded toward the
    epoch.
    """
    result = Timestamp(value).to_datetime()
    assert result == expected
    assert result.tzinfo is UTC


@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param(0, "1970-01-01T00:00:00Z", id="epoch"),
        pytest.param(1, "1970-01-01T00:00:00.000000001Z", id="nanosecond"),
        pytest.param(-1, "1969-12-31T23:59:59.999999999Z", id="before-epoch"),
        pytest.param(1758024000_500000000, "2025-09-16T12:00:00.5Z", id="half"),
        pytest.param(NOON, "2025-09-16T12:00:00.123456789Z", id="nanoseconds"),
    ],
)
def test_timestamp_str(value: int, expected: str):
    """
    A timestamp is written in RFC 3339 with as many fractional digits as it needs,
    as Go's RFC3339Nano does, and parses back to itself.
    """
    ts = Timestamp(value)
    assert str(ts) == expected
    assert ts.isoformat() == expected
    assert Timestamp.parse(expected) == ts


@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param("2025-09-16T12:00:00Z", 1758024000_000000000, id="utc"),
        pytest.param("2025-09-16t12:00:00z", 1758024000_000000000, id="lower-case"),
        pytest.param("2025-09-16 12:00:00Z", 1758024000_000000000, id="space"),
        pytest.param("2025-09-16T08:00:00-04:00", 1758024000_000000000, id="offset"),
        pytest.param("2025-09-16T12:00:00.1Z", 1758024000_100000000, id="tenth"),
        pytest.param("2025-09-16T13:00:00.123456789+01:00", NOON, id="nanoseconds"),
    ],
)
def test_parse(value: str, expected: int):
    assert Timestamp.parse(value) == Timestamp(expected)


@pytest.mark.parametrize(
    "value,message",
    [
        pytest.param("", "not an RFC 3339 time", id="empty"),
        pytest.param("2025-09-16T12:00:00", "not an RFC 3339 time", id="no-zone"),
        pytest.param(
            "2025-09-16T12:00:00.1234567891Z", "not an RFC 3339 time", id="ten-digits"
        ),
        pytest.param("2025-02-30T12:00:00Z", "not a valid time", id="february-30"),
        pytest.param("1600-01-01T00:00:00Z", "out of the range", id="before-min"),
    ],
)
def test_parse_invalid(value: str, message: str):
    with pytest.raises(LaniUnrepresentableTime, match=message):
        Timestamp.parse(value)


def test_strftime():
    ts = Timestamp(NOON)
    assert ts.strftime("%Y-%m-%d %H:%M:%S.%f") == "2025-09-16 12:00:00.123456"
    assert ts.strftime("%d %b %Y") == "16 Sep 2025"


def test_round_trip():
    ts = Timestamp.from_datetime(datetime(2025, 9, 16, 12, 0, 0, 123456, tzinfo=UTC))
    encoder = Encoder()
    encoder.encode_time(ts)
    decoded = Decoder(encoder.getvalue()).decode_time()
    assert decoded == ts
    assert decoded is not None
    assert decoded.to_datetime() == ts.to_datetime()
