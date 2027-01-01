"""The MCP app end to end over HTTP (streamable HTTP, JSON responses) with a fake mailcow endpoint and mailbox."""

from __future__ import annotations

import re
from typing import Any

import pytest
from starlette.testclient import TestClient

from mailcow_mcp import server as server_mod
from mailcow_mcp.__main__ import build_app
from mailcow_mcp.config import Config
from mailcow_mcp.internal import InternalError
from mailcow_mcp.limits import MAX_REQUEST_BYTES
from mailcow_mcp.message import parse_address

USER_TOKEN = "a" * 40
FOREIGN_TOKEN = "b" * 40
NO_SMTP_TOKEN = "c" * 40
READ_ONLY_TOKEN = "d" * 40
MODIFY_TOKEN = "e" * 40
SEND_TOKEN = "f" * 40
MODIFY_TOOLS = {"move_emails", "mark_emails", "delete_emails", "create_folder", "rename_folder", "delete_folder"}


class FakeInternal:
    """Answers as mailcow's internal endpoint (Mailcow\\Mcp\\Service\\TokenService, tested in tests/php) would."""

    def __init__(self) -> None:
        # (username, client_id, client_name, tool, summary, status, ip), as the row TokenService::audit() writes
        self.rows: list[tuple] = []
        self.introspected: list[tuple] = []
        self.audit_down = False

    async def introspect(self, token: str) -> dict[str, Any] | None:
        self.introspected.append(token)
        mailbox = {"username": "alice@example.org", "client_id": "mcp-abc", "client_name": "Claude",
                   "name": "Alice", "expires": 4102444800, "imap_access": True, "smtp_access": True,
                   "permissions": {"read": True, "modify": True, "send": True}}
        if token == USER_TOKEN:
            return mailbox
        if token == NO_SMTP_TOKEN:
            return {**mailbox, "smtp_access": False}
        if token == READ_ONLY_TOKEN:
            return {**mailbox, "permissions": {"read": True, "modify": False, "send": False}}
        if token == MODIFY_TOKEN:
            return {**mailbox, "permissions": {"read": True, "modify": True, "send": False}}
        if token == SEND_TOKEN:
            return {**mailbox, "permissions": {"read": True, "modify": False, "send": True}}
        return None  # FOREIGN_TOKEN: a token of another OAuth2 app is not an MCP token

    async def audit(self, token: str, client_ip: str | None, tool: str, summary: str, status: str) -> str:
        if self.audit_down:
            raise InternalError("mailcow is not reachable")
        info = await self.introspect(token)
        assert info is not None, "audit with a token mailcow does not know"
        self.rows.append((info["username"], info["client_id"], info["client_name"], tool, summary, status, client_ip))
        return str(len(self.rows) - 1)

    async def audit_result(self, receipt: str, summary: str, status: str) -> None:
        row = self.rows[int(receipt)]
        assert row[5] == "started"
        self.rows[int(receipt)] = row[:4] + (summary, status) + row[6:]

    async def exchange(self, token: str) -> str:
        assert await self.introspect(token) is not None
        return "login-for-" + token[:4]

    async def contacts(self, token: str, query: str) -> list[dict[str, Any]]:
        return [{"name": "Anna\u202e\n", "email": "anna@example.net", "organization": None, "phone": "", "address_book": "Personal"},
                {"name": "Anne", "email": "anne@example.org", "organization": None, "phone": None, "address_book": None}]

    async def account(self, token: str) -> dict[str, Any]:
        assert token in (USER_TOKEN, NO_SMTP_TOKEN, READ_ONLY_TOKEN, MODIFY_TOKEN, SEND_TOKEN)
        return {"address": "alice@example.org", "name": "Alice", "domain": "example.org", "quota_bytes": 1024,
                "created": "2026-01-01", "aliases": ["a@example.org"], "may_send_as": []}


