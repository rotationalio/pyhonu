from enum import IntEnum, StrEnum
from typing import NamedTuple, cast
from pathlib import Path
from datetime import UTC, datetime, timezone, timedelta
from collections import OrderedDict
from dataclasses import dataclass

import pytest
import msgpack

from honu import (
    Object,
    Metadata,
    HonuError,
    Timestamp,
    NotMsgpack,
    InvalidMsgpack,
    MsgpackDocument,
    MsgpackTrailingData,
    UnencodableDocument,
    decode_msgpack,
    encode_msgpack,
)

MSGPACK = "application/msgpack"

# The document that the Go client's EncodeMsgpack wrote for the Duck of
# testdata/msgpack/generate.
GO_DOCUMENT = Path(__file__).parent / "testdata" / "msgpack" / "mallard.msgpack"


class Point(NamedTuple):
    x: int
    y: int


@dataclass(frozen=True, slots=True)
class Duck:
    name: str
    seen: tuple[Point, ...]


class Custom:
    def asdict(self) -> dict[str, object]:
        return {"duck": Duck("mallard", ())}


class Color(StrEnum):
    GREEN = "green"


class Rank(IntEnum):
    FIRST = 1


def document(data: bytes, mime: str = MSGPACK) -> Object:
    return Object(metadata=Metadata(mime=mime), data=data)


def round_trip(value: object) -> object:
    return decode_msgpack(document(*encode_msgpack(value)))


@pytest.mark.parametrize(
    "value",
    [
        pytest.param(None, id="none"),
        pytest.param(True, id="bool"),
        pytest.param(-(2**63), id="min_int64"),
        pytest.param(2**64 - 1, id="max_uint64"),
        pytest.param(0.95, id="float"),
        pytest.param("straße", id="str"),
        pytest.param(b"\x00\xff", id="bytes"),
        pytest.param([1, [2, "three"]], id="list"),
        pytest.param({"a": {"b": []}}, id="dict"),
        pytest.param({1: "one"}, id="int_keys"),
        pytest.param(datetime(2026, 4, 12, 7, 30, 0, 123456, UTC), id="time"),
        pytest.param(datetime(1, 1, 1, tzinfo=UTC), id="go_zero_time"),
        pytest.param(datetime(1969, 12, 31, 23, 59, 59, 500000, UTC), id="pre_epoch"),
        pytest.param(msgpack.ExtType(42, b"x"), id="other_extension"),
    ],
)
def test_round_trip(value: object):
    assert round_trip(value) == value


@pytest.mark.parametrize(
    "value, expected",
    [
        pytest.param((1, 2), [1, 2], id="tuple"),
        pytest.param(Point(1, 2), {"x": 1, "y": 2}, id="named_tuple"),
        pytest.param(
            Duck("teal", (Point(1, 2),)),
            {"name": "teal", "seen": [{"x": 1, "y": 2}]},
            id="nested_dataclass",
        ),
        pytest.param(
            [Custom()], [{"duck": {"name": "mallard", "seen": []}}], id="asdict"
        ),
        pytest.param(
            OrderedDict(a=Point(1, 2)), {"a": {"x": 1, "y": 2}}, id="subclass"
        ),
        pytest.param({Color.GREEN: Rank.FIRST}, {"green": 1}, id="enums"),
        pytest.param(
            datetime(2026, 4, 12, 3, 30, tzinfo=timezone(timedelta(hours=-4))),
            datetime(2026, 4, 12, 7, 30, tzinfo=UTC),
            id="time_zone",
        ),
        pytest.param(
            Timestamp(1_500_000_999),
            datetime(1970, 1, 1, 0, 0, 1, 500000, UTC),
            id="timestamp",
        ),
    ],
)
def test_converted(value: object, expected: object):
    assert round_trip(value) == expected


@pytest.mark.parametrize(
    "value, seconds, nanoseconds",
    [
        pytest.param(datetime(1970, 1, 1, 0, 0, 1, 5, UTC), 1, 5000, id="datetime"),
        pytest.param(Timestamp(1_000_000_007), 1, 7, id="timestamp"),
        pytest.param(Timestamp(-1), -1, 999_999_999, id="before_epoch"),
    ],
)
def test_time_extension(value: object, seconds: int, nanoseconds: int):
    payload = seconds.to_bytes(8, signed=True) + nanoseconds.to_bytes(4, signed=True)
    # An ext8 of 12 bytes with extension type 5, as msgp writes times in Go.
    assert encode_msgpack(value) == MsgpackDocument(b"\xc7\x0c\x05" + payload, MSGPACK)


def test_standard_timestamp():
    when = datetime(2026, 4, 12, 7, 30, tzinfo=UTC)
    data = cast(bytes, msgpack.packb(when, datetime=True))
    assert decode_msgpack(document(data)) == when


@pytest.mark.parametrize(
    "value",
    [
        pytest.param(object(), id="object"),
        pytest.param({1, 2}, id="set"),
        pytest.param(Duck, id="class"),
        pytest.param(datetime(2026, 4, 12), id="naive_time"),
        pytest.param(2**64, id="large_int"),
    ],
)
def test_unencodable(value: object):
    with pytest.raises(UnencodableDocument):
        encode_msgpack(value)


def test_unencodable_cycle():
    value: list[object] = []
    value.append(value)
    with pytest.raises(UnencodableDocument):
        encode_msgpack(value)


@pytest.mark.parametrize(
    "mime",
    [
        pytest.param("Application/MsgPack", id="case"),
        pytest.param("application/msgpack; charset=binary", id="parameters"),
    ],
)
def test_decode_mime(mime: str):
    assert decode_msgpack(document(b"\x01", mime)) == 1


@pytest.mark.parametrize(
    "obj, error",
    [
        pytest.param(document(b"\x01", ""), NotMsgpack, id="no_mime"),
        pytest.param(document(b"{}", "application/json"), NotMsgpack, id="json"),
        pytest.param(document(b"\x01\xc0"), MsgpackTrailingData, id="trailing"),
        pytest.param(document(b""), InvalidMsgpack, id="empty"),
        pytest.param(document(b"\x92\x01"), InvalidMsgpack, id="truncated"),
        pytest.param(document(b"\xc1"), InvalidMsgpack, id="malformed"),
        pytest.param(document(b"\xd4\x05\x00"), InvalidMsgpack, id="short_time"),
        pytest.param(document(b"\x81\x90\x01"), InvalidMsgpack, id="array_key"),
    ],
)
def test_decode_errors(obj: Object, error: type[HonuError]):
    with pytest.raises(error):
        decode_msgpack(obj)


def test_decode_go_document():
    assert decode_msgpack(document(GO_DOCUMENT.read_bytes())) == {
        "name": "mallard",
        "wingspan": 0.95,
        # Go wrote 123456789 nanoseconds; a datetime holds the microseconds.
        "banded": datetime(2026, 4, 12, 7, 30, 0, 123456, UTC),
        # The zero time of Go.
        "released": datetime(1, 1, 1, tzinfo=UTC),
        "tags": ["dabbling", "migratory"],
        "sightings": {"pond": 12},
        "ring": b"\x00\xff",
        "nest": {"eggs": 9, "occupied": True},
    }
