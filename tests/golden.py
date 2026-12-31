"""
Load the golden test vectors that Honu publishes: a zip of encoded values and a
manifest that describes them, so that the codecs can be checked against Go.

The vectors are downloaded once per test session into the pytest cache. If the
download fails, the tests use the copy cached by an earlier session, and fail if there
is none. To test against a local zip instead, set the environment variable of the
codec, such as HONU_LANI_GOLDEN, to its path.
"""

import io
import os
import json
import zipfile
import warnings

from typing import Any
from pathlib import Path
from dataclasses import dataclass

import httpx
import pytest

# The format of the manifest that the tests read.
GOLDEN_FORMAT = 1


@dataclass(frozen=True)
class Vector:
    """
    One golden vector: the encoding of a value of a type, with the value as JSON.
    The decoded value is the value that decoding returns, if it is not the value.
    """

    name: str
    type: str
    file: str
    description: str
    value: Any
    decoded: Any
    data: bytes


def load_golden(config: pytest.Config, url: str, env: str, key: str) -> list[Vector]:
    """
    Returns the golden vectors from the path in the environment variable, a download
    of the URL, or the copy cached under the key.
    """
    if path := os.environ.get(env):
        return read_golden(Path(path).read_bytes())

    cached = config.cache.mkdir(key) / "golden.zip"
    try:
        reply = httpx.get(url, follow_redirects=True, timeout=30)
        reply.raise_for_status()
    except httpx.HTTPError as err:
        if not cached.exists():
            pytest.fail(f"could not download {url} and none is cached: {err}")
        warnings.warn(
            f"could not download {url}, so the cached copy is used: {err}",
            stacklevel=1,
        )
        return read_golden(cached.read_bytes())

    vectors = read_golden(reply.content)
    cached.write_bytes(reply.content)
    return vectors


def read_golden(data: bytes) -> list[Vector]:
    """
    Returns the vectors of a golden zip, read in memory, after checking that its
    manifest has the format the tests read.
    """
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        if manifest.get("format") != GOLDEN_FORMAT:
            pytest.fail(
                f"the golden manifest has format {manifest.get('format')!r}, but "
                f"these tests read format {GOLDEN_FORMAT}"
            )

        return [
            Vector(
                name=vector["name"],
                type=vector["type"],
                file=vector["file"],
                description=vector["description"],
                value=vector["value"],
                decoded=vector.get("decoded", vector["value"]),
                data=archive.read(vector["file"]),
            )
            for vector in manifest["vectors"]
        ]