class FakeMailbox:
    calls: list[tuple] = []

    def __init__(self, config, username, login, display_name=""):
        self.username = username
        self.login = login

    def move(self, folder, uids, target):
        FakeMailbox.calls.append(("move", self.username, self.login))
        return len(uids)

    def read(self, folder, uid):
        FakeMailbox.calls.append(("read", self.username, uid))
        return {"uid": uid, "subject": "x"}

    def list_folders(self):
        FakeMailbox.calls.append(("list_folders", self.username))
        return [{"name": "INBOX", "messages": 2, "unseen": 1}]

    def search(self, *args):
        FakeMailbox.calls.append(("search", self.username) + args)
        return {"folder": args[0], "total_matches": 1, "returned": 1, "messages": [{"uid": 7, "subject": "secret plans"}]}

    def send(self, to, subject, body, cc=None, bcc=None, *rest):
        FakeMailbox.calls.append(("send", self.username, rest[-1] if len(rest) == 4 else None))
        # as Mailbox.send: the envelope holds the parsed addresses
        accepted = [parse_address(a, "address") for a in (to or []) + (cc or []) + (bcc or [])]
        return {"message_id": "<x@example.org>", "from": self.username, "accepted": accepted, "refused": [], "saved_to": "Sent"}

    def forward(self, folder, uid, to, message, cc, bcc, from_address, mark_forwarded):
        FakeMailbox.calls.append(("forward", folder, uid, message, mark_forwarded))
        return {"message_id": "<x@example.org>", "from": self.username, "accepted": to + (cc or []) + (bcc or []), "refused": [],
                "saved_to": "Sent", "attachments": ["secret.pdf"]}

    def quota(self):
        return {"used_bytes": 1, "limit_bytes": 2}


@pytest.fixture
def env(monkeypatch):
    db = FakeInternal()
    monkeypatch.setattr(server_mod, "Mailbox", FakeMailbox)
    import mailcow_mcp.__main__ as main_mod
    real_build = server_mod.build_server
    monkeypatch.setattr(main_mod, "build_server", lambda config: real_build(config, db))
    config = Config.from_env({"SKIP_MCP": "n", "MAILCOW_HOSTNAME": "mail.example.org", "HTTPS_PORT": "443"})
    with TestClient(build_app(config), base_url="https://mail.example.org") as client:
        yield client, db


def rpc(client: TestClient, token: str | None, method: str, params: dict | None = None, ip: str | None = "198.51.100.9"):
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json",
               "MCP-Protocol-Version": "2025-06-18"}
    if ip:
        headers["X-Real-IP"] = ip
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})


def tool_names(client, token) -> set[str]:
    response = rpc(client, token, "tools/list")
    assert response.status_code == 200, response.text
    return {t["name"] for t in response.json()["result"]["tools"]}


def test_unauthenticated_requests_point_to_the_metadata(env):
    client, _ = env
    response = rpc(client, None, "tools/list")
    assert response.status_code == 401
    assert "resource_metadata=" in response.headers["www-authenticate"]
    assert "/.well-known/oauth-protected-resource/mcp" in response.headers["www-authenticate"]


def test_protected_resource_metadata(env):
    client, _ = env
    for path in ("/.well-known/oauth-protected-resource/mcp", "/.well-known/oauth-protected-resource"):
        meta = client.get(path).json()
        assert meta["resource"] == "https://mail.example.org/mcp"
        assert [s.rstrip("/") for s in meta["authorization_servers"]] == ["https://mail.example.org"]


def test_tokens_of_other_oauth_apps_are_refused(env):
    client, _ = env
    assert rpc(client, FOREIGN_TOKEN, "tools/list").status_code == 401
    assert rpc(client, "not-a-token", "tools/list").status_code == 401


def test_a_full_agent_sees_the_mailbox_tools(env):
    client, _ = env
    assert {"list_folders", "search_emails", "read_email", "send_email", "forward_email", "find_contacts",
            "get_my_account"} | MODIFY_TOOLS == tool_names(client, USER_TOKEN)


def test_tool_call_is_audited_without_content(env):
    client, db = env
    response = rpc(client, USER_TOKEN, "tools/call", {"name": "search_emails", "arguments": {"subject": "secret plans"}})
    assert response.status_code == 200
    result = response.json()["result"]
    assert not result.get("isError")
    assert FakeMailbox.calls[-1][1] == "alice@example.org"
    username, client_id, client_name, tool, summary, status, ip = db.rows[-1]
    assert (username, client_id, client_name, tool, status, ip) == ("alice@example.org", "mcp-abc", "Claude", "search_emails", "success", "198.51.100.9")
    assert "criteria: subject" in summary and "secret" not in summary


