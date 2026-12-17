"""
The limits of the lani integer types and the layout of a uvarint, shared by the
encoder, the decoder, frames, and timestamps.
"""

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

# The longest uvarint of a 64-bit number is ten bytes; the tenth holds only 1 bit.
MAX_VARINT_LENGTH = 10
