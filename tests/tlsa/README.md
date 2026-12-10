# TLSA probe regression tests

Run from the repository root:

```sh
python3 tests/tlsa/test_generate_tlsa_digest.py
```

Requirements: Python 3, PHP CLI with OpenSSL (PHP 8+) and the `openssl` executable.
No Python packages or external mail server are needed. The tests use temporary
self-signed certificates and ephemeral loopback ports. Allow about 30 seconds:
two tests intentionally exercise the ten-second negotiation deadline.

The PHP runner loads the production functions file. Its fallback for `intl` is
limited to the ASCII `localhost` fixture; it does not test IDN conversion.

Coverage includes delayed, fragmented and multiline SMTP replies, malformed and
negative replies, EOF, reply limits, timeouts, TLS handshake failure, IMAP,
POP3, ManageSieve and implicit TLS with RSA and EC public keys. Successful probes
must match an independently calculated SHA-256 digest of DER SubjectPublicKeyInfo.
Failure cases check that no subsequent command or TLS handshake is sent.
These are protocol integration tests, not a complete mailcow deployment test.
