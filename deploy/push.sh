#!/bin/bash
# Copies this checkout and data/ to the server's ~/garmin-setup. Usage: deploy/push.sh USER@HOST
# Then, on the server: sudo bash ~/garmin-setup/deploy/install.sh
set -euo pipefail
target=${1:?Usage: deploy/push.sh USER@HOST}
cd "$(dirname "$0")/.."
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
uv export -q --frozen --no-dev --no-emit-project -o "$stage/requirements-server.txt" >/dev/null
uv export -q --frozen --no-dev --no-emit-project --project deploy/proxy -o "$stage/requirements-proxy.txt" >/dev/null
parts=(src scripts deploy)
[ -d data ] && parts+=(data)
COPYFILE_DISABLE=1 tar --no-xattrs --exclude __pycache__ --exclude .venv --exclude .pytest_cache \
    -czf - "${parts[@]}" -C "$stage" requirements-server.txt requirements-proxy.txt |
    ssh -T ${SSH_OPTS:-} "$target" 'umask 077; rm -rf ~/garmin-setup.new; mkdir ~/garmin-setup.new &&
        tar -xzf - -C ~/garmin-setup.new && rm -rf ~/garmin-setup && mv ~/garmin-setup.new ~/garmin-setup'
echo "Copied to $target:garmin-setup"
