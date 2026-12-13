"""
Test the honu package metadata.
"""

from importlib.metadata import version

import honu


def test_version():
    """
    honu.__version__ matches the version of the installed distribution, which
    comes from pyproject.toml, so the two cannot drift apart.
    """
    assert honu.__version__ == version("honudb")
