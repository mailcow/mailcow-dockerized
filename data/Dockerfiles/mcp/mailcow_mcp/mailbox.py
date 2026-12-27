"""Mailbox access for one mailcow user: IMAP (Dovecot) and SMTP submission (Postfix), both as the user.

mcp-mailcow never sees user passwords and holds no credential of its own. For each tool call it exchanges the
agent's access token at mailcow for a short-lived mail login of that mailbox (the token itself is never passed on)
and logs in as the mailbox user with it. Both go through nginx, the only other container on mcp-mailcow's
network, to the MCP ports of Dovecot (11993) and Postfix (592). Dovecot asks mailcowauth.php, which accepts the
login only on these ports, only for the mailbox it was issued for and only while the agent is connected (SMTP also
only if sending was permitted on the consent page). Every action runs as the mailbox, with its ACLs and quota, and
the sender checks of Postfix apply: an agent can only send from addresses the mailbox may send from.

All methods block: call them through anyio.to_thread.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import email.utils
import imaplib
import re
import smtplib
import threading
from email.message import EmailMessage, Message
from typing import Any, Iterator

from . import imap_utf7
from .config import Config
from .forward import add_original, forward_subject
from .internal import internal_tls_context
from .message import MESSAGE_ID, MailboxError, header, message_view, parse, parse_address, parse_headers

# The headers that are shown or used, cut by the mail server: a sender can put millions of them into one message
HEADER_BYTES = 65536
HEADERS = f"BODY.PEEK[HEADER.FIELDS (FROM TO CC SUBJECT DATE REPLY-TO MESSAGE-ID REFERENCES)]<0.{HEADER_BYTES}>"
MAX_SEARCH_LIMIT = 100
MAX_UIDS = 500
NOT_ALLOWED = "No right to change this in this folder"
MAX_RECIPIENTS = 50
# Messages parsed at the same time: one can take 200 MB, the container has 768 MB
_FULL_FETCHES = threading.BoundedSemaphore(2)


def _quote(value: str) -> str:
    # A quoted string must not contain CR, LF or NUL (RFC 3501 4.3): they would end the command
    if re.search(r"[\x00\r\n]", value):
        raise MailboxError("Line breaks and NUL characters are not allowed here")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _imap_date(value: str) -> str:
    try:
        day = dt.date.fromisoformat(value.strip()[:10])
    except ValueError as exc:
        raise MailboxError(f"Invalid date {value!r}, use YYYY-MM-DD") from exc
    return day.strftime("%d-%b-%Y")


# What agents get as the UID of a message: <UIDVALIDITY of the folder>-<IMAP UID>. A folder that was deleted and created
# again starts over with its UIDs but has another UIDVALIDITY, so an old UID never means another message.
MESSAGE_UID = r"[1-9][0-9]{0,9}-[1-9][0-9]{0,9}"


def _uids(uid_set: str) -> list[int]:
    """The UIDs of an IMAP sequence set (2:4,20), highest first"""
    ranges = [item.partition(":") for item in uid_set.split(",")]
    return sorted((uid for first, _, last in ranges for uid in range(int(first), int(last or first) + 1)), reverse=True)


class Mailbox:
    def __init__(self, config: Config, username: str, login: str, display_name: str = ""):
        self._config = config
        self.username = username
        self.display_name = display_name
        # Short-lived mail login from mailcow (InternalApi.exchange): the password of the IMAP and SMTP login
        self._login = login
        # Flags that can be changed in the open folder (PERMANENTFLAGS, lower case)
        self._settable: list[str] = []

    # IMAP

    @contextlib.contextmanager
    def imap(self) -> Iterator[imaplib.IMAP4_SSL]:
        conn = imaplib.IMAP4_SSL(self._config.imap_host, self._config.imap_port, ssl_context=internal_tls_context(), timeout=30)
        try:
            try:
                conn.login(self.username, self._login)
            except imaplib.IMAP4.error as exc:
                raise MailboxError("Login to the mailbox failed") from exc
            yield conn
        finally:
            with contextlib.suppress(Exception):
                conn.logout()

    @staticmethod
    def _ok(result: tuple[str, list[Any]], what: str) -> list[Any]:
        typ, data = result
        if typ != "OK":
            detail = b" ".join(d for d in data if isinstance(d, bytes)).decode(errors="replace")
            raise MailboxError(f"{what} failed: {detail}".strip())
        return data

    @classmethod
    def _foreign_namespaces(cls, conn: imaplib.IMAP4_SSL) -> list[str]:
        """Prefixes of the folders other mailboxes share with this one (Shared/)"""
        data = cls._ok(conn.namespace(), "Reading the namespaces")
        match = re.fullmatch(rb'(?:NIL|\(\(.*?\)\)) (.*)', data[0] or b"")
        if not match:
            raise MailboxError("The mail server did not name its namespaces")
        return [prefix.decode() for prefix in re.findall(rb'\("([^"]+)" ', match[1])]

    @staticmethod
    def _name(folder: str) -> str:
        """The IMAP argument for a folder"""
        return _quote(imap_utf7.encode(folder))

    def _select(self, conn: imaplib.IMAP4_SSL, folder: str, readonly: bool) -> str:
        """Opens the folder, returns its UIDVALIDITY"""
        try:
            self._ok(conn.select(self._name(folder), readonly=readonly), f"Opening folder {folder!r}")
        except imaplib.IMAP4.readonly as exc:  # opened, but the user has no right to change anything in it
            raise MailboxError(NOT_ALLOWED) from exc
        self._settable = (conn.response("PERMANENTFLAGS")[1][-1] or b"").decode().strip("()").lower().split()
        return (conn.response("UIDVALIDITY")[1][0] or b"").decode()

    def _store(self, conn: imaplib.IMAP4_SSL, uid_set: str, changes: dict[str, bool]) -> None:
        """Sets (True) or removes (False) flags in the open folder, all or none. Dovecot ignores flags the user may not
        change there (a folder shared read-only) without an error, but names those that can be changed when it opens the
        folder."""
        for flag in changes:
            if flag.lower() not in self._settable and (flag.startswith("\\") or "\\*" not in self._settable):
                raise MailboxError(NOT_ALLOWED)
        for flag, value in changes.items():
            self._ok(conn.uid("STORE", uid_set, ("+" if value else "-") + "FLAGS.SILENT", f"({flag})"), "Changing flags")

    def _open(self, conn: imaplib.IMAP4_SSL, folder: str, uids: list[str], readonly: bool = True) -> list[int]:
        """Opens the folder, returns the IMAP UIDs of these messages (see MESSAGE_UID)"""
        if not 0 < len(uids) <= MAX_UIDS:
            raise MailboxError(f"Name 1 to {MAX_UIDS} messages")
        if any(not re.fullmatch(MESSAGE_UID, uid) for uid in uids):
            raise MailboxError("Use the message UIDs as search_emails returned them")
        validity = self._select(conn, folder, readonly)
        if any(uid.split("-")[0] != validity for uid in uids):
            raise MailboxError(f"These messages are not from the current folder {folder!r}, search it again")
        return sorted({int(uid.split("-")[1]) for uid in uids})

    def _list(self, conn: imaplib.IMAP4_SSL, subscribed: bool = False) -> list[dict[str, Any]]:
        folders = []
        for line in self._ok(conn.lsub() if subscribed else conn.list(), "Listing folders"):
            if not isinstance(line, bytes):
                continue
            match = re.match(rb'\((?P<flags>[^)]*)\) (?:"(?P<delim>[^"]*)"|NIL) (?P<name>.+)$', line)
            if not match:
                continue
            raw = match.group("name").decode("utf-8", errors="replace")
            if raw.startswith('"') and raw.endswith('"'):
                raw = raw[1:-1].replace('\\"', '"').replace("\\\\", "\\")
            flags = match.group("flags").decode(errors="replace").split()
            folders.append({"name": imap_utf7.decode(raw), "flags": flags})
        return folders

    def _special(self, conn: imaplib.IMAP4_SSL, use: str) -> list[str]:
        """The user's own folders for a special use (\\Sent, \\Trash), never those of a mailbox shared with the user. There
        can be several (Trash, Papierkorb, Deleted Items): the first is the one to use, that is mailcow's own (Trash, Sent)."""
        shared = tuple(self._foreign_namespaces(conn))
        names = [f["name"] for f in self._list(conn) if (use in f["flags"] or f["name"] == use[1:])
                 and not (f["name"] + "/").startswith(shared)]
        if not names:
            raise MailboxError(f"No {use[1:]} folder found")
        return sorted(names, key=lambda name: (name != use[1:], name))

    def list_folders(self) -> list[dict[str, Any]]:
        with self.imap() as conn:
            result = []
            for folder in self._list(conn):
                if "\\Noselect" in folder["flags"] or "\\NonExistent" in folder["flags"]:
                    continue
                entry = {"name": folder["name"]}
                special = [f for f in folder["flags"] if f in ("\\Sent", "\\Trash", "\\Junk", "\\Drafts", "\\Archive", "\\Flagged", "\\All")]
                if special:
                    entry["special_use"] = special[0][1:].lower()
                typ, data = conn.status(_quote(imap_utf7.encode(folder["name"])), "(MESSAGES UNSEEN)")
                if typ == "OK" and data and isinstance(data[0], bytes):
                    counts = dict(re.findall(rb"(MESSAGES|UNSEEN) (\d+)", data[0]))
                    entry["messages"] = int(counts.get(b"MESSAGES", 0))
                    entry["unseen"] = int(counts.get(b"UNSEEN", 0))
                result.append(entry)
            return result

    def search(self, folder: str = "INBOX", sender: str | None = None, recipient: str | None = None, subject: str | None = None,
               text: str | None = None, since: str | None = None, before: str | None = None, unread_only: bool = False,
               flagged_only: bool = False, limit: int = 20) -> dict[str, Any]:
        limit = max(1, min(int(limit), MAX_SEARCH_LIMIT))
        criteria: list[str] = []
        for key, value in (("FROM", sender), ("TO", recipient), ("SUBJECT", subject), ("TEXT", text)):
            if value:
                criteria += [key, _quote(value)]
        if since:
            criteria += ["SINCE", _imap_date(since)]
        if before:
            criteria += ["BEFORE", _imap_date(before)]
        if unread_only:
            criteria.append("UNSEEN")
        if flagged_only:
            criteria.append("FLAGGED")
        if not criteria:
            criteria.append("ALL")
        with self.imap() as conn:
            validity = self._select(conn, folder, readonly=True)
            query = " ".join(criteria)
            if any(ord(c) > 127 for c in query):
                # Dovecot takes UTF-8 in quoted strings with CHARSET UTF-8
                conn._encoding = "utf-8"  # noqa: SLF001
                query = "CHARSET UTF-8 " + query
            try:
                # Dovecot keeps the result ($) and returns only its last page (RFC 5182, 5267): the UIDs of all matches in
                # a large folder can exceed the line limit of imaplib (1 MB)
                total = int(self._esearch(conn, "(SAVE COUNT)", query, r" COUNT (\d+)") or 0)
                page = self._esearch(conn, f"(PARTIAL {max(1, total - limit + 1)}:{total})", "$", r" PARTIAL \(\S+ ([\d:,]+)\)") if total else None
            except imaplib.IMAP4.error as exc:
                raise MailboxError("The search failed, try narrower criteria") from exc
            messages = self._headers(conn, _uids(page) if page else [], validity)
        return {"folder": folder, "total_matches": total, "returned": len(messages), "messages": messages}

    def _esearch(self, conn: imaplib.IMAP4_SSL, returns: str, query: str, wanted: str) -> str | None:
        """The wanted part of an extended search answer (RFC 4731)"""
        self._ok(conn.uid("SEARCH", "RETURN", returns, query), "Search")
        found = re.search(wanted, (conn.response("ESEARCH")[1][0] or b"").decode())
        return found[1] if found else None

    def _headers(self, conn: imaplib.IMAP4_SSL, uids: list[int], validity: str) -> list[dict[str, Any]]:
        if not uids:
            return []
        data = self._ok(conn.uid("FETCH", ",".join(map(str, uids)),
                                 f"(UID FLAGS RFC822.SIZE {HEADERS})"), "Fetching headers")
        found: dict[int, dict[str, Any]] = {}
        for item in data:
            if not isinstance(item, tuple):
                continue
            meta, raw = item[0].decode(errors="replace"), item[1]
            uid = re.search(r"UID (\d+)", meta)
            if not uid:
                continue
            msg = parse_headers(raw)
            flags = re.search(r"FLAGS \(([^)]*)\)", meta)
            size = re.search(r"RFC822\.SIZE (\d+)", meta)
            flag_list = flags.group(1).split() if flags else []
            found[int(uid.group(1))] = {
                "uid": f"{validity}-{uid.group(1)}",
                "date": header(msg, "Date"),
                "from": header(msg, "From"),
                "to": header(msg, "To"),
                "cc": header(msg, "Cc") or None,
                "subject": header(msg, "Subject"),
                "unread": "\\Seen" not in flag_list,
                "flagged": "\\Flagged" in flag_list,
                "answered": "\\Answered" in flag_list,
                "size": int(size.group(1)) if size else None,
            }
            if len(raw) >= HEADER_BYTES:
                found[int(uid.group(1))]["note"] = "The headers are too long, some may be missing or cut"
        return [found[uid] for uid in uids if uid in found]

    def _fetch_raw(self, conn: imaplib.IMAP4_SSL, uid: int, what: str = "BODY.PEEK[]") -> bytes:
        data = self._ok(conn.uid("FETCH", str(uid), f"({what})"), "Fetching the message")
        for item in data:
            if isinstance(item, tuple):
                return item[1]
        raise MailboxError(f"Message {uid} not found")

    def _size_of(self, conn: imaplib.IMAP4_SSL, uid: int) -> int:
        data = self._ok(conn.uid("FETCH", str(uid), "(RFC822.SIZE)"), "Fetching the message size")
        for item in data:
            meta = item[0] if isinstance(item, tuple) else item
            size = re.search(rb"RFC822\.SIZE (\d+)", meta or b"")
            if size:
                return int(size.group(1))
        raise MailboxError(f"Message {uid} not found")

    @contextlib.contextmanager
    def _full_message(self) -> Iterator[None]:
        """A full message is parsed in memory: few at a time (and only up to Config.max_read_bytes)"""
        if not _FULL_FETCHES.acquire(timeout=60):
            raise MailboxError("The server is busy reading other messages, try again")
        try:
            yield
        finally:
            _FULL_FETCHES.release()

    def read(self, folder: str, uid: str) -> dict[str, Any]:
        with self._full_message():
            with self.imap() as conn:
                [number] = self._open(conn, folder, [uid])
                size = self._size_of(conn, number)
                raw = self._fetch_raw(conn, number, HEADERS if size > self._config.max_read_bytes else "BODY.PEEK[]")
            return {"folder": folder, "uid": uid, **message_view(raw, size, self._config)}

    def _existing(self, conn: imaplib.IMAP4_SSL, folder: str, messages: list[str]) -> str:
        """Opens the folder to change it: the UID set of the requested messages that exist, so counts are true"""
        return self._found(conn, folder, ",".join(map(str, self._open(conn, folder, messages, readonly=False))))

    def _found(self, conn: imaplib.IMAP4_SSL, folder: str, uid_set: str, *state: str) -> str:
        """The messages of the UID set that are in the open folder now, and in this state (SEEN, DELETED, ...)"""
        data = self._ok(conn.uid("SEARCH", "UID", uid_set, *state), "Searching")
        found = sorted({int(u) for u in b" ".join(x for x in data if isinstance(x, bytes)).split()} & set(_uids(uid_set)))
        if not found:
            raise MailboxError(f"None of these messages are in {folder!r}")
        return ",".join(map(str, found))

    def move(self, folder: str, uids: list[str], target: str) -> int:
        if folder == target or folder.upper() == target.upper() == "INBOX":
            raise MailboxError(f"The messages are already in {folder!r}")  # Dovecot would only give them new UIDs
        with self.imap() as conn:
            uid_set = self._existing(conn, folder, uids)
            # All or none: Dovecot refuses if another mail client has just removed one of them
            self._ok(conn.uid("MOVE", uid_set, self._name(target)), f"Moving to {target!r}")
        return uid_set.count(",") + 1

    def set_flags(self, folder: str, uids: list[str], read: bool | None = None, flagged: bool | None = None) -> int:
        if read is None and flagged is None:
            raise MailboxError("Nothing to change: set read and/or flagged")
        with self.imap() as conn:
            uid_set = self._existing(conn, folder, uids)
            self._store(conn, uid_set, {flag: value for flag, value in (("\\Seen", read), ("\\Flagged", flagged)) if value is not None})
            # Another mail client may have removed some in the meantime, which is no error for STORE
            changed = self._found(conn, folder, uid_set, *(f"{'' if value else 'UN'}{flag}" for flag, value in
                                                           (("SEEN", read), ("FLAGGED", flagged)) if value is not None))
        return changed.count(",") + 1

    def delete(self, folder: str, uids: list[str], permanent: bool = False) -> tuple[int, str]:
        with self.imap() as conn:
            trash = [] if permanent else self._special(conn, "\\Trash")
            uid_set = self._existing(conn, folder, uids)
            if trash and folder not in trash:
                self._ok(conn.uid("MOVE", uid_set, self._name(trash[0])), "Moving to the trash")
                return uid_set.count(",") + 1, f"moved to {trash[0]}"
            self._store(conn, uid_set, {"\\Deleted": True})
            uid_set = self._found(conn, folder, uid_set, "DELETED")  # without those another mail client has just removed
            self._ok(conn.uid("EXPUNGE", uid_set), "Expunging")
            return uid_set.count(",") + 1, "deleted permanently"

    def create_folder(self, name: str) -> str:
        """Returns the name of the folder, without the spaces around it"""
        name = name.strip()
        if not name:
            raise MailboxError("Folder name is empty")
        with self.imap() as conn:
            self._ok(conn.create(self._name(name)), f"Creating folder {name!r}")
            conn.subscribe(self._name(name))
        return name

    def rename_folder(self, folder: str, new_name: str) -> str:
        """Renames or moves the folder with its subfolders, returns its new name like create_folder. Dovecot leaves the
        subscriptions at the old names, and mail clients that show only subscribed folders would lose them."""
        new_name = new_name.strip()
        if not new_name:
            raise MailboxError("Folder name is empty")
        with self.imap() as conn:
            self._ok(conn.rename(self._name(folder), self._name(new_name)), f"Renaming folder {folder!r}")
            for old in (f["name"] for f in self._list(conn, subscribed=True)):
                if (old + "/").startswith(folder + "/"):
                    conn.subscribe(self._name(new_name + old[len(folder):]))
                    conn.unsubscribe(self._name(old))
        return new_name

    def delete_folder(self, folder: str, permanent: bool = False) -> int:
        """Deletes the folder for good, not its subfolders. Returns how many messages it had. IMAP cannot delete a folder
        only if it is empty (mail may arrive after the count), so an empty one needs permanent too."""
        with self.imap() as conn:
            status = self._ok(conn.status(self._name(folder), "(MESSAGES)"), f"Opening folder {folder!r}")
            messages = int(re.search(rb"MESSAGES (\d+)", status[0])[1])
            if not permanent:
                raise MailboxError(f"{folder!r} has {messages} messages. The folder and everything in it would be deleted for "
                                   "good: move the messages first, or confirm with the user and set permanent")
            self._ok(conn.delete(self._name(folder)), f"Deleting folder {folder!r}")
            conn.unsubscribe(self._name(folder))
            return messages

    def quota(self) -> dict[str, Any] | None:
        with self.imap() as conn:
            typ, data = conn.getquotaroot("INBOX")
            if typ != "OK":
                return None
            for line in data:
                for item in line if isinstance(line, list) else [line]:
                    if isinstance(item, bytes):
                        storage = re.search(rb"STORAGE (\d+) (\d+)", item)
                        if storage:
                            return {"used_bytes": int(storage.group(1)) * 1024, "limit_bytes": int(storage.group(2)) * 1024}
        return None

    # Sending

    def _new_message(self, to: list[str], cc: list[str] | None, bcc: list[str] | None,
                     from_address: str | None) -> tuple[EmailMessage, str, list[str]]:
        """A message with its address headers, its envelope sender and its envelope recipients"""
        to, cc, bcc = ([a for a in (addresses or []) if a and a.strip()] for addresses in (to, cc, bcc))
        if not to:
            raise MailboxError("At least one recipient (to) is required")
        if len(to + cc + bcc) > MAX_RECIPIENTS:
            raise MailboxError(f"At most {MAX_RECIPIENTS} recipients")
        # the envelope gets the parsed addresses, so the headers and the envelope name the same recipients
        envelope = [parse_address(address, "address") for address in to + cc + bcc]
        sender = parse_address(from_address, "sender address") if from_address and from_address.strip() else self.username
        msg = EmailMessage()
        msg["From"] = email.utils.formataddr((self.display_name, sender)) if self.display_name else sender
        msg["To"] = ", ".join(to)
        if cc:
            msg["Cc"] = ", ".join(cc)
        msg["Date"] = email.utils.formatdate(localtime=True)
        msg["Message-ID"] = email.utils.make_msgid(domain=sender.rsplit("@", 1)[-1])
        msg["User-Agent"] = "mailcow MCP"
        return msg, sender, envelope

    def send(self, to: list[str], subject: str, body: str, cc: list[str] | None = None, bcc: list[str] | None = None,
             reply_to_folder: str | None = None, reply_to_uid: str | None = None, from_address: str | None = None,
             mark_answered: bool = False) -> dict[str, Any]:
        """mark_answered: flag the original of a reply as answered once the mail is sent (a change to the mailbox)"""
        msg, sender, envelope = self._new_message(to, cc, bcc, from_address)
        folder = reply_to_folder or "INBOX"
        with self.imap() as conn:
            if reply_to_uid is not None:
                [number] = self._open(conn, folder, [reply_to_uid])
                original = parse_headers(self._fetch_raw(conn, number, HEADERS))
                parent_id = self._add_references(msg, original)
                if parent_id:
                    msg["In-Reply-To"] = parent_id
                if not subject:
                    subject = header(original, "Subject")[:500]
                    if not re.match(r"(?i)^(re|aw|sv):", subject):
                        subject = "Re: " + subject
            msg["Subject"] = re.sub(r"[\x00-\x1f\x7f]+", " ", subject)  # a header has no line breaks
            msg.set_content(body)
            result = self._deliver(conn, msg, sender, envelope)
            result["marked_answered"] = (reply_to_uid is not None and mark_answered
                                         and self._flag_original(conn, folder, reply_to_uid, "\\Answered"))
        return result

    def forward(self, folder: str, uid: str, to: list[str], message: str = "", cc: list[str] | None = None,
                bcc: list[str] | None = None, from_address: str | None = None, mark_forwarded: bool = False) -> dict[str, Any]:
        """mark_forwarded: flag the original as forwarded once the mail is sent (a change to the mailbox)"""
        msg, sender, envelope = self._new_message(to, cc, bcc, from_address)
        with self._full_message(), self.imap() as conn:
            [number] = self._open(conn, folder, [uid])
            if self._size_of(conn, number) > self._config.max_read_bytes:
                raise MailboxError(f"Messages above {self._config.max_read_bytes // 1048576} MB cannot be forwarded here")
            try:
                original = parse(self._fetch_raw(conn, number))
                self._add_references(msg, original)
                msg["Subject"] = forward_subject(original)
                attachments = add_original(msg, original, message)
                del original
                result = self._deliver(conn, msg, sender, envelope)
            except RecursionError:
                raise MailboxError("The message nests too many parts to be forwarded") from None
            result["attachments"] = attachments
            result["marked_forwarded"] = mark_forwarded and self._flag_original(conn, folder, uid, "$Forwarded")
        return result

    @staticmethod
    def _add_references(msg: EmailMessage, original: Message) -> str | None:
        """Puts msg into the thread of the original, returns its message id. Only well-formed ids are taken over (a
        sender can put anything in these headers)."""
        parent_id = MESSAGE_ID.findall(header(original, "Message-ID"))[:1]
        if not parent_id:
            return None
        msg["References"] = " ".join((MESSAGE_ID.findall(header(original, "References")) + parent_id)[-20:])
        return parent_id[0]

    def _deliver(self, conn: imaplib.IMAP4_SSL, msg: EmailMessage, sender: str, envelope: list[str]) -> dict[str, Any]:
        """Submits the message and saves it to the Sent folder"""
        refused = self._submit(msg, sender, envelope)
        saved_to = None
        with contextlib.suppress(MailboxError, imaplib.IMAP4.error, OSError):  # the mail is sent either way
            sent = self._special(conn, "\\Sent")[0]
            self._ok(conn.append(self._name(sent), "(\\Seen)", imaplib.Time2Internaldate(dt.datetime.now().astimezone()),
                                 msg.as_bytes()), "Saving to the Sent folder")
            saved_to = sent
        return {
            "message_id": msg["Message-ID"],
            "from": sender,
            "accepted": [r for r in envelope if r not in refused],
            "refused": sorted(refused),
            "saved_to": saved_to,
        }

    def _submit(self, msg: EmailMessage, sender: str, envelope: list[str]) -> dict[str, Any]:
        """Hands the message to Postfix, returns the refused recipients"""
        with contextlib.closing(smtplib.SMTP(self._config.smtp_host, self._config.smtp_port, timeout=60)) as smtp:
            smtp.ehlo("mcp-mailcow")
            smtp.starttls(context=internal_tls_context())
            smtp.ehlo("mcp-mailcow")
            try:
                smtp.login(self.username, self._login)
                refused = smtp.send_message(msg, from_addr=sender, to_addrs=envelope)
            except smtplib.SMTPAuthenticationError as exc:
                raise MailboxError("The mail server refused the login for sending: sending is not permitted for this agent"
                                   " or the mailbox has no SMTP access") from exc
            except smtplib.SMTPSenderRefused as exc:
                reason = exc.smtp_error.decode(errors="replace")
                if exc.smtp_code == 552:
                    raise MailboxError(f"The message is too large for the mail server: {reason}") from exc
                raise MailboxError(f"The mail server refused the sender {sender}: {reason}") from exc
            except smtplib.SMTPRecipientsRefused as exc:
                reasons = sorted({err[1].decode(errors="replace") for err in exc.recipients.values()})
                if sender.lower() != self.username.lower() and any("not owned by user" in r for r in reasons):
                    raise MailboxError(f"{self.username} may not send as {sender}") from exc
                raise MailboxError(f"The mail server refused all recipients ({', '.join(exc.recipients)}): {'; '.join(reasons)}") from exc
            except smtplib.SMTPException as exc:
                raise MailboxError(f"Sending failed: {exc}") from exc
            with contextlib.suppress(smtplib.SMTPException):  # the mail is accepted, whatever Postfix answers to QUIT
                smtp.quit()
            return refused

    def _flag_original(self, conn: imaplib.IMAP4_SSL, folder: str, uid: str, flag: str) -> bool:
        """Best effort: the mail is sent either way"""
        try:
            [number] = self._open(conn, folder, [uid], readonly=False)
            self._store(conn, str(number), {flag: True})
            return True
        except (MailboxError, imaplib.IMAP4.error, OSError):
            return False
