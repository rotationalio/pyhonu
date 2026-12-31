"""
Test the credentials, tokens, and audiences of authentication, and the credentials
that the clients take.
"""

import pytest

from honu.dsn import parse_dsn
from honu.auth import Token, Credentials, audience, resolve_credentials
from honu.lani import Timestamp
from honu.client import Client, AsyncClient
from honu.exceptions import IncompleteCredentials

BARE = "honu://localhost?tlsmode=disable"
FULL = "honu://admin:secret@localhost?tlsmode=disable"
NOW = Timestamp.parse("2025-10-31T18:00:00Z")


@pytest.mark.parametrize(
    "dsn,username,password,expected",
    [
        pytest.param(BARE, None, None, None, id="none"),
        pytest.param(
            "honu://@localhost?tlsmode=disable", None, None, None, id="empty-userinfo"
        ),
        pytest.param(FULL, None, None, Credentials("admin", "secret"), id="dsn"),
        pytest.param(
            "honu://a%40b:p%3A%2F@localhost",
            None,
            None,
            Credentials("a@b", "p:/"),
            id="dsn-percent-encoded",
        ),
        pytest.param(
            BARE, "ada", "p@:/", Credentials("ada", "p@:/"), id="arguments-only"
        ),
        pytest.param(
            FULL, "ada", "other", Credentials("ada", "other"), id="override-both"
        ),
        pytest.param(FULL, "ada", None, Credentials("ada", "secret"), id="username"),
        pytest.param(FULL, None, "other", Credentials("admin", "other"), id="password"),
        pytest.param(
            "honu://admin@localhost",
            None,
            "secret",
            Credentials("admin", "secret"),
            id="password-completes-dsn",
        ),
    ],
)
def test_resolve_credentials(
    dsn: str,
    username: str | None,
    password: str | None,
    expected: Credentials | None,
):
    assert resolve_credentials(parse_dsn(dsn), username, password) == expected


@pytest.mark.parametrize(
    "dsn,username,password",
    [
        pytest.param("honu://admin@localhost", None, None, id="dsn-username"),
        pytest.param("honu://admin:@localhost", None, None, id="dsn-empty-password"),
        pytest.param("honu://:secret@localhost", None, None, id="dsn-password"),
        pytest.param(BARE, "ada", None, id="username-argument"),
        pytest.param(BARE, None, "secret", id="password-argument"),
        pytest.param(FULL, "", None, id="empty-username-overrides"),
        pytest.param(FULL, None, "", id="empty-password-overrides"),
    ],
)
def test_incomplete_credentials(dsn: str, username: str | None, password: str | None):
    with pytest.raises(IncompleteCredentials) as excinfo:
        resolve_credentials(parse_dsn(dsn), username, password)
    assert "secret" not in str(excinfo.value)


@pytest.mark.parametrize("cls", [Client, AsyncClient])
def test_client_credentials(cls: type[Client] | type[AsyncClient]):
    assert cls(BARE).credentials is None
    assert cls(FULL).credentials == Credentials("admin", "secret")

    client = cls(FULL, username="ada", password="lovelace")
    assert client.credentials == Credentials("ada", "lovelace")
    assert "lovelace" not in repr(client) + repr(client.credentials)

    with pytest.raises(IncompleteCredentials):
        cls(BARE, username="ada")


@pytest.mark.parametrize(
    "expires,fresh",
    [
        pytest.param("2025-10-31T19:00:00Z", True, id="later"),
        pytest.param("2025-10-31T18:01:00.000000001Z", True, id="outside-window"),
        pytest.param("2025-10-31T18:01:00Z", False, id="window"),
        pytest.param("2025-10-31T17:00:00Z", False, id="expired"),
        pytest.param(None, False, id="no-expiry"),
    ],
)
def test_token_fresh(expires: str | None, fresh: bool):
    token = Token("a.b.c", Timestamp.parse(expires) if expires else None)
    assert token.fresh(NOW) is fresh
    assert "a.b.c" not in repr(token)


def test_token_fresh_defaults_to_now():
    assert Token("a.b.c", Timestamp.max).fresh()
    assert not Token("a.b.c", NOW).fresh()
    assert not Token("", Timestamp.max).fresh()


# The cases of TestAudience in pkg/client/auth_test.go of rotationalio/honu.
@pytest.mark.parametrize(
    "path,expected",
    [
        pytest.param("/v1/db", "honu", id="databases"),
        pytest.param("/v1/db/reef", "honu", id="database"),
        pytest.param("/v1/db/reef/clct", "reef", id="collections"),
        pytest.param("/v1/db/Reef/clct", "reef", id="canonical"),
        pytest.param("/v1/db/café/clct/c/obj", "café", id="unicode"),
        pytest.param("/v1/db/honu/clct", "honu", id="system-database"),
        pytest.param("/v1/status", None, id="status"),
        pytest.param("/v1/authenticate", None, id="authenticate"),
        pytest.param("/v1/db/reef/authenticate", None, id="database-authenticate"),
        pytest.param("/healthz", None, id="health-probe"),
        pytest.param("/", None, id="root"),
    ],
)
def test_audience(path: str, expected: str | None):
    assert audience(path) == expected
