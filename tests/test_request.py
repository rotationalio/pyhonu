"""
Test building requests and handling replies.
"""

import json
import itertools

from collections.abc import Callable

import httpx
import pytest

import honu

from honu.api import Reply, Decodable, StatusReply
from honu.lani import marshal, unmarshal
from honu.msgp import pack, unpack
from honu.ulid import new_ulid
from honu.objects import ObjectState
from honu.request import (
    ListReply,
    IfNoneMatch,
    backoff,
    read_list,
    read_reply,
    user_agent,
    check_reply,
    decode_reply,
    parse_format,
    build_request,
    decode_format,
    decode_object,
    encode_format,
    decode_object_state,
    if_none_match_headers,
)
from honu.streams import encode_collection_list
from honu.metadata import Scalar, Database, Metadata, Collection
from honu.exceptions import (
    JSON,
    LANI,
    MSGPACK,
    Deleted,
    APIError,
    NotFound,
    InvalidETag,
    NotModified,
    InvalidReply,
    InvalidFormat,
    InvalidRequest,
    ServiceUnavailable,
    UnexpectedContentType,
)

ENDPOINT = "http://localhost:3264"


def test_user_agent():
    assert user_agent() == f"HonuDB Python Client/{honu.__version__}"


@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param("lani", LANI, id="lani"),
        pytest.param("LANI", LANI, id="lani-case"),
        pytest.param(" json ", JSON, id="json"),
        pytest.param(LANI, LANI, id="lani-media-type"),
        pytest.param(JSON, JSON, id="json-media-type"),
        pytest.param("MsgPack", MSGPACK, id="msgpack"),
        pytest.param(MSGPACK, MSGPACK, id="msgpack-media-type"),
    ],
)
def test_parse_format(value: str, expected: str):
    assert parse_format(value) == expected


@pytest.mark.parametrize("value", ["yaml", "", "application/yaml"])
def test_parse_format_invalid(value: str):
    with pytest.raises(InvalidFormat, match="format must be lani, msgpack, or json"):
        parse_format(value)


@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param(None, {}, id="none"),
        pytest.param([], {}, id="empty"),
        pytest.param(Scalar(8, 12), {"If-None-Match": '"8.12"'}, id="scalar"),
        pytest.param("8.12", {"If-None-Match": '"8.12"'}, id="string"),
        pytest.param("*", {"If-None-Match": "*"}, id="wildcard"),
        pytest.param(
            (Scalar(1, 2), "8.12", "*"),
            {"If-None-Match": '"1.2", "8.12", *'},
            id="several",
        ),
        pytest.param(
            (Scalar(pid, vid) for pid, vid in ((1, 2), (8, 12))),
            {"If-None-Match": '"1.2", "8.12"'},
            id="generator",
        ),
    ],
)
def test_if_none_match_headers(value: IfNoneMatch | None, expected: dict[str, str]):
    assert if_none_match_headers(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("", id="empty"),
        pytest.param("8", id="no-vid"),
        pytest.param("8.", id="empty-vid"),
        pytest.param(".8", id="empty-pid"),
        pytest.param("8.x", id="not-a-number"),
        pytest.param("-1.2", id="negative"),
        pytest.param("8.1.2", id="two-dots"),
        pytest.param(" 8.1", id="leading-space"),
        pytest.param('"8.1"', id="quoted"),
        pytest.param("W/8.1", id="weak-unquoted"),
        pytest.param(("8.1", "8.x"), id="invalid-in-list"),
    ],
)
def test_if_none_match_headers_invalid(value: IfNoneMatch):
    with pytest.raises(InvalidETag):
        if_none_match_headers(value)


@pytest.mark.parametrize(
    "format,value,expected",
    [
        pytest.param(JSON, {"name": "ducks"}, JSON, id="json-object"),
        pytest.param(JSON, StatusReply(status="ok"), JSON, id="json-reply"),
        pytest.param(LANI, {"name": "ducks"}, JSON, id="lani-object"),
        pytest.param(LANI, StatusReply(status="ok"), LANI, id="lani-reply"),
        pytest.param(LANI, None, JSON, id="lani-none"),
        pytest.param(MSGPACK, {"name": "ducks"}, JSON, id="msgpack-object"),
        pytest.param(MSGPACK, Collection("ducks"), MSGPACK, id="msgpack-collection"),
        pytest.param(MSGPACK, Metadata(), JSON, id="msgpack-metadata"),
    ],
)
def test_encode_format(format: str, value: object, expected: str):
    assert encode_format(value, format) == expected


@pytest.mark.parametrize(
    "format,reply,expected",
    [
        pytest.param(JSON, StatusReply, JSON, id="json-reply"),
        pytest.param(JSON, None, JSON, id="json-none"),
        pytest.param(LANI, StatusReply, LANI, id="lani-reply"),
        pytest.param(LANI, None, LANI, id="lani-none"),
        pytest.param(MSGPACK, StatusReply, MSGPACK, id="msgpack-reply"),
        pytest.param(MSGPACK, Database, MSGPACK, id="msgpack-database"),
        pytest.param(MSGPACK, Metadata, JSON, id="msgpack-metadata"),
        pytest.param(MSGPACK, None, MSGPACK, id="msgpack-none"),
    ],
)
def test_decode_format(format: str, reply: type[Decodable] | None, expected: str):
    assert decode_format(reply, format) == expected


