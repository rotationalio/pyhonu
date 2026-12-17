"""
Test converting between region names and the codes that lani writes for them.
"""

import pytest

from honu.regions import REGION_CODES, region_code, region_name
from honu.lani.exceptions import LaniOutOfRange, LaniUnknownCode


@pytest.mark.parametrize(
    "name,code",
    [
        pytest.param("lke-us-east-1a", 1840060, id="linode"),
        pytest.param("gcp-us-west-4c", 2840362, id="gcp"),
        pytest.param("localhost", 1, id="localhost"),
        pytest.param("staging", 4, id="staging"),
    ],
)
def test_region_codes(name: str, code: int):
    assert region_code(name) == code
    assert region_name(code) == name


@pytest.mark.parametrize(
    "name",
    [
        pytest.param("LKE_US_EAST_1A", id="go-constant"),
        pytest.param(" Lke-Us-East-1a ", id="mixed-case-and-spaces"),
        pytest.param("lke us east 1a", id="spaces"),
        pytest.param("1840060", id="digits"),
    ],
)
def test_region_code_forms(name: str):
    """
    A region name is accepted in the forms that Go's region.Parse accepts.
    """
    assert region_code(name) == 1840060


@pytest.mark.parametrize(
    "name",
    [pytest.param("", id="empty"), pytest.param("unknown", id="unknown")],
)
def test_region_zero(name: str):
    """
    An empty name and Go's "unknown" are region 0, which decodes as an empty name.
    """
    assert region_code(name) == 0
    assert region_name(0) == ""


def test_unknown_region_code():
    """
    A code this client does not know is named by its digits, so that it encodes as
    the same code again.
    """
    assert 1840099 not in REGION_CODES.values()
    assert region_name(1840099) == "1840099"
    assert region_code(region_name(1840099)) == 1840099


def test_unknown_region_name():
    with pytest.raises(LaniUnknownCode, match="'lke-mars-1a' is not a known region"):
        region_code("lke-mars-1a")


def test_region_code_too_large():
    with pytest.raises(LaniOutOfRange, match="larger than a uint32"):
        region_code(str(2**32))


def test_region_table():
    """
    The generated table has every region of the Go package once, by its JSON name.
    """
    assert len(REGION_CODES) == 128
    assert len(set(REGION_CODES.values())) == len(REGION_CODES)
    assert all(name == name.lower() and "_" not in name for name in REGION_CODES)
