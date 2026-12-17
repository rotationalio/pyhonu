"""
The lani encoder, which writes values in the order a type's fields are encoded (see
pkg/lani/encode.go in rotationalio/honu).
"""

from collections.abc import Iterable

from .exceptions import LaniOutOfRange

__all__ = ["Encoder"]

MAX_UINT8 = (1 << 8) - 1
MAX_UINT32 = (1 << 32) - 1
MAX_UINT64 = (1 << 64) - 1
MIN_INT64 = -(1 << 63)
MAX_INT64 = (1 << 63) - 1

# The bytes of a uvarint hold 7 bits each, and every byte but the last has its high
# bit set.
VARINT_BITS = 7
VARINT_MASK = 0x7F
VARINT_MORE = 0x80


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
        followed by the bytes.
        """
        self.encode_bytes(value.encode("utf-8"))

    def encode_string_slice(self, values: Iterable[str] | None) -> None:
        """
        Encodes a list of strings as the number of strings as a uvarint followed by
        each string. None and an empty list are both a count of zero.
        """
        strings = list(values) if values is not None else []
        self.encode_uvarint(len(strings))
        for value in strings:
            self.encode_string(value)


def check_range(value: int, low: int, high: int, kind: str) -> None:
    """
    Raises LaniOutOfRange if the value is not between low and high, inclusive.
    """
    if not low <= value <= high:
        message = f"{value} is out of the range of a lani {kind}, from {low} to {high}"
        raise LaniOutOfRange(message)
