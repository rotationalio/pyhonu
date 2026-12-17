"""
Timestamps, the times that lani encodes: int64 nanoseconds since the Unix epoch.

A Timestamp keeps the nanoseconds that a datetime cannot hold, and converts to and
from datetimes and RFC 3339 strings::

    ts = Timestamp.parse("2025-09-16T12:00:00.123456789Z")
    ts.nanoseconds  # 1758024000123456789
    str(ts)  # "2025-09-16T12:00:00.123456789Z"
    ts.to_datetime()  # 2025-09-16 12:00:00.123456+00:00

Go's zero time is None rather than a Timestamp.
"""

import re
import time

from typing import Self, ClassVar
from datetime import UTC, datetime, timedelta
from dataclasses import dataclass

from .constants import MAX_INT64, MIN_INT64
from .exceptions import LaniUnrepresentableTime

__all__ = ["Timestamp"]

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
NANOSECONDS = 1_000_000_000

# An RFC 3339 time, with up to nine fractional digits; datetime parses only six.
RFC3339 = re.compile(
    r"(?P<seconds>\d{4}-\d\d-\d\d[Tt ]\d\d:\d\d:\d\d)(?:\.(?P<fraction>\d{1,9}))?"
    r"(?P<zone>[Zz]|[+-]\d\d:\d\d)"
)


@dataclass(frozen=True, order=True, slots=True)
class Timestamp:
    """
    An instant as int64 nanoseconds since the Unix epoch, from 1677-09-21 to
    2262-04-11 (Timestamp.min to Timestamp.max). Timestamps are immutable, hashable,
    and ordered.

    Raises LaniUnrepresentableTime for nanoseconds outside the range of an int64.
    Encoder.encode_time also rejects the epoch itself, Timestamp(0), since lani
    encodes the zero time as 0.
    """

    nanoseconds: int

    min: ClassVar["Timestamp"]
    max: ClassVar["Timestamp"]

    def __post_init__(self) -> None:
        if not MIN_INT64 <= self.nanoseconds <= MAX_INT64:
            raise LaniUnrepresentableTime(
                f"{self.nanoseconds} is out of the range of lani unix nanoseconds, "
                f"from {MIN_INT64} to {MAX_INT64}"
            )

    @classmethod
    def now(cls) -> Self:
        """
        Returns the current time, to the nanosecond if the clock has them.
        """
        return cls(time.time_ns())

    @classmethod
    def from_datetime(cls, value: datetime) -> Self:
        """
        Returns the timestamp of a datetime. Raises LaniUnrepresentableTime for a
        datetime without a time zone, since its instant is not known, or one outside
        the range of a Timestamp.
        """
        if value.utcoffset() is None:
            raise LaniUnrepresentableTime(
                f"{value.isoformat()} has no time zone, so its instant is not known"
            )
        return cls((value - EPOCH) // timedelta(microseconds=1) * 1000)

    @classmethod
    def parse(cls, value: str) -> Self:
        """
        Returns the timestamp of an RFC 3339 time with up to nine fractional digits,
        such as "2025-09-16T12:00:00.123456789Z" or "2025-09-16T08:00:00-04:00".
        Raises LaniUnrepresentableTime if the value is not one, or is outside the
        range of a Timestamp.
        """
        match = RFC3339.fullmatch(value)
        if match is None:
            raise LaniUnrepresentableTime(f"{value!r} is not an RFC 3339 time")

        zone = "+00:00" if match["zone"] in "Zz" else match["zone"]
        try:
            seconds = datetime.fromisoformat(match["seconds"] + zone) - EPOCH
        except ValueError as err:
            raise LaniUnrepresentableTime(f"{value!r} is not a valid time") from err

        fraction = int((match["fraction"] or "").ljust(9, "0"))
        return cls(seconds // timedelta(seconds=1) * NANOSECONDS + fraction)

    def to_datetime(self) -> datetime:
        """
        Returns the timestamp as a datetime in UTC. A datetime cannot hold
        nanoseconds, so they are rounded toward the epoch to the microsecond.
        """
        # Rounding toward the epoch, rather than down, keeps Timestamp.min within the
        # range that from_datetime accepts.
        ns = self.nanoseconds
        micros = ns // 1000 if ns >= 0 else -(-ns // 1000)
        return EPOCH + timedelta(microseconds=micros)

    def strftime(self, format: str) -> str:  # noqa: A002 (the name datetime uses)
        """
        Formats the timestamp in UTC as datetime.strftime does. %f gives only the
        microseconds.
        """
        return self.to_datetime().strftime(format)

    def isoformat(self) -> str:
        """
        Returns the timestamp as an RFC 3339 string in UTC, the same as str().
        """
        return str(self)

    def __str__(self) -> str:
        """
        Returns the timestamp as an RFC 3339 string in UTC with as many fractional
        digits as it needs, as Go's RFC3339Nano does: "2025-09-16T12:00:00Z" or
        "2025-09-16T12:00:00.5Z".
        """
        seconds, fraction = divmod(self.nanoseconds, NANOSECONDS)
        text = (EPOCH + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%S")
        if fraction:
            text += "." + f"{fraction:09d}".rstrip("0")
        return text + "Z"


Timestamp.min = Timestamp(MIN_INT64)
Timestamp.max = Timestamp(MAX_INT64)