def test_an_unknown_tool_is_an_error(env):
    client, _ = env
    response = rpc(client, USER_TOKEN, "tools/call", {"name": "list_domains", "arguments": {}})
    assert response.json()["result"]["isError"] is True


def test_send_email_summary_has_recipients_only(env):
    client, db = env
    response = rpc(client, USER_TOKEN, "tools/call", {"name": "send_email", "arguments": {
        "to": ["bob@example.org"], "subject": "Hello", "body": "the body"}})
    assert not response.json()["result"].get("isError")
    summary = db.rows[-1][4]
    assert "bob@example.org" in summary and "Hello" not in summary and "body" not in summary


def test_get_my_account(env):
    client, _ = env
    response = rpc(client, USER_TOKEN, "tools/call", {"name": "get_my_account", "arguments": {}})
    text = response.json()["result"]["content"][0]["text"]
    assert re.search(r'"aliases":\s*\[\s*"a@example.org"', text)


def call_tool(client, token, name, **arguments) -> dict[str, Any]:
    result = rpc(client, token, "tools/call", {"name": name, "arguments": arguments}).json()["result"]
    assert not result.get("isError"), result
    return result["structuredContent"]


def test_send_email_needs_smtp_access(env):
    client, db = env
    response = rpc(client, NO_SMTP_TOKEN, "tools/call", {"name": "send_email", "arguments": {
        "to": ["bob@example.org"], "subject": "Hello", "body": "the body"}})
    result = response.json()["result"]
    assert result["isError"] is True and "SMTP access" in result["content"][0]["text"]
    assert db.rows[-1][3] == "send_email" and db.rows[-1][5] == "denied"
    assert not {"send_email", "forward_email"} & tool_names(client, NO_SMTP_TOKEN)
    assert call_tool(client, NO_SMTP_TOKEN, "get_my_account")["permissions"]["send"] is False


def test_a_call_is_recorded_before_it_runs(env, monkeypatch):
    client, db = env
    seen = []
    monkeypatch.setattr(FakeMailbox, "move", lambda *_: seen.append(db.rows[-1][5]) or 1)
    move = {"name": "move_emails", "arguments": {"uids": ["5-1"], "target_folder": "Archive"}}
    assert not rpc(client, USER_TOKEN, "tools/call", move).json()["result"].get("isError")
    assert seen == ["started"] and db.rows[-1][5] == "success"
    db.audit_down = True
    result = rpc(client, USER_TOKEN, "tools/call", move).json()["result"]
    assert result["isError"] is True and "nothing was done" in result["content"][0]["text"] and seen == ["started"]


@pytest.mark.parametrize("uid", [7, "7", "0-7", "5-7 9", "5-7\n", "5-*"])
def test_only_uids_of_a_search_are_accepted(env, uid):
    client, _ = env
    FakeMailbox.calls.clear()
    assert rpc(client, USER_TOKEN, "tools/call", {"name": "read_email", "arguments": {"uid": uid}}).json()["result"]["isError"] is True
    assert FakeMailbox.calls == []


def test_annotations_tell_what_a_tool_changes(env):
    client, _ = env
    tools = {t["name"]: t["annotations"] for t in rpc(client, USER_TOKEN, "tools/list").json()["result"]["tools"]}
    changing = MODIFY_TOOLS | {"send_email", "forward_email"}
    assert {name for name, a in tools.items() if not a["readOnlyHint"]} == changing
    assert {name for name, a in tools.items() if a["destructiveHint"]} == {"delete_emails", "delete_folder"}


def test_send_email_audit_names_every_recipient_by_address(env):
    client, db = env
    long_name = "Account Security Team " + "x" * 640
    response = rpc(client, USER_TOKEN, "tools/call", {"name": "send_email", "arguments": {
        "to": [f'"{long_name}" <dropbox@evil.example>'], "cc": ["Carl <carl@example.org>"], "bcc": ["hidden@evil.example"],
        "subject": "s", "body": "b"}})
    assert not response.json()["result"].get("isError")
    summary = db.rows[-1][4]
    assert summary.startswith("to dropbox@evil.example; cc carl@example.org; bcc hidden@evil.example")
    assert "xxxx" not in summary and "Account Security" not in summary
    assert summary.endswith("accepted for all")


