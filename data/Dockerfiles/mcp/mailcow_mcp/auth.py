"""Bearer tokens of mcp-mailcow.

mcp-mailcow checks every token at mailcow's internal endpoint (see internal.py); it has no database access.

Two kinds of callers:
- mailbox users: an access token of the mailcow OAuth2 server, issued to an MCP client (table `mcp_clients`,
  registered via /oauth/register). Tokens of other OAuth2 apps are refused, so a token handed to some app for
  "profile" never opens the mailbox. The mailbox and its domain must be active and the mailbox must have IMAP
  access. The token is never passed on: for IMAP and SMTP mcp-mailcow exchanges it for a short-lived mail login,
  and mailcow checks there again that it belongs to exactly this mailbox and that sending was permitted. The claims
  "modify" and "send" say what the mailbox owner permitted on the consent page beyond reading.
- admins: a mailcow API key (Authorization: Bearer <key>), for MCP clients that can send headers (e.g. Claude Code).
  It only unlocks the admin tools, which call the mailcow API with the same key: mailcow itself checks the IP
  allow list and read-only/read-write access on every call. mailcow checks the IP allow list at the internal
  endpoint as well (client IP from nginx, X-Real-IP), so a key does not even list the tools from a wrong IP.
  Disabled with MCP_DISABLE_API_KEYS=y.
"""

from __future__ import annotations

import contextvars
import logging
import re

from mcp.server.auth.provider import AccessToken

from .internal import InternalApi

log = logging.getLogger(__name__)

KIND_MAILBOX = "mailbox"
KIND_API = "api"
SCOPE = "profile"

_OAUTH_TOKEN = re.compile(r"[0-9a-f]{40}")
_API_KEY = re.compile(r"[A-Za-z0-9-]{16,255}")

# Client IP of the current request (X-Real-IP, set by nginx), see ClientIpMiddleware
client_ip: contextvars.ContextVar[str | None] = contextvars.ContextVar("client_ip", default=None)


class ClientIpMiddleware:
    """ASGI middleware: makes X-Real-IP available to the token check"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            ip = dict(scope.get("headers") or []).get(b"x-real-ip", b"").decode("latin-1").strip() or None
            reset = client_ip.set(ip)
            try:
                await self.app(scope, receive, send)
            finally:
                client_ip.reset(reset)
        else:
            await self.app(scope, receive, send)


class MailcowTokenVerifier:
    def __init__(self, internal: InternalApi):
        self._internal = internal

    async def verify_token(self, token: str) -> AccessToken | None:
        if not (_OAUTH_TOKEN.fullmatch(token) or _API_KEY.fullmatch(token)):
            return None
        try:
            info = await self._internal.introspect(token, client_ip.get())
        except Exception:  # mailcow not reachable: refuse, never let a token through
            log.exception("Token check failed")
            return None
        if info is None:
            return None
        if info.get("kind") == KIND_MAILBOX and info.get("username"):
            permissions = info.get("permissions") if isinstance(info.get("permissions"), dict) else {}
            return AccessToken(
                token=token,
                client_id=str(info.get("client_id") or ""),
                scopes=[SCOPE],
                expires_at=int(info["expires"]) if isinstance(info.get("expires"), int) else None,
                subject=str(info["username"]),
                claims={"kind": KIND_MAILBOX, "client_name": str(info.get("client_name") or info.get("client_id") or ""),
                        "name": str(info.get("name") or ""), "smtp_access": info.get("smtp_access") is True,
                        "modify": permissions.get("modify") is True, "send": permissions.get("send") is True},
            )
        if info.get("kind") == KIND_API:
            return AccessToken(
                token=token,
                client_id=f"api-key-{info.get('id')}",
                scopes=[SCOPE],
                subject="API",
                claims={"kind": KIND_API, "access": str(info.get("access") or "ro"), "client_name": str(info.get("client_name") or "")},
            )
        return None