def test_decode_format_not_lani():
    """
    A reply type that cannot be decoded from lani is accepted as JSON.
    """

    class Plain:
        pass

    assert decode_format(Plain, LANI) == JSON


def test_build_request():
    request = build_request(ENDPOINT, "GET", "/v1/status", reply=StatusReply)

    assert request.method == "GET"
    assert request.url == "http://localhost:3264/v1/status"
    assert request.headers["User-Agent"] == user_agent()
    assert request.headers["Accept"] == LANI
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


def test_build_request_lani():
    request = build_request(
        ENDPOINT, "GET", "/v1/status", reply=StatusReply, format=LANI
    )
    assert request.headers["Accept"] == LANI


def test_build_request_with_lani_data():
    collection = Collection(name="ducks", permissions=6)
    request = build_request(
        ENDPOINT, "POST", "/v1/db/reef/clct", data=collection, format=LANI
    )

    assert request.headers["Content-Type"] == LANI
    assert unmarshal(request.content, Collection) == collection


def test_build_request_with_json_data_object():
    """
    A value that has to_json is sent as JSON when the format is JSON.
    """
    collection = Collection(name="ducks", permissions=6)
    request = build_request(
        ENDPOINT, "POST", "/v1/db/reef/clct", data=collection, format=JSON
    )

    assert request.headers["Content-Type"] == JSON
    assert json.loads(request.content) == collection.to_json()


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
    assert request.headers["Accept"] == LANI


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


def test_read_reply_not_modified():
    """
    A 304 raises NotModified without trying to decode its body as the reply type.
    """
    response = httpx.Response(304, json={"not": "a status reply"})
    with pytest.raises(NotModified):
        read_reply(response, StatusReply)


@pytest.mark.parametrize(
    "content_type",
    [
        pytest.param("application/yaml", id="yaml"),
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


def test_decode_reply_lani():
    reply = StatusReply(status="ok", uptime="1s", version="0.6.0")
    response = httpx.Response(
        200, headers={"Content-Type": LANI}, content=marshal(reply)
    )
    assert decode_reply(response, StatusReply) == reply


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(b"", id="empty"),
        pytest.param(b"\x05\x00", id="truncated"),
        pytest.param(b"\x00", id="empty-frame"),
    ],
)
def test_decode_reply_invalid_lani(content: bytes):
    response = httpx.Response(200, headers={"Content-Type": LANI}, content=content)
    with pytest.raises(InvalidReply):
        decode_reply(response, StatusReply)


def test_read_list_json():
    response = httpx.Response(200, json=[{"name": "ducks"}])
    assert read_list(response, Collection) == [Collection(name="ducks")]


def test_read_list_lani():
    collections = [Collection(name="ducks"), Collection(name="geese")]
    response = httpx.Response(
        200,
        headers={"Content-Type": LANI},
        content=encode_collection_list(collections),
    )
    assert read_list(response, Collection) == collections


def test_read_list_lani_empty():
    response = httpx.Response(200, headers={"Content-Type": LANI}, content=b"")
    assert read_list(response, Collection) == []


def test_read_list_lani_truncated():
    content = encode_collection_list([Collection(name="ducks")])[:-1]
    response = httpx.Response(200, headers={"Content-Type": LANI}, content=content)
    with pytest.raises(InvalidReply):
        read_list(response, Collection)


def test_decode_reply_lani_not_decodable():
    """
    A reply type that cannot be decoded from lani is not read as lani, even if the
    replica sends it.
    """
    response = httpx.Response(200, headers={"Content-Type": LANI}, content=b"\x00")
    with pytest.raises(UnexpectedContentType):
        decode_reply(response, ListReply)


def test_read_list_lani_not_decodable():
    response = httpx.Response(200, headers={"Content-Type": LANI}, content=b"")
    with pytest.raises(UnexpectedContentType):
        read_list(response, ListReply)


def test_read_list_unexpected_content_type():
    response = httpx.Response(
        200, headers={"Content-Type": "text/plain"}, content=b"ducks"
    )
    with pytest.raises(UnexpectedContentType):
        read_list(response, Collection)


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


@pytest.mark.parametrize(
    "status,state",
    [
        pytest.param(200, ObjectState.LIVE, id="live"),
        pytest.param(410, ObjectState.DELETED, id="deleted"),
        pytest.param(404, ObjectState.NOT_FOUND, id="not-found"),
    ],
)
def test_decode_object_state(status: int, state: ObjectState):
    assert decode_object_state(httpx.Response(status)) is state


