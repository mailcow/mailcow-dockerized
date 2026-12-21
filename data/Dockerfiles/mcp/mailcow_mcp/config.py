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
    # Everything goes through nginx, the only other container on mcp-mailcow's network: it forwards IMAPS to the MCP
    # port of Dovecot (11993) and port 592 to Postfix (SMTP AUTH only), and serves the internal endpoint and the
    # mailcow API. mcp-mailcow logs in to Dovecot and Postfix as the user with a short-lived mail login (no master
    # login, no database). Both ports accept nothing else.
    imap_host: str = "nginx"
    imap_port: int = 11993
    smtp_host: str = "nginx"
    smtp_port: int = 592
    internal_url: str = "https://nginx:9083/"
    api_url: str = "https://nginx:443/api/v1"
    api_host_header: str = ""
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
            internal_url=(env.get("MCP_INTERNAL_URL") or "https://nginx:9083/"),
            api_url=(env.get("MCP_MAILCOW_API_URL") or f"https://nginx:{https_port}/api/v1").rstrip("/"),
            api_host_header=(env.get("MAILCOW_HOSTNAME") or "").strip(),
            max_read_bytes=as_int("MCP_MAX_READ_MB", 25, 1) * 1048576,
            log_level=(env.get("MCP_LOG_LEVEL") or "INFO").upper(),
        )
