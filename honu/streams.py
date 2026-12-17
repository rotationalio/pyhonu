"""
Read and write the lani bodies of replies that hold many values: object streams,
which the routes that list objects and versions reply with, and collection lists.

Both readers are sans-I/O: feed them the chunks of a body as they arrive, and
iterate over them for the values that are complete::

    reader = ObjectStreamReader()
    for chunk in body:
        reader.feed(chunk)
        for obj in reader:
            print(obj.metadata.object_id)
    status = reader.close()  # raises if the stream was cut short
"""

from collections.abc import Iterable, Iterator

from .api import StreamStatus
from .lani import Encoder, FrameReader, decode
from .objects import Object
from .metadata import Collection
from .lani.exceptions import LaniTruncated, LaniUnknownCode, LaniTrailingData

__all__ = [
    "FRAME_OBJECT",
    "FRAME_STATUS",
    "CollectionListReader",
    "ObjectStreamReader",
    "encode_collection_list",
    "encode_object_stream",
]

# The kind byte before each frame of an object stream.
FRAME_OBJECT = 0x01
FRAME_STATUS = 0x02


class ObjectStreamReader:
    """
    Reads an object stream: a stored object frame for each object, each after the
    kind byte 01, and then one status frame after the kind byte 02. Iterating over
    the reader returns the objects that are complete; the status is set once its
    frame arrives.

    Raises LaniUnknownCode for a kind other than 01 or 02, and LaniTrailingData for
    bytes after the status frame. close() raises LaniTruncated if the stream ended
    before its status frame.
    """

    def __init__(self) -> None:
        self._frames = FrameReader()
        self.status: StreamStatus | None = None

    def feed(self, data: bytes | bytearray | memoryview) -> None:
        """
        Adds the next chunk of the stream.
        """
        if self.status is not None and data:
            raise LaniTrailingData("data follows the status frame of the stream")
        self._frames.feed(data)

    def __iter__(self) -> Iterator[Object]:
        """
        Returns each complete object that has been fed, in order, and reads the
        status frame if it has arrived.
        """
        while (item := self._frames.read_kind_frame()) is not None:
            kind, frame = item
            if kind == FRAME_OBJECT:
                yield decode(frame, Object)
            elif kind == FRAME_STATUS:
                self.status = decode(frame, StreamStatus)
                if self._frames.pending:
                    raise LaniTrailingData(
                        f"{self._frames.pending} bytes follow the status frame of "
                        "the stream"
                    )
                return
            else:
                raise LaniUnknownCode(f"{kind:02x} is not the kind of a stream frame")

    def close(self) -> StreamStatus:
        """
        Checks that the stream ended with its status frame, and returns the status.
        Raises LaniTruncated if the stream ended before it.
        """
        self._frames.close()
        if self.status is None:
            raise LaniTruncated("the stream ended before its status frame")
        return self.status


class CollectionListReader:
    """
    Reads a list of collections: a frame for each collection, read until the end of
    the body. An empty body is an empty list. close() raises LaniTruncated if the
    body ends inside a frame.
    """

    def __init__(self) -> None:
        self._frames = FrameReader()

    def feed(self, data: bytes | bytearray | memoryview) -> None:
        """
        Adds the next chunk of the body.
        """
        self._frames.feed(data)

    def __iter__(self) -> Iterator[Collection]:
        """
        Returns each complete collection that has been fed, in order.
        """
        for frame in self._frames:
            yield decode(frame, Collection)

    def close(self) -> None:
        """
        Checks that the body ended at the end of a frame.
        """
        self._frames.close()


def encode_object_stream(objects: Iterable[Object], status: StreamStatus) -> bytes:
    """
    Returns an object stream of the objects, ending with the status frame.
    """
    encoder = Encoder()
    for obj in objects:
        encoder.encode_uint8(FRAME_OBJECT)
        encoder.encode_frame(obj)
    encoder.encode_uint8(FRAME_STATUS)
    encoder.encode_frame(status)
    return encoder.getvalue()


def encode_collection_list(collections: Iterable[Collection]) -> bytes:
    """
    Returns a list of collections: the frame of each collection, one after another.
    """
    encoder = Encoder()
    for collection in collections:
        encoder.encode_frame(collection)
    return encoder.getvalue()
