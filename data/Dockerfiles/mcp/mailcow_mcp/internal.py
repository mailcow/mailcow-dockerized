"""Client of the internal endpoint of mailcow (nginx port 9083, data/conf/phpfpm/mcp-internal).

mcp-mailcow has no database access. It checks tokens, exchanges them for mail logins, writes its audit log and
reads the account details of a mailbox there, always with the token it was called with: mailcow looks everything
up from that token, so mcp-mailcow cannot act for a mailbox it holds no token for. The endpoint is reached on
mcp-network, which mcp-mailcow shares with nginx only: nginx and PHP refuse calls from the mailcow network.
"""

from __future__ import annotations

import logging
import ssl
from typing import Any

import httpx

from .config import Config

log = logging.getLogger(__name__)


class InternalError(Exception):
    pass


class InternalApi:
    def __init__(self, config: Config):
        self._url = config.internal_url
        ctx = ssl.create_default_context()
        # Internal connection on the mailcow network: the certificate is issued for MAILCOW_HOSTNAME, not "nginx"
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        # local_address 0.0.0.0: IPv4 only, mailcow accepts mcp-mailcow by its fixed IPv4 address
        self._client = httpx.AsyncClient(verify=ctx, timeout=15.0, transport=httpx.AsyncHTTPTransport(verify=ctx, local_address="0.0.0.0"))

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

    async def introspect(self, token: str, client_ip: str | None) -> dict[str, Any] | None:
        """What the token stands for (kind mailbox or api), None if it is not valid"""
        status, data = await self._post({"action": "introspect", "token": token, "client_ip": client_ip})
        if status != 200 or data.get("active") is not True:
            return None
        return data

    async def audit(self, token: str, client_ip: str | None, tool: str, summary: str, status: str) -> None:
        code, _ = await self._post({"action": "audit", "token": token, "client_ip": client_ip, "tool": tool,
                                    "summary": summary, "status": status})
        if code != 200:
            raise InternalError("mailcow refused the audit entry (token no longer valid)")

    async def exchange(self, token: str) -> str:
        """A short-lived mail login (IMAP/SMTP password) of the token's mailbox, in exchange for the token: the
        access token itself is never passed on to Dovecot or Postfix (MCP authorization spec, no token passthrough)"""
        status, data = await self._post({"action": "exchange", "token": token})
        login = data.get("login")
        if status != 200 or not isinstance(login, str) or not login:
            raise InternalError("The mailbox login is not available (token no longer valid)")
        return login

    async def account(self, token: str) -> dict[str, Any]:
        status, data = await self._post({"action": "account", "token": token})
        if status != 200:
            raise InternalError("The account details are not available (token no longer valid)")
        return data
