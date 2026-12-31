// Writes mallard.msgpack, the document that the Go client stores for a Duck. See
// tests/testdata/README.md for how to run it.
package main

import (
	"log"
	"os"
	"time"

	"go.rtnl.ai/honu/pkg/client"
)

func main() {
	duck := &Duck{
		Name:      "mallard",
		Wingspan:  0.95,
		Banded:    time.Date(2026, 4, 12, 7, 30, 0, 123456789, time.UTC),
		Released:  time.Time{},
		Tags:      []string{"dabbling", "migratory"},
		Sightings: map[string]int64{"pond": 12},
		Ring:      []byte{0x00, 0xff},
		Nest:      Nest{Eggs: 9, Occupied: true},
	}

	obj, err := client.EncodeMsgpack(duck)
	if err != nil {
		log.Fatal(err)
	}

	if err := os.WriteFile("mallard.msgpack", obj.Data, 0o644); err != nil {
		log.Fatal(err)
	}
	log.Printf("wrote mallard.msgpack as %s", obj.Metadata.MIME)
}
