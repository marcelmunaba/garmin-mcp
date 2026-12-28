"""Asks for the GitHub OAuth app's details and saves them, readable only by this user."""

import argparse
import json
import os
import re
import secrets
from getpass import getpass

from garmin_proxy import CONFIG_DIR


def save(name: str, text: str) -> None:
    path = CONFIG_DIR / name
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(text)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public-url", required=True, help="https://NAME.TAILNET.ts.net")
    parser.add_argument("--github-user-id", required=True, type=int, help="the one numeric ID let in")
    args = parser.parse_args()
    if not args.public_url.startswith("https://"):
        parser.error("--public-url must start with https://")
    client_id = input("GitHub OAuth app Client ID: ").strip()
    if re.fullmatch(r"[0-9a-f]{40}", client_id):
        raise SystemExit("That is a client secret, not the Client ID. It is now on your screen, so "
                         "delete it on GitHub and make a new one. Nothing was saved.")
    client_secret = getpass("GitHub OAuth app Client secret (hidden): ").strip()
    if not client_id or not client_secret:
        raise SystemExit("Both are needed. Nothing was saved.")
    CONFIG_DIR.mkdir(mode=0o700, exist_ok=True)
    CONFIG_DIR.chmod(0o700)
    save("github_client_secret", client_secret)
    if not (CONFIG_DIR / "signing_key").exists():
        save("signing_key", secrets.token_urlsafe(48))
    save("config.json", json.dumps({"public_url": args.public_url.rstrip("/"), "github_client_id": client_id,
                                    "allowed_user_id": args.github_user_id}, indent=2))
    print(f"Saved to {CONFIG_DIR}")


if __name__ == "__main__":
    main()
