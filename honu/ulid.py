"""
Generate and check ULIDs, the sortable unique identifiers that Honu uses for the IDs
of requests and objects.

A ULID is 128 bits: a 48-bit timestamp in milliseconds since the Unix epoch, followed
by 80 random bits, written as 26 characters of Crockford's base32
(https://github.com/ulid/spec). ULIDs generated in different milliseconds sort in the
order they were generated.
"""

import time
import secrets

__all__ = ["is_ulid", "new_ulid", "ulid_from_bytes", "ulid_to_bytes"]

# Crockford's base32 alphabet, which leaves out I, L, O, and U.
# cspell:disable-next-line
ENCODING = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"

# The largest timestamp a ULID can hold, in milliseconds (in the year 10889).
MAX_TIMESTAMP = (1 << 48) - 1


def new_ulid(timestamp_ms: int | None = None) -> str:
    """
    Returns a new ULID as a string of 26 characters, for the current time or for a
    timestamp in milliseconds since the Unix epoch.
    """
    if timestamp_ms is None:
        timestamp_ms = time.time_ns() // 1_000_000
    if not 0 <= timestamp_ms <= MAX_TIMESTAMP:
        raise ValueError(f"timestamp must be between 0 and {MAX_TIMESTAMP}")

    value = timestamp_ms << 80 | int.from_bytes(secrets.token_bytes(10))

    # 26 characters of 5 bits each hold 130 bits, so the first holds only 3.
    return "".join(ENCODING[(value >> shift) & 0x1F] for shift in range(125, -1, -5))


def is_ulid(value: str) -> bool:
    """
    Returns True if the value is a ULID: 26 characters of Crockford's base32, in any
    case, whose first character is at most 7 (since it holds only 3 bits).
    """
    return (
        len(value) == 26
        and value[0] <= "7"
        and all(char in ENCODING for char in value.upper())
    )


def ulid_to_bytes(value: str) -> bytes:
    """
    Returns the 16 bytes of a ULID, most significant first, from its 26 characters
    in any case. Raises ValueError if the value is not a ULID.
    """
    if not is_ulid(value):
        raise ValueError(f"{value!r} is not a ULID")
    number = 0
    for char in value.upper():
        number = number << 5 | ENCODING.index(char)
    return number.to_bytes(16)


def ulid_from_bytes(data: bytes | bytearray | memoryview) -> str:
    """
    Returns the ULID of 16 bytes, most significant first, as 26 uppercase
    characters. Raises ValueError if there are not 16 bytes.
    """
    if len(data) != 16:
        raise ValueError(f"a ULID is 16 bytes, not {len(data)}")
    number = int.from_bytes(data)
    return "".join(ENCODING[(number >> shift) & 0x1F] for shift in range(125, -1, -5))
