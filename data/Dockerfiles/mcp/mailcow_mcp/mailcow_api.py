"""mailcow API client for the admin tools (kind "api" tokens: the caller's own API key).

mailcow checks the key itself on every call (active, read-only/read-write, IP allow list). The client IP
nginx saw is passed on in X-Forwarded-For, which nginx trusts from the mailcow network, so the IP allow
list of the key applies to the real client and not to mcp-mailcow.
"""

from __future__ import annotations

import ssl
from typing import Any
from urllib.parse import quote

import httpx

from .config import Config


class ApiError(Exception):
    pass


class MailcowApi:
    def __init__(self, config: Config):
        self._config = config
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        self._ssl = ctx

    @staticmethod
    def path(*parts: str) -> str:
        return "/".join(quote(str(p), safe="") for p in parts)

    async def call(self, api_key: str, method: str, path: str, client_ip: str | None, body: Any = None) -> Any:
        headers = {"X-API-Key": api_key, "Accept": "application/json"}
        if self._config.api_host_header:
            headers["Host"] = self._config.api_host_header
        if client_ip:
            headers["X-Forwarded-For"] = client_ip
        async with httpx.AsyncClient(verify=self._ssl, timeout=30.0) as client:
            response = await client.request(method, f"{self._config.api_url}/{path}", headers=headers, json=body)
        try:
            data = response.json()
        except ValueError:
            data = response.text[:2000]
        if response.status_code == 401:
            raise ApiError("The mailcow API refused the API key (inactive, or not allowed from your IP)")
        if response.status_code >= 400:
            raise ApiError(f"mailcow API error {response.status_code}: {data}")
        return data

    async def get(self, api_key: str, client_ip: str | None, *parts: str) -> Any:
        return await self.call(api_key, "GET", "get/" + self.path(*parts), client_ip)

    async def post(self, api_key: str, client_ip: str | None, action: str, category: str, body: Any) -> Any:
        result = await self.call(api_key, "POST", f"{action}/{self.path(category)}", client_ip, body)
        messages = result if isinstance(result, list) else [result]
        if any(isinstance(m, dict) and m.get("type") in ("danger", "error") for m in messages):
            raise ApiError(f"mailcow refused the change: {result}")
        return result
