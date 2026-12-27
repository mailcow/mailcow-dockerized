"""Forwarding: puts the content of a received message (text, HTML, images, attachments) into a new one.

The original is untrusted. Its headers are never copied: every part is built anew from its decoded content, with a
checked content type and file name.
"""

from __future__ import annotations

import html
import logging
import re
import urllib.parse
from email.message import EmailMessage, Message
from email.policy import compat32

from .html_text import CONTROL, html_to_text_details
from .message import MailboxError, contents, filename_of, header, is_html, text_of

log = logging.getLogger(__name__)

# Longest text part (encoded): it is held in several versions, each up to 4 bytes per character
_MAX_TEXT = 5 * 1048576
_HEADERS = ("From", "Date", "Subject", "To", "Cc")
_CONTENT_TYPE = re.compile(r"[a-z0-9][a-z0-9!#$&^_.+-]{0,63}/[a-z0-9][a-z0-9!#$&^_.+-]{0,126}")
_CONTENT_ID = re.compile(r"\s*<([A-Za-z0-9.!#$%&'*+/=?^_{|}~@-]{1,250})>\s*")
_CID_LINK = re.compile(r"cid:([^\s\"'<>()]{1,300})", re.IGNORECASE)
# Inline and !important wins over every rule of a style sheet; no elements inside that a rule could hide
_INTRO_STYLE = ";".join(f"{rule}!important" for rule in (
    "all:initial", "display:block", "white-space:pre-wrap", "font-family:sans-serif", "color:#000", "background:#fff"))
_FORWARDED = re.compile(r"(?i)^(fwd|fw|wg)\s*:")


def forward_subject(original: Message) -> str:
    subject = header(original, "Subject")[:500]
    return subject if _FORWARDED.match(subject) else f"Fwd: {subject}".strip()


def add_original(msg: EmailMessage, original: Message, note: str) -> list[str]:
    """Sets the content of msg: the note, the main headers and the text of the original, and all its attachments.
    Returns their names."""
    texts, attached = contents(original)
    if sum(len(part.get_payload() or "") for part in texts) > _MAX_TEXT:
        raise MailboxError(f"Messages with more than {_MAX_TEXT // 1048576} MB of text cannot be forwarded here")
    note = note.strip()
    fields = [(name, value) for name in _HEADERS if (value := header(original, name))]

    intro = f"{note}\n\n" if note else ""
    intro += "---------- Forwarded message ----------\n" + "".join(f"{name}: {value}\n" for name, value in fields) + "\n"
    msg.set_content(intro + "\n\n".join(_plain(part) for part in texts))
    embedded = set()
    if any(map(is_html, texts)):
        # In front of the whole original document, not inside it: mail clients read on after the <html> and <body> tags
        # that follow. The style sheets of the original apply here too, so the style resists them.
        quoted = f'<div style="{_INTRO_STYLE}">{html.escape(intro)}</div>\n'
        markup = "<br>\n".join(text_of(part) if is_html(part) else f"<div>{_html(text_of(part))}</div>" for part in texts)
        msg.add_alternative(quoted + markup, subtype="html", cte="base64")
        related = msg.get_payload()[1]
        links = {urllib.parse.unquote(link) for link in _CID_LINK.findall(markup)}
        for part in attached:
            cid = _CONTENT_ID.fullmatch(str(part.get("Content-ID", "")))
            if cid and cid.group(1) in links and part.get_content_maintype() == "image":
                embedded.add(id(part))
                maintype, subtype = _content_type(part)
                related.add_related(part.get_payload(decode=True) or b"", maintype, subtype, cid=f"<{cid.group(1)}>",
                                    disposition="inline", filename=_name(part) or None)
    return [_attach(msg, part, number) for number, part in enumerate((p for p in attached if id(p) not in embedded), 1)]


def _html(text: str) -> str:
    return html.escape(text).replace("\n", "<br>\n")


def _plain(part: Message) -> str:
    if not is_html(part):
        return CONTROL.sub("", text_of(part))
    try:
        return html_to_text_details(text_of(part))[0]
    except Exception:  # noqa: BLE001 - untrusted markup
        log.exception("The HTML of a forwarded message could not be converted")
        return "(This message is only readable as HTML)"


def _content_type(part: Message) -> tuple[str, str]:
    content_type = part.get_content_type()
    if not _CONTENT_TYPE.fullmatch(content_type) or part.get_content_maintype() in ("multipart", "message"):
        content_type = "application/octet-stream"
    maintype, subtype = content_type.split("/")
    return maintype, subtype


def _name(part: Message) -> str:
    return re.sub(r'[\\/"\x00-\x1f]', "_", filename_of(part))[-150:]


def _attach(msg: EmailMessage, part: Message, number: int) -> str:
    """Attaches a part of the original, returns its name"""
    maintype, subtype = _content_type(part)
    nested = part.get_payload()
    if isinstance(nested, list):  # message/rfc822 and other message/* types: the parser read their content
        content = b"\n".join(inner.as_bytes(policy=compat32) for inner in nested)
        name = _name(part) or f"message-{number}.eml"
        if part.get_content_type() == "message/rfc822" and content.isascii():
            # an attached message must not be base64 encoded (RFC 2046 5.2.1)
            attached = EmailMessage()
            attached["Content-Type"] = "message/rfc822"
            attached.add_header("Content-Disposition", "attachment", filename=name)
            attached.set_payload(content.decode("ascii"))
            if msg.get_content_type() != "multipart/mixed":
                msg.make_mixed()
            msg.attach(attached)
            return name
    else:
        content = part.get_payload(decode=True) or b""
        calendar = (maintype, subtype) == ("text", "calendar")
        name = _name(part) or f"attachment-{number}" + (".ics" if calendar else ".txt" if maintype == "text" else "")
    params = {}
    if maintype == "text":
        if (charset := part.get_content_charset()) and re.fullmatch(r"[a-z0-9_.:-]{1,40}", charset):
            params["charset"] = charset
        method = part.get_param("method")  # makes a calendar file an invitation, a cancellation, ... (RFC 6047)
        if subtype == "calendar" and isinstance(method, str) and re.fullmatch(r"[A-Za-z]{1,20}", method):
            params["method"] = method
    msg.add_attachment(content, maintype, subtype, filename=name, params=params)
    return name
