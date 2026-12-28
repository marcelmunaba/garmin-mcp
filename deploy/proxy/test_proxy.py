"""Full sign-in against a fake GitHub, with the real garmin-mcp web mode behind the proxy."""

import base64
import hashlib
import json
import os
import re
import socket
import subprocess
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx2
import pytest
from key_value.aio.stores.memory import MemoryStore
from starlette.testclient import TestClient

import garmin_proxy

REPO = Path(__file__).resolve().parents[2]
HOST = "pad.example.ts.net"
ME, STRANGER = 1001, 2002
JSON = {"Accept": "application/json, text/event-stream"}


@pytest.fixture(scope="module")
def backend(tmp_path_factory):
    home = tmp_path_factory.mktemp("home")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "HOME": str(home)}
    env.pop("VIRTUAL_ENV", None)
    process = subprocess.Popen([REPO / ".venv/bin/garmin-mcp", "--http", "--port", str(port)], env=env)
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    yield f"http://127.0.0.1:{port}/mcp", (home / ".garmin-mcp/http_token").read_text()
    process.terminate()
    process.wait(10)


@pytest.fixture
def site(backend, monkeypatch):
    """A client for the proxy; site.github_user is who signs in at the fake GitHub."""
    state = {"user": ME}

    def github(request):
        body = {"id": state["user"], "login": "someone"} if request.url.path == "/user" else []
        return httpx2.Response(200, json=body, headers={"x-oauth-scopes": "read:user"})

    class Upstream:
        async def __aenter__(self): return self
        async def __aexit__(self, *_): pass
        async def aclose(self): pass
        async def fetch_token(self, **_):
            return {"access_token": f"gho_{state['user']}", "token_type": "bearer", "scope": "read:user"}

    monkeypatch.setattr(garmin_proxy.OneAccount, "_create_upstream_oauth_client", lambda self: Upstream())
    url, key = backend
    app = garmin_proxy.build(
        {"public_url": f"https://{HOST}", "github_client_id": "id", "allowed_user_id": ME},
        "secret", "signing-key-for-tests-only", key, url, client_storage=MemoryStore(),
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(github)),
    ).http_app(path="/mcp", stateless_http=True, host_origin_protection=True, allowed_hosts=[HOST],
                allowed_origins=["https://claude.ai"])
    with TestClient(app, base_url=f"https://{HOST}", follow_redirects=False) as client:
        client.state = state
        yield client


def register(site, redirect=garmin_proxy.CLAUDE_CALLBACK):
    return site.post("/register", json={
        "client_name": "Claude", "redirect_uris": [redirect], "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"]})


def sign_in(site, user):
    site.state["user"] = user
    client_id = register(site).json()["client_id"]
    verifier = "v" * 64
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    r = site.get("/authorize", params={
        "client_id": client_id, "redirect_uri": garmin_proxy.CLAUDE_CALLBACK, "response_type": "code",
        "state": "s", "code_challenge": challenge, "code_challenge_method": "S256",
        "resource": f"https://{HOST}/mcp"})
    assert "/consent" in r.headers["location"], r.text
    page = site.get(r.headers["location"]).text
    form = dict(re.findall(r'name="(txn_id|csrf_token)"\s+value="([^"]+)"', page))
    r = site.post("/consent", data={**form, "action": "approve"})
    github = urlparse(r.headers["location"])
    assert github.netloc == "github.com"
    assert parse_qs(github.query)["scope"] == ["read:user"]
    r = site.get("/auth/callback", params={"code": "c", "state": parse_qs(github.query)["state"][0]})
    back = r.headers["location"]
    assert back.startswith(garmin_proxy.CLAUDE_CALLBACK)
    r = site.post("/token", data={
        "grant_type": "authorization_code", "code": parse_qs(urlparse(back).query)["code"][0],
        "redirect_uri": garmin_proxy.CLAUDE_CALLBACK, "client_id": client_id, "code_verifier": verifier})
    return r.json().get("access_token")


