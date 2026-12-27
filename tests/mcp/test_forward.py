"""Forwarded messages keep their content; nothing of a crafted original reaches the headers of the new message."""

from __future__ import annotations

import email
import email.policy
import time
import tracemalloc
from email.message import EmailMessage

import pytest

from mailcow_mcp.config import Config
from mailcow_mcp.forward import add_original
from mailcow_mcp.mailbox import Mailbox
from mailcow_mcp.message import MailboxError, parse

CONFIG = Config.from_env({"SKIP_MCP": "n", "MAILCOW_HOSTNAME": "mail.example.org"})
PNG, PDF = b"\x89PNG\r\n\x1a\n" + bytes(range(256)), b"%PDF-1.7\n" + bytes(range(256)) * 20


class FakeImap:
    def __init__(self, raw: bytes, size: int | None = None):
        self.raw, self.size, self.stored, self.flags = raw, size or len(raw), [], []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def select(self, folder, readonly=False):
        return "OK", [b"1"]

    def response(self, code):
        return code, [b"(\\Seen \\*)" if code == "PERMANENTFLAGS" else b"5"]

    def namespace(self):
        return "OK", [b'(("" "/")) NIL NIL']

    def list(self):
        return "OK", [b'(\\Sent) "/" "Sent"']

    def append(self, folder, flags, date, data):
        self.stored.append((folder, data))
        return "OK", [b""]

    def uid(self, command, uid, what, *args):
        if command == "STORE":
            self.flags.append(args[0])
            return "OK", [b""]
        if "RFC822.SIZE" in what:
            return "OK", [b"1 (UID 7 RFC822.SIZE %d)" % self.size]
        return "OK", [(b"1 (UID 7 BODY[] {%d}" % len(self.raw), self.raw), b")"]


def forward(monkeypatch, raw: bytes, size: int | None = None, **kwargs):
    """The result, the parsed message as Postfix gets it, and the IMAP connection"""
    conn, sent = FakeImap(raw, size), []
    mailbox = Mailbox(CONFIG, "alice@example.org", "a" * 64, "Alice")
    monkeypatch.setattr(mailbox, "imap", lambda: conn)
    monkeypatch.setattr(mailbox, "_submit", lambda msg, sender, envelope: sent.append(msg.as_bytes(policy=email.policy.SMTP)) or {})
    result = mailbox.forward("INBOX", "5-7", **{"to": ["bob@example.net"], **kwargs})
    return result, email.message_from_bytes(sent[0].replace(b"\r\n", b"\n"), policy=email.policy.default), conn


def original() -> EmailMessage:
    attached = EmailMessage()
    attached["Subject"], attached["From"] = "Older", "dave@example.net"
    attached.set_content("older text")
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = "Carol <carol@example.net>", "alice@example.org", "Offer für März"
    msg["Date"], msg["Message-ID"], msg["References"] = "Mon, 01 Jun 2026 10:00:00 +0200", "<m2@example.net>", "<m1@example.net>"
    msg.set_content("plain offer")
    msg.add_alternative('<html><body><p>The <b>offer</b> ä</p><img src="cid:logo@x"></body></html>', subtype="html", charset="iso-8859-1")
    msg.get_payload()[1].add_related(PNG, "image", "png", cid="<logo@x>", filename="logo.png")
    msg.add_attachment(PDF, "application", "pdf", filename="Angebot März.pdf")
    msg.add_attachment("a;b\n1;2\n", subtype="csv", filename="list.csv")
    msg.add_attachment(attached, filename="older.eml")
    return msg


def test_forward_keeps_text_html_images_and_attachments(monkeypatch):
    result, sent, conn = forward(monkeypatch, original().as_bytes(), message="See <below>\nAlice", cc=["Eve <eve@example.net>"],
                                 bcc=["boss@example.net"], mark_forwarded=True)
    assert sent["Subject"] == "Fwd: Offer für März" and sent["From"] == "Alice <alice@example.org>"
    assert sent["To"] == "bob@example.net" and "Eve" in sent["Cc"] and "boss" not in sent.as_string()
    assert sent["References"] == "<m1@example.net> <m2@example.net>" and sent["In-Reply-To"] is None
    plain = sent.get_body(("plain",)).get_content()
    assert plain.startswith("See <below>\nAlice\n\n---------- Forwarded message ----------\nFrom: Carol <carol@example.net>\n")
    assert "The offer ä" in plain
    markup = sent.get_body(("html",)).get_content()
    assert "!important\">See &lt;below&gt;\nAlice\n\n----------" in markup and "From: Carol &lt;carol@example.net&gt;\n" in markup
    assert '<p>The <b>offer</b> ä</p><img src="cid:logo@x">' in markup
    image = next(p for p in sent.walk() if p.get_content_type() == "image/png")
    assert image["Content-ID"] == "<logo@x>" and image.get_payload(decode=True) == PNG and image.get_content_disposition() == "inline"
    pdf, csv, eml = sent.iter_attachments()
    assert (pdf.get_filename(), pdf.get_content()) == ("Angebot März.pdf", PDF)
    assert (csv.get_filename(), csv.get_content_type(), csv.get_content().split()) == ("list.csv", "text/csv", ["a;b", "1;2"])
    assert eml.get_content_type() == "message/rfc822" and eml.get_filename() == "older.eml"
    assert eml.get_content()["Subject"] == "Older" and eml.get_content().get_content().strip() == "older text"
    assert result["attachments"] == ["Angebot März.pdf", "list.csv", "older.eml"]
    assert result["accepted"] == ["bob@example.net", "eve@example.net", "boss@example.net"]
    assert result["marked_forwarded"] is True and conn.flags == ["($Forwarded)"] and result["saved_to"] == "Sent"


