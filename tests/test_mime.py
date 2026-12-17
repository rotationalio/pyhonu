"""
Test detecting the MIME type of a document.
"""

import gzip
import base64

import pytest

from honu.mime import detect_mime

# The smallest PNG image: one transparent pixel.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)

TEXT = "text/plain; charset=utf-8"
JSON = "application/json"
BINARY = "application/octet-stream"


@pytest.mark.parametrize(
    "data,expected",
    [
        pytest.param(b'{"name": "Mallard"}', JSON, id="json-object"),
        pytest.param(b"[1, 2, 3]", JSON, id="json-array"),
        pytest.param(b'\n  {"nested": {"a": [true, null]}}\n', JSON, id="json-spaces"),
        pytest.param(
            '{"name": "Mallard 🦆", "café": true}'.encode(), JSON, id="json-unicode"
        ),
        pytest.param(b'{"name": "Mallard"', TEXT, id="json-truncated"),
        pytest.param(b"[not json]", TEXT, id="brackets"),
        pytest.param(b"42", TEXT, id="json-number"),
        pytest.param(b'"quack"', TEXT, id="json-string"),
        pytest.param(b"quack", TEXT, id="text"),
        pytest.param("quack 🦆\nhonk\r\n".encode(), TEXT, id="text-unicode"),
        pytest.param(b"name,age\nMallard,3\n", TEXT, id="csv"),
        pytest.param(b"<html><body>quack</body></html>", TEXT, id="html"),
        pytest.param(b"BMW and BMX", TEXT, id="text-like-bmp"),
        pytest.param(b"%PDF-1.4 all text", TEXT, id="text-like-pdf"),
        pytest.param(PNG, "image/png", id="png"),
        pytest.param(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n", "application/pdf", id="pdf"),
        pytest.param(gzip.compress(b"quack"), "application/gzip", id="gzip"),
        pytest.param(b"\xff\xd8\xff\xe0\x00\x10JFIF\x00", "image/jpeg", id="jpeg"),
        pytest.param(b"quack\x00honk", BINARY, id="nul"),
        pytest.param(b"quack\x1b[0m", BINARY, id="escape"),
        pytest.param(b"\xc3\x28", BINARY, id="invalid-utf8"),
        pytest.param(bytes(range(256)), BINARY, id="binary"),
        pytest.param(b"", BINARY, id="empty"),
    ],
)
def test_detect_mime(data: bytes, expected: str):
    assert detect_mime(data) == expected
