"""
Test database, collection, and index names, with cases ported from the Go tests in
rotationalio/honu (pkg/metadata/names_test.go), so that both clients canonicalize and
validate names the same way, and cases where Python's own case mapping and digit
tests differ from Go's.
"""

import pytest

from honu.names import validate_name, canonical_name
from honu.exceptions import EmptyName, InvalidName, NameCharacter, NameDigitStart


@pytest.mark.parametrize(
    "name,canonical",
    [
        pytest.param("", "", id="empty"),
        pytest.param("reef", "reef", id="lowercase"),
        pytest.param("REEF", "reef", id="uppercase"),
        pytest.param("Reef_Turtles-2", "reef_turtles-2", id="mixed-case"),
        pytest.param("\u00c9l\u00e8ve", "\u00e9l\u00e8ve", id="composed"),
        pytest.param("E\u0301le\u0300ve", "\u00e9l\u00e8ve", id="decomposed"),
        pytest.param("\u212aing", "king", id="kelvin-sign"),
        pytest.param("ПРИМЕР", "пример", id="non-latin"),
        pytest.param("你好", "你好", id="uncased"),
        pytest.param("Straße", "straße", id="sharp-s-kept"),
        pytest.param("İstanbul", "istanbul", id="dotted-capital-i"),
        pytest.param("ΟΔΟΣ", "οδοσ", id="final-sigma"),
        pytest.param("\u01c5", "\u01c6", id="title-case-digraph"),
        pytest.param("Two Words", "two words", id="invalid-name-kept"),
    ],
)
def test_canonical_name(name: str, canonical: str):
    """
    The canonical name is normalized to NFC and lowercased one character at a time,
    as Go's strings.ToLower does.
    """
    assert canonical_name(name) == canonical
    assert canonical_name(canonical) == canonical


def test_canonical_name_differs_from_lower():
    """
    Python's str.lower differs from Go for these names, so canonical_name must not
    use it on the whole name.
    """
    assert "İstanbul".lower() != canonical_name("İstanbul")
    assert "ΟΔΟΣ".lower() != canonical_name("ΟΔΟΣ")


@pytest.mark.parametrize(
    "name",
    [
        pytest.param("myVariable", id="myVariable"),
        pytest.param("età", id="età"),
        pytest.param("你好", id="你好"),
        pytest.param("_variable1", id="_variable1"),
        pytest.param("_42", id="_42"),
        pytest.param("a೬", id="a೬"),
        pytest.param("t0", id="t0"),
        pytest.param("my_awesome_collection", id="my_awesome_collection"),
        pytest.param("_my_protected_collection", id="_my_protected_collection"),
        pytest.param("my-cool-collection", id="my-cool-collection"),
        pytest.param("ends-with-dash-", id="ends-with-dash-"),
        pytest.param("ends_with_underscore_", id="ends_with_underscore_"),
        pytest.param("_starts_with_underscore", id="_starts_with_underscore"),
        pytest.param("élève", id="élève"),
        pytest.param("Straße", id="Straße"),
        pytest.param("пример", id="пример"),
        pytest.param("שלום", id="שלום"),
        pytest.param("こんにちは", id="こんにちは"),
        pytest.param("안녕하세요", id="안녕하세요"),
        pytest.param("résumé", id="résumé"),
        pytest.param("naïve", id="naïve"),
        pytest.param("español", id="español"),
        pytest.param("über", id="über"),
        pytest.param("E\u0301le\u0300ve", id="decomposed"),
        pytest.param("REEF", id="uppercase"),
        pytest.param("_", id="underscore"),
        pytest.param("İstanbul", id="dotted-capital-i"),
    ],
)
def test_validate_name(name: str):
    validate_name(name)


@pytest.mark.parametrize(
    "name,exception",
    [
        pytest.param("", EmptyName, id="empty"),
        pytest.param("1variable", NameDigitStart, id="digit-start"),
        pytest.param("\u0cecvariable", NameDigitStart, id="kannada-digit-start"),
        pytest.param("variable name", NameCharacter, id="space"),
        pytest.param("variable-name!", NameCharacter, id="punctuation"),
        pytest.param("-starts-with-dash", NameDigitStart, id="dash-start"),
        pytest.param("abc\u203bdef", NameCharacter, id="reference-mark"),
        pytest.param("_\U0001f929_", NameCharacter, id="emoji"),
        pytest.param("\u0301reef", NameCharacter, id="leading-combining-accent"),
        pytest.param("reef/ducks", NameCharacter, id="slash"),
        pytest.param("reef.db", NameCharacter, id="period"),
        pytest.param("reef\u00b2", NameCharacter, id="superscript-digit"),
        pytest.param("\u2167", NameCharacter, id="roman-numeral"),
    ],
)
def test_validate_name_invalid(name: str, exception: type[InvalidName]):
    """
    An invalid name raises the subclass of InvalidName for the rule it breaks, which
    is also a ValueError.
    """
    with pytest.raises(exception):
        validate_name(name)

    with pytest.raises(ValueError):
        validate_name(name)


@pytest.mark.parametrize(
    "name,message",
    [
        pytest.param("", "identifier names cannot be empty", id="empty"),
        pytest.param(
            "two words",
            "identifier names cannot contain spaces or punctuation: "
            "invalid character ' ' at position 3",
            id="space",
        ),
        pytest.param(
            "Café!",
            "identifier names cannot contain spaces or punctuation: "
            "invalid character '!' at position 4",
            id="character-index",
        ),
        pytest.param(
            "Cafe\u0301!",
            "identifier names cannot contain spaces or punctuation: "
            "invalid character '!' at position 4",
            id="index-in-canonical-name",
        ),
        pytest.param("1reef", "identifier names cannot start with a digit", id="digit"),
    ],
)
def test_validate_name_message(name: str, message: str):
    """
    The messages are Go's, and the position of an invalid character is its index in
    the canonical name, where Go reports its byte offset in UTF-8.
    """
    with pytest.raises(InvalidName) as excinfo:
        validate_name(name)
    assert str(excinfo.value) == message
