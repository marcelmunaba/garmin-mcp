"""The upload page, against a fake GitHub and a temporary data folder."""

import re
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx2
import pytest
from key_value.aio.stores.memory import MemoryStore
from starlette.testclient import TestClient

import garmin_proxy
import upload

SAMPLE = (Path(__file__).resolve().parents[2] / "tests/fixtures/hevy.csv").read_bytes()
URL = "https://pad.example.ts.net"
ME, STRANGER = 1001, 2002


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("GARMIN_MCP_DATA", str(tmp_path))
    monkeypatch.delenv("HEVY_CSV", raising=False)
    return tmp_path / "hevy"


@pytest.fixture
def site(data):
    state = {"user": ME}

    def github(request):
        if request.url.path == "/login/oauth/access_token":
            sent = parse_qs(request.content.decode())
            assert sent["code_verifier"] and sent["redirect_uri"] == [f"{URL}/upload/callback"]
            return httpx2.Response(200, json={"access_token": "t"})
        return httpx2.Response(200, json={"id": state["user"]})

    app = garmin_proxy.build(
        {"public_url": URL, "github_client_id": "id", "allowed_user_id": ME}, "secret", "signing-key-for-tests",
        "backend-key", client_storage=MemoryStore(),
        upload_github=lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(github)),
    ).http_app(path="/mcp", stateless_http=True)
    with TestClient(app, base_url=URL, follow_redirects=False) as client:
        client.state = state
        yield client


def sign_in(site, user=ME):
    site.state["user"] = user
    to = urlparse(site.get("/upload").headers["location"])
    assert to.netloc == "github.com" and "scope" not in parse_qs(to.query)
    return site.get("/upload/callback", params={"code": "c", "state": parse_qs(to.query)["state"][0]})


def send(site, content=SAMPLE, token=None, headers=None, **fields):
    if token is None:
        found = re.search(r'name="token" value="(\w+)"', site.get("/upload").text)
        token = found[1] if found else "none"
    return site.post("/upload", data={"source": "hevy", "token": token} | fields, headers=headers,
                     files={"file": ("workouts.csv", content, "text/csv")})


def test_upload_needs_sign_in(site, data):
    assert site.get("/upload").status_code == 302
    assert send(site).status_code == 401
    assert not data.exists()


def test_another_account_is_refused(site, data):
    assert sign_in(site, STRANGER).status_code == 403
    assert send(site).status_code == 401
    assert not data.exists()


def test_forged_state_and_cookie_are_refused(site):
    site.get("/upload")
    assert site.get("/upload/callback", params={"code": "c", "state": "guess"}).status_code == 400
    site.cookies.set(upload.SESSION, "eyJ1c2VyIjogMTAwMX0=.bad")
    assert send(site).status_code == 401


def test_state_cookie_cannot_be_used_as_a_session(site):
    site.get("/upload")
    site.cookies.set(upload.SESSION, site.cookies[upload.STATE])
    assert send(site).status_code == 401


def test_session_expires(site, monkeypatch):
    sign_in(site)
    assert site.get("/upload").status_code == 200
    now = upload.time.time()
    monkeypatch.setattr(upload.time, "time", lambda: now + upload.SESSION_SECONDS + 1)
    assert site.get("/upload").status_code == 302


def test_upload_saves_and_keeps_the_previous_file(site, data):
    assert sign_in(site).status_code == 303
    r = send(site)
    assert r.status_code == 200 and "Saved." in r.text
    assert (data / "workouts.csv").read_bytes() == SAMPLE
    assert (data / "workouts.csv").stat().st_mode & 0o077 == 0
    assert send(site, SAMPLE + b"\n").status_code == 200
    assert (data / "workouts.csv.previous").read_bytes() == SAMPLE
    assert not list(data.glob(".upload-*"))


@pytest.mark.parametrize("bad", [b"", b"a,b\n1,2\n", b"\xff\xfe\x00\x01" * 50, SAMPLE.splitlines()[0] + b"\n",
                                 b"<script>alert(1)</script>,x\n1,2\n", b'"\x00' * 90])
def test_wrong_files_change_nothing(site, data, bad):
    sign_in(site)
    send(site)
    r = send(site, bad)
    assert r.status_code == 400 and "Nothing was changed" in r.text and "<script>" not in r.text
    assert (data / "workouts.csv").read_bytes() == SAMPLE
    assert not list(data.glob(".upload-*"))


@pytest.mark.parametrize("name", ["x" * 201, "Bench\u202e Press", "Bench\x1b[2J"])
def test_odd_names_are_refused(site, data, name):
    sign_in(site)
    first = SAMPLE.decode("utf-8-sig").splitlines(keepends=True)
    row = first[1].replace(first[1].split(",")[0], f'"{name}"', 1)
    r = send(site, (first[0] + row).encode())
    assert r.status_code == 400 and not (data / "workouts.csv").exists()


def test_page_shows_no_garmin_data_and_mcp_ignores_its_cookie(site):
    sign_in(site)
    r = site.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                  headers={"Accept": "application/json, text/event-stream"})
    assert r.status_code == 401


def test_fewer_workouts_need_the_checkbox(site, data):
    sign_in(site)
    send(site)
    short = b"".join(SAMPLE.splitlines(keepends=True)[:2])
    assert send(site, short).status_code == 400
    assert (data / "workouts.csv").read_bytes() == SAMPLE
    assert send(site, short, older="yes").status_code == 200


def test_cross_site_wrong_token_unknown_source_and_big_files(site, data, monkeypatch):
    sign_in(site)
    assert send(site, headers={"Origin": "https://evil.example"}).status_code == 403
    assert send(site, token="wrong").status_code == 403
    assert send(site, source="../../etc").status_code == 400
    monkeypatch.setattr(upload, "MAX_BYTES", 100)
    assert send(site).status_code == 413
    assert not (data / "workouts.csv").exists()


def test_page_cannot_be_framed_and_cookies_are_locked_down(site):
    r = site.get("/upload")
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    cookie = r.headers["set-cookie"].lower()
    assert "secure" in cookie and "httponly" in cookie and "samesite=lax" in cookie
