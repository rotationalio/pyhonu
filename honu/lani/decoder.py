"""
The lani decoder, which reads values in the order a type's fields are encoded (see
pkg/lani/decode.go in rotationalio/honu).
"""

from uuid import UUID
from typing import Self, Protocol

from ..ulid import ulid_from_bytes
from .encoder import MAX_UINT32, VARINT_BITS, VARINT_MASK, VARINT_MORE
from .exceptions import (
    LaniTruncated,
    LaniTrailingData,
    LaniInvalidString,
    LaniInvalidVarint,
    LaniInvalidBoolean,
)

__all__ = ["Decodable", "Decoder"]

# The longest uvarint of a 64-bit number is ten bytes; the tenth holds only 1 bit.
MAX_VARINT_LENGTH = 10


class Decoder:
    """
    Reads lani values one after another from data, in the order that the fields of a
    type are encoded::

        decoder = Decoder(data)
        pid = decoder.decode_uint32()
        name = decoder.decode_string()

    Each method raises LaniTruncated if the data ends before the value does, and
    leaves the offset where it was when it raises an error.
    """

    def __init__(self, data: bytes | bytearray | memoryview, offset: int = 0) -> None:
        self._data = memoryview(data).cast("B")
        self.offset = offset

    @property
    def remaining(self) -> int:
        """
        The number of bytes after the offset that have not been decoded.
        """
        return len(self._data) - self.offset

    def decode_uvarint(self) -> int:
        """
        Decodes an unsigned integer of up to 64 bits from a uvarint. Raises
        LaniInvalidVarint if the uvarint holds more than 64 bits, which also stops it
        at ten bytes.
        """
        value, shift, index = 0, 0, self.offset
        while True:
            if index >= len(self._data):
                raise LaniTruncated()
            byte = self._data[index]

            # The tenth byte holds only the 64th bit, so it is 00 or 01 and ends the
            # uvarint.
            if shift == VARINT_BITS * (MAX_VARINT_LENGTH - 1) and byte > 1:
                raise LaniInvalidVarint("a lani varint holds more than 64 bits")

            value |= (byte & VARINT_MASK) << shift
            index += 1
            if not byte & VARINT_MORE:
                self.offset = index
                return value
            shift += VARINT_BITS

    def decode_varint(self) -> int:
        """
        Decodes a signed integer of up to 64 bits from a zig-zag varint.
        """
        value = self.decode_uvarint()
        return (value >> 1) ^ -(value & 1)

    def decode_uint8(self) -> int:
        """
        Decodes a uint8 from one raw byte.
        """
        return self._read(1)[0]

    def decode_uint32(self) -> int:
        """
        Decodes a uint32 from a uvarint. Raises LaniInvalidVarint if the number does
        not fit in 32 bits, rather than truncating it, as Go does.
        """
        offset = self.offset
        value = self.decode_uvarint()
        if value > MAX_UINT32:
            self.offset = offset
            raise LaniInvalidVarint("a lani uint32 holds more than 32 bits")
        return value

    def decode_uint64(self) -> int:
        """
        Decodes a uint64 from a uvarint.
        """
        return self.decode_uvarint()

    def decode_int64(self) -> int:
        """
        Decodes an int64 from a zig-zag varint.
        """
        return self.decode_varint()

    def decode_bool(self) -> bool:
        """
        Decodes a boolean from the byte 01 (true) or 00 (false). Raises
        LaniInvalidBoolean for any other byte.
        """
        if self.remaining < 1:
            raise LaniTruncated()
        byte = self._data[self.offset]
        if byte > 1:
            raise LaniInvalidBoolean(
                f"{LaniInvalidBoolean.default_message}, not {byte:02x}"
            )
        self.offset += 1
        return byte == 1

    def decode_bytes(self) -> bytes:
        """
        Decodes a byte slice from its length as a uvarint followed by its bytes. An
        empty or nil byte slice decodes as empty bytes.
        """
        offset = self.offset
        length = self.decode_uvarint()
        if length > self.remaining:
            # The length is not trusted: check it before reading any bytes.
            self.offset = offset
            raise LaniTruncated()
        return self._read(length)

    def decode_string(self) -> str:
        """
        Decodes a string from its UTF-8 bytes. Raises LaniInvalidString if they are
        not valid UTF-8.
        """
        offset = self.offset
        data = self.decode_bytes()
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError as err:
            self.offset = offset
            raise LaniInvalidString() from err

    def decode_string_slice(self) -> tuple[str, ...]:
        """
        Decodes a list of strings from the number of strings as a uvarint followed
        by each string. An empty or nil list decodes as an empty tuple.
        """
        offset = self.offset
        try:
            count = self.decode_uvarint()
            # Each string takes at least one byte, so a count larger than the bytes
            # that remain is truncated; checking it first bounds the loop.
            if count > self.remaining:
                raise LaniTruncated()
            return tuple(self.decode_string() for _ in range(count))
        except Exception:
            self.offset = offset
            raise

    def decode_ulid(self) -> str:
        """
        Decodes a ULID from its 16 bytes, as its 26 uppercase characters.
        """
        return ulid_from_bytes(self._read(16))

    def decode_uuid(self) -> UUID:
        """
        Decodes a UUID from its 16 bytes.
        """
        return UUID(bytes=self._read(16))

    def decode_time(self) -> int | None:
        """
        Decodes a time from an int64 as nanoseconds since the Unix epoch, or None for
        0, which is Go's zero time. Use ns_to_datetime to convert it to a datetime.
        """
        return self.decode_int64() or None

    def decode_struct[T: Decodable](self, kind: type[T]) -> T | None:
        """
        Decodes a struct nested in another struct: None for the byte 00, or for the
        byte 01, the struct that kind.decode_lani reads from the fields that follow.
        """
        offset = self.offset
        try:
            if not self.decode_bool():
                return None
            return kind.decode_lani(self)
        except Exception:
            self.offset = offset
            raise

    def decode_struct_list[T: Decodable](self, kind: type[T]) -> tuple[T | None, ...]:
        """
        Decodes a list of structs from the number of structs as a uvarint followed by
        each struct as a nested struct, which is None if its not-nil flag is 00. An
        empty or nil list decodes as an empty tuple.
        """
        offset = self.offset
        try:
            count = self.decode_uvarint()
            # Each struct takes at least its one-byte flag, so a count larger than
            # the bytes that remain is truncated; checking it first bounds the loop.
            if count > self.remaining:
                raise LaniTruncated()
            return tuple(self.decode_struct(kind) for _ in range(count))
        except Exception:
            self.offset = offset
            raise

    def decode_frame[T: Decodable](self, kind: type[T]) -> T:
        """
        Decodes a value from a frame: the size of its encoding as a uvarint, followed
        by the encoding. Raises LaniTruncated if the data ends before the frame does,
        or the frame before the value does, and LaniTrailingData if the value does
        not use all of the frame.
        """
        offset = self.offset
        try:
            frame = Decoder(self.decode_bytes())
            value = kind.decode_lani(frame)
            if frame.remaining:
                raise LaniTrailingData(
                    f"{frame.remaining} bytes remain after the lani {kind.__name__} "
                    "was decoded"
                )
        except Exception:
            self.offset = offset
            raise
        return value

    def _read(self, length: int) -> bytes:
        """
        Returns the next length bytes, and advances the offset past them. Raises
        LaniTruncated if fewer bytes remain.
        """
        if length > self.remaining:
            raise LaniTruncated()
        data = bytes(self._data[self.offset : self.offset + length])
        self.offset += length
        return data


class Decodable(Protocol):
    """
    A type that can be decoded from lani: decode_lani reads its fields, in order,
    with the decoder's methods, and returns a new instance.
    """

    @classmethod
    def decode_lani(cls, decoder: Decoder) -> Self: ...
