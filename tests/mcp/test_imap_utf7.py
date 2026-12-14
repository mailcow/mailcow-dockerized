import pytest

from mailcow_mcp import imap_utf7


@pytest.mark.parametrize("name,encoded", [
    ("INBOX", "INBOX"),
    ("Entwürfe", "Entw&APw-rfe"),
    ("A&B", "A&-B"),
    ("日本語", "&ZeVnLIqe-"),
    ("Archive/2026", "Archive/2026"),
])
def test_roundtrip(name, encoded):
    assert imap_utf7.encode(name) == encoded
    assert imap_utf7.decode(encoded) == name