def rpc(site, token, method, params=None):
    headers = JSON | ({"Authorization": f"Bearer {token}"} if token else {})
    return site.post("/mcp", headers=headers,
                     json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})


def result(response):
    assert response.status_code == 200, response.text
    text = response.text
    if "data: " in text:
        text = [line[6:] for line in text.splitlines() if line.startswith("data: ")][-1]
    return json.loads(text)["result"]


def test_no_or_wrong_token_is_401_and_points_to_sign_in(site, backend):
    for token in (None, "wrong", backend[1]):  # the backend's own key must not work here either
        r = rpc(site, token, "tools/list")
        assert r.status_code == 401
        assert "resource_metadata=" in r.headers["www-authenticate"]


def test_discovery_matches_what_claude_needs(site):
    resource = site.get("/.well-known/oauth-protected-resource/mcp").json()
    assert resource["resource"] == f"https://{HOST}/mcp"
    server = site.get("/.well-known/oauth-authorization-server").json()
    assert server["code_challenge_methods_supported"] == ["S256"]
    assert server["registration_endpoint"].startswith(f"https://{HOST}/")


def test_my_account_reaches_the_garmin_tools(site):
    token = sign_in(site, ME)
    tools = result(rpc(site, token, "tools/list"))["tools"]
    assert "get_weekly_overview" in {t["name"] for t in tools}
    assert all(t["annotations"]["readOnlyHint"] for t in tools)
    answer = result(rpc(site, token, "tools/call", {"name": "get_data_overview", "arguments": {}}))
    assert not answer.get("isError") and "none configured" in json.dumps(answer)


def test_another_github_account_is_401(site):
    token = sign_in(site, STRANGER)
    assert token  # GitHub said yes; the account check must still say no
    assert rpc(site, token, "tools/list").status_code == 401


def test_only_claudes_callback_is_accepted(site):
    r = register(site, "https://evil.example/callback")
    if r.status_code < 400:
        r = site.get("/authorize", params={
            "client_id": r.json()["client_id"], "redirect_uri": "https://evil.example/callback",
            "response_type": "code", "state": "s", "code_challenge": "x" * 43, "code_challenge_method": "S256"})
        assert "evil.example" not in r.headers.get("location", "")
        assert r.status_code >= 400


def test_unknown_host_is_refused(site):
    token = sign_in(site, ME)
    r = site.post("/mcp", headers=JSON | {"Authorization": f"Bearer {token}", "Host": "evil.example"},
                  json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r.status_code in (403, 421)


CHATGPT = "https://chatgpt.com/connector_platform_oauth_redirect"


def built(**config):
    return garmin_proxy.build({"public_url": f"https://{HOST}", "github_client_id": "id",
                               "allowed_user_id": ME} | config, "secret", "signing-key-for-tests-only",
                              "key", client_storage=MemoryStore()).http_app(path="/mcp", stateless_http=True)


@pytest.mark.parametrize("extra, status", [([], 400), ([CHATGPT], 201)])
def test_other_apps_only_when_allowed(extra, status):
    with TestClient(built(extra_callbacks=extra), base_url=f"https://{HOST}") as client:
        assert register(client, CHATGPT).status_code == status
        assert register(client).status_code == 201
        assert register(client, CHATGPT + "/other").status_code == 400


@pytest.mark.parametrize("bad", ["http://a.example/cb", "https://*.example/cb", "https://a.example", "https://"])
def test_loose_callbacks_are_rejected(bad):
    with pytest.raises(ValueError):
        built(extra_callbacks=[bad])


def test_allow_callback_keeps_the_other_settings(tmp_path, monkeypatch):
    import configure
    monkeypatch.setattr(configure, "CONFIG_DIR", tmp_path)
    (tmp_path / "config.json").write_text(json.dumps({"allowed_user_id": ME}))
    monkeypatch.setattr("sys.argv", ["configure.py", "--allow-callback", CHATGPT])
    configure.main()
    assert json.loads((tmp_path / "config.json").read_text()) == {
        "allowed_user_id": ME, "extra_callbacks": [CHATGPT]}
