"""
Test the lani errors, which are defined in honu.lani.exceptions and exported from
honu with the other errors.
"""

import pytest

import honu

from honu.lani import exceptions
from honu.exceptions import HonuError
from honu.lani.exceptions import (
    LaniError,
    LaniTruncated,
    LaniOutOfRange,
    LaniInvalidULID,
    LaniUnknownCode,
    LaniTrailingData,
    LaniInvalidString,
    LaniInvalidVarint,
    LaniInvalidBoolean,
    LaniUnrepresentableTime,
)


@pytest.mark.parametrize(
    "cls,message",
    [
        pytest.param(LaniError, "could not encode or decode lani", id="lani"),
        pytest.param(
            LaniTruncated, "the lani data ends before the value does", id="truncated"
        ),
        pytest.param(
            LaniInvalidVarint, "could not decode a lani varint", id="invalid-varint"
        ),
        pytest.param(
            LaniInvalidBoolean,
            "a lani boolean must be the byte 00 or 01",
            id="invalid-boolean",
        ),
        pytest.param(
            LaniInvalidString, "a lani string must be UTF-8", id="invalid-string"
        ),
        pytest.param(
            LaniOutOfRange,
            "the value is out of the range of its lani type",
            id="out-of-range",
        ),
        pytest.param(
            LaniInvalidULID,
            "a lani ULID must be 26 characters of Crockford's base32",
            id="invalid-ulid",
        ),
        pytest.param(
            LaniUnrepresentableTime,
            "the time cannot be represented as lani unix nanoseconds",
            id="unrepresentable-time",
        ),
        pytest.param(
            LaniTrailingData,
            "lani data remains after the value was decoded",
            id="trailing-data",
        ),
        pytest.param(LaniUnknownCode, "the value has no lani code", id="unknown-code"),
    ],
)
def test_lani_errors(cls: type[LaniError], message: str):
    """
    Lani errors can be caught as LaniError, ValueError, or HonuError.
    """
    err = cls()
    assert isinstance(err, LaniError)
    assert isinstance(err, ValueError)
    assert isinstance(err, HonuError)
    assert str(err) == message


def test_exported_from_package():
    for name in exceptions.__all__:
        assert getattr(honu, name) is getattr(exceptions, name)
        assert name in honu.__all__
