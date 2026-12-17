"""
Test converting between datetimes and the int64 nanoseconds that lani encodes times
as.
"""

from datetime import UTC, datetime, timezone, timedelta

import pytest

from honu.lani import (
    MAX_TIME,
    MIN_TIME,
    Decoder,
    Encoder,
    datetime_to_ns,
    ns_to_datetime,
)
from honu.lani.exceptions import LaniUnrepresentableTime

MIN_INT64 = -(2**63)
MAX_INT64 = 2**63 - 1
EDT = timezone(timedelta(hours=-4))


@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param(None, None, id="zero-time"),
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
        pytest.param(MIN_TIME, MIN_INT64 + 808, id="min"),
        pytest.param(MAX_TIME, MAX_INT64 - 807, id="max"),
    ],
)
def test_datetime_to_ns(value: datetime | None, expected: int | None):
    assert datetime_to_ns(value) == expected


@pytest.mark.parametrize(
    "value,message",
    [
        pytest.param(datetime(2025, 9, 16, 12), "has no time zone", id="naive"),
        pytest.param(
            MIN_TIME - timedelta(microseconds=1), "out of the range", id="before-min"
        ),
        pytest.param(
            MAX_TIME + timedelta(microseconds=1), "out of the range", id="after-max"
        ),
    ],
)
def test_datetime_to_ns_unrepresentable(value: datetime, message: str):
    with pytest.raises(LaniUnrepresentableTime, match=message):
        datetime_to_ns(value)


@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param(None, None, id="zero-time"),
        pytest.param(1, datetime(1970, 1, 1, tzinfo=UTC), id="nanosecond"),
        pytest.param(
            1758024000_123456789,
            datetime(2025, 9, 16, 12, 0, 0, 123456, tzinfo=UTC),
            id="nanoseconds",
        ),
        pytest.param(
            -1758024000_123456789,
            datetime(1914, 4, 17, 11, 59, 59, 876544, tzinfo=UTC),
            id="nanoseconds-before-epoch",
        ),
        pytest.param(MIN_INT64, MIN_TIME, id="min"),
        pytest.param(MAX_INT64, MAX_TIME, id="max"),
    ],
)
def test_ns_to_datetime(value: int | None, expected: datetime | None):
    """
    Times are decoded in UTC, with their nanoseconds rounded toward the epoch.
    """
    result = ns_to_datetime(value)
    assert result == expected
    if result is not None:
        assert result.tzinfo is UTC


def test_time_limits():
    assert MIN_TIME.isoformat() == "1677-09-21T00:12:43.145225+00:00"
    assert MAX_TIME.isoformat() == "2262-04-11T23:47:16.854775+00:00"


def test_datetime_round_trip():
    value = datetime(2025, 9, 16, 12, 0, 0, 123456, tzinfo=UTC)
    encoder = Encoder()
    encoder.encode_time(datetime_to_ns(value))
    assert ns_to_datetime(Decoder(encoder.getvalue()).decode_time()) == value
