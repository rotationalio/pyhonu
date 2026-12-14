"""
Test status and wait_for_ready against each test replica, with both clients.
"""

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


def test_wait_for_ready(replica: Replica):
    with replica.client() as client:
        client.wait_for_ready(READY_TIMEOUT)


@pytest.mark.anyio
async def test_async_wait_for_ready(replica: Replica):
    async with replica.async_client() as client:
        await client.wait_for_ready(READY_TIMEOUT)
