"""A small page for uploading another app's export, e.g. from a phone.

Behind its own GitHub sign-in for the same single account. It can only replace export files
in the data folder; it shows no Garmin data. A file must parse with its source's definition
before it replaces the old one, which is kept next to it as *.previous.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import tempfile
import threading
import time
from html import escape
from pathlib import Path
from urllib.parse import urlencode

import anyio
import httpx2
from garmin_mcp import imports
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

MAX_BYTES = 5 * 1024 * 1024
MAX_TEXT = 200  # longest workout or exercise name
SESSION, STATE = "__Host-garmin-upload", "__Host-garmin-state"
SESSION_SECONDS, STATE_SECONDS = 1800, 600
HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; "
                               "base-uri 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
}
PAGE = """<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Upload an export</title>
<style>
:root {{ color-scheme: light dark }}
body {{ font: 17px/1.5 system-ui, sans-serif; max-width: 30rem; margin: 0 auto; padding: 2rem 1rem }}
h1 {{ font-size: 1.4rem }}
label {{ display: block; margin: 1.25rem 0 }}
select, input[type=file] {{ display: block; font: inherit; width: 100%; margin-top: .4rem }}
button {{ font: inherit; font-weight: 600; width: 100%; padding: .8rem }}
[role=status], [role=alert] {{ border: 1px solid; border-radius: .5rem; padding: .8rem }}
</style>
<h1>{title}</h1>{body}</html>"""


def page(title: str, body: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(PAGE.format(title=escape(title), body=body), status, HEADERS)


_saving = threading.Lock()  # one file at a time


def check_text(records: list[dict]) -> None:
    """Names end up in what the assistant reads, so keep them short, printable and plain."""
    names = {w["title"] for w in records} | {s["exercise"] for w in records for s in w["sets"]}
    if any(len(n) > MAX_TEXT or not n.isprintable() for n in names):
        raise Refused(f"A workout or exercise name is over {MAX_TEXT} characters or has hidden characters.")


class Refused(ValueError):
    """The file was not saved; the message is for the person uploading."""


def save(name: str, data: bytes, allow_older: bool = False) -> dict:
    """Check the export with its own definition, then swap it in. Returns what it covers."""
    with _saving:
        return _save(name, data, allow_older)


def _save(name: str, data: bytes, allow_older: bool) -> dict:
    path = imports.definitions().get(name)
    if path is None:
        raise Refused("Unknown source.")
    folder = imports.data_root() / name
    source = imports.CSVSource(name, path, folder)
    target = source.path
    if target.resolve().parent != folder.resolve():
        raise Refused(f"The {source.label} export is kept outside the data folder, so it can't be replaced here.")
    try:
        old = source.info() if target.is_file() else None
    except (ValueError, OSError):
        old = None  # the current file is broken: anything that parses is better
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=folder, prefix=".upload-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        checked = imports.CSVSource(name, path, folder)
        checked.path = Path(temporary)
        try:
            new = checked.info()
        except (ValueError, KeyError) as e:  # includes bytes that are not text
            why = "it is not a text file" if isinstance(e, UnicodeError) else str(e)
            raise Refused(f"This file can't be used: {why}") from None
        except Exception:  # csv.Error and other malformed input
            raise Refused("This file can't be read as a CSV export.") from None
        if not new["workouts"]:
            raise Refused("This file has no workouts in it.")
        check_text(checked.records)
        if old and old["workouts"] and not allow_older and (
                new["workouts"] < old["workouts"] or new["to"] < old["to"]):
            raise Refused(
                f"This file has {new['workouts']} workouts up to {new['to']}. The current one has "
                f"{old['workouts']} up to {old['to']}. To use it anyway, choose it again and tick the box.")
        if target.is_file():
            os.replace(target, target.with_name(target.name + ".previous"))
        os.replace(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return new | {"label": source.label, "before": old["workouts"] if old else 0}


class UploadPage:
    def __init__(self, *, public_url: str, client_id: str, client_secret: str, signing_key: str,
                 allowed_user_id: int, github=None):
        self.url = public_url.rstrip("/")
        self.client_id, self.client_secret = client_id, client_secret
        self.allowed = allowed_user_id
        self.key = hmac.new(signing_key.encode(), b"garmin upload page", hashlib.sha256).digest()
        self.github = github or (lambda: httpx2.AsyncClient(timeout=10))

    def add_to(self, server) -> None:
        server.custom_route("/upload", methods=["GET"])(self.show)
        server.custom_route("/upload", methods=["POST"])(self.receive)
        server.custom_route("/upload/callback", methods=["GET"])(self.callback)

    # ---------- signed cookies ----------

    def _sign(self, use: str, text: str) -> str:
        return hmac.new(self.key, f"{use}|{text}".encode(), hashlib.sha256).hexdigest()

    def _seal(self, use: str, seconds: int, **values) -> str:
        raw = json.dumps(values | {"until": int(time.time()) + seconds}).encode()
        text = base64.urlsafe_b64encode(raw).decode()
        return f"{text}.{self._sign(use, text)}"

    def _open(self, use: str, sealed: str | None) -> dict | None:
        text, _, signature = (sealed or "").partition(".")
        if not hmac.compare_digest(signature.encode(), self._sign(use, text).encode()):
            return None
        values = json.loads(base64.urlsafe_b64decode(text))
        return values if values["until"] > time.time() else None

    def _session(self, request: Request) -> dict | None:
        found = self._open("session", request.cookies.get(SESSION))
        return found if found and found.get("user") == self.allowed else None

    def _cookie(self, response: Response, name: str, value: str, seconds: int) -> None:
        response.set_cookie(name, value, max_age=seconds, path="/", secure=True, httponly=True, samesite="lax")

    # ---------- pages ----------

    async def show(self, request: Request) -> Response:
        session = self._session(request)
        if session:
            return self._form(session)
        state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        response = RedirectResponse("https://github.com/login/oauth/authorize?" + urlencode({
            "client_id": self.client_id, "redirect_uri": f"{self.url}/upload/callback", "state": state,
            "code_challenge": challenge, "code_challenge_method": "S256"}), 302, HEADERS)
        self._cookie(response, STATE, self._seal("state", STATE_SECONDS, state=state, verifier=verifier),
                     STATE_SECONDS)
        return response

    async def callback(self, request: Request) -> Response:
        expected = self._open("state", request.cookies.get(STATE))
        code, state = request.query_params.get("code"), request.query_params.get("state") or ""
        if not (expected and code and hmac.compare_digest(state.encode(), expected["state"].encode())):
            return page("Sign-in didn't finish", '<p><a href="/upload">Try again</a></p>', 400)
        try:
            async with self.github() as client:
                answer = await client.post(
                    "https://github.com/login/oauth/access_token", headers={"Accept": "application/json"},
                    data={"client_id": self.client_id, "client_secret": self.client_secret, "code": code,
                          "redirect_uri": f"{self.url}/upload/callback", "code_verifier": expected["verifier"]})
                user = await client.get("https://api.github.com/user", headers={
                    "Authorization": f"Bearer {answer.json()['access_token']}"})
                user_id = user.json()["id"]
        except (httpx2.HTTPError, ValueError, KeyError, TypeError):
            return page("GitHub didn't confirm the sign-in", '<p><a href="/upload">Try again</a></p>', 502)
        if user_id != self.allowed:
            return page("This account isn't allowed", "<p>Sign in to GitHub with the account set up for "
                                                      "this server.</p>", 403)
        response = RedirectResponse("/upload", 303, HEADERS)
        self._cookie(response, SESSION, self._seal("session", SESSION_SECONDS, user=user_id,
                                                   id=secrets.token_urlsafe(16)), SESSION_SECONDS)
        response.delete_cookie(STATE, path="/", secure=True, httponly=True, samesite="lax")
        return response

    def _form(self, session: dict, note: str = "", status: int = 200) -> HTMLResponse:
        options = "".join(f'<option value="{escape(n)}">{escape(imports.CSVSource(n, p, imports.data_root() / n).label)}'
                          f"</option>" for n, p in imports.definitions().items() if n in imports.names())
        return page("Upload an export", f"""{note}
