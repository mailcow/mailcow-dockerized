"""Mailbox operations count only the messages that exist (IMAP ignores unknown UIDs silently)."""

from __future__ import annotations

import pytest

from mailcow_mcp.config import Config
from mailcow_mcp.mailbox import Mailbox, MailboxError


class FakeImap:
    def __init__(self, existing: list[int]):
        self.existing = existing
        self.commands: list[tuple] = []

    def uid(self, command, *args):
        self.commands.append((command,) + args)
        if command == "SEARCH":
            wanted = {int(u) for u in args[1].split(",")}
            return "OK", [" ".join(str(u) for u in sorted(wanted & set(self.existing))).encode()]
        return "OK", [b""]


@pytest.fixture
def mailbox():
    return Mailbox(Config.from_env({"SKIP_MCP": "n", "MAILCOW_HOSTNAME": "mail.example.org"}), "alice@example.org")


def test_existing_keeps_only_found_uids(mailbox):
    conn = FakeImap([2, 3, 9])
    assert mailbox._existing(conn, "INBOX", [3, 4, 9]) == "3,9"


def test_existing_refuses_when_nothing_matches(mailbox):
    with pytest.raises(MailboxError, match="None of these messages are in 'INBOX'"):
        mailbox._existing(FakeImap([1]), "INBOX", [5, 6])
