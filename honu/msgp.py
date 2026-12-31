"""
The msgpack encoding of the API and metadata types, as the code that
github.com/tinylib/msgp generates for them in rotationalio/honu writes it.

A type that supports msgpack has a ``to_msgp`` method, which returns a map keyed by
the ``msg`` names of its fields, and a ``from_msgp`` class method, which decodes that
map. ``pack`` and ``unpack`` convert the maps to and from bytes.

Two things differ from what the msgpack package does on its own:

- Times are extension type 5: int64 seconds since the Unix epoch and int32
  nanoseconds, big-endian. ``unpack`` returns them as Timestamps, and Go's zero time
  as None.
- msgp writes Go's signed integers in the signed formats, so that 200 is an int16 and
  not a uint8. Wrap such a value in ``Signed``.
"""

import struct

from typing import Any, cast

import msgpack

from .lani import Timestamp
from .exceptions import InvalidReply

__all__ = ["Signed", "encode_time", "encode_timestamp", "pack", "unpack"]

# The extension type of a time, and the layout of its payload.
TIME_EXTENSION = 5
TIME = struct.Struct(">qi")

NANOSECONDS = 1_000_000_000

# Go's zero time, 0001-01-01T00:00:00Z, in seconds since the Unix epoch.
ZERO_TIME_SECONDS = -62_135_596_800


class Signed(int):
    """
    An integer that Go holds in a signed type, such as int or int64.
    """


def pack(value: object) -> bytes:
    """
    Returns the msgpack encoding of a value made of maps, lists, Signed integers,
    extension types, and the other values that the msgpack package can pack.
    """
    buffer = bytearray()
    write(buffer, msgpack.Packer(), value)
    return bytes(buffer)


def unpack(data: bytes) -> Any:  # noqa: ANN401 (any msgpack value)
    """
    Returns the value of a msgpack document. Raises InvalidReply if it cannot be
    decoded or has data after its value.
    """
    try:
        return msgpack.unpackb(data, ext_hook=decode_extension)
    except (TypeError, ValueError, OverflowError) as err:
        raise InvalidReply(f"{InvalidReply.default_message}: {err}") from err


def encode_time(seconds: int, nanoseconds: int) -> msgpack.ExtType:
    """
    Returns the extension value of a time.
    """
    return msgpack.ExtType(TIME_EXTENSION, TIME.pack(seconds, nanoseconds))


def encode_timestamp(value: Timestamp | None) -> msgpack.ExtType:
    """
    Returns the extension value of a Timestamp, or of Go's zero time for None.
    """
    if value is None:
        return encode_time(ZERO_TIME_SECONDS, 0)
    return encode_time(*divmod(value.nanoseconds, NANOSECONDS))


def decode_extension(code: int, data: bytes) -> Timestamp | msgpack.ExtType | None:
    if code != TIME_EXTENSION:
        return msgpack.ExtType(code, data)

    if len(data) != TIME.size:
        raise ValueError(f"a time has {TIME.size} bytes, not {len(data)}")

    seconds, nanoseconds = TIME.unpack(data)
    if seconds == ZERO_TIME_SECONDS and nanoseconds == 0:
        return None
    # Raises a ValueError for a time that a Timestamp cannot hold.
    return Timestamp(seconds * NANOSECONDS + nanoseconds)


def write(buffer: bytearray, packer: msgpack.Packer, value: object) -> None:
    # packer is only typed as returning None if it does not autoreset.
    if isinstance(value, Signed):
        buffer += signed(value)
    elif isinstance(value, dict):
        buffer += cast(bytes, packer.pack_map_header(len(value)))
        for key, item in value.items():
            write(buffer, packer, key)
            write(buffer, packer, item)
    # An ExtType is a tuple, but is not written as an array.
    elif isinstance(value, (list, tuple)) and not isinstance(value, msgpack.ExtType):
        buffer += cast(bytes, packer.pack_array_header(len(value)))
        for item in value:
            write(buffer, packer, item)
    else:
        buffer += cast(bytes, packer.pack(value))


def signed(value: int) -> bytes:
    """
    Returns an integer in the smallest of msgpack's signed formats, as msgp does.
    """
    if -32 <= value <= 127:
        return struct.pack(">b", value)
    for prefix, layout, bits in ((0xD0, "b", 8), (0xD1, "h", 16), (0xD2, "i", 32)):
        if -(1 << bits - 1) <= value < 1 << bits - 1:
            return struct.pack(f">B{layout}", prefix, value)
    return struct.pack(">Bq", 0xD3, value)