<form method="post" action="/upload" enctype="multipart/form-data">
<input type="hidden" name="token" value="{self._sign('form', session['id'])}">
<label>App <select name="source">{options}</select></label>
<label>CSV file <input type="file" name="file" required></label>
<label><input type="checkbox" name="older" value="yes"> Allow a file with fewer or older workouts</label>
<button>Upload</button></form>""", status)

    async def receive(self, request: Request) -> Response:
        session = self._session(request)
        if session is None:
            return page("Please sign in again", '<p>Nothing was uploaded. <a href="/upload">Sign in</a></p>', 401)
        if request.headers.get("origin") not in (None, self.url):
            return page("Refused", "<p>This request came from another site.</p>", 403)
        length = request.headers.get("content-length", "")
        if not length.isdigit():
            return page("Refused", "<p>The upload has no size.</p>", 411)
        if int(length) > MAX_BYTES:
            return self._form(session, '<p role="alert">That file is over 5 MB.</p>', 413)
        async with request.form(max_files=1, max_fields=5) as form:
            token, file = form.get("token"), form.get("file")
            if not isinstance(token, str) or not hmac.compare_digest(
                    token.encode(), self._sign("form", session["id"]).encode()):
                return page("Refused", '<p>The form is out of date. <a href="/upload">Reload it</a></p>', 403)
            if file is None or isinstance(file, str):
                return self._form(session, '<p role="alert">Choose a file first.</p>', 400)
            try:
                # In a thread, so a big file can't hold up Claude's requests.
                done = await anyio.to_thread.run_sync(
                    save, str(form.get("source")), await file.read(), form.get("older") == "yes")
            except Refused as e:
                print("Upload refused", flush=True)
                return self._form(session, f'<p role="alert">{escape(str(e))} Nothing was changed.</p>', 400)
        print(f"Upload saved: {done['label']}, {done['workouts']} workouts, was {done['before']}", flush=True)
        new = done["workouts"] - done["before"]
        unmapped = done.get("unmapped") or []
        extra = f" {len(unmapped)} exercises have no muscle group yet." if unmapped else ""
        return self._form(session, f'<p role="status">Saved. {escape(done["label"])} now has {done["workouts"]} '
                                   f'workouts, from {done["from"]} to {done["to"]} ({new:+d}).{extra}</p>')
