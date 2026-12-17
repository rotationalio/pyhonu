"""
Lani, the binary format that Honu stores metadata in and sends to clients that accept
``application/honu+lani``, as specified at https://honudb.dev/architecture/lani/
(pkg/lani in rotationalio/honu is the reference).

Lani has no field names or type tags: each type writes its fields in a fixed order
with an Encoder, and reads them back in the same order with a Decoder.
"""

from .frames import FrameReader, decode, marshal, unmarshal
from .decoder import Decoder, Decodable
from .encoder import Encoder, Encodable
from .timestamps import MAX_TIME, MIN_TIME, datetime_to_ns, ns_to_datetime

__all__ = [
    "MAX_TIME",
    "MIN_TIME",
    "Decodable",
    "Decoder",
    "Encodable",
    "Encoder",
    "FrameReader",
    "datetime_to_ns",
    "decode",
    "marshal",
    "ns_to_datetime",
    "unmarshal",
]