def test_forward_of_a_plain_message(monkeypatch):
    result, sent, conn = forward(monkeypatch, b"From: c@example.net\r\nSubject: WG: x\r\n\r\nhello")
    assert sent["Subject"] == "WG: x" and sent.get_content_type() == "text/plain" and sent.get_content().endswith("\n\nhello\n")
    assert result["attachments"] == [] and result["marked_forwarded"] is False and conn.flags == []


def test_forward_of_a_message_without_text(monkeypatch):
    result, sent, _ = forward(monkeypatch, b"Subject: x\r\nContent-Type: application/pdf\r\nContent-Transfer-Encoding: base64\r\n\r\nJVBERi0=")
    assert [p.get_content() for p in sent.iter_attachments()] == [b"%PDF-"] and result["attachments"] == ["attachment-1"]


@pytest.mark.parametrize("params, sent_params, name", [
    ("charset=utf-8; method=REQUEST", {"charset": "utf-8", "method": "REQUEST"}, "attachment-1.ics"),
    ('method=CANCEL; name="invite.ics"', {"method": "CANCEL"}, "invite.ics"),
    ('method="REQUEST; x=y"', {}, "attachment-1.ics"),
    ("method*=utf-8''REQUEST", {}, "attachment-1.ics"),
])
def test_a_calendar_invitation_stays_one(monkeypatch, params, sent_params, name):
    raw = (f"Content-Type: multipart/alternative; boundary=b\r\n\r\n--b\r\n\r\nMeeting\r\n--b\r\nContent-Type: text/calendar; {params}"
           "\r\n\r\nBEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n--b--").encode()
    result, sent, _ = forward(monkeypatch, raw)
    [part] = sent.iter_attachments()
    assert part.get_content_type() == "text/calendar" and dict(part["Content-Type"].params) == sent_params
    assert "BEGIN:VCALENDAR" in part.get_payload(decode=True).decode()
    assert part.get_filename() == name and result["attachments"] == [name]


def test_every_text_part_and_every_attachment_is_forwarded(monkeypatch):
    raw = (b"Content-Type: multipart/mixed; boundary=a\r\n\r\n--a\r\n\r\nfirst <b>\r\n--a\r\n"
           b"Content-Type: multipart/alternative; boundary=b\r\n\r\n--b\r\n\r\nold plain\r\n"
           b"--b\r\nContent-Type: text/html\r\n\r\n<p>second</p>\r\n"
           b"--b\r\nContent-Type: text/plain\r\nContent-Disposition: attachment; filename=log.txt\r\n\r\nlog\r\n--b--\r\n--a--")
    result, sent, _ = forward(monkeypatch, raw)
    markup, plain = (sent.get_body((kind,)).get_content() for kind in ("html", "plain"))
    assert "first &lt;b&gt;" in markup and "<p>second</p>" in markup and "old plain" not in markup
    assert "first <b>\n\nsecond" in plain.replace("\r", "") and result["attachments"] == ["log.txt"]


def test_mail_that_left_is_never_reported_as_failed(monkeypatch):
    def timeout(*_):
        raise TimeoutError
    monkeypatch.setattr(FakeImap, "append", timeout)
    result, _, _ = forward(monkeypatch, b"Subject: x\r\n\r\nx")
    assert result["accepted"] == ["bob@example.net"] and result["saved_to"] is None


def test_line_breaks_in_a_subject_become_spaces(monkeypatch):
    sent = []
    mailbox = Mailbox(CONFIG, "alice@example.org", "a" * 64)
    monkeypatch.setattr(mailbox, "imap", lambda: FakeImap(b""))
    monkeypatch.setattr(mailbox, "_submit", lambda msg, sender, envelope: sent.append(msg) or {})
    mailbox.send(["bob@example.net"], "a\r\nBcc: x@evil.example", "text")
    assert sent[0]["Subject"] == "a Bcc: x@evil.example" and sent[0]["Bcc"] is None


def test_an_attached_message_with_8bit_text_is_kept(monkeypatch):
    raw = ("Content-Type: multipart/mixed; boundary=b\r\n\r\n--b\r\nContent-Type: message/rfc822\r\n\r\n"
           "Subject: x\r\nContent-Type: text/plain; charset=utf-8\r\nContent-Transfer-Encoding: 8bit\r\n\r\nGrüße\r\n--b--").encode()
    result, sent, _ = forward(monkeypatch, raw)
    [eml] = sent.iter_attachments()
    assert "Grüße".encode() in eml.get_content() and result["attachments"] == ["message-1.eml"]


