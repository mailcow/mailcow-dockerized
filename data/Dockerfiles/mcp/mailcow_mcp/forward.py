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
from .message import MailboxError, body_part, filename_of, header, leaves, text_of

log = logging.getLogger(__name__)

# Longest text part (encoded): it is held in several versions, each up to 4 bytes per character
_MAX_TEXT = 5 * 1048576
_HEADERS = ("From", "Date", "Subject", "To", "Cc")
_CONTENT_TYPE = re.compile(r"[a-z0-9][a-z0-9!#$&^_.+-]{0,63}/[a-z0-9][a-z0-9!#$&^_.+-]{0,126}")
_CONTENT_ID = re.compile(r"\s*<([A-Za-z0-9.!#$%&'*+/=?^_{|}~@-]{1,250})>\s*")
_CID_LINK = re.compile(r"cid:([^\s\"'<>()]{1,300})", re.IGNORECASE)
_FORWARDED = re.compile(r"(?i)^(fwd|fw|wg)\s*:")


def forward_subject(original: Message) -> str:
    subject = header(original, "Subject")[:500]
    return subject if _FORWARDED.match(subject) else f"Fwd: {subject}".strip()


def add_original(msg: EmailMessage, original: Message, note: str) -> list[str]:
    """Sets the content of msg: the note, the main headers and the text of the original, and all its attachments.
    Returns their names."""
    parts = leaves(original, whole=True)
    body = body_part(parts)
    if body is not None and len(body.get_payload() or "") > _MAX_TEXT:
        raise MailboxError(f"Messages with more than {_MAX_TEXT // 1048576} MB of text cannot be forwarded here")
    markup = text_of(body) if body is not None and body.get_content_subtype() == "html" else None
    note = note.strip()
    fields = [(name, value) for name in _HEADERS if (value := header(original, name))]

    intro = f"{note}\n\n" if note else ""
    intro += "---------- Forwarded message ----------\n" + "".join(f"{name}: {value}\n" for name, value in fields) + "\n"
    if markup is not None:
        plain = _plain(markup)
    else:
        plain = CONTROL.sub("", text_of(body)) if body is not None else ""
    msg.set_content(intro + plain)
    done = {id(body)}
    if markup is not None:
        done |= {id(part) for part in _plain_alternatives(original, body)}
        # In front of the whole original document, not inside it: no markup of the original can hide or change it.
        # Mail clients read on after the <html> and <body> tags that follow.
        quoted = (f"<div>{_html(note)}</div><br>" if note else "") + "<div>---------- Forwarded message ----------<br>" + "".join(
            f"<b>{name}:</b> {_html(value)}<br>" for name, value in fields) + "</div><br>\n"
        msg.add_alternative(quoted + markup, subtype="html", cte="base64")
        related = msg.get_payload()[1]
        links = {urllib.parse.unquote(link) for link in _CID_LINK.findall(markup)}
        for part in parts:
            cid = _CONTENT_ID.fullmatch(str(part.get("Content-ID", "")))
            if id(part) not in done and cid and cid.group(1) in links and part.get_content_maintype() == "image":
                done.add(id(part))
                maintype, subtype = _content_type(part)
                related.add_related(part.get_payload(decode=True) or b"", maintype, subtype, cid=f"<{cid.group(1)}>",
                                    disposition="inline", filename=_name(part) or None)
    names = []
    for part in parts:
        if id(part) not in done:
            names.append(_attach(msg, part, len(names) + 1))
    return names


def _html(text: str) -> str:
    return html.escape(text).replace("\n", "<br>\n")


def _plain(markup: str) -> str:
    try:
        return html_to_text_details(markup)[0]
    except Exception:  # noqa: BLE001 - untrusted markup
        log.exception("The HTML of a forwarded message could not be converted")
        return "(This message is only readable as HTML)"


def _plain_alternatives(original: Message, body: Message) -> list[Message]:
    """The plain text versions of the HTML part: replaced by the text made from it, not attachments"""
    for container in original.walk():
        if container.get_content_type() == "multipart/alternative" and any(part is body for part in container.walk()):
            return [part for part in container.get_payload() if part.get_content_type() == "text/plain"]
    return []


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
        name = _name(part) or f"attachment-{number}" + (".txt" if maintype == "text" else "")
    charset = part.get_content_charset() if maintype == "text" else None
    params = {"charset": charset} if charset and re.fullmatch(r"[a-z0-9_.:-]{1,40}", charset) else None
    msg.add_attachment(content, maintype, subtype, filename=name, params=params)
    return name
