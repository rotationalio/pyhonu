"""
The text form of the values of an index query, which the replica parses by the type
of the indexed field (see FormatValue in pkg/index/parse.go in rotationalio/honu).
"""

import math
import base64

from uuid import UUID
from decimal import Decimal
from datetime import datetime

from .lani import Timestamp
from .exceptions import InvalidRequest

# The Python types of the values that an index query can match. A ULID is a str.
type IndexValue = str | bytes | int | float | bool | datetime | Timestamp | UUID


def format_value(value: IndexValue) -> str:
    """
    Returns the value as the text of a query parameter: a str as it is, bytes in
    standard base64, a bool as true or false, numbers and UUIDs as Go writes them,
    and a datetime or Timestamp as an RFC 3339 time in UTC.

    Raises InvalidRequest for a value of any other type, including None, and
    LaniUnrepresentableTime for a datetime without a time zone, since its instant is
    not known, or one outside the range of a Timestamp.
    """
    # The base class methods write the value of a subclass, such as a StrEnum, rather
    # than its name. A bool is also an int, so it is checked first.
    match value:
        case str():
            return str.__str__(value)
        case bytes() | bytearray() | memoryview():
            return base64.b64encode(value).decode("ascii")
        case bool():
            return "true" if value else "false"
        case int():
            return int.__repr__(value)
        case float():
            return _format_float(value)
        case datetime():
            return str(Timestamp.from_datetime(value))
        case Timestamp() | UUID():
            return str(value)
        case _:
            message = f"an index value cannot be a {type(value).__name__}"
            raise InvalidRequest(f"{InvalidRequest.default_message}: {message}")


def _format_float(value: float) -> str:
    """
    Returns the float as Go's strconv.FormatFloat(value, 'g', -1, 64) does: the
    fewest digits that give the same float, with an exponent if it is less than -4
    or at least 6.
    """
    if math.isnan(value):
        return "NaN"
    if math.isinf(value):
        return "+Inf" if value > 0 else "-Inf"

    number = Decimal(float.__repr__(value)).normalize()
    if number == 0 or -4 <= number.adjusted() < 6:
        return f"{number:f}"

    precision = len(number.as_tuple().digits) - 1
    return f"{value:.{precision}e}"
