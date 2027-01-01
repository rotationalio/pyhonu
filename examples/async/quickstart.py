"""
The basics of the asyncio client, which has the same methods as the blocking client.
This example also writes objects concurrently.

    uv run python examples/async/quickstart.py

Connects to the local replica of docker compose unless HONU_DSN names another one.
The DSN must name a database, which is created if it does not exist. The example
drops its collection when it is done.
"""

import os
import json
import asyncio

from contextlib import suppress

import honu

DSN = os.environ.get("HONU_DSN", "honu://admin:honudb@localhost/reef?tlsmode=disable")
COLLECTION = "async-quickstart"
DUCKS = ("Mallard", "Teal", "Wigeon")


async def main() -> None:
    async with honu.AsyncClient(DSN) as client:
        await client.wait_for_ready(timeout=30)
        print("replica status:", (await client.status()).status)

        # Create the database and collection, ignoring the error if either is
        # left from an earlier run. Other errors are still raised.
        with suppress(honu.AlreadyExists):
            await client.create_database(honu.parse_dsn(DSN).database)

        with suppress(honu.AlreadyExists):
            await client.create_collection(COLLECTION)

        try:
            # The requests run concurrently over the client's connection
            created = await asyncio.gather(
                *(
                    client.create_object(
                        COLLECTION, json.dumps({"name": name}).encode()
                    )
                    for name in DUCKS
                )
            )
            print("created", len(created), "objects")

            # Metadata fields are optional, but the replica sets this on a write
            object_id = created[0].object_id
            assert object_id
            obj = await client.retrieve_object(COLLECTION, object_id)
            print("retrieved", json.loads(obj.data))

            async for obj in client.list_objects(COLLECTION):
                print("listed", json.loads(obj.data))

            print("objects:", await client.count_objects(COLLECTION))
        finally:
            await client.delete_collection(COLLECTION)


if __name__ == "__main__":
    asyncio.run(main())
