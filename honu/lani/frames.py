"""
Marshal values to frames, unmarshal them, and read frames from a stream.

A frame is a value that is sent or stored on its own: the size of the value's
encoding in bytes as a uvarint, followed by the encoding. A Scalar of 8.12 is the
frame 02080c::

    data = marshal(Scalar(8, 12))  # b"\\x02\\x08\\x0c"
    scalar = unmarshal(data, Scalar)

The size lets a reader find the end of a value without decoding it, so a FrameReader
can split a stream into frames as its chunks arrive.
"""

from collections.abc import Iterator

from .decoder import Decoder, Decodable
from .encoder import Encoder, Encodable
from .constants import VARINT_MORE, MAX_VARINT_LENGTH
from .exceptions import LaniTruncated, LaniTrailingData, LaniInvalidVarint

__all__ = ["FrameReader", "decode", "marshal", "unmarshal"]


def marshal(value: Encodable) -> bytes:
    """
    Returns the frame of a value: the size of its encoding as a uvarint, followed by
    the encoding.
    """
    encoder = Encoder()
    encoder.encode_frame(value)
    return encoder.getvalue()


def unmarshal[T: Decodable](data: bytes | bytearray | memoryview, kind: type[T]) -> T:
    """
    Returns the value of a type decoded from data that is exactly one frame, as
    marshal returns. Raises LaniTruncated if the data ends before the frame or the
    value does, and LaniTrailingData if bytes follow the frame or remain in the frame
    after the value is decoded.
    """
    decoder = Decoder(data)
    value = decoder.decode_frame(kind)
    if decoder.remaining:
        raise LaniTrailingData(
            f"{decoder.remaining} bytes follow the frame of the lani {kind.__name__}"
        )
    return value


def decode[T: Decodable](data: bytes | bytearray | memoryview, kind: type[T]) -> T:
    """
    Returns the value of a type decoded from its encoding without a frame, such as a
    frame that a FrameReader returns. Raises LaniTruncated if the data ends before
    the value does, and LaniTrailingData if bytes remain after it.
    """
    decoder = Decoder(data)
    value = kind.decode_lani(decoder)
    if decoder.remaining:
        raise LaniTrailingData(
            f"{decoder.remaining} bytes remain after the lani {kind.__name__} was "
            "decoded"
        )
    return value


class FrameReader:
    """
    Splits a stream of frames into the encoding of each frame, without doing any I/O:
    feed it the chunks of a body as they arrive, and iterate over it for the frames
    that are complete::

        reader = FrameReader()
        for chunk in body:
            reader.feed(chunk)
            for frame in reader:
                scalar = decode(frame, Scalar)
        reader.close()

    A frame may be split across chunks, and a chunk may hold many frames. The size of
    a frame is not trusted: the reader holds only the bytes it has been fed, rather
    than a buffer of the size a frame claims.
    """

    def __init__(self) -> None:
        self._buffer = bytearray()
        # The start of the first frame that has not been read; the bytes before it
        # are dropped when the next chunk is fed.
        self._offset = 0

    @property
    def pending(self) -> int:
        """
        The number of bytes that have been fed but are not yet part of a complete
        frame.
        """
        return len(self._buffer) - self._offset

    def feed(self, data: bytes | bytearray | memoryview) -> None:
        """
        Adds the next chunk of the stream.
        """
        del self._buffer[: self._offset]
        self._offset = 0
        self._buffer += data

    def read_frame(self) -> bytes | None:
        """
        Returns the encoding of the next frame, without its size, or None if the
        whole frame has not been fed yet. Raises LaniInvalidVarint if the size of the
        frame is not a uvarint.
        """
        span = self._frame_at(self._offset)
        if span is None:
            return None
        start, self._offset = span
        return bytes(self._buffer[start : self._offset])

    def read_kind_frame(self) -> tuple[int, bytes] | None:
        """
        Returns the next kind byte and the encoding of the frame that follows it, as
        in an object stream, or None if they have not both been fed yet.
        """
        if self.pending < 1:
            return None
        span = self._frame_at(self._offset + 1)
        if span is None:
            return None
        kind = self._buffer[self._offset]
        start, self._offset = span
        return kind, bytes(self._buffer[start : self._offset])

    def _frame_at(self, position: int) -> tuple[int, int] | None:
        """
        Returns where the encoding of the frame whose size is at a position of the
        buffer starts and ends, or None if the whole frame has not been fed yet.
        """
        # The size is decoded only once all of its bytes have arrived: the last byte
        # of a uvarint is the first without its high bit set.
        header = bytes(self._buffer[position : position + MAX_VARINT_LENGTH])
        if all(byte & VARINT_MORE for byte in header):
            if len(header) == MAX_VARINT_LENGTH:
                raise LaniInvalidVarint("a lani varint holds more than 64 bits")
            return None

        decoder = Decoder(header)
        size = decoder.decode_uvarint()
        start = position + decoder.offset
        if size > len(self._buffer) - start:
            return None
        return start, start + size

    def __iter__(self) -> Iterator[bytes]:
        """
        Returns each complete frame that has been fed, in order, and stops at the
        first frame that is incomplete.
        """
        while (frame := self.read_frame()) is not None:
            yield frame

    def close(self) -> None:
        """
        Checks that the stream ended at the end of a frame. Raises LaniTruncated if
        the bytes of an incomplete frame remain.
        """
        if self.pending:
            raise LaniTruncated(
                f"the lani stream ends with {self.pending} bytes of an incomplete frame"
            )
