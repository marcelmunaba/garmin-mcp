#!/bin/bash
# For a laptop used as a server: ignore the lid, never sleep and, where the hardware allows it,
# stop charging at 80%. Run with sudo. Safe to run again.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Run this with sudo."; exit 1; }

echo "1/2 Lid and sleep"
mkdir -p /etc/systemd/logind.conf.d
printf '[Login]\nHandleLidSwitch=ignore\nHandleLidSwitchExternalPower=ignore\nHandleLidSwitchDocked=ignore\n' \
    > /etc/systemd/logind.conf.d/lid.conf
systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target
systemctl reload systemd-logind

echo "2/2 Battery"
if [ -w /sys/class/power_supply/BAT0/charge_control_end_threshold ]; then
    cat > /etc/systemd/system/battery-limit.service <<'UNIT'
[Unit]
Description=Limit battery charge to 80%

[Service]
Type=oneshot
ExecStart=/bin/sh -c 'cd /sys/class/power_supply/BAT0 && { [ ! -e charge_control_start_threshold ] || echo 75 > charge_control_start_threshold; } && echo 80 > charge_control_end_threshold'

[Install]
WantedBy=multi-user.target
UNIT
    systemctl daemon-reload
    systemctl enable battery-limit.service
    systemctl restart battery-limit.service || echo "This battery refused the limit; the rest is done."
else
    echo "No charge limit on this battery; skipped."
fi
echo "Done."
