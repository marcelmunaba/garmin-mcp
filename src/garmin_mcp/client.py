"""Garmin Connect sign-in from cached tokens. Only scripts/login.py ever sees a password."""

from __future__ import annotations

from pathlib import Path

from garminconnect import (
    Garmin,
    GarminConnectAuthenticationError,
    GarminConnectTooManyRequestsError,
)

TOKEN_DIR = Path.home() / ".garmin-mcp"
TOKEN_FILE = "garmin_tokens.json"


class NotLoggedIn(RuntimeError):
    pass


def connect(token_dir: Path = TOKEN_DIR) -> Garmin:
    """Resume the saved session. Never falls back to a password login."""
    hint = "Run `uv run python scripts/login.py` in a terminal."
    if not (token_dir / TOKEN_FILE).is_file():
        raise NotLoggedIn(f"Not logged in to Garmin. {hint}")
    garmin = Garmin(retry_attempts=1)
    try:
        garmin.login(str(token_dir))
    except GarminConnectAuthenticationError:
        raise NotLoggedIn(f"The saved Garmin session no longer works. {hint}") from None
    except GarminConnectTooManyRequestsError:
        raise RuntimeError("Garmin is rate limiting (HTTP 429). Wait a while before trying again.") from None
    return garmin
