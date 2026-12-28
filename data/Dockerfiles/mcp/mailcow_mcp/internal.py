"""Client of the internal endpoint of mailcow (nginx port 9083, data/conf/phpfpm/mcp-internal).

mcp-mailcow has no database access. It checks tokens, exchanges them for mail logins, writes its audit log and
reads the account details of a mailbox there, always with the token it was called with: mailcow looks everything
up from that token, so mcp-mailcow cannot act for a mailbox it holds no token for. The endpoint is reached on
mcp-network, which mcp-mailcow shares with nginx only. It is not published.
"""

from __future__ import annotations

import ssl
from typing import Any

import httpx

from .config import Config


class InternalError(Exception):
    pass


def internal_tls_context() -> ssl.SSLContext:
    """TLS to nginx on mcp-network, also for IMAP and SMTP: the certificate is issued for MAILCOW_HOSTNAME, not "nginx" """
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


class InternalApi:
    def __init__(self, config: Config):
        self._url = config.internal_url
        # Few connections: mailcow's web interface has 15 PHP processes for everything
        self._client = httpx.AsyncClient(verify=internal_tls_context(), timeout=15.0, limits=httpx.Limits(max_connections=8))

    async def _post(self, body: dict[str, Any]) -> tuple[int, Any]:
        try:
            response = await self._client.post(self._url, json=body)
        except httpx.HTTPError as exc:
            raise InternalError(f"mailcow is not reachable ({type(exc).__name__})") from exc
        try:
            data = response.json()
        except ValueError:
            data = None
        if response.status_code >= 500 or response.status_code in (400, 404, 405) or not isinstance(data, dict):
            raise InternalError(f"mailcow answered {response.status_code}")
        return response.status_code, data

    async def introspect(self, token: str) -> dict[str, Any] | None:
        """The mailbox and permissions of the token, None if it is not valid"""
        status, data = await self._post({"action": "introspect", "token": token})
        if status != 200 or data.get("active") is not True:
            return None
        return data

    async def audit(self, token: str, client_ip: str | None, tool: str, summary: str, status: str) -> str:
        """Records a tool call. With status "started" the result follows with audit_result() and the returned receipt."""
        code, data = await self._post({"action": "audit", "token": token, "client_ip": client_ip, "tool": tool,
                                    "summary": summary, "status": status})
        if code != 200:
            raise InternalError("mailcow refused the audit entry (token no longer valid)")
        return str(data.get("receipt"))

    async def audit_result(self, receipt: str, summary: str, status: str) -> None:
        code, _ = await self._post({"action": "audit_result", "receipt": receipt, "summary": summary, "status": status})
        if code != 200:
            raise InternalError("mailcow refused the audit entry (receipt no longer valid)")

    async def exchange(self, token: str) -> str:
        """A short-lived mail login (IMAP/SMTP password) of the token's mailbox, in exchange for the token: the
        access token itself is never passed on to Dovecot or Postfix (MCP authorization spec, no token passthrough)"""
        status, data = await self._post({"action": "exchange", "token": token})
        login = data.get("login")
        if status != 200 or not isinstance(login, str) or not login:
            raise InternalError("The mailbox login is not available (token no longer valid)")
        return login

    async def contacts(self, token: str, query: str) -> list[dict[str, Any]]:
        status, data = await self._post({"action": "contacts", "token": token, "query": query})
        if status != 200:
            raise InternalError("The contacts are not available (token no longer valid)")
        return data["contacts"]

    async def account(self, token: str) -> dict[str, Any]:
        status, data = await self._post({"action": "account", "token": token})
        if status != 200:
            raise InternalError("The account details are not available (token no longer valid)")
        return data
