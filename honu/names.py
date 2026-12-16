"""
Database, collection, and index names, as in pkg/metadata/names.go of
rotationalio/honu.

Names are case-insensitive. A replica stores and compares a name in its canonical
form, so ``Reef``, ``REEF``, and ``reef`` are the same database::

    >>> canonical_name("Reef")
    'reef'

A valid name has only letters, digits, underscores, and dashes, and does not start
with a digit or a dash. validate_name checks the canonical form, which is the form the
replica stores, so ``Cafe`` followed by a combining acute accent is valid because it
composes to ``café``.
"""

import unicodedata

from .exceptions import EmptyName, NameCharacter, NameDigitStart

__all__ = ["canonical_name", "validate_name"]

# The lowercase letter of the only character whose full lowercase mapping in Python is
# more than one character: Python lowercases U+0130 (İ) to "i" and a combining dot
# above, but Go maps it to "i" alone.
SIMPLE_LOWERCASE = {"İ": "i"}


def canonical_name(name: str) -> str:
    """
    Returns the canonical form of a name: normalized to Unicode NFC and then
    lowercased, as Go's CanonicalName does.

    Go lowercases each character on its own, so this does too. Python's str.lower
    would differ for U+0130 (İ), and would lowercase a Σ at the end of a word to ς
    rather than σ.
    """
    return "".join(
        SIMPLE_LOWERCASE.get(char) or char.lower()
        for char in unicodedata.normalize("NFC", name)
    )


def validate_name(name: str) -> None:
    """
    Raises an InvalidName error if the canonical form of the name is not a valid
    name: EmptyName if it is empty, NameCharacter if it has a character other than a
    letter, a decimal digit, an underscore, or a dash, and NameDigitStart if it starts
    with a digit or a dash.

    The position in a NameCharacter message is the index of the character in the
    canonical name. (Go reports its byte offset in UTF-8 instead, which differs for a
    name with characters outside ASCII.)
    """
    canonical = canonical_name(name)
    if not canonical:
        raise EmptyName()

    for index, char in enumerate(canonical):
        # str.isalpha matches Go's unicode.IsLetter (the L categories), and
        # str.isdecimal matches unicode.IsDigit (the Nd category).
        if not (char.isalpha() or char.isdecimal() or char in "_-"):
            raise NameCharacter(
                f"{NameCharacter.default_message}: "
                f"invalid character '{char}' at position {index}"
            )

        if index == 0 and (char.isdecimal() or char == "-"):
            raise NameDigitStart()
