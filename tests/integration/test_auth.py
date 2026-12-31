"""
Test authentication against each test replica, with both clients. Every other
integration test also authenticates, since a replica requires it.
"""

from urllib.parse import quote

import pytest

from honu.auth import Token
from honu.client import Client, AsyncClient
from honu.exceptions import NotFound, NotAuthenticated

from .conftest import TIMEOUT, DATABASE, PASSWORD, USERNAME, Replica

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("database")]


def make_client[C: (Client, AsyncClient)](
    kind: type[C],
    replica: Replica,
    dsn: str | None = None,
    password: str | None = None,
) -> C:
    """
    Returns a client of the replica with only the credentials of the DSN, and with
    the password argument if it is given.
    """
    return kind(
        dsn or replica.dsn(),
        timeout=TIMEOUT,
        format=replica.format,
        tls_ca_cert=replica.tls_ca_cert,
        tls_chain=replica.tls_chain,
        password=password,
    )


def with_userinfo(replica: Replica, password: str = PASSWORD) -> str:
    userinfo = f"{quote(USERNAME, safe='')}:{quote(password, safe='')}@"
    return replica.dsn().replace("honu://", f"honu://{userinfo}")


def test_credentials_from_dsn(replica: Replica):
    with make_client(Client, replica, with_userinfo(replica)) as client:
        assert DATABASE in [db.name for db in client.list_databases()]
        client.list_collections()


@pytest.mark.anyio
async def test_async_credentials_from_dsn(replica: Replica):
    async with make_client(AsyncClient, replica, with_userinfo(replica)) as client:
        assert DATABASE in [db.name for db in await client.list_databases()]
        await client.list_collections()


def test_wrong_password(replica: Replica):
    dsn = with_userinfo(replica)
    with (
        make_client(Client, replica, dsn, password="wrong") as client,
        pytest.raises(NotAuthenticated, match="invalid username or password"),
    ):
        client.list_collections()


@pytest.mark.anyio
async def test_async_wrong_password(replica: Replica):
    dsn = with_userinfo(replica)
    async with make_client(AsyncClient, replica, dsn, password="wrong") as client:
        with pytest.raises(NotAuthenticated, match="invalid username or password"):
            await client.list_collections()


def test_no_credentials(replica: Replica):
    with make_client(Client, replica) as client:
        assert client.status().status == "ok"
        with pytest.raises(NotAuthenticated):
            client.list_databases()


@pytest.mark.anyio
async def test_async_no_credentials(replica: Replica):
    async with make_client(AsyncClient, replica) as client:
        assert (await client.status()).status == "ok"
        with pytest.raises(NotAuthenticated):
            await client.list_databases()


def test_unknown_database(replica: Replica):
    with replica.client("nowhere") as client, pytest.raises(NotFound):
        client.list_collections()


def test_rejected_token_is_replaced(replica: Replica):
    """
    A token that the replica rejects is replaced, and the request is sent again.
    """
    with replica.client() as client:
        client.list_collections()
        token = client._tokens[DATABASE]
        client._tokens[DATABASE] = Token("rejected", token.expires)

        client.list_collections()
        assert client._tokens[DATABASE].value != "rejected"


@pytest.mark.anyio
async def test_async_rejected_token_is_replaced(replica: Replica):
    async with replica.async_client() as client:
        await client.list_collections()
        token = client._tokens[DATABASE]
        client._tokens[DATABASE] = Token("rejected", token.expires)

        await client.list_collections()
        assert client._tokens[DATABASE].value != "rejected"
