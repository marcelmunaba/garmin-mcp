"""One-time Garmin sign-in. Run this yourself in a terminal.

Asks for email, password (hidden) and, if Garmin wants one, an MFA code. Only the
session tokens are saved, to ~/.garmin-mcp/. Then makes one real call to prove it works.
"""
import sys
from datetime import date
from getpass import getpass

from garminconnect import Garmin, GarminConnectTooManyRequestsError

from garmin_mcp import client


def main() -> int:
    client.TOKEN_DIR.mkdir(mode=0o700, exist_ok=True)
    client.TOKEN_DIR.chmod(0o700)
    try:
        try:
            garmin = client.connect(client.TOKEN_DIR)
            print("Already logged in with the saved tokens.")
        except client.NotLoggedIn:
            email = input("Garmin email: ").strip()
            password = getpass("Garmin password (hidden): ")
            garmin = Garmin(email, password, retry_attempts=1,
                            prompt_mfa=lambda: input("MFA code: ").strip())
            garmin.login(str(client.TOKEN_DIR))
            # The library ignores a failed save, so save again and let errors show.
            garmin.client.dump(str(client.TOKEN_DIR))
            print(f"Logged in. Tokens saved to {client.TOKEN_DIR}")

        today = date.today().isoformat()
        stats = garmin.get_stats(today)
        print(f"Test call OK. Steps on {today}: {stats.get('totalSteps')}")
    except GarminConnectTooManyRequestsError:
        print("Garmin is rate limiting (429). Wait at least an hour; do not retry in a loop.")
        return 1
    except KeyboardInterrupt:
        print("\nCancelled.")
        return 1
    except Exception as e:  # keep tracebacks, which may hold request details, off screen
        print(f"Failed ({type(e).__name__}). {str(e)[:300]}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
