"""Settings of mcp-mailcow, read once from the container environment (mailcow.conf via docker-compose.yml)."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field


def _yes(value: str | None) -> bool:
    return bool(re.fullmatch(r"([yY][eE][sS]|[yY])+", (value or "").strip()))


def base_url_from_env(env: dict[str, str]) -> str:
    """Public base URL; must match Mailcow\\Mcp\\Service\\MetadataService::issuerFromEnv() (the OAuth issuer)."""
    base = (env.get("MCP_BASE_URL") or "").strip()
    if base:
        return base.rstrip("/")
    host = (env.get("MAILCOW_HOSTNAME") or "").strip().lower()
    port = (env.get("HTTPS_PORT") or "443").strip()
    return f"https://{host}" + ("" if port in ("", "443") else f":{port}")


@dataclass(frozen=True)
class Config:
    enabled: bool
    base_url: str
    db_name: str
    db_user: str
    db_pass: str
    db_socket: str = "/var/run/mysqld/mysqld.sock"
    imap_host: str = "dovecot"
    imap_port: int = 993
    smtp_host: str = "postfix"
    smtp_port: int = 588
    master_creds_file: str = "/etc/sogo/sieve.creds"
    master_user: str = ""
    master_pass: str = ""
    api_url: str = "https://nginx:443/api/v1"
    api_host_header: str = ""
    allow_api_keys: bool = True
    audit_retention_days: int = 90
    max_body_chars: int = 50000
    max_read_bytes: int = 25 * 1048576
    listen_port: int = 8000
    log_level: str = "INFO"
    extra: dict[str, str] = field(default_factory=dict)

    @property
    def resource_url(self) -> str:
        return self.base_url + "/mcp"

    @staticmethod
    def from_env(env: dict[str, str] | None = None) -> "Config":
        env = dict(os.environ if env is None else env)

        def as_int(name: str, default: int, minimum: int = 0) -> int:
            try:
                return max(minimum, int(env.get(name, default)))
            except ValueError:
                return default

        https_port = (env.get("HTTPS_PORT") or "443").strip() or "443"
        return Config(
            # SKIP_MCP unset means skipped: the MCP server is opt-in
            enabled=not _yes(env.get("SKIP_MCP", "y")),
            base_url=base_url_from_env(env),
            db_name=env.get("DBNAME", ""),
            db_user=env.get("DBUSER", ""),
            db_pass=env.get("DBPASS", ""),
            master_user=(env.get("DOVECOT_MASTER_USER") or "").strip(),
            master_pass=(env.get("DOVECOT_MASTER_PASS") or "").strip(),
            api_url=(env.get("MCP_MAILCOW_API_URL") or f"https://nginx:{https_port}/api/v1").rstrip("/"),
            api_host_header=(env.get("MAILCOW_HOSTNAME") or "").strip(),
            allow_api_keys=not _yes(env.get("MCP_DISABLE_API_KEYS", "n")),
            audit_retention_days=as_int("MCP_AUDIT_RETENTION_DAYS", 90, 1),
            max_read_bytes=as_int("MCP_MAX_READ_MB", 25, 1) * 1048576,
            log_level=(env.get("MCP_LOG_LEVEL") or "INFO").upper(),
        )
