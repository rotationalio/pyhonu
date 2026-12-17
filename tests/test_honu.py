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


def test_client_exports():
    assert honu.Client is honu.client.Client
    assert honu.AsyncClient is honu.client.AsyncClient
    assert honu.StatusReply is honu.api.StatusReply
    for name in ("Client", "AsyncClient", "StatusReply"):
        assert name in honu.__all__


def test_object_exports():
    assert honu.Metadata is honu.metadata.Metadata
    assert honu.CountReply is honu.api.CountReply
    assert honu.Object is honu.objects.Object
    assert honu.ObjectState is honu.objects.ObjectState
    assert honu.detect_mime is honu.mime.detect_mime
    for name in ("Metadata", "CountReply", "Object", "ObjectState", "detect_mime"):
        assert name in honu.__all__
