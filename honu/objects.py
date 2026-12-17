"""
The objects of a collection: a document and the metadata of its version.
"""

from enum import Enum
from typing import Self
from dataclasses import dataclass

from .lani import Decoder, Encoder
from .metadata import Metadata
from .lani.exceptions import LaniUnknownCode

__all__ = ["Object", "ObjectState"]

# The version of the format that Honu stores an object in, which is the first byte
# of a stored object in lani.
STORAGE_VERSION = 1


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

    def encode_lani(self, encoder: Encoder) -> None:
        """
        Encodes the object in lani as Honu stores it: the storage version, the
        document as bytes, and the metadata as a nested struct. A tombstone has no
        document; its version says that it is deleted.
        """
        encoder.encode_uint8(STORAGE_VERSION)
        encoder.encode_bytes(self.data)
        encoder.encode_struct(self.metadata)

    @classmethod
    def decode_lani(cls, decoder: Decoder) -> Self:
        """
        Decodes a stored object. Raises LaniUnknownCode for a storage version other
        than 1. An empty document and a nil document both decode as empty bytes, and
        nil metadata as empty metadata.
        """
        offset = decoder.offset
        version = decoder.decode_uint8()
        if version != STORAGE_VERSION:
            decoder.offset = offset
            raise LaniUnknownCode(f"lani storage version {version} is not known")
        data = decoder.decode_bytes()
        metadata = decoder.decode_struct(Metadata)
        return cls(metadata=metadata or Metadata(), data=data)
