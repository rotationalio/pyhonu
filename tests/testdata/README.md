# Test data

The certificates in `certs` and `other-certs` are for tests only. Each folder has its own certificate authority, so the tests can check that a certificate from one CA is not trusted by the other. The private keys are committed on purpose: they protect nothing.

Both folders were generated with `scripts/devcerts.sh` and are valid for 100 years. The CAs have different names, because OpenSSL finds the CA that issued a certificate by its name: with the same name, a replica that trusts both CAs could check a certificate against the wrong one.

```bash
scripts/devcerts.sh --out tests/testdata/certs --days 36500 --ca-name "pyhonu test CA"
scripts/devcerts.sh --out tests/testdata/other-certs --days 36500 --ca-name "pyhonu other test CA"
```

Each folder has the files that `scripts/devcerts.sh` documents: `ca.pem`, `honudb.pem` (the replica's chain), `client.crt` and `client.key`, and `client.pem` (the client's chain). Run the commands with `--force` to replace them.

## Msgpack

`msgpack/mallard.msgpack` is a document written by the Go client's `EncodeMsgpack`, so that the tests can check that Python decodes it. `msgpack/generate` has the program that writes it. To write it again, run the program in a new folder, so that the Go module files stay out of this repository:

```bash
work=$(mktemp -d)
cp tests/testdata/msgpack/generate/*.go "$work"
(
    cd "$work"
    go mod init duck
    go get go.rtnl.ai/honu@e015016cef70 github.com/tinylib/msgp@v1.6.5
    go generate duck.go
    go mod tidy
    go run .
)
cp "$work/mallard.msgpack" tests/testdata/msgpack/
```