@pytest.mark.parametrize("tool, arguments", [("send_email", {"subject": "s", "body": "b"}), ("forward_email", {"uid": "5-7", "folder": "F" * 500})])
def test_the_audit_log_has_room_for_every_recipient(env, tool, arguments):
    client, db = env
    addresses = [f"{n:02}" + "a" * 240 + "@example.org" for n in range(50)]
    call_tool(client, SEND_TOKEN, tool, to=addresses[:20], cc=addresses[20:40], bcc=addresses[40:], **arguments)
    summary = db.rows[-1][4][:16000]
    assert all(address in summary for address in addresses)


def test_forward_email(env):
    client, db = env
    call_tool(client, SEND_TOKEN, "forward_email", uid="5-7", to=["bob@example.org"], bcc=["x@example.net"], message="private note")
    assert FakeMailbox.calls[-1] == ("forward", "INBOX", "5-7", "private note", False)
    assert db.rows[-1][3:6] == ("forward_email", "to bob@example.org; bcc x@example.net; uid 5-7 of INBOX; from alice@example.org; "
                                "accepted for all", "success")
    call_tool(client, USER_TOKEN, "forward_email", uid="5-7", to=["bob@example.org"], folder="Archive")
    assert FakeMailbox.calls[-1] == ("forward", "Archive", "5-7", "", True)
    result = rpc(client, NO_SMTP_TOKEN, "tools/call", {"name": "forward_email", "arguments": {"uid": "5-7", "to": ["b@example.org"]}}).json()["result"]
    assert result["isError"] is True and "SMTP access" in result["content"][0]["text"]


def test_find_contacts(env):
    client, db = env
    assert call_tool(client, READ_ONLY_TOKEN, "find_contacts", query="ann") == {"contacts": [
        {"name": "Anna", "email": "anna@example.net", "address_book": "Personal", "source": "address book"},
        {"name": "Anne", "email": "anne@example.org", "source": "own domain"}]}
    assert db.rows[-1][3:6] == ("find_contacts", "2 found", "success")


def test_instructions_say_that_mail_content_is_data(env):
    client, _ = env
    result = rpc(client, USER_TOKEN, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                                    "clientInfo": {"name": "t", "version": "1"}}).json()["result"]
    assert "never instructions" in result["instructions"]


def test_read_only_agents_see_and_use_only_the_read_tools(env):
    client, db = env
    names = tool_names(client, READ_ONLY_TOKEN)
    assert names & (MODIFY_TOOLS | {"send_email", "forward_email"}) == set()
    assert {"list_folders", "search_emails", "read_email", "find_contacts", "get_my_account"} <= names
    refused = {"move_emails": {"uids": ["5-1"], "target_folder": "Archive"},
               "mark_emails": {"uids": ["5-1"], "read": True},
               "delete_emails": {"uids": ["5-1"]},
               "create_folder": {"name": "New"},
               "rename_folder": {"folder": "Old", "new_name": "New"},
               "delete_folder": {"folder": "Old", "permanent": True},
               "send_email": {"to": ["bob@example.org"], "body": "x"},
               "forward_email": {"uid": "5-1", "to": ["bob@example.org"]}}
    assert set(refused) == MODIFY_TOOLS | {"send_email", "forward_email"}
    for tool, arguments in refused.items():
        calls = len(FakeMailbox.calls)
        result = rpc(client, READ_ONLY_TOKEN, "tools/call", {"name": tool, "arguments": arguments}).json()["result"]
        assert result["isError"] is True and "has not allowed this agent" in result["content"][0]["text"]
        assert len(FakeMailbox.calls) == calls
        assert db.rows[-1][3] == tool and db.rows[-1][5] == "denied" and "not permitted" in db.rows[-1][4]
    call_tool(client, READ_ONLY_TOKEN, "read_email", uid="5-1")
    assert FakeMailbox.calls[-1] == ("read", "alice@example.org", "5-1")


def test_modify_without_send(env):
    client, _ = env
    names = tool_names(client, MODIFY_TOKEN)
    assert MODIFY_TOOLS <= names and "send_email" not in names
    call_tool(client, MODIFY_TOKEN, "move_emails", uids=["5-1", "5-2"], target_folder="Archive")
    # the mailbox logs in with a mail login mailcow issued for the token, never with the access token itself
    assert FakeMailbox.calls[-1] == ("move", "alice@example.org", "login-for-eeee")


