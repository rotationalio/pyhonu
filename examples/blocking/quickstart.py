"""
The basics of the blocking client: connect to a replica, then create, read, update,
and list objects.

    uv run python examples/blocking/quickstart.py

Connects to the local replica of docker compose unless HONU_DSN names another one.
The DSN must name a database, which is created if it does not exist. The example
drops its collection when it is done.
"""

import os
import json

from contextlib import suppress

import honu

DSN = os.environ.get("HONU_DSN", "honu://admin:honudb@localhost/reef?tlsmode=disable")
COLLECTION = "quickstart"


def main() -> None:
    with honu.Client(DSN) as client:
        client.wait_for_ready(timeout=30)
        print("replica status:", client.status().status)

        # Create the database and collection, ignoring the error if either is
        # left from an earlier run. Other errors are still raised.
        with suppress(honu.AlreadyExists):
            client.create_database(honu.parse_dsn(DSN).database)

        with suppress(honu.AlreadyExists):
            client.create_collection(COLLECTION)

        try:
            # Store a document; the replica assigns its ID and first version
            meta = client.create_object(COLLECTION, b'{"name": "Mallard"}')
            # Metadata fields are optional, but the replica sets these on a write
            assert meta.object_id and meta.version
            object_id = meta.object_id
            print("created", object_id, "version", meta.version.scalar)

            obj = client.retrieve_object(COLLECTION, object_id)
            print("retrieved", json.loads(obj.data))

            # Write a new version, only if no one else has written one since
            meta = client.update_object(
                COLLECTION,
                object_id,
                b'{"name": "Teal"}',
                expected=meta.version.scalar,
            )
            assert meta.version
            print("updated to version", meta.version.scalar)

            for obj in client.list_objects(COLLECTION):
                print("listed", json.loads(obj.data))

            print("objects:", client.count_objects(COLLECTION))
        finally:
            client.delete_collection(COLLECTION)


if __name__ == "__main__":
    main()
