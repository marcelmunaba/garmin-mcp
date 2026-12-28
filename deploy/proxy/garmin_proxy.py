"""GitHub sign-in for one account, in front of `garmin-mcp --http`.

Separate from garmin-mcp because FastMCP 4 needs a newer `mcp` package. Listens on
127.0.0.1 only. Settings come from config.json and secrets from their own files, all in
~/.garmin-proxy (made by configure.py).
"""

from __future__ import annotations

import json
from pathlib import Path

from fastmcp.client.transports import StreamableHttpTransport
from fastmcp.server import create_proxy
from fastmcp.server.auth.auth import AccessToken
from fastmcp.server.auth.providers.github import GitHubProvider
from fastmcp.server.providers.proxy import ProxyClient

from upload import UploadPage

CONFIG_DIR = Path.home() / ".garmin-proxy"
BACKEND_KEY = Path.home() / ".garmin-mcp" / "http_token"
BACKEND_URL = "http://127.0.0.1:8765/mcp"
PORT = 8766
CLAUDE_CALLBACK = "https://claude.ai/api/mcp/auth_callback"


def check_callback(url: str) -> str:
    """Another AI app's sign-in address: one exact https URL, since sign-ins are sent there."""
    if not url.startswith("https://") or any(c in url for c in "*?#@ ") or url.count("/") < 3:
        raise ValueError(f"{url!r} must be one exact https:// address, without wildcards")
    return url


class OneAccount(GitHubProvider):
    """A valid GitHub login is not enough: the numeric user ID must match, on every request."""

    def __init__(self, *, allowed_user_id: int, **kwargs):
        if type(allowed_user_id) is not int or allowed_user_id <= 0:
            raise ValueError("allowed_user_id must be a positive number")
        super().__init__(**kwargs)
        self._allowed = str(allowed_user_id)

    async def load_access_token(self, token: str) -> AccessToken | None:
        found = await super().load_access_token(token)
        if found is None or (found.claims or {}).get("sub") != self._allowed:
            return None  # answered with 401
        return found


def build(config: dict, client_secret: str, signing_key: str, backend_key: str,
          backend_url: str = BACKEND_URL, upload_github=None, **auth_options):
    if not config["public_url"].startswith("https://"):
        raise ValueError("public_url must start with https://")
    auth = OneAccount(
        allowed_user_id=config["allowed_user_id"],
        client_id=config["github_client_id"],
        client_secret=client_secret,
        base_url=config["public_url"].rstrip("/"),
        jwt_signing_key=signing_key,
        required_scopes=["read:user"],
        allowed_client_redirect_uris=[CLAUDE_CALLBACK, *map(check_callback, config.get("extra_callbacks", []))],
        cache_ttl_seconds=300,
        **auth_options,
    )
    backend = ProxyClient(
        StreamableHttpTransport(backend_url, headers={"Authorization": f"Bearer {backend_key}"}),
        forward_incoming_headers=False,
    )
    server = create_proxy(backend, name="garmin", auth=auth)
    UploadPage(public_url=config["public_url"], client_id=config["github_client_id"],
               client_secret=client_secret, signing_key=signing_key,
               allowed_user_id=config["allowed_user_id"], github=upload_github).add_to(server)
    return server


def main() -> None:
    def secret(path: Path) -> str:
        if path.stat().st_mode & 0o077:
            raise SystemExit(f"{path} is readable by others. Run: chmod 600 {path}")
        return path.read_text().strip()

    config = json.loads((CONFIG_DIR / "config.json").read_text())
    app = build(config, secret(CONFIG_DIR / "github_client_secret"),
                secret(CONFIG_DIR / "signing_key"), secret(BACKEND_KEY))
    host = config["public_url"].removeprefix("https://").rstrip("/")
    app.run(transport="http", host="127.0.0.1", port=PORT, path="/mcp", stateless_http=True,
            show_banner=False, host_origin_protection=True, allowed_hosts=[host, f"127.0.0.1:{PORT}"],
            allowed_origins=["https://claude.ai"],
            uvicorn_config={"access_log": False})


if __name__ == "__main__":
    main()
