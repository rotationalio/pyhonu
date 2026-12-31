"""
Test status and wait_for_ready against each test replica, with both clients.
"""

import httpx
import pytest

from honu.client import Client, AsyncClient

from .conftest import READY_TIMEOUT, Replica

pytestmark = pytest.mark.integration


def test_status(client: Client):
    reply = client.status()
    assert reply.status == "ok"
    assert reply.version
    assert reply.uptime


@pytest.mark.anyio
async def test_async_status(async_client: AsyncClient):
    reply = await async_client.status()
    assert reply.status == "ok"
    assert reply.version
    assert reply.uptime


def test_format(client: Client, replica: Replica):
    """
    The replica replies in the format of the client, so the runs in each format do
    not fall back to JSON.
    """
    content_types: list[str] = []

    def record(response: httpx.Response) -> None:
        content_types.append(response.headers["Content-Type"].split(";")[0])

    client._http.event_hooks = {"response": [record]}
    client.status()
    client.list_collections()

    assert content_types
    assert set(content_types) == {replica.format}


def test_wait_for_ready(replica: Replica):
    with replica.client() as client:
        client.wait_for_ready(READY_TIMEOUT)


@pytest.mark.anyio
async def test_async_wait_for_ready(replica: Replica):
    async with replica.async_client() as client:
        await client.wait_for_ready(READY_TIMEOUT)
