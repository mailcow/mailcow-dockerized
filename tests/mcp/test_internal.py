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


def test_defaults_to_the_internal_endpoint_through_the_gateway():
    assert CONFIG.internal_url == "https://mcp-gateway:9083/"


def test_introspect_sends_token_and_client_ip():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"active": True, "kind": "mailbox", "username": "a@example.org"})
    assert run(api(handler).introspect("t", "198.51.100.7"))["username"] == "a@example.org"
    assert seen == [{"action": "introspect", "token": "t", "client_ip": "198.51.100.7"}]


def test_inactive_tokens():
    assert run(api(lambda r: httpx.Response(200, json={"active": False})).introspect("t", None)) is None
    assert run(api(lambda r: httpx.Response(403, json={"error": "forbidden"})).introspect("t", None)) is None


@pytest.mark.parametrize("response", [httpx.Response(500, json={}), httpx.Response(200, text="<html>"),
                                      httpx.Response(404, text="nope"), httpx.Response(200, json=[1])])
def test_broken_answers_raise(response):
    with pytest.raises(InternalError):
        run(api(lambda r: response).introspect("t", None))


def test_refused_audit_and_account_raise():
    refused = api(lambda r: httpx.Response(403, json={"error": "invalid_token"}))
    with pytest.raises(InternalError):
        run(refused.audit("t", None, "read_email", "", "success"))
    with pytest.raises(InternalError):
        run(refused.account("t"))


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
    async def introspect(self, token, client_ip):
        raise InternalError("mailcow is not reachable")


class Answers:
    def __init__(self, info):
        self.info = info

    async def introspect(self, token, client_ip):
        return self.info


def test_verifier_refuses_when_mailcow_is_down():
    assert run(MailcowTokenVerifier(Down()).verify_token("a" * 40)) is None


def test_verifier_maps_permissions_strictly():
    token = run(MailcowTokenVerifier(Answers({"kind": "mailbox", "username": "a@example.org", "client_id": "mcp-1",
                                              "permissions": {"modify": "yes", "send": True}, "smtp_access": 1})).verify_token("a" * 40))
    assert token.subject == "a@example.org" and token.token == "a" * 40
    assert token.claims["modify"] is False and token.claims["send"] is True and token.claims["smtp_access"] is False


def test_verifier_refuses_unknown_kinds_and_mailbox_without_user():
    assert run(MailcowTokenVerifier(Answers({"kind": "root"})).verify_token("a" * 40)) is None
    assert run(MailcowTokenVerifier(Answers({"kind": "mailbox", "username": ""})).verify_token("a" * 40)) is None
