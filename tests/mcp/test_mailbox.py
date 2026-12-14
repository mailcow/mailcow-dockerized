"""Mailbox operations count only the messages that exist (IMAP ignores unknown UIDs silently)."""

from __future__ import annotations

import pytest

from mailcow_mcp.config import Config
import time

from mailcow_mcp.mailbox import Mailbox, MailboxError, _address, _quote, html_to_text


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


def test_html_to_text():
    markup = "<html><head><title>t</title><style>p{}</style></head><body><p>Hello&nbsp;<b>Bob</b></p>" \
             "<script>alert(1)</script><div>Line&amp;2</div></body></html>"
    assert html_to_text(markup) == "Hello\xa0Bob\n\nLine&2"


def test_html_to_text_is_linear_on_hostile_markup():
    started = time.monotonic()
    html_to_text("<script" * 200_000 + "<" * 200_000 + "<a " * 200_000)
    assert time.monotonic() - started < 5


@pytest.mark.parametrize("value", ["INBOX\r\nA1 DELETE INBOX", "a\nb", "a\x00b"])
def test_quote_refuses_line_breaks(value):
    with pytest.raises(MailboxError):
        _quote(value)


def test_quote_escapes():
    assert _quote('a"b\\c') == '"a\\"b\\\\c"'


@pytest.mark.parametrize("value,expected", [
    ("bob@example.org", "bob@example.org"),
    ("Bob Example <bob@example.org>", "bob@example.org"),
])
def test_address(value, expected):
    assert _address(value, "address") == expected


@pytest.mark.parametrize("value", ["bob@example.org, eve@example.org", "bob", "bob@example.org\r\nBcc: eve@example.org",
                                   "<bob@example.org> eve@example.org", ""])
def test_address_refuses(value):
    with pytest.raises(MailboxError):
        _address(value, "address")
