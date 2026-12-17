"""
Detect the MIME type of a document, for objects that are stored without one.

A replica stores the Content-Type of a document as the MIME type of its object and
requires one, but it does not detect types itself. When an object is created or
updated with ``mime="auto"`` (the default), the client detects the type from the
document's bytes with ``detect_mime``.
"""

import re
import json

import filetype

__all__ = ["AUTO", "detect_mime"]

# The MIME type argument that asks the client to detect the type of a document.
AUTO = "auto"

JSON_TYPE = "application/json"
TEXT_TYPE = "text/plain; charset=utf-8"
BINARY_TYPE = "application/octet-stream"

# The control characters that text documents do not contain: all but tab, line
# feed, vertical tab, form feed, and carriage return.
CONTROL = re.compile(rb"[\x00-\x08\x0e-\x1f\x7f]")


def detect_mime(data: bytes) -> str:
    """
    Returns the MIME type of a document, detected from its bytes:

    - A JSON object or array is "application/json".
    - Other UTF-8 text without control characters is "text/plain; charset=utf-8".
    - A binary format that the filetype package recognizes, such as a PNG image or
      a PDF, is its MIME type ("image/png" or "application/pdf").
    - Anything else, including an empty document, is "application/octet-stream".

    JSON and text are checked first, since filetype recognizes formats by their
    first few bytes, and some text starts with the same bytes (text that starts
    with "BM" looks like a BMP image). A binary format whose bytes are all text,
    such as a PDF without binary data, is detected as text; pass its MIME type when
    that matters.
    """
    if not data:
        return BINARY_TYPE

    if CONTROL.search(data) is None:
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            pass
        else:
            return JSON_TYPE if is_json(text) else TEXT_TYPE

    return filetype.guess_mime(data) or BINARY_TYPE


def is_json(text: str) -> bool:
    """
    Returns True if the text is a JSON object or array. Other JSON values, such as
    a number or a quoted string, are left as text, since plain text like "42" is
    valid JSON too.
    """
    if text.lstrip()[:1] not in ("{", "["):
        return False
    try:
        json.loads(text)
    except ValueError:
        return False
    return True
