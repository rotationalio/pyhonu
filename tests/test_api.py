"""
Test the types of the v1 API.
"""

from typing import Any

import pytest

from honu.api import CountReply, StatusReply
from honu.exceptions import InvalidReply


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
