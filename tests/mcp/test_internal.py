"""The client of mailcow's internal endpoint and the token check built on it."""

from __future__ import annotations

import json

import anyio
import httpx
import pytest

from mailcow_mcp.auth import MailcowTokenVerifier
from mailcow_mcp.config import Config
from mailcow_mcp.internal import InternalApi, InternalError

CONFIG = Config.from_env({"SKIP_MCP": "n", "MAILCOW_HOSTNAME": "mail.example.org"})


def api(handler) -> InternalApi:
    internal = InternalApi(CONFIG)
    internal._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return internal


def run(coro):
    return anyio.run(lambda: coro)


def test_defaults_to_the_internal_endpoint_of_nginx():
    assert CONFIG.internal_url == "https://nginx:9083/"


def test_introspect_sends_the_token():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"active": True, "username": "a@example.org"})
    assert run(api(handler).introspect("t"))["username"] == "a@example.org"
    assert seen == [{"action": "introspect", "token": "t"}]


def test_inactive_tokens():
    assert run(api(lambda r: httpx.Response(200, json={"active": False})).introspect("t")) is None
    assert run(api(lambda r: httpx.Response(403, json={"error": "forbidden"})).introspect("t")) is None


@pytest.mark.parametrize("response", [httpx.Response(500, json={}), httpx.Response(200, text="<html>"),
                                      httpx.Response(404, text="nope"), httpx.Response(200, json=[1])])
def test_broken_answers_raise(response):
    with pytest.raises(InternalError):
        run(api(lambda r: response).introspect("t"))


def test_refused_audit_and_account_raise():
    refused = api(lambda r: httpx.Response(403, json={"error": "invalid_token"}))
    with pytest.raises(InternalError):
        run(refused.audit("t", None, "read_email", "", "success"))
    with pytest.raises(InternalError):
        run(refused.account("t"))


def test_audit_result_goes_with_the_receipt_only():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"receipt": "r"} if len(seen) == 1 else {"ok": True})
    assert run(api(handler).audit("t", None, "read_email", "", "started")) == "r"
    run(api(handler).audit_result("r", "done", "success"))
    assert seen[1] == {"action": "audit_result", "receipt": "r", "summary": "done", "status": "success"}
    with pytest.raises(InternalError):
        run(api(lambda r: httpx.Response(403, json={"error": "invalid_receipt"})).audit_result("r", "", "success"))


def test_exchange_returns_the_mail_login():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"username": "a@example.org", "login": "f" * 64, "expires_in": 300})
    assert run(api(handler).exchange("t")) == "f" * 64
    assert seen == [{"action": "exchange", "token": "t"}]
    with pytest.raises(InternalError):
        run(api(lambda r: httpx.Response(403, json={"error": "invalid_token"})).exchange("t"))
    with pytest.raises(InternalError):
        run(api(lambda r: httpx.Response(200, json={"login": 5})).exchange("t"))


class Down:
    async def introspect(self, token):
        raise InternalError("mailcow is not reachable")


class Answers:
    def __init__(self, info):
        self.info = info

    async def introspect(self, token):
        return self.info


def test_verifier_refuses_when_mailcow_is_down():
    assert run(MailcowTokenVerifier(Down()).verify_token("a" * 40)) is None


def test_verifier_maps_permissions_strictly():
    token = run(MailcowTokenVerifier(Answers({"username": "a@example.org", "client_id": "mcp-1",
                                              "permissions": {"modify": "yes", "send": True}, "smtp_access": True})).verify_token("a" * 40))
    assert token.subject == "a@example.org" and token.token == "a" * 40
    assert token.claims["modify"] is False and token.claims["send"] is True and token.claims["smtp_access"] is True


def test_shared_mailboxes_are_a_list_of_addresses():
    for shared, expected in ((["info@example.org", 5, "", None], ["info@example.org"]), ("info@example.org", []), (None, []), ({"a": 1}, [])):
        token = run(MailcowTokenVerifier(Answers({"username": "a@example.org", "permissions": {"shared": shared}})).verify_token("a" * 40))
        assert token.claims["shared"] == expected


def test_nothing_is_sent_without_smtp_access():
    for access in (False, 1, None):
        token = run(MailcowTokenVerifier(Answers({"username": "a@example.org", "client_id": "mcp-1",
                                                  "permissions": {"send": True}, "smtp_access": access})).verify_token("a" * 40))
        assert token.claims["send"] is False and token.claims["smtp_access"] is False


def test_verifier_refuses_answers_without_a_mailbox():
    for info in ({}, {"username": ""}, {"username": ["a@example.org"]}):
        assert run(MailcowTokenVerifier(Answers(info)).verify_token("a" * 40)) is None
