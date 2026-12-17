"""
Convert between datetimes and the times that lani encodes: int64 nanoseconds since
the Unix epoch, with None for Go's zero time.

Lani cannot encode the epoch itself, because 0 is reserved for the zero time, or any
time outside the range of an int64, from MIN_TIME to MAX_TIME. A datetime holds only
microseconds, so a time with nanoseconds loses them when it becomes a datetime::

    ns = datetime_to_ns(datetime(2025, 9, 16, 12, tzinfo=UTC))  # 1758024000000000000
    ns_to_datetime(1758024000123456789)  # 2025-09-16 12:00:00.123456+00:00
"""

from datetime import UTC, datetime, timedelta

from .encoder import MAX_INT64, MIN_INT64
from .exceptions import LaniUnrepresentableTime

__all__ = [
    "MAX_TIME",
    "MIN_TIME",
    "datetime_to_ns",
    "ns_to_datetime",
]

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

# The first and last times of int64 nanoseconds, 1677-09-21T00:12:43.145224192Z and
# 2262-04-11T23:47:16.854775807Z, rounded toward the epoch to the microsecond.
MIN_TIME = EPOCH + timedelta(microseconds=-(-MIN_INT64 // 1000))
MAX_TIME = EPOCH + timedelta(microseconds=MAX_INT64 // 1000)


def datetime_to_ns(value: datetime | None) -> int | None:
    """
    Returns a datetime as nanoseconds since the Unix epoch, or None for None (the
    zero time). Raises LaniUnrepresentableTime for a datetime without a time zone,
    since its instant is not known, or one outside the range of an int64.

    The epoch itself returns 0, which Encoder.encode_time rejects.
    """
    if value is None:
        return None
    if value.utcoffset() is None:
        raise LaniUnrepresentableTime(
            f"{value.isoformat()} has no time zone, so its instant is not known"
        )

    ns = (value - EPOCH) // timedelta(microseconds=1) * 1000
    if not MIN_INT64 <= ns <= MAX_INT64:
        raise LaniUnrepresentableTime(
            f"{value.isoformat()} is out of the range of lani unix nanoseconds"
        )
    return ns


def ns_to_datetime(value: int | None) -> datetime | None:
    """
    Returns nanoseconds since the Unix epoch as a datetime in UTC, or None for None
    (the zero time). A datetime cannot hold nanoseconds, so they are rounded toward
    the epoch to the microsecond.
    """
    if value is None:
        return None

    # Rounding toward the epoch, rather than down, keeps the earliest times within
    # MIN_TIME, so that datetime_to_ns can convert them back.
    micros = value // 1000 if value >= 0 else -(-value // 1000)
    return EPOCH + timedelta(microseconds=micros)
