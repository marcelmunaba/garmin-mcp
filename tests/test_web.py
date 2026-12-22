"""Web mode refuses everything without the key."""
import pytest
from starlette.testclient import TestClient

from garmin_mcp import server, web

KEY = "k" * 43
INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
    "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}
ACCEPT = {"accept": "application/json, text/event-stream"}


@pytest.fixture(scope="module")
def http():
    app = web.build(server.mcp, KEY, "mac.example.ts.net")
    with TestClient(app, base_url="https://mac.example.ts.net") as c:
        yield c


@pytest.mark.parametrize("auth", [None, "Bearer wrong", KEY, f"Bearer {KEY}x", "Bearer "])
def test_refused_without_the_key(http, auth):
    headers = ACCEPT | ({"authorization": auth} if auth else {})
    for response in (http.post("/mcp", json=INIT, headers=headers), http.get("/anything", headers=headers)):
        assert response.status_code == 401 and response.text == "Unauthorized"


def test_key_works_and_other_hosts_do_not(http):
    headers = ACCEPT | {"authorization": f"Bearer {KEY}"}
    ok = http.post("/mcp", json=INIT, headers=headers)
    assert ok.status_code == 200 and ok.json()["result"]["serverInfo"]["name"] == "garmin"
    assert http.post("/mcp", json=INIT, headers=headers | {"host": "evil.example"}).status_code == 421


def test_key_is_private_long_and_stable(tmp_path):
    key = web.load_key(tmp_path / "d")
    assert len(key) >= 43 and web.load_key(tmp_path / "d") == key
    assert (tmp_path / "d" / web.KEY_FILE).stat().st_mode & 0o777 == 0o600
    (tmp_path / "d" / web.KEY_FILE).write_text("short")
    with pytest.raises(RuntimeError):
        web.load_key(tmp_path / "d")
