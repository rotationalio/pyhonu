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
    "LaniInvalidString",
    "LaniInvalidVarint",
    "LaniOutOfRange",
    "LaniTruncated",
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
    A lani string is not valid UTF-8.
    """

    default_message = "a lani string must be UTF-8"


class LaniOutOfRange(LaniError):
    """
    A value is outside the range of the lani type it is encoded as, such as a
    negative number as a uint64.
    """

    default_message = "the value is out of the range of its lani type"
