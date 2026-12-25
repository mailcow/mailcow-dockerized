"""Bearer tokens of mcp-mailcow.

mcp-mailcow checks every token at mailcow's internal endpoint (see internal.py); it has no database access.

Callers are mailbox users: an access token of the mailcow OAuth2 server, issued to an MCP client (table `mcp_clients`,
registered via /oauth/register). Tokens of other OAuth2 apps are refused, so a token handed to some app for
"profile" never opens the mailbox. The mailbox and its domain must be active and the mailbox must have IMAP
access. The token is never passed on: for IMAP and SMTP mcp-mailcow exchanges it for a short-lived mail login,
and mailcow checks there again that it belongs to exactly this mailbox and that sending was permitted. The claims
"modify" and "send" say what the agent may do beyond reading: what the mailbox owner permitted on the consent page, and
sending only if the mailbox has SMTP access. "shared" lists the mailboxes shared with the user it may use as well.
"""

from __future__ import annotations

import logging
import re

from mcp.server.auth.provider import AccessToken

from .internal import InternalApi

log = logging.getLogger(__name__)

SCOPE = "profile"

_OAUTH_TOKEN = re.compile(r"[0-9a-f]{40}")


class MailcowTokenVerifier:
    def __init__(self, internal: InternalApi):
        self._internal = internal

    async def verify_token(self, token: str) -> AccessToken | None:
        if not _OAUTH_TOKEN.fullmatch(token):
            return None
        try:
            info = await self._internal.introspect(token)
        except Exception:  # mailcow not reachable: refuse, never let a token through
            log.exception("Token check failed")
            return None
        if info is None or not isinstance(info.get("username"), str) or not info["username"]:
            return None
        permissions = info.get("permissions") if isinstance(info.get("permissions"), dict) else {}
        smtp_access = info.get("smtp_access") is True
        shared = permissions.get("shared")
        return AccessToken(
            token=token,
            client_id=str(info.get("client_id") or ""),
            scopes=[SCOPE],
            expires_at=int(info["expires"]) if isinstance(info.get("expires"), int) else None,
            subject=info["username"],
            claims={"client_name": str(info.get("client_name") or info.get("client_id") or ""),
                    "name": str(info.get("name") or ""), "smtp_access": smtp_access,
                    "modify": permissions.get("modify") is True, "send": smtp_access and permissions.get("send") is True,
                    "shared": [s for s in shared if isinstance(s, str) and s] if isinstance(shared, list) else []},
        )
