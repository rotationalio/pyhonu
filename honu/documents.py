"""
Store Python values as msgpack documents, a compact JSON representation, similar
to the msgpack helpers of the Go client in rotationalio/honu (pkg/client).

Times are msgpack **extension type 5**, which github.com/tinylib/msgp writes in Go: a
12-byte payload of int64 seconds since the Unix epoch and int32 nanoseconds, both
big-endian. It is not the standard msgpack timestamp, extension type -1, so other
msgpack libraries need a hook to read it.
"""

import struct

from typing import Any, NamedTuple, cast
from datetime import UTC, datetime, timedelta
from dataclasses import fields, is_dataclass

import msgpack

from .lani import Timestamp
from .objects import Object
from .exceptions import (
    MSGPACK,
    NotMsgpack,
    InvalidMsgpack,
    MsgpackTrailingData,
    UnencodableDocument,
)

__all__ = ["MsgpackDocument", "decode_msgpack", "encode_msgpack"]

# The extension type of a time, and the layout of its payload.
TIME_EXTENSION = 5
TIME = struct.Struct(">qi")

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


class MsgpackDocument(NamedTuple):
    """
    A msgpack document and its MIME type, in the order that create_object and
    update_object take them.
    """

    data: bytes
    mime: str


def encode_msgpack(value: object) -> MsgpackDocument:
    """
    Encodes a value as a msgpack document, to store it in an object::

        client.create_object("ducks", *encode_msgpack(duck))

    The value can be None, a bool, int, float, str, bytes, list, tuple, dict,
    datetime, or honu.Timestamp, or hold them. A dataclass, a named tuple, or any
    object with an asdict or _asdict method is written as a map, keyed by its field
    names, at any depth.

    A datetime or Timestamp is written as extension type 5, not as the standard
    msgpack timestamp.

    Raises UnencodableDocument for any other type, a datetime without a time zone,
    an int outside 64 bits, or a value nested too deeply (or in itself).
    """
    try:
        # strict_types sends tuples and subclasses of the standard types to convert,
        # so that a named tuple is not written as an array.
        packed = msgpack.packb(value, default=convert, strict_types=True)
    except (TypeError, ValueError, OverflowError, RecursionError) as err:
        raise UnencodableDocument(
            f"could not encode the document as msgpack: {err}"
        ) from err
    # packb is only typed as returning None for a Packer that does not autoreset.
    return MsgpackDocument(cast(bytes, packed), MSGPACK)


def decode_msgpack(obj: Object) -> Any:  # noqa: ANN401
    """
    Decodes the msgpack document of an object. Maps are dicts and arrays are lists;
    dataclasses and named tuples are not rebuilt.

    Times, in extension type 5 or the standard timestamp (type -1), are datetimes in
    UTC, which drop the nanoseconds past the microsecond. Other extension types are
    msgpack.ExtType values.

    Raises NotMsgpack if the MIME type of the object is not application/msgpack,
    MsgpackTrailingData if the document has data after its value, and InvalidMsgpack
    if it cannot be decoded.
    """
    mime = obj.metadata.mime
    if mime.split(";", 1)[0].strip().lower() != MSGPACK:
        raise NotMsgpack(f"the document of the object is not {MSGPACK}: {mime!r}")

    try:
        return msgpack.unpackb(
            obj.data, ext_hook=decode_extension, timestamp=3, strict_map_key=False
        )
    except msgpack.ExtraData as err:
        raise MsgpackTrailingData() from err
    except (TypeError, ValueError, OverflowError) as err:
        raise InvalidMsgpack(f"could not decode the msgpack document: {err}") from err


def convert(value: object) -> object:
    """
    Returns a value that msgpack can pack in place of one that it cannot.
    """
    if isinstance(value, datetime):
        if value.utcoffset() is None:
            raise UnencodableDocument(
                f"{value.isoformat()} has no time zone, so its instant is not known"
            )
        since = value - EPOCH
        seconds = since // timedelta(seconds=1)
        return encode_time(seconds, since.microseconds * 1000)

    # Before the dataclasses, since a Timestamp is one.
    if isinstance(value, Timestamp):
        return encode_time(*divmod(value.nanoseconds, 1_000_000_000))

    if not isinstance(value, type):
        for name in ("asdict", "_asdict"):
            method = getattr(value, name, None)
            if callable(method):
                return method()

        if is_dataclass(value):
            return {f.name: getattr(value, f.name) for f in fields(value)}

    # Subclasses of the standard types, as the types themselves.
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, (list, tuple)):
        return list(value)
    if isinstance(value, str):
        return str.__str__(value)
    if isinstance(value, int):
        return int.__int__(value)
    if isinstance(value, float):
        return float.__float__(value)
    if isinstance(value, (bytes, bytearray)):
        return bytes(memoryview(value))

    raise TypeError(f"cannot encode a {type(value).__name__}")


def encode_time(seconds: int, nanoseconds: int) -> msgpack.ExtType:
    return msgpack.ExtType(TIME_EXTENSION, TIME.pack(seconds, nanoseconds))


def decode_extension(code: int, data: bytes) -> datetime | msgpack.ExtType:
    if code != TIME_EXTENSION:
        return msgpack.ExtType(code, data)

    if len(data) != TIME.size:
        raise ValueError(f"a time has {TIME.size} bytes, not {len(data)}")
    seconds, nanoseconds = TIME.unpack(data)
    return EPOCH + timedelta(seconds=seconds, microseconds=nanoseconds // 1000)
