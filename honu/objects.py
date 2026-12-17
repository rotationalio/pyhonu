"""
The objects of a collection: a document and the metadata of its version.
"""

from enum import Enum
from dataclasses import dataclass

from .metadata import Metadata

__all__ = ["Object", "ObjectState"]


class ObjectState(Enum):
    """
    Whether an object exists in a collection: it was never created (or was destroyed
    and its tombstone removed), it is live, or it was deleted and its latest version
    is a tombstone.
    """

    NOT_FOUND = "not_found"
    LIVE = "live"
    DELETED = "deleted"


@dataclass(frozen=True)
class Object:
    """
    A version of an object: its document as bytes, and its metadata, which holds the
    MIME type of the document (such as "application/json") for decoding it.
    """

    metadata: Metadata
    data: bytes

    def __repr__(self) -> str:
        # A document can be large, so show only its size.
        return f"Object(metadata={self.metadata!r}, data=<{len(self.data)} bytes>)"
