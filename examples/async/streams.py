"""
Streamed lists with the asyncio client. Lists of objects and versions have no
pages: each item is yielded as it arrives from the replica.

    uv run python examples/async/streams.py

Connects to the local replica of docker compose unless HONU_DSN names another one.
The DSN must name a database, which is created if it does not exist. The example
drops its collection when it is done.
"""

import os
import asyncio

from contextlib import suppress

import honu

DSN = os.environ.get("HONU_DSN", "honu://admin:honudb@localhost/reef?tlsmode=disable")
COLLECTION = "async-streams"
COUNT = 50


async def streams(client: honu.AsyncClient) -> None:
    ids = []
    for i in range(COUNT):
        meta = await client.create_object(COLLECTION, f"duck {i}".encode())
        ids.append(meta.object_id)

    # Metadata fields are optional, but the replica sets this on a write
    first_id = ids[0]
    assert first_id

    # The request is sent when the loop starts
    total = 0
    async for _ in client.list_objects(COLLECTION):
        total += 1
    print("listed", total, "objects")

    # Stop early: leaving the async with block closes the stream. Without it, a
    # stream stopped early is only closed later by the event loop.
    async with client.list_objects(COLLECTION) as objects:
        first = await anext(objects)
    print("first object:", first.data.decode())

    await client.update_object(COLLECTION, first_id, b"duck 0, banded")
    async for obj in client.list_versions(COLLECTION, first_id):
        assert obj.metadata.version
        print("version", obj.metadata.version.scalar, obj.data.decode())


async def main() -> None:
    async with honu.AsyncClient(DSN) as client:
        await client.wait_for_ready(timeout=30)

        # Create the database and collection, ignoring the error if either is
        # left from an earlier run. Other errors are still raised.
        with suppress(honu.AlreadyExists):
            await client.create_database(honu.parse_dsn(DSN).database)

        with suppress(honu.AlreadyExists):
            await client.create_collection(COLLECTION)

        try:
            await streams(client)
        finally:
            await client.delete_collection(COLLECTION)


if __name__ == "__main__":
    asyncio.run(main())
