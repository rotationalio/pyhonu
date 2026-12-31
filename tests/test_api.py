"""
Test the types of the v1 API.
"""

from typing import Any

import pytest

from honu.api import (
    Reply,
    CountReply,
    StatusReply,
    StreamStatus,
    RestoreRequest,
    AuthenticateReply,
    AuthenticateRequest,
)
from honu.lani import Timestamp, marshal, unmarshal
from honu.exceptions import ErrorDetail, InvalidReply


@pytest.mark.parametrize(
    "data,expected",
    [
        pytest.param(
            {"status": "ok", "uptime": "8.4s", "version": "0.6.0"},
            StatusReply(status="ok", uptime="8.4s", version="0.6.0"),
            id="ok",
        ),
        pytest.param(
            {"status": "maintenance"},
            StatusReply(status="maintenance"),
            id="maintenance",
        ),
        pytest.param(
            {"status": "ok", "uptime": None, "version": None},
            StatusReply(status="ok"),
            id="null-fields",
        ),
        pytest.param(
            {"status": "ok", "region": "localhost"},
            StatusReply(status="ok"),
            id="unknown-field",
        ),
    ],
)
def test_status_reply(data: dict[str, Any], expected: StatusReply):
    assert StatusReply.from_json(data) == expected


@pytest.mark.parametrize(
    "data,message",
    [
        pytest.param(["ok"], "expected an object", id="not-an-object"),
        pytest.param(None, "expected an object", id="null"),
        pytest.param({}, "status must be a string", id="no-status"),
        pytest.param({"status": None}, "status must be a string", id="null-status"),
        pytest.param({"status": 1}, "status must be a string", id="status-number"),
        pytest.param(
            {"status": "ok", "uptime": 8.4}, "uptime must be a string", id="uptime"
        ),
        pytest.param(
            {"status": "ok", "version": ["0.6.0"]},
            "version must be a string",
            id="version",
        ),
    ],
)
def test_status_reply_invalid(data: object, message: str):
    with pytest.raises(InvalidReply) as excinfo:
        StatusReply.from_json(data)
    assert str(excinfo.value) == f"{InvalidReply.default_message}: {message}"


@pytest.mark.parametrize(
    "data,expected",
    [
        pytest.param({"count": 2}, 2, id="count"),
        pytest.param({"count": 0}, 0, id="zero"),
        pytest.param({"count": 1, "total": 3}, 1, id="unknown-field"),
    ],
)
def test_count_reply(data: dict[str, Any], expected: int):
    assert CountReply.from_json(data) == CountReply(count=expected)


@pytest.mark.parametrize(
    "data,message",
    [
        pytest.param([2], "expected an object", id="not-an-object"),
        pytest.param({}, "count must be a non-negative integer", id="no-count"),
        pytest.param(
            {"count": "2"}, "count must be a non-negative integer", id="string"
        ),
        pytest.param(
            {"count": 2.0}, "count must be a non-negative integer", id="float"
        ),
        pytest.param(
            {"count": True}, "count must be a non-negative integer", id="bool"
        ),
        pytest.param({"count": -1}, "count must be a non-negative integer", id="neg"),
    ],
)
def test_count_reply_invalid(data: object, message: str):
    with pytest.raises(InvalidReply) as excinfo:
        CountReply.from_json(data)
    assert str(excinfo.value) == f"{InvalidReply.default_message}: {message}"


@pytest.mark.parametrize(
    "data,expected",
    [
        pytest.param({"success": True}, Reply(success=True), id="success"),
        pytest.param(
            {
                "success": False,
                "error": "could not validate the request",
                "errors": [{"field": "name", "error": "name is required"}],
            },
            Reply(
                error="could not validate the request",
                errors=(ErrorDetail("name", "name is required"),),
            ),
            id="errors",
        ),
        pytest.param({"errors": None}, Reply(), id="null-errors"),
    ],
)
def test_reply(data: dict[str, Any], expected: Reply):
    assert Reply.from_json(data) == expected


