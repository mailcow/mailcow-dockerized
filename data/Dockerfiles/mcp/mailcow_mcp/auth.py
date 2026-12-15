"""Bearer tokens of mcp-mailcow.

Two kinds of callers:
- mailbox users: an access token of the mailcow OAuth2 server, issued to an MCP client (table `mcp_clients`,
  registered via /oauth/register). Tokens of other OAuth2 apps are refused, so a token handed to some app for
  "profile" never opens the mailbox. The mailbox and its domain must be active and the mailbox must have IMAP
  access (the Dovecot master login skips the checks of a normal login); sending also needs SMTP access.
- admins: a mailcow API key (Authorization: Bearer <key>), for MCP clients that can send headers (e.g. Claude Code).
  It only unlocks the admin tools, which call the mailcow API with the same key: mailcow itself checks the IP
  allow list and read-only/read-write access on every call. The IP allow list is checked here as well (client IP
  from nginx, X-Real-IP), so a key does not even list the tools from a wrong IP. Disabled with MCP_DISABLE_API_KEYS=y.
"""

from __future__ import annotations

import contextvars
import ipaddress
import logging
import re

import anyio.to_thread
from mcp.server.auth.provider import AccessToken

from .config import Config
from .db import Database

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


def ip_allowed(ip: str | None, allow_from: str | None) -> bool:
    """ip is in the allow list of an API key (IPs and networks separated by spaces, commas, semicolons or lines),
    as ip_acl() of mailcow checks it"""
    try:
        address = ipaddress.ip_address((ip or "").strip())
    except ValueError:
        return False
    for entry in re.split(r"[ ,;\n]+", allow_from or ""):
        try:
            if entry.strip() and address in ipaddress.ip_network(entry.strip(), strict=False):
                return True
        except ValueError:
            continue
    return False


class MailcowTokenVerifier:
    def __init__(self, config: Config, db: Database):
        self._config = config
        self._db = db

    async def verify_token(self, token: str) -> AccessToken | None:
        ip = client_ip.get()
        try:
            return await anyio.to_thread.run_sync(self._verify, token, ip)
        except Exception:  # database down: refuse, never let a token through
            log.exception("Token check failed")
            return None

    def _verify(self, token: str, ip: str | None = None) -> AccessToken | None:
        if _OAUTH_TOKEN.fullmatch(token):
            return self._verify_oauth(token)
        if self._config.allow_api_keys and _API_KEY.fullmatch(token):
            return self._verify_api_key(token, ip)
        return None

    def _verify_oauth(self, token: str) -> AccessToken | None:
        row = self._db.fetch_one(
            "SELECT `t`.`user_id`, UNIX_TIMESTAMP(`t`.`expires`) AS `expires_ts`, `t`.`client_id`, `c`.`client_name`, `m`.`name`,"
            " COALESCE(JSON_VALUE(`m`.`attributes`, '$.smtp_access'), '1') AS `smtp_access`"
            " FROM `oauth_access_tokens` `t`"
            " JOIN `mcp_clients` `c` ON `c`.`client_id` = `t`.`client_id`"
            " JOIN `mailbox` `m` ON `m`.`username` = `t`.`user_id` AND `m`.`active` = '1'"
            "  AND COALESCE(JSON_VALUE(`m`.`attributes`, '$.imap_access'), '1') = '1'"
            " JOIN `domain` `d` ON `d`.`domain` = `m`.`domain` AND `d`.`active` = '1'"
            # Same clock as the OAuth2 server: PHP and MariaDB share the TZ of mailcow.conf
            " WHERE `t`.`access_token` = %s AND `t`.`expires` > NOW()",
            (token,),
        )
        if not row:
            return None
        return AccessToken(
            token=token,
            client_id=row["client_id"],
            scopes=[SCOPE],
            expires_at=int(row["expires_ts"]) if row.get("expires_ts") is not None else None,
            subject=row["user_id"],
            claims={"kind": KIND_MAILBOX, "client_name": row["client_name"] or row["client_id"], "name": row["name"] or "",
                    "smtp_access": str(row.get("smtp_access")) == "1"},
        )

    def _verify_api_key(self, token: str, ip: str | None = None) -> AccessToken | None:
        row = self._db.fetch_one("SELECT `id`, `access`, `description`, `allow_from`, `skip_ip_check` FROM `api`"
                                 " WHERE `api_key` = %s AND `active` = '1'", (token,))
        if not row:
            return None
        if str(row.get("skip_ip_check")) != "1" and not ip_allowed(ip, row.get("allow_from")):
            log.warning("API key %s refused from %s (not in its IP allow list)", row["id"], ip)
            return None
        return AccessToken(
            token=token,
            client_id=f"api-key-{row['id']}",
            scopes=[SCOPE],
            subject="API",
            claims={"kind": KIND_API, "access": row["access"], "client_name": f"API key {row['description'] or row['id']}"},
        )
