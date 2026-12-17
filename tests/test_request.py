"""
Test building requests and handling replies.
"""

import json
import itertools

from collections.abc import Callable

import httpx
import pytest

import honu

from honu.api import StatusReply
from honu.ulid import new_ulid
from honu.request import (
    backoff,
    user_agent,
    check_reply,
    decode_reply,
    build_request,
    decode_format,
    encode_format,
)
from honu.exceptions import (
    APIError,
    NotFound,
    InvalidReply,
    InvalidRequest,
    ServiceUnavailable,
    UnexpectedContentType,
)

ENDPOINT = "http://localhost:3264"


def test_user_agent():
    assert user_agent() == f"HonuDB Python Client/{honu.__version__}"


@pytest.mark.parametrize(
    "value",
    [
        pytest.param({"name": "ducks"}, id="object"),
        pytest.param(None, id="none"),
        pytest.param(StatusReply(status="ok"), id="reply"),
    ],
)
def test_encode_format(value: object):
    assert encode_format(value) == "application/json"


@pytest.mark.parametrize(
    "reply",
    [
        pytest.param(StatusReply, id="reply"),
        pytest.param(None, id="none"),
    ],
)
def test_decode_format(reply: type[StatusReply] | None):
    assert decode_format(reply) == "application/json"


def test_build_request():
    request = build_request(ENDPOINT, "GET", "/v1/status", reply=StatusReply)

    assert request.method == "GET"
    assert request.url == "http://localhost:3264/v1/status"
    assert request.headers["User-Agent"] == user_agent()
    assert request.headers["Accept"] == "application/json"
    assert request.headers["Accept-Language"] == "en-US,en"
    assert "Content-Type" not in request.headers
    assert request.content == b""

    # Each request has a new request ID.
    request_id = request.headers["X-Request-ID"]
    assert len(request_id) == 26
    other = build_request(ENDPOINT, "GET", "/v1/status")
    assert other.headers["X-Request-ID"] != request_id


def test_build_request_with_data():
    data = {"name": "ducks", "description": "a collection of ducks 🦆"}
    request = build_request(ENDPOINT, "POST", "/v1/db/reef/clct", data=data)

    assert request.method == "POST"
    assert request.url == "http://localhost:3264/v1/db/reef/clct"
    assert request.headers["Content-Type"] == "application/json"
    assert json.loads(request.content) == data
    assert request.headers["Content-Length"] == str(len(request.content))


@pytest.mark.parametrize(
    "document,mime",
    [
        pytest.param(b'{"name": "Mallard"}', "application/json", id="json"),
        pytest.param("quack 🦆".encode(), "text/plain; charset=utf-8", id="text"),
        pytest.param(b"\x00\xff", "application/octet-stream", id="binary"),
        pytest.param(b"", "text/plain", id="empty"),
    ],
)
def test_build_request_with_document(document: bytes, mime: str):
    """
    A document is sent as it is, with its MIME type as the Content-Type.
    """
    request = build_request(
        ENDPOINT, "POST", "/v1/db/reef/clct/ducks/obj", document=document, mime=mime
    )
    assert request.content == document
    assert request.headers["Content-Type"] == mime
    assert request.headers["Content-Length"] == str(len(document))


def test_build_request_with_document_without_mime():
    """
    A document without a MIME type has no Content-Type, so the replica rejects it.
    """
    request = build_request(ENDPOINT, "POST", "/obj", document=b"quack")
    assert request.content == b"quack"
    assert "Content-Type" not in request.headers


def test_build_request_with_data_and_document():
    with pytest.raises(InvalidRequest, match="a request has data or a document"):
        build_request(ENDPOINT, "POST", "/obj", data={}, document=b"quack")


def test_build_request_with_headers():
    request = build_request(
        ENDPOINT, "PUT", "/obj", headers={"If-Match": '"1.2"', "Honu-Owner": "me"}
    )
    assert request.headers["If-Match"] == '"1.2"'
    assert request.headers["Honu-Owner"] == "me"
    assert request.headers["Accept"] == "application/json"


def test_build_request_with_params():
    request = build_request(
        ENDPOINT, "GET", "/v1/db/reef/clct/ducks/obj", params={"limit": "10"}
    )
    assert request.url == "http://localhost:3264/v1/db/reef/clct/ducks/obj?limit=10"


def test_build_request_with_request_id():
    request_id = new_ulid()
    request = build_request(ENDPOINT, "GET", "/v1/status", request_id=request_id)
    assert request.headers["X-Request-ID"] == request_id


