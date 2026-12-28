# Deploy on an always-on Ubuntu machine

This runs the same tools on an always-on Ubuntu machine, so your own computer can be off. The
local setup in the [README](../README.md) keeps working next to it.

    Claude -> Tailscale Funnel (HTTPS) -> garmin-proxy (GitHub sign-in) -> garmin-mcp (web mode)

Both services listen on 127.0.0.1 only. The sign-in page is reachable from the internet, but
only one GitHub account, set by its numeric ID, gets past it; everyone else gets a 401.

You need Ubuntu 24.04 or newer with SSH and an admin login, plus free Tailscale and GitHub
accounts. It was tested on 24.04.

In the commands below, `USER@SERVER` is your admin login on the server and
`NAME.TAILNET.ts.net` its Tailscale address.

## Set up

1. From the repository folder on your computer, copy the files over. This includes `data/`:

       deploy/push.sh USER@SERVER

2. On the server, prepare it and join Tailscale. The machine's name ends up in public
   certificate logs, so choose a neutral one:

       sudo bash ~/garmin-setup/deploy/prepare.sh
       sudo tailscale up --hostname=NAME

   In the Tailscale admin console, choose **Disable key expiry** for this machine, or access
   stops after about 180 days.

   If the server is a laptop, also run this. It ignores the lid, blocks sleep and, where
   supported, limits battery charge to 80%:

       sudo bash ~/garmin-setup/deploy/laptop.sh

3. Install, then log in to Garmin:

       sudo bash ~/garmin-setup/deploy/install.sh
       cd /opt/garmin-mcp
       sudo -u garmin-mcp -H env PYTHONPATH=src .venv/bin/python scripts/login.py

4. Create a [GitHub OAuth app](https://github.com/settings/applications/new) with these two
   redirect URLs, without wildcard matching. The second is for the upload page:

       https://NAME.TAILNET.ts.net/auth/callback
       https://NAME.TAILNET.ts.net/upload/callback

   Then save its details; your numeric ID is
   the `id` at `https://api.github.com/users/YOUR_LOGIN`:

       cd /opt/garmin-mcp/deploy/proxy
       sudo -u garmin-mcp -H ../../.venv-proxy/bin/python configure.py \
         --public-url https://NAME.TAILNET.ts.net --github-user-id YOUR_ID
       sudo systemctl restart garmin-proxy

5. Make it public:

       sudo tailscale funnel --bg 8766

6. In [Connectors](https://claude.ai/customize/connectors), add a custom connector with the URL
   `https://NAME.TAILNET.ts.net/mcp`. Leave the client ID and secret empty.

## Start, stop and check

    sudo systemctl start garmin-mcp garmin-proxy
    sudo systemctl stop garmin-proxy garmin-mcp
    systemctl status garmin-mcp garmin-proxy
    sudo journalctl -u garmin-mcp -u garmin-proxy -n 50

Both start at boot. `sudo tailscale funnel reset` takes the address off the internet.

## Upload an export from your phone

Open `https://NAME.TAILNET.ts.net/upload`, sign in to GitHub, and choose the CSV file. It takes
effect right away. Save the page to your home screen to keep it handy.

- Only the GitHub account from step 4 gets in, for 30 minutes at a time. The page shows no
  Garmin data, and its sign-in doesn't work for the tools.
- A file is checked before it replaces anything: it must be under 5 MB, match the app's
  definition and contain workouts. One with fewer or older workouts needs an extra tick.
- The file it replaces is kept as `*.previous` in `/var/lib/garmin-mcp/data/`.

## Update the code or imported data

Run `deploy/push.sh USER@SERVER` on your computer, then on the server:

    sudo bash ~/garmin-setup/deploy/install.sh

Logins and keys are kept. So are files on the server that are newer than your computer's copy.

## Revoke access

- **Every Claude sign-in:** delete the saved sign-ins. Claude then has to connect again.

      sudo systemctl stop garmin-proxy
      sudo rm -rf /var/lib/garmin-mcp/.local/share/fastmcp
      sudo systemctl start garmin-proxy

- **The GitHub secret:** make a new one in the OAuth app, delete the old one and repeat step 4.
- **Garmin:** delete the saved login with
  `sudo rm /var/lib/garmin-mcp/.garmin-mcp/garmin_tokens.json`, restart `garmin-mcp` and change
  your Garmin password.

## Troubleshooting

| What you see | What to do |
|---|---|
| `garmin-proxy` is inactive after installing | Normal until `configure.py` has saved the GitHub details. Then restart it |
| `configure.py` says you pasted a client secret | The secret went into the Client ID prompt and is on your screen. Delete it on GitHub, make a new one and try again |
| "Serve is not enabled" or a similar message with a link | Open the link and approve it, then check with `tailscale funnel status` |
| The address isn't found right after turning on Funnel | Wait a few minutes; DNS services pick it up at different times |
| GitHub says the redirect URI doesn't match | The callback URL must be exactly the public URL plus `/auth/callback`, and `/upload/callback` for the upload page. Renaming the machine changes the public URL, so repeat steps 4 and 6 |
| You sign in but every request gets a 401 | The numeric ID saved in step 4 isn't the account you signed in with |
| Tools say Garmin isn't logged in | Repeat the login in step 3. If Garmin reports rate limiting (429), wait at least an hour |
| Strength data is missing or old | Upload a new export, as described above |
| Everything stops after about six months | Tailscale key expiry is still on. Run `sudo tailscale up` and disable it |

## How sign-in is limited

`deploy/proxy/garmin_proxy.py` checks the GitHub user ID on every request, and only sends
sign-ins back to Claude's callback URL. Its tests run the whole flow against a fake GitHub:

    uv sync
    cd deploy/proxy && uv run pytest
