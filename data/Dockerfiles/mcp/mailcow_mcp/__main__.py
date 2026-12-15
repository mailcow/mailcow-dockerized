"""Entry point: python -m mailcow_mcp"""

from __future__ import annotations

import contextlib
import logging
import signal
import sys
import time

import anyio
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Mount, Route

from mcp.server.transport_security import TransportSecuritySettings

from .auth import ClientIpMiddleware
from .config import Config
from .server import build_server


def build_app(config: Config) -> Starlette:
    mcp, audit = build_server(config)
    app = mcp.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        # Behind nginx on the mailcow network, which also answers for ADDITIONAL_SERVER_NAMES; every call needs a token
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        host="0.0.0.0",
    )

    async def health(_: Request) -> PlainTextResponse:
        return PlainTextResponse("ok")

    async def resource_metadata(_: Request) -> JSONResponse:
        # Some clients look up the metadata at the root instead of /.well-known/oauth-protected-resource/mcp
        return JSONResponse({
            "resource": config.resource_url,
            "authorization_servers": [config.base_url],
            "scopes_supported": ["profile"],
            "bearer_methods_supported": ["header"],
            "resource_name": "mailcow",
        }, headers={"Access-Control-Allow-Origin": "*"})

    app.router.routes.append(Route("/healthz", health, methods=["GET"]))
    app.router.routes.append(Route("/.well-known/oauth-protected-resource", resource_metadata, methods=["GET"]))

    inner_lifespan = app.router.lifespan_context

    @contextlib.asynccontextmanager
    async def lifespan(a: Starlette):
        async with inner_lifespan(a) as state, anyio.create_task_group() as tg:
            tg.start_soon(audit.prune_forever)
            yield state
            tg.cancel_scope.cancel()

    app.router.lifespan_context = lifespan
    # Outermost, so that the token check knows the client IP
    app.add_middleware(ClientIpMiddleware)
    return app


def main() -> None:
    config = Config.from_env()
    logging.basicConfig(level=config.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not config.enabled:
        print("SKIP_MCP=y, skipping the MCP server...", flush=True)
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
        while True:
            time.sleep(3600)
    logging.getLogger(__name__).info("MCP server for %s", config.resource_url)
    uvicorn.run(build_app(config), host="0.0.0.0", port=config.listen_port, proxy_headers=False,
                log_level=config.log_level.lower(), access_log=False)


if __name__ == "__main__":
    main()