@pytest.mark.parametrize(
    "status,cls,message",
    [
        pytest.param(204, APIError, "[204] No Content", id="no-content"),
        pytest.param(400, APIError, "[400] Bad Request", id="bad-request"),
        pytest.param(
            503, ServiceUnavailable, "[503] Service Unavailable", id="unavailable"
        ),
    ],
)
def test_decode_object_state_error(status: int, cls: type[APIError], message: str):
    """
    As in the Go client, any other status raises its APIError with the standard
    text, since a reply to HEAD has no body.
    """
    with pytest.raises(cls) as info:
        decode_object_state(httpx.Response(status))
    assert type(info.value) is cls
    assert info.value.status_code == status
    assert str(info.value) == message


def test_decode_object():
    headers = {
        "Content-Type": "text/plain",
        "ETag": '"1.1"',
        "Honu-Object-ID": new_ulid(),
    }
    obj = decode_object(httpx.Response(200, headers=headers, content=b"quack"))
    assert obj.data == b"quack"
    assert obj.metadata.mime == "text/plain"


def test_decode_object_not_modified():
    """
    A 304 raises NotModified without reading metadata or a document from the reply.
    """
    response = httpx.Response(304, content=b"not an object")
    with pytest.raises(NotModified):
        decode_object(response)


def test_decode_object_error():
    reply = httpx.Response(
        410, json={"success": False, "error": "object has been deleted"}
    )
    with pytest.raises(APIError, match="object has been deleted"):
        decode_object(reply)


# The headers of a 410 reply to a retrieve of a deleted object.
TOMBSTONE_HEADERS = {
    "Content-Type": "application/json; charset=utf-8",
    "ETag": '"1.3"',
    "Honu-Created": "2026-12-17T00:17:47.837742876Z",
    "Honu-Object-ID": "01KCDH9B8XQ0A1N7V5JZQ2R3T0",
    "Last-Modified": "Thu, 17 Dec 2026 00:17:52 GMT",
}
DELETED = {"success": False, "error": "object has been deleted"}


def test_check_reply_tombstone():
    reply = httpx.Response(410, headers=TOMBSTONE_HEADERS, json=DELETED)
    with pytest.raises(Deleted, match="object has been deleted") as info:
        check_reply(reply)
    tombstone = info.value.tombstone
    assert tombstone is not None
    assert tombstone.object_id == "01KCDH9B8XQ0A1N7V5JZQ2R3T0"
    assert tombstone.is_tombstone
    assert tombstone.version is not None
    assert str(tombstone.version.scalar) == "1.3"
    assert tombstone.mime == ""


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({}, id="no-headers"),
        pytest.param({**TOMBSTONE_HEADERS, "ETag": "1.3"}, id="invalid-etag"),
        pytest.param({**TOMBSTONE_HEADERS, "Honu-Object-ID": ""}, id="no-object-id"),
    ],
)
def test_check_reply_no_tombstone(headers: dict[str, str]):
    """
    A 410 reply without a valid tombstone, such as the reply to an update, still
    raises Deleted, without a tombstone.
    """
    reply = httpx.Response(410, headers=headers, json=DELETED)
    with pytest.raises(Deleted) as info:
        check_reply(reply)
    assert info.value.tombstone is None


def msgpack_response(content: bytes, status_code: int = 200) -> httpx.Response:
    return httpx.Response(
        status_code, content=content, headers={"Content-Type": MSGPACK}
    )


def test_build_request_with_msgpack_data():
    collection = Collection(name="ducks", permissions=6)
    request = build_request(
        ENDPOINT,
        "POST",
        "/v1/db/reef/clct",
        data=collection,
        reply=Collection,
        format=MSGPACK,
    )

    assert request.headers["Accept"] == MSGPACK
    assert request.headers["Content-Type"] == MSGPACK
    assert Collection.from_msgp(unpack(request.content)) == collection


def test_decode_msgpack_reply():
    reply = StatusReply("ok", "1h", "v0.9.0")
    response = msgpack_response(pack(reply.to_msgp()))
    assert decode_reply(response, StatusReply) == reply


@pytest.mark.parametrize(
    "items",
    [
        pytest.param([], id="empty"),
        pytest.param([Database("reef"), Database("lagoon")], id="databases"),
    ],
)
def test_read_msgpack_list(items: list[Database]):
    response = msgpack_response(pack([item.to_msgp() for item in items]))
    assert read_list(response, Database) == items


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(b"", id="empty-body"),
        pytest.param(pack({"name": "reef"}), id="not-an-array"),
        pytest.param(pack([None]), id="nil-item"),
        pytest.param(pack([]) + b"\x00", id="trailing-data"),
    ],
)
def test_read_msgpack_list_invalid(content: bytes):
    with pytest.raises(InvalidReply):
        read_list(msgpack_response(content), Database)


@pytest.mark.parametrize("read", [read_reply, read_list], ids=["reply", "list"])
def test_msgpack_without_codec(
    read: Callable[[httpx.Response, type[Metadata]], object],
):
    """
    Object metadata has no msgpack encoding, so a msgpack reply is not expected.
    """
    with pytest.raises(UnexpectedContentType):
        read(msgpack_response(pack({})), Metadata)


def test_msgpack_error_reply():
    reply = Reply(False, "collection not found")
    response = msgpack_response(pack(reply.to_msgp()), 404)
    with pytest.raises(NotFound, match="collection not found"):
        check_reply(response)
