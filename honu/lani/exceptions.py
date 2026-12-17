"""
The errors of encoding and decoding lani, which are exported from honu with the other
errors. They live in the lani package, so that the lani package does not depend on
anything in honu but HonuError.

Since they subclass HonuError, this module imports honu.exceptions. So honu.exceptions
must not import lani when it is loaded: to decode a lani error reply, it imports lani
inside the function that decodes it.
"""

from ..exceptions import HonuError

__all__ = [
    "LaniError",
    "LaniInvalidBoolean",
    "LaniInvalidIPAddress",
    "LaniInvalidString",
    "LaniInvalidULID",
    "LaniInvalidVarint",
    "LaniOutOfRange",
    "LaniTrailingData",
    "LaniTruncated",
    "LaniUnknownCode",
    "LaniUnrepresentableTime",
]


class LaniError(HonuError, ValueError):
    """
    A value cannot be encoded in lani, or lani data cannot be decoded (see
    honu.lani).
    """

    default_message = "could not encode or decode lani"


class LaniTruncated(LaniError):
    """
    The lani data ends before the value that is being decoded does.
    """

    default_message = "the lani data ends before the value does"


class LaniInvalidVarint(LaniError):
    """
    A lani varint is longer than ten bytes, or holds a number that is too large for
    its type.
    """

    default_message = "could not decode a lani varint"


class LaniInvalidBoolean(LaniError):
    """
    A lani boolean is a byte other than 00 (false) or 01 (true).
    """

    default_message = "a lani boolean must be the byte 00 or 01"


class LaniInvalidString(LaniError):
    """
    A lani string is not valid UTF-8, or a string to encode holds a lone surrogate,
    which has no UTF-8 encoding.
    """

    default_message = "a lani string must be UTF-8"


class LaniOutOfRange(LaniError):
    """
    A value is outside the range of the lani type it is encoded as, such as a
    negative number as a uint64.
    """

    default_message = "the value is out of the range of its lani type"


class LaniInvalidULID(LaniError):
    """
    A value encoded as a lani ULID is not a ULID: 26 characters of Crockford's
    base32.
    """

    default_message = "a lani ULID must be 26 characters of Crockford's base32"


class LaniUnrepresentableTime(LaniError):
    """
    A time cannot be encoded in lani, which writes a time as int64 nanoseconds since
    the Unix epoch: it is outside the range of an int64 (before 1677-09-21 or after
    2262-04-11), it is the epoch itself (0 is reserved for the zero time), it is a
    datetime without a time zone, or it is a string that is not RFC 3339.
    """

    default_message = "the time cannot be represented as lani unix nanoseconds"


class LaniTrailingData(LaniError):
    """
    Bytes are left over after a lani value: the data holds more than one frame, or a
    frame holds more than the value that was decoded from it, such as the frame of
    another type.
    """

    default_message = "lani data remains after the value was decoded"


class LaniUnknownCode(LaniError):
    """
    A lani code, such as the uint8 code of an enumeration or the code of a region,
    has no known value, or a value has no lani code.
    """

    default_message = "the value has no lani code"


class LaniInvalidIPAddress(LaniError):
    """
    An IP address cannot be encoded in lani, which writes it as its 4 bytes (IPv4) or
    16 bytes (IPv6), or lani data holds an IP address of another length.
    """

    default_message = "a lani IP address must be 4 or 16 bytes"
