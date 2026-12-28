#!/bin/bash
# One-time preparation for Ubuntu 24.04 or newer. Run with sudo. Safe to run again.
# Makes nothing public: Tailscale is installed but not logged in.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Run this with sudo."; exit 1; }
. /etc/os-release
python3 -c "import sys; sys.exit(sys.version_info < (3, 12))" || { echo "This needs Python 3.12 (Ubuntu 24.04 or newer)."; exit 1; }

echo "1/3 Packages"
apt-get update -q
apt-get install -y -q python3-venv git curl unattended-upgrades

echo "2/3 Service user (no password, no login shell, no sudo)"
id garmin-mcp >/dev/null 2>&1 || useradd --system --user-group --create-home \
    --home-dir /var/lib/garmin-mcp --shell /usr/sbin/nologin garmin-mcp
chmod 700 /var/lib/garmin-mcp

echo "3/3 Tailscale, from its own signed package source"
base=https://pkgs.tailscale.com/stable/ubuntu/$VERSION_CODENAME
curl -fsSL "$base.noarmor.gpg" -o /usr/share/keyrings/tailscale-archive-keyring.gpg
curl -fsSL "$base.tailscale-keyring.list" -o /etc/apt/sources.list.d/tailscale.list
apt-get update -q
apt-get install -y -q tailscale

echo "Done. Next: sudo tailscale up"