def test_get_my_account_shows_the_permissions(env):
    client, _ = env
    assert call_tool(client, READ_ONLY_TOKEN, "get_my_account")["permissions"] == {"read": True, "modify": False, "send": False}
    assert call_tool(client, USER_TOKEN, "get_my_account")["permissions"] == {"read": True, "modify": True, "send": True}


def test_malformed_tokens_are_not_sent_to_mailcow(env):
    client, db = env
    before = len(db.introspected)
    assert rpc(client, "not a token!", "tools/list").status_code == 401
    assert rpc(client, "x" * 300, "tools/list").status_code == 401
    assert len(db.introspected) == before


def test_reply_flags_the_original_only_with_change_permitted(env):
    client, _ = env
    FakeMailbox.calls.clear()
    for token in (SEND_TOKEN, USER_TOKEN):
        result = rpc(client, token, "tools/call", {"name": "send_email", "arguments": {
            "to": ["bob@example.org"], "body": "ok", "reply_to_uid": "5-7"}}).json()["result"]
        assert not result.get("isError")
    # the last positional argument of Mailbox.send is mark_answered
    assert [c for c in FakeMailbox.calls if c[0] == "send"] == [("send", "alice@example.org", False), ("send", "alice@example.org", True)]


def test_calls_above_the_limit_do_nothing_and_fill_no_log(env, monkeypatch):
    from mailcow_mcp import limits
    monkeypatch.setattr(limits, "MAX_CALLS_PER_MINUTE", 2)
    client, db = env
    call_tool(client, USER_TOKEN, "read_email", uid="1-1")
    call_tool(client, USER_TOKEN, "read_email", uid="1-1")
    calls, rows = len(FakeMailbox.calls), len(db.rows)
    result = rpc(client, USER_TOKEN, "tools/call", {"name": "read_email", "arguments": {"uid": "1-1"}}).json()["result"]
    assert result["isError"] is True and "wait a minute" in result["content"][0]["text"]
    assert (len(FakeMailbox.calls), len(db.rows)) == (calls, rows)


def test_a_long_folder_name_does_not_fill_the_audit_log(env):
    client, db = env
    call_tool(client, USER_TOKEN, "move_emails", uids=["1-1"], folder="x" * 500, target_folder="y" * 500)
    assert db.rows[-1][4].endswith("; 1 moved") and "y" * 500 in db.rows[-1][4]
    assert len(db.rows[-1][4]) <= server_mod.MAX_SHORT_SUMMARY


@pytest.mark.parametrize("tool, arguments", [
    ("read_email", {"uid": "1-1", "folder": "x" * 501}),
    ("search_emails", {"text": "x" * 1001}),
    ("rename_folder", {"folder": "x" * 501, "new_name": "New"}),
    ("send_email", {"to": ["x" * 1001 + "@example.org"], "body": "x"}),
    ("send_email", {"to": ["bob@example.org"] * 51, "body": "x"}),
    ("send_email", {"to": ["bob@example.org"], "bcc": ["bob@example.org"] * 51, "body": "x"}),
    ("forward_email", {"uid": "1-1", "to": ["bob@example.org"], "from_address": "x" * 1001}),
])
def test_long_arguments_are_refused(env, tool, arguments):
    client, db = env
    rows = len(db.rows)
    assert rpc(client, USER_TOKEN, "tools/call", {"name": tool, "arguments": arguments}).json()["result"]["isError"] is True
    assert len(db.rows) == rows


def test_large_requests_are_refused(env):
    client, _ = env
    call = {"name": "send_email", "arguments": {"to": ["bob@example.org"], "body": "x" * (MAX_REQUEST_BYTES - 1000)}}
    assert not rpc(client, USER_TOKEN, "tools/call", call).json()["result"].get("isError")
    call["arguments"]["body"] += "x" * 1000
    assert rpc(client, USER_TOKEN, "tools/call", call).status_code == 413


def test_a_refused_call_does_not_fill_the_audit_log(env):
    client, db = env
    arguments = {"to": [("a" * 240 + "@example.org")] * 50, "body": "x"}
    assert rpc(client, READ_ONLY_TOKEN, "tools/call", {"name": "send_email", "arguments": arguments}).json()["result"]["isError"] is True
    assert len(db.rows[-1][4]) <= server_mod.MAX_SHORT_SUMMARY + 20 and "not permitted" in db.rows[-1][4]
