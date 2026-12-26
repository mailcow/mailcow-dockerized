"""Settings of mcp-mailcow, read once from the container environment (mailcow.conf via docker-compose.yml)."""

from __future__ import annotations

import os
from dataclasses import dataclass


def is_enabled(skip_mcp: str | None) -> bool:
    """The MCP server is opt-in: it runs only with SKIP_MCP=n. PHP (McpModule) and nginx (bootstrap.py) decide the same."""
    return (skip_mcp or "").strip().lower() in ("n", "no")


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
    # port of Dovecot (11993) and port 592 to Postfix (SMTP AUTH only), and serves the internal endpoint.
    # Both ports accept only the short-lived mail logins of the user, no passwords.
    imap_host: str = "nginx"
    imap_port: int = 11993
    smtp_host: str = "nginx"
    smtp_port: int = 592
    internal_url: str = "https://nginx:9083/"
    max_body_chars: int = 50000
    max_read_bytes: int = 25 * 1048576  # larger messages are shown with headers only
    listen_port: int = 8000
    log_level: str = "INFO"

    @property
    def resource_url(self) -> str:
        return self.base_url + "/mcp"

    @staticmethod
    def from_env(env: dict[str, str] | None = None) -> "Config":
        env = dict(os.environ if env is None else env)
        return Config(
            enabled=is_enabled(env.get("SKIP_MCP")),
            base_url=base_url_from_env(env),
        )
