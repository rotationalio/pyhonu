"""
Convert between region names, such as "lke-us-east-1a", and the uint32 codes that
lani writes for them, such as 1840060. The codes come from the Go region package
(go.rtnl.ai/x/region); scripts/regions.py generates the table in region_codes.py.

An empty name is region 0, which Go calls "unknown". A code that this client does not
know, such as a region added after it was released, is named by its digits, so that
it is not lost when it is decoded and encoded again::

    region_code("lke-us-east-1a")  # 1840060
    region_name(1840060)  # "lke-us-east-1a"
    region_name(1840099)  # "1840099"
"""

from .region_codes import REGION_CODES
from .lani.constants import MAX_UINT32
from .lani.exceptions import LaniOutOfRange, LaniUnknownCode

__all__ = ["REGION_CODES", "region_code", "region_name"]

# The name of each region by its code.
REGION_NAMES: dict[int, str] = {code: name for name, code in REGION_CODES.items()}


def region_code(name: str) -> int:
    """
    Returns the code of a region from its name, in any case and with hyphens,
    underscores, or spaces, or from its code as digits. An empty name is region 0.
    Raises LaniUnknownCode for an unknown name, and LaniOutOfRange for digits that
    are not a uint32.
    """
    name = name.strip()
    if not name:
        return 0

    if name.isascii() and name.isdigit():
        code = int(name)
        if code > MAX_UINT32:
            raise LaniOutOfRange(f"region code {code} is larger than a uint32")
        return code

    normalized = name.lower().replace("_", "-").replace(" ", "-")
    try:
        return REGION_CODES[normalized]
    except KeyError:
        raise LaniUnknownCode(f"{name!r} is not a known region") from None


def region_name(code: int) -> str:
    """
    Returns the name of a region from its code: "" for 0, the region's name if it
    is known, or the code as digits if it is not.
    """
    if code == 0:
        return ""
    return REGION_NAMES.get(code, str(code))
