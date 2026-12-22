"""Web mode: the same tools over streamable HTTP, behind a secret key.

Listens on 127.0.0.1 only. Put an HTTPS tunnel in front of it to reach it from
claude.ai; every request must carry `Authorization: Bearer <key>`.
"""

from __future__ import annotations

import hmac
import os
import secrets
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from . import client

KEY_FILE = "http_token"
MIN_KEY_LENGTH = 32


def load_key(directory: Path | None = None) -> str:
    """The saved key, made on first use. Delete the file to get a new one."""
    directory = directory or client.TOKEN_DIR
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / KEY_FILE
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        pass
    else:
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_urlsafe(32))
    key = path.read_text().strip()
    if len(key) < MIN_KEY_LENGTH:
        raise RuntimeError(f"The key in {path} is too short. Delete the file to make a new one.")
    return key


class RequireKey:
    """Refuse any request without the key, before the MCP app sees it."""

    def __init__(self, app, key: str):
        self.app = app
        self.expected = f"Bearer {key}".encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self.app(scope, receive, send)
        given = dict(scope.get("headers") or []).get(b"authorization", b"")
        if scope["type"] != "http" or not hmac.compare_digest(given, self.expected):
            await send({"type": "http.response.start", "status": 401,
                        "headers": [(b"content-type", b"text/plain")]})
            await send({"type": "http.response.body", "body": b"Unauthorized"})
            return
        await self.app(scope, receive, send)


def build(mcp: FastMCP, key: str, public_host: str | None = None):
    """The protected ASGI app. public_host is the tunnel's hostname."""
    local = ["127.0.0.1:*", "localhost:*"]
    hosts = local + ([public_host, f"{public_host}:443"] if public_host else [])
    mcp.settings.stateless_http = True
    mcp.settings.json_response = True
    mcp.settings.transport_security = TransportSecuritySettings(
        allowed_hosts=hosts,
        allowed_origins=[f"http://{h}" for h in local] + ["https://claude.ai"],
    )
    mcp._session_manager = None  # rebuild with the settings above
    return RequireKey(mcp.streamable_http_app(), key)


def serve(mcp: FastMCP, port: int, public_host: str | None = None) -> None:
    import uvicorn

    app = build(mcp, load_key(), public_host)
    print(f"Garmin MCP on http://127.0.0.1:{port}/mcp; key is in {client.TOKEN_DIR / KEY_FILE}", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
