"""
The lani encoder, which writes values in the order a type's fields are encoded (see
pkg/lani/encode.go in rotationalio/honu).
"""

from uuid import UUID
from typing import Protocol
from datetime import datetime
from collections.abc import Iterable

from ..ulid import is_ulid, ulid_to_bytes
from .constants import (
    MAX_INT64,
    MAX_UINT8,
    MIN_INT64,
    MAX_UINT32,
    MAX_UINT64,
    VARINT_BITS,
    VARINT_MASK,
    VARINT_MORE,
)
from .exceptions import (
    LaniOutOfRange,
    LaniInvalidULID,
    LaniInvalidString,
    LaniUnrepresentableTime,
)
from .timestamps import Timestamp

__all__ = ["Encodable", "Encoder"]


class Encoder:
    """
    Writes lani values one after another into a buffer, in the order that the fields
    of a type are encoded::

        encoder = Encoder()
        encoder.encode_uint32(8)
        encoder.encode_string("honu")
        data = encoder.getvalue()

    Each method raises LaniOutOfRange for a value outside the range of its type, and
    writes nothing in that case.
    """

    def __init__(self) -> None:
        self._buffer = bytearray()

    def getvalue(self) -> bytes:
        """
        Returns the bytes that have been encoded.
        """
        return bytes(self._buffer)

    def __len__(self) -> int:
        return len(self._buffer)

    def encode_uvarint(self, value: int) -> None:
        """
        Encodes an unsigned integer of up to 64 bits as a uvarint: 7 bits per byte,
        least significant first, with the high bit set on every byte but the last.
        """
        check_range(value, 0, MAX_UINT64, "uvarint")
        while value > VARINT_MASK:
            self._buffer.append((value & VARINT_MASK) | VARINT_MORE)
            value >>= VARINT_BITS
        self._buffer.append(value)

    def encode_varint(self, value: int) -> None:
        """
        Encodes a signed integer of up to 64 bits as a zig-zag varint, which maps 0,
        -1, 1, -2, ... to 0, 1, 2, 3, ... so that small negative numbers stay small.
        """
        check_range(value, MIN_INT64, MAX_INT64, "int64")
        self.encode_uvarint(((value << 1) ^ (value >> 63)) & MAX_UINT64)

    def encode_uint8(self, value: int) -> None:
        """
        Encodes a uint8 as one raw byte, not as a uvarint.
        """
        check_range(value, 0, MAX_UINT8, "uint8")
        self._buffer.append(value)

    def encode_uint32(self, value: int) -> None:
        """
        Encodes a uint32 as a uvarint.
        """
        check_range(value, 0, MAX_UINT32, "uint32")
        self.encode_uvarint(value)

    def encode_uint64(self, value: int) -> None:
        """
        Encodes a uint64 as a uvarint.
        """
        check_range(value, 0, MAX_UINT64, "uint64")
        self.encode_uvarint(value)

    def encode_int64(self, value: int) -> None:
        """
        Encodes an int64 as a zig-zag varint.
        """
        self.encode_varint(value)

    def encode_bool(self, value: bool) -> None:
        """
        Encodes a boolean as the byte 01 for true or 00 for false.
        """
        self._buffer.append(1 if value else 0)

    def encode_bytes(self, value: bytes | bytearray | memoryview | None) -> None:
        """
        Encodes a byte slice as its length as a uvarint followed by its bytes. None
        and empty bytes are both a length of zero.
        """
        data = bytes(value) if value is not None else b""
        self.encode_uvarint(len(data))
        self._buffer += data

    def encode_string(self, value: str) -> None:
        """
        Encodes a string as its UTF-8 bytes: the number of bytes, not characters,
        followed by the bytes. Raises LaniInvalidString if the string holds a lone
        surrogate, which has no UTF-8 encoding.
        """
        try:
            data = value.encode("utf-8")
        except UnicodeEncodeError as err:
            raise LaniInvalidString() from err
        self.encode_bytes(data)

    def encode_string_slice(self, values: Iterable[str] | None) -> None:
        """
        Encodes a list of strings as the number of strings as a uvarint followed by
        each string. None and an empty list are both a count of zero.
        """
        strings = list(values) if values is not None else []
        length = len(self._buffer)
        try:
            self.encode_uvarint(len(strings))
            for value in strings:
                self.encode_string(value)
        except Exception:
            del self._buffer[length:]
            raise

    def encode_ulid(self, value: str) -> None:
        """
        Encodes a ULID, given as its 26 characters, as its 16 bytes. Raises
        LaniInvalidULID if the value is not a ULID.
        """
        if not is_ulid(value):
            raise LaniInvalidULID(f"{LaniInvalidULID.default_message}, not {value!r}")
        self._buffer += ulid_to_bytes(value)

    def encode_uuid(self, value: UUID) -> None:
        """
        Encodes a UUID as its 16 bytes.
        """
        self._buffer += value.bytes

    def encode_time(self, value: Timestamp | datetime | int | None) -> None:
        """
        Encodes a time as its nanoseconds since the Unix epoch, as an int64. The time
        is a Timestamp, a datetime with a time zone, or an int of nanoseconds since
        the epoch. None is Go's zero time, which is encoded as 0.

        Raises LaniUnrepresentableTime for the epoch itself, since it cannot be told
        apart from the zero time, for a time outside the range of an int64, and for a
        datetime without a time zone.
        """
        if value is None:
            self.encode_int64(0)
            return

        if isinstance(value, datetime):
            value = Timestamp.from_datetime(value)
        elif not isinstance(value, Timestamp):
            value = Timestamp(value)

        if value.nanoseconds == 0:
            raise LaniUnrepresentableTime(
                "lani cannot encode the Unix epoch, since 0 is the zero time"
            )
        self.encode_int64(value.nanoseconds)

    def encode_struct(self, value: "Encodable | None") -> None:
        """
        Encodes a struct nested in another struct: the byte 00 if it is None, or the
        byte 01 followed by its fields, which it writes with encode_lani.
        """
        length = len(self._buffer)
        try:
            self.encode_bool(value is not None)
            if value is not None:
                value.encode_lani(self)
        except Exception:
            del self._buffer[length:]
            raise

    def encode_struct_list(self, values: "Iterable[Encodable | None] | None") -> None:
        """
        Encodes a list of structs as the number of structs as a uvarint, followed by
        each struct as a nested struct with its own not-nil flag. None and an empty
        list are both a count of zero.
        """
        structs = list(values) if values is not None else []
        length = len(self._buffer)
        try:
            self.encode_uvarint(len(structs))
            for value in structs:
                self.encode_struct(value)
        except Exception:
            del self._buffer[length:]
            raise

    def encode_frame(self, value: "Encodable") -> None:
        """
        Encodes a value as a frame: the size of its encoding as a uvarint, followed
        by the encoding. Frames are written only at the top level, one value after
        another; a struct inside another struct is a nested struct.
        """
        inner = Encoder()
        value.encode_lani(inner)
        self.encode_bytes(inner._buffer)


class Encodable(Protocol):
    """
    A type that can be encoded in lani: encode_lani writes its fields, in order, with
    the encoder's methods.
    """

    def encode_lani(self, encoder: Encoder) -> None: ...


def check_range(value: int, low: int, high: int, kind: str) -> None:
    """
    Raises LaniOutOfRange if the value is not between low and high, inclusive.
    """
    if not low <= value <= high:
        message = f"{value} is out of the range of a lani {kind}, from {low} to {high}"
        raise LaniOutOfRange(message)
