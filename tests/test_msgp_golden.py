"""
Test that the msgpack codec matches the golden vectors that Honu generates from its Go
types byte for byte, in both directions. The expected values of the vectors are the
JSON of the REST API, parsed with each model's from_json.

The vectors are read as the lani golden vectors are (see golden.py). To test against a
local zip, set HONU_MSGPACK_GOLDEN to its path.
"""

from typing import Any
from collections.abc import Callable

import pytest

from golden import Vector, load_golden

from honu.api import (
    Reply,
    CountReply,
    StatusReply,
    StreamStatus,
    RestoreRequest,
    AuthenticateReply,
    AuthenticateRequest,
)
from honu.msgp import pack, unpack
from honu.metadata import (
    Field,
    Index,
    Scalar,
    Version,
    Database,
    Publisher,
    Collection,
    Encryption,
    Compression,
    AccessControl,
    SchemaVersion,
)
from honu.exceptions import ErrorDetail

GOLDEN_URL = "https://honudb.dev/msgpack/golden.zip"
GOLDEN_ENV = "HONU_MSGPACK_GOLDEN"

# How to parse the JSON of each type's vectors into the model it is encoded from.
TYPES: dict[str, Callable[[Any], Any]] = {
    "Scalar": Scalar.parse,
    "Version": Version.from_json,
    "SchemaVersion": SchemaVersion.from_json,
    "AccessControl": AccessControl.from_json,
    "Publisher": Publisher.from_json,
    "Encryption": Encryption.from_json,
    "Compression": Compression.from_json,
    "Field": Field.from_json,
    "Index": Index.from_json,
    "Collection": Collection.from_json,
    "Database": Database.from_json,
    "DetailError": lambda value: ErrorDetail(**value),
    "Reply": Reply.from_json,
    "StatusReply": StatusReply.from_json,
    "CountReply": CountReply.from_json,
    "RestoreRequest": RestoreRequest.from_json,
    "StreamStatus": StreamStatus.from_json,
    "AuthenticateRequest": AuthenticateRequest.from_json,
    "AuthenticateReply": AuthenticateReply.from_json,
}


@pytest.fixture(scope="session")
def golden(pytestconfig: pytest.Config) -> list[Vector]:
    """
    Returns the golden vectors, from HONU_MSGPACK_GOLDEN, a download, or the cache.
    """
    return load_golden(pytestconfig, GOLDEN_URL, GOLDEN_ENV, "msgpack-golden")


# TODO: remove this xfail when sc-42524 publishes the msgpack golden vectors.
@pytest.mark.xfail(reason="sc-42524 has not published the msgpack golden vectors")
def test_golden_types(golden: list[Vector], subtests: pytest.Subtests):
    """
    Each type vector is the encoding of the model parsed from its JSON, and decodes
    to the same model.
    """
    assert golden
    assert {vector.type for vector in golden} <= TYPES.keys()
    for vector in golden:
        with subtests.test(vector.name, description=vector.description):
            parse = TYPES[vector.type]
            value = parse(vector.value)
            assert pack(value.to_msgp()).hex() == vector.data.hex()

            # An error detail is decoded only as part of a reply.
            if not isinstance(value, ErrorDetail):
                decoded = type(value).from_msgp(unpack(vector.data))
                assert decoded == parse(vector.decoded)
