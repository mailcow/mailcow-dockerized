"""The MCP audit log (table `mcp_audit_log`, shown to mailbox users in the mailcow UI under "AI agents").

Every tool call is logged with a summary that never contains message content (no bodies, no subjects)."""

from __future__ import annotations

import logging

import anyio
import anyio.to_thread

from .db import Database

log = logging.getLogger(__name__)

STATUS_SUCCESS = "success"
STATUS_ERROR = "error"
STATUS_DENIED = "denied"


class AuditLog:
    def __init__(self, db: Database, retention_days: int):
        self._db = db
        self._retention_days = retention_days

    async def tool_call(self, username: str, client_id: str | None, client_name: str, tool: str, summary: str,
                        status: str, remote_ip: str | None) -> None:
        try:
            await anyio.to_thread.run_sync(self._insert, username, client_id, client_name, tool, summary, status, remote_ip)
        except Exception:
            log.exception("Writing the audit log failed")

    def _insert(self, username: str, client_id: str | None, client_name: str, tool: str, summary: str, status: str,
                remote_ip: str | None) -> None:
        self._db.execute(
            "INSERT INTO `mcp_audit_log` (`username`, `client_id`, `client_name`, `event`, `tool`, `summary`, `status`, `remote_ip`)"
            " VALUES (%s, %s, %s, 'tool_call', %s, %s, %s, %s)",
            (username[:255], client_id, (client_name or "")[:255], tool[:100], summary[:16000], status, (remote_ip or None) and remote_ip[:50]),
        )

    def prune(self) -> int:
        return self._db.execute(
            "DELETE FROM `mcp_audit_log` WHERE `created` < NOW() - INTERVAL %s DAY", (self._retention_days,))

    async def prune_forever(self, interval_seconds: int = 3600) -> None:
        while True:
            try:
                deleted = await anyio.to_thread.run_sync(self.prune)
                if deleted:
                    log.info("Pruned %d audit log entries older than %d days", deleted, self._retention_days)
            except Exception:
                log.exception("Pruning the audit log failed")
            await anyio.sleep(interval_seconds)
