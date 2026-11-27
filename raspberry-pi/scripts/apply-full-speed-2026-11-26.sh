#!/bin/bash
# apply-full-speed-2026-11-26.sh - after the official supply passed the load tests
# (16-power-supply-tests.md): keep the CPU at full speed for good, and install the
# pending package upgrades.
#
# Run on the Pi as root:   sudo bash ~/apply-full-speed-2026-11-26.sh
# Undo the governor part:  sudo bash ~/apply-full-speed-2026-11-26.sh --undo
#   (puts back cpupower-powersave.service, 600 MHz from the next boot and now)
# Package upgrades are not undone.

set -eu
UNIT=/etc/systemd/system/cpupower-powersave.service
BAK=/etc/systemd/system/cpupower-powersave.service.bak-2026-11-26
GOV=/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }

if [ "${1:-}" = "--undo" ]; then
  [ -f "$BAK" ] && mv "$BAK" "$UNIT"
  systemctl daemon-reload
  systemctl enable --now cpupower-powersave.service
  echo "governor now: $(cat $GOV)"
  exit 0
fi

echo "== 1/2 CPU governor: ondemand (up to 1200 MHz), permanently"
if [ -f "$UNIT" ]; then
  systemctl disable --now cpupower-powersave.service 2>/dev/null || true
  mv "$UNIT" "$BAK"
  systemctl daemon-reload
fi
echo ondemand > "$GOV"
echo "governor now: $(cat $GOV); is-enabled: $(systemctl is-enabled cpupower-powersave.service 2>&1 || true)"

echo "== 2/2 package upgrades"
export DEBIAN_FRONTEND=noninteractive
nice -n 10 apt-get update -q
nice -n 10 apt-get -y -q upgrade
echo "still upgradable:"; apt list --upgradable 2>/dev/null | tail -n +2
[ -f /var/run/reboot-required ] && echo "REBOOT REQUIRED" || echo "no reboot needed"