@pytest.mark.parametrize(
    "data,message",
    [
        pytest.param([], "expected an object", id="not-an-object"),
        pytest.param({"success": 1}, "success must be a boolean", id="success"),
        pytest.param({"errors": {}}, "errors must be a list", id="errors"),
        pytest.param({"errors": ["bad"]}, "each error must be an object", id="error"),
        pytest.param({"error": 1}, "error must be a string", id="message"),
    ],
)
def test_reply_invalid(data: object, message: str):
    with pytest.raises(InvalidReply, match=message):
        Reply.from_json(data)


def test_restore_request():
    request = RestoreRequest.from_json({"version": "8.12"})
    assert request == RestoreRequest("8.12")
    assert request.to_json() == {"version": "8.12"}


@pytest.mark.parametrize(
    "data,message",
    [
        pytest.param([], "expected an object", id="not-an-object"),
        pytest.param({}, "version must be a string", id="missing"),
    ],
)
def test_restore_request_invalid(data: object, message: str):
    with pytest.raises(InvalidReply, match=message):
        RestoreRequest.from_json(data)


@pytest.mark.parametrize(
    "data,expected,complete",
    [
        pytest.param(
            {"code": 200, "count": 3}, StreamStatus(200, count=3), True, id="complete"
        ),
        pytest.param(
            {"code": 500, "message": "internal server error", "count": 1},
            StreamStatus(500, "internal server error", 1),
            False,
            id="error",
        ),
        pytest.param({"code": 200}, StreamStatus(200), True, id="no-count"),
    ],
)
def test_stream_status(data: dict[str, Any], expected: StreamStatus, complete: bool):
    status = StreamStatus.from_json(data)
    assert status == expected
    assert status.complete is complete


@pytest.mark.parametrize(
    "data,message",
    [
        pytest.param([], "expected an object", id="not-an-object"),
        pytest.param({}, "code must be a non-negative integer", id="missing-code"),
        pytest.param(
            {"code": 200, "count": -1},
            "count must be a non-negative integer",
            id="negative-count",
        ),
    ],
)
def test_stream_status_invalid(data: object, message: str):
    with pytest.raises(InvalidReply, match=message):
        StreamStatus.from_json(data)


def test_authenticate_request():
    data = {"username": "ada", "password": "lovelace analytical engine"}
    request = AuthenticateRequest.from_json(data)
    assert request == AuthenticateRequest("ada", "lovelace analytical engine")
    assert request.to_json() == data
    assert unmarshal(marshal(request), AuthenticateRequest) == request
    assert repr(request) == "AuthenticateRequest(username='ada')"


@pytest.mark.parametrize(
    "data,message",
    [
        pytest.param([], "authentication request must be an object", id="array"),
        pytest.param({"password": "p"}, "username is required", id="no-username"),
        pytest.param({"username": "ada"}, "password is required", id="no-password"),
        pytest.param(
            {"username": "ada", "password": 1},
            "password must be a string",
            id="password-number",
        ),
    ],
)
def test_authenticate_request_invalid(data: object, message: str):
    with pytest.raises(InvalidReply, match=message):
        AuthenticateRequest.from_json(data)


@pytest.mark.parametrize(
    "data,expires",
    [
        pytest.param(
            {"token": "a.b.c", "expires": "2025-10-31T18:21:32Z"},
            Timestamp.parse("2025-10-31T18:21:32Z"),
            id="expires",
        ),
        pytest.param(
            {"token": "a.b.c", "expires": "0001-01-01T00:00:00Z"}, None, id="zero-time"
        ),
        pytest.param({"token": "a.b.c"}, None, id="no-expires"),
    ],
)
def test_authenticate_reply(data: dict[str, Any], expires: Timestamp | None):
    reply = AuthenticateReply.from_json(data)
    assert reply == AuthenticateReply("a.b.c", expires)
    assert unmarshal(marshal(reply), AuthenticateReply) == reply
    assert "a.b.c" not in repr(reply)


@pytest.mark.parametrize(
    "data,message",
    [
        pytest.param(None, "authentication reply must be an object", id="null"),
        pytest.param({}, "token is required", id="no-token"),
        pytest.param({"token": 1}, "token must be a string", id="token-number"),
        pytest.param(
            {"token": "a.b.c", "expires": "soon"},
            "expires must be an RFC 3339 time",
            id="bad-time",
        ),
    ],
)
def test_authenticate_reply_invalid(data: object, message: str):
    with pytest.raises(InvalidReply, match=message):
        AuthenticateReply.from_json(data)
