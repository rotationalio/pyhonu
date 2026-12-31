from typing import Any

import pytest
import msgpack

from honu.api import (
    Reply,
    CountReply,
    StatusReply,
    StreamStatus,
    RestoreRequest,
    AuthenticateReply,
    AuthenticateRequest,
)
from honu.lani import Timestamp
from honu.msgp import Signed, pack, unpack, encode_timestamp
from honu.exceptions import ErrorDetail, InvalidReply


@pytest.mark.parametrize(
    "value, expected",
    [
        pytest.param(0, "00", id="zero"),
        pytest.param(127, "7f", id="one-byte-max"),
        pytest.param(128, "d10080", id="int16"),
        pytest.param(200, "d100c8", id="status-code"),
        pytest.param(32768, "d200008000", id="int32"),
        pytest.param(1 << 31, "d30000000080000000", id="int64"),
        pytest.param(-32, "e0", id="one-byte-min"),
        pytest.param(-33, "d0df", id="int8"),
        pytest.param(-129, "d1ff7f", id="negative-int16"),
    ],
)
def test_pack_signed(value: int, expected: str):
    data = pack(Signed(value))
    assert data.hex() == expected
    assert unpack(data) == value


@pytest.mark.parametrize(
    "value, expected",
    [
        pytest.param(
            Timestamp(1_758_024_000_123_456_789),
            "c70c050000000068c95140075bcd15",
            id="nanoseconds",
        ),
        pytest.param(
            Timestamp(-1), "c70c05ffffffffffffffff3b9ac9ff", id="before-epoch"
        ),
        pytest.param(Timestamp(0), "c70c05000000000000000000000000", id="epoch"),
        pytest.param(None, "c70c05fffffff1886e090000000000", id="zero-time"),
    ],
)
def test_pack_time(value: Timestamp | None, expected: str):
    data = pack(encode_timestamp(value))
    assert data.hex() == expected
    assert unpack(data) == value


@pytest.mark.parametrize(
    "value",
    [
        pytest.param({"a": [1, "b", b"c", None, True]}, id="nested"),
        pytest.param({str(i): i for i in range(16)}, id="map16"),
        pytest.param(list(range(16)), id="array16"),
        pytest.param(msgpack.ExtType(9, b"data"), id="other-extension"),
    ],
)
def test_pack_like_msgpack(value: object):
    data = pack(value)
    assert data == msgpack.packb(value)
    assert unpack(data) == value


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(b"", id="empty"),
        pytest.param(b"\x81", id="truncated"),
        pytest.param(b"\x00\x00", id="trailing-data"),
        pytest.param(b"\xd6\x05\x00\x00\x00\x00", id="short-time"),
        pytest.param(pack(msgpack.ExtType(5, b"\x7f" + b"\x00" * 11)), id="far-time"),
    ],
)
def test_unpack_invalid(data: bytes):
    with pytest.raises(InvalidReply):
        unpack(data)


@pytest.mark.parametrize(
    "value, keys",
    [
        pytest.param(StatusReply("ok"), ["status"], id="status-empty"),
        pytest.param(
            StatusReply("ok", "1h", "v0.9.0"),
            ["status", "uptime", "version"],
            id="status",
        ),
        pytest.param(
            AuthenticateRequest("admin", "secret"),
            ["username", "password"],
            id="authenticate-request",
        ),
        pytest.param(
            AuthenticateReply("token", Timestamp(1_758_024_000_000_000_001)),
            ["token", "expires"],
            id="authenticate-reply",
        ),
        pytest.param(
            AuthenticateReply("token"), ["token", "expires"], id="authenticate-never"
        ),
        pytest.param(CountReply(1000), ["count"], id="count"),
        pytest.param(Reply(), ["success"], id="reply-empty"),
        pytest.param(
            Reply(False, "bad request", (ErrorDetail("name", "is required"),)),
            ["success", "error", "errors"],
            id="reply-errors",
        ),
        pytest.param(RestoreRequest("8.12"), ["version"], id="restore"),
        pytest.param(StreamStatus(200), ["code", "count"], id="stream-status"),
        pytest.param(
            StreamStatus(500, "failed", 3),
            ["code", "message", "count"],
            id="stream-status-error",
        ),
    ],
)
def test_api_types(value: Any, keys: list[str]):  # noqa: ANN401
    data = pack(value.to_msgp())
    decoded = unpack(data)
    assert list(decoded) == keys
    assert type(value).from_msgp(decoded) == value


def test_reply_skips_nil_details():
    data = {"success": False, "errors": [None, {"field": "a", "error": "b"}]}
    assert Reply.from_msgp(data).errors == (ErrorDetail("a", "b"),)


@pytest.mark.parametrize(
    "kind, data",
    [
        pytest.param(StatusReply, {}, id="missing-status"),
        pytest.param(CountReply, {"count": -1}, id="negative-count"),
        pytest.param(AuthenticateReply, {"token": "t", "expires": 1}, id="not-a-time"),
        pytest.param(RestoreRequest, ["8.12"], id="not-a-map"),
    ],
)
def test_from_msgp_invalid(kind: Any, data: object):  # noqa: ANN401
    with pytest.raises(InvalidReply):
        kind.from_msgp(data)