@pytest.mark.parametrize(
    "endpoint",
    [
        pytest.param("https://[::1]:3264", id="ipv6"),
        pytest.param(httpx.URL("https://[::1]:3264"), id="url"),
        pytest.param("https://[::1]:3264/", id="trailing-slash"),
    ],
)
def test_build_request_endpoint(endpoint: str | httpx.URL):
    request = build_request(endpoint, "GET", "/v1/status")
    assert request.url == "https://[::1]:3264/v1/status"


@pytest.mark.parametrize(
    "status_code",
    [
        pytest.param(200, id="ok"),
        pytest.param(201, id="created"),
        pytest.param(204, id="no-content"),
    ],
)
def test_check_reply_success(status_code: int):
    check_reply(httpx.Response(status_code))


@pytest.mark.parametrize(
    "response,cls,message",
    [
        pytest.param(
            httpx.Response(404, json={"success": False, "error": "no such duck"}),
            NotFound,
            "[404] no such duck",
            id="not-found",
        ),
        pytest.param(
            httpx.Response(503, json={"status": "maintenance"}),
            ServiceUnavailable,
            "[503] Service Unavailable",
            id="maintenance",
        ),
        pytest.param(
            httpx.Response(502, text="bad gateway"),
            APIError,
            "[502] Bad Gateway",
            id="proxy",
        ),
        pytest.param(
            httpx.Response(302),
            APIError,
            "[302] Found",
            id="redirect",
        ),
    ],
)
def test_check_reply_error(response: httpx.Response, cls: type[APIError], message: str):
    with pytest.raises(cls) as excinfo:
        check_reply(response)
    assert type(excinfo.value) is cls
    assert str(excinfo.value) == message


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({"Content-Type": "application/json"}, id="json"),
        pytest.param({"Content-Type": "application/json; charset=utf-8"}, id="charset"),
        pytest.param({"Content-Type": "Application/JSON"}, id="case"),
        pytest.param({"Content-Type": " "}, id="blank"),
        pytest.param({}, id="missing"),
    ],
)
def test_decode_reply(headers: dict[str, str]):
    content = b'{"status":"ok","uptime":"1s","version":"0.6.0"}'
    response = httpx.Response(200, headers=headers, content=content)
    reply = decode_reply(response, StatusReply)
    assert reply == StatusReply(status="ok", uptime="1s", version="0.6.0")


@pytest.mark.parametrize(
    "content_type",
    [
        pytest.param("application/msgpack", id="msgpack"),
        pytest.param("application/honu+lani", id="lani"),
        pytest.param("text/plain; charset=utf-8", id="text"),
    ],
)
def test_decode_reply_unexpected_content_type(content_type: str):
    response = httpx.Response(200, headers={"Content-Type": content_type}, content=b"")
    with pytest.raises(UnexpectedContentType) as excinfo:
        decode_reply(response, StatusReply)
    assert str(excinfo.value).endswith(f': "{content_type}"')


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(b"", id="empty"),
        pytest.param(b'{"status":', id="truncated"),
        pytest.param(b"\xff\xfe", id="not-utf8"),
    ],
)
def test_decode_reply_invalid_json(content: bytes):
    response = httpx.Response(
        200, headers={"Content-Type": "application/json"}, content=content
    )
    with pytest.raises(InvalidReply) as excinfo:
        decode_reply(response, StatusReply)
    assert type(excinfo.value) is InvalidReply


def test_decode_reply_invalid_reply():
    response = httpx.Response(200, json={"uptime": "1s"})
    with pytest.raises(InvalidReply, match="status must be a string"):
        decode_reply(response, StatusReply)


@pytest.mark.parametrize(
    "rand,expected",
    [
        pytest.param(
            lambda: 0.5,
            [0.5, 0.75, 1.125, 1.6875, 2.53125, 3.796875],
            id="middle",
        ),
        pytest.param(
            lambda: 0.0,
            [0.25, 0.375, 0.5625, 0.84375, 1.265625, 1.8984375],
            id="shortest",
        ),
        pytest.param(
            lambda: 1.0,
            [0.75, 1.125, 1.6875, 2.53125, 3.796875, 5.6953125],
            id="longest",
        ),
    ],
)
def test_backoff(rand: Callable[[], float], expected: list[float]):
    delays = list(itertools.islice(backoff(rand), len(expected)))
    assert delays == pytest.approx(expected)


def test_backoff_max_interval():
    delays = list(itertools.islice(backoff(lambda: 0.5), 30))
    assert max(delays) == 60.0
    assert delays[-1] == 60.0


def test_backoff_random():
    for delay, interval in zip(backoff(), [0.5, 0.75, 1.125, 1.6875], strict=False):
        assert interval * 0.5 <= delay <= interval * 1.5
