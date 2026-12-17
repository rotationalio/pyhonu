"""
Test the objects of a collection: a document and the metadata of its version.
"""

from honu.objects import Object, ObjectState
from honu.metadata import Scalar, Version, Metadata


def test_object():
    metadata = Metadata(
        object_id="01KCDH9B8XQ0A1N7V5JZQ2R3T0",
        version=Version(Scalar(1, 1)),
        mime="text/plain",
    )
    obj = Object(metadata=metadata, data=b"quack")
    assert obj.data == b"quack"
    assert obj.metadata.mime == "text/plain"
    assert obj == Object(metadata=metadata, data=b"quack")
    assert obj != Object(metadata=metadata, data=b"honk")


def test_object_repr():
    """
    The repr of an object shows the size of its document, not the document.
    """
    obj = Object(metadata=Metadata(mime="text/plain"), data=b"quack" * 1000)
    assert "<5000 bytes>" in repr(obj)
    assert "quack" not in repr(obj)
    assert repr(obj).startswith("Object(metadata=Metadata(")


def test_object_state():
    assert list(ObjectState) == [
        ObjectState.NOT_FOUND,
        ObjectState.LIVE,
        ObjectState.DELETED,
    ]
