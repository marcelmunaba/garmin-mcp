#!/bin/bash
# Installs or updates the server from the folder this script was unpacked in. Run with sudo.
# Code goes to /opt/garmin-mcp, owned by root, so the service cannot change it. Logins and
# keys in /var/lib/garmin-mcp are left alone.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Run this with sudo."; exit 1; }
id garmin-mcp >/dev/null 2>&1 || { echo "Run prepare.sh first."; exit 1; }
from=$(cd "$(dirname "$0")/.." && pwd)
to=/opt/garmin-mcp
home=/var/lib/garmin-mcp

echo "1/3 Code and Python packages"
mkdir -p "$to"
for part in src scripts deploy; do
    rm -rf "${to:?}/$part"
    cp -r --no-preserve=ownership "$from/$part" "$to/$part"
done
[ -x "$to/.venv/bin/python" ] || python3 -m venv "$to/.venv"
[ -x "$to/.venv-proxy/bin/python" ] || python3 -m venv "$to/.venv-proxy"
"$to/.venv/bin/pip" install -q --require-hashes -r "$from/requirements-server.txt"
"$to/.venv-proxy/bin/pip" install -q --require-hashes -r "$from/requirements-proxy.txt"
chown -R root:root "$to"
chmod -R u=rwX,go=rX "$to"

echo "2/3 Data from other apps"
install -d -o garmin-mcp -g garmin-mcp -m 700 "$home/data" "$home/.local"
if [ -d "$from/data" ]; then
    # -u: a file uploaded or changed on the server since then is newer, so it stays.
    cp -ru --no-preserve=ownership "$from/data/." "$home/data/"
fi
chown -R garmin-mcp:garmin-mcp "$home/data"
chmod -R u=rwX,go= "$home/data"

echo "3/3 Services"
cp "$to/deploy/garmin-mcp.service" "$to/deploy/garmin-proxy.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable garmin-mcp garmin-proxy
systemctl restart garmin-mcp garmin-proxy
echo "Done."
