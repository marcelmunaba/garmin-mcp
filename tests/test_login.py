"""Sign-in paths with a fake Garmin. No network, no real credentials."""
import importlib.util
from pathlib import Path

import pytest
from garminconnect import GarminConnectAuthenticationError, GarminConnectTooManyRequestsError

from garmin_mcp import client

spec = importlib.util.spec_from_file_location("login", Path(__file__).parents[1] / "scripts/login.py")
login = importlib.util.module_from_spec(spec)
spec.loader.exec_module(login)


class Fake:
    error = None
    made = []

    def __init__(self, email=None, password=None, **kwargs):
        self.email = email
        self.client = self
        Fake.made.append(email)

    def login(self, tokenstore):
        if Fake.error:
            raise Fake.error
        self.dump(tokenstore)

    def dump(self, path):
        (Path(path) / client.TOKEN_FILE).write_text("{}")

    def get_stats(self, day):
        return {"totalSteps": 123}


@pytest.fixture(autouse=True)
def fake(tmp_path, monkeypatch):
    Fake.error, Fake.made = None, []
    monkeypatch.setattr(client, "Garmin", Fake)
    monkeypatch.setattr(login, "Garmin", Fake)
    monkeypatch.setattr(client, "TOKEN_DIR", tmp_path / "tokens")
    monkeypatch.setattr("builtins.input", lambda _: "me@example.com")
    monkeypatch.setattr(login, "getpass", lambda _: "hunter2")


def test_no_tokens_never_attempts_login():
    with pytest.raises(client.NotLoggedIn, match="scripts/login.py"):
        client.connect(client.TOKEN_DIR)
    assert Fake.made == []


def test_first_login_then_resume_without_password(capsys):
    assert login.main() == 0
    assert login.main() == 0
    assert Fake.made == ["me@example.com", None]
    assert client.TOKEN_DIR.stat().st_mode & 0o777 == 0o700
    out = capsys.readouterr().out
    assert "123" in out and "hunter2" not in out


def test_expired_and_rate_limited(capsys):
    client.TOKEN_DIR.mkdir()
    (client.TOKEN_DIR / client.TOKEN_FILE).write_text("{}")
    Fake.error = GarminConnectAuthenticationError("x")
    with pytest.raises(client.NotLoggedIn):
        client.connect(client.TOKEN_DIR)
    Fake.error = GarminConnectTooManyRequestsError("x")
    with pytest.raises(RuntimeError, match="429"):
        client.connect(client.TOKEN_DIR)
    assert login.main() == 1 and "429" in capsys.readouterr().out
