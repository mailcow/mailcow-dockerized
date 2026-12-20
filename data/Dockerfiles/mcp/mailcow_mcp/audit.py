"""The MCP audit log (table `mcp_audit_log`, shown to mailbox users in the mailcow UI under "AI agents").

Every tool call is logged with a summary that never contains message content (no bodies, no subjects). The entry
is written by mailcow's internal endpoint for the mailbox (or API key) of the token the call was made with; mailcow
prunes old entries (MCP_AUDIT_RETENTION_DAYS)."""

from __future__ import annotations

import logging

from .internal import InternalApi

log = logging.getLogger(__name__)

STATUS_SUCCESS = "success"
STATUS_ERROR = "error"
STATUS_DENIED = "denied"


class AuditLog:
    def __init__(self, internal: InternalApi):
        self._internal = internal

    async def tool_call(self, token: str | None, tool: str, summary: str, status: str, remote_ip: str | None) -> None:
        if not token:
            return
        try:
            await self._internal.audit(token, remote_ip, tool[:100], summary[:16000], status)
        except Exception:
            log.exception("Writing the audit log failed (tool %s, status %s)", tool, status)