def test_a_bounce_is_kept(monkeypatch):
    raw = (b"Content-Type: multipart/report; boundary=b\r\n\r\n--b\r\n\r\nfailed\r\n--b\r\nContent-Type: message/delivery-status\r\n\r\n"
           b"Reporting-MTA: dns; x\r\n\r\nFinal-Recipient: rfc822; y@example.net\r\n--b--")
    _, sent, _ = forward(monkeypatch, raw)
    assert b"Final-Recipient: rfc822; y@example.net" in next(sent.iter_attachments()).get_content()


def test_headers_of_the_original_cannot_add_headers(monkeypatch):
    raw = (b"From: =?utf-8?q?a=0D=0ABcc:_x@evil.example?= <c@example.net>\r\nSubject: =?utf-8?q?a=0D=0ABcc:_x@evil.example?=\r\n"
           b"Message-ID: <a\r\nReferences: <ok@x> \"<b c>\r\nContent-Type: multipart/mixed; boundary=b\r\n\r\n"
           b"--b\r\nContent-Type: text/html\r\n\r\n<img src='cid:a@b'><!--\r\n"
           b"--b\r\nContent-Type: image/png; name=\"=?utf-8?q?a=0D=0AX-Evil:_1?=\"\r\nContent-ID: <a@b>\r\nX-Evil: 1\r\n\r\nx\r\n"
           b"--b\r\nContent-Type: te\xffxt/pl ain; name=\"../../etc/pass\\\"wd\"\r\nBcc: x@evil.example\r\n\r\nx\r\n"
           b"--b\r\nContent-Type: multipart/mixed\r\nX-Evil: 1\r\n\r\nx\r\n--b--")
    result, sent, _ = forward(monkeypatch, raw)
    for part in sent.walk():
        assert part["Bcc"] is None and part["X-Evil"] is None
    assert result["accepted"] == ["bob@example.net"]
    assert all("/" not in name and "\n" not in name for name in result["attachments"]) and len(result["attachments"]) == 2
    assert sent.get_body(("html",)).get_content().startswith('<div style="all:initial!important')


def test_too_large_or_too_complex_messages_are_refused(monkeypatch):
    with pytest.raises(MailboxError, match="above 25 MB"):
        forward(monkeypatch, b"x", size=26 * 1048576)
    with pytest.raises(MailboxError, match="more than 5 MB of text"):
        forward(monkeypatch, b"\r\n" + b"x" * (6 * 1048576))
    many = b"Content-Type: multipart/mixed; boundary=b\r\n\r\n" + b"--b\r\n\r\nx\r\n"
    nested = b"".join(b"Content-Type: multipart/mixed; boundary=b%d\r\n\r\n--b%d\r\n" % (i, i) for i in range(30)) + b"\r\nx"
    for raw in (many + b"--b\r\n\r\nx\r\n" * 600, many + b"--b\r\n\r\nx\r\n" * 5000, nested):
        with pytest.raises(MailboxError, match="too many lines or parts"):
            forward(monkeypatch, raw)


@pytest.mark.parametrize("raw", [
    b"Subject: " + b"=?utf-8?q?a?= " * 100_000 + b"\r\nFrom: " + b"\"a\\" * 100_000 + b"<a@b>\r\nTo: " + b"a@b, " * 100_000 + b"\r\n\r\nx",
    b"References: " + b"<a@b> " * 200_000 + b"\r\nMessage-ID: <c@d>\r\n\r\nx",
    b"Content-Type: multipart/mixed; boundary=b\r\n\r\n" + b"".join(
        b"--b\r\nContent-Type: application/x; name=\"" + b"=?utf-8?q?=C3=A4?= " * 2000 + b"\"\r\n\r\nx\r\n" for _ in range(400)) + b"--b--",
    b"Content-Type: multipart/mixed; boundary=b\r\n\r\n--b\r\nContent-Type: message/rfc822\r\n\r\nSubject: "
    + b"=?utf-8?q?a?= " * 200_000 + b"\r\nTo: " + b"a, " * 200_000 + b"\r\n\r\nx\r\n--b--",
    b"Content-Type: message/rfc822\r\n\r\n" * 3000 + b"x",
    b"Content-Type: text/html\r\n\r\n" + b"<img src=cid:a@b>" * 300_000,
], ids=["headers", "references", "names", "attached headers", "attached in attached", "links"])
def test_crafted_messages_are_forwarded_fast(monkeypatch, raw):
    started = time.monotonic()
    try:
        forward(monkeypatch, raw)
    except MailboxError:
        pass
    assert time.monotonic() - started < 10


def test_memory_of_a_large_message():
    msg = EmailMessage()
    msg.set_content("x")
    msg.add_attachment(bytes(10 * 1048576), "application", "zip", filename="a.zip")
    raw = msg.as_bytes()
    del msg
    tracemalloc.start()
    copy, message = EmailMessage(), parse(raw)
    add_original(copy, message, "")
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert peak < 7 * len(raw), peak / len(raw)
