#!/bin/bash
# apply-uv-root-2026-11-26.sh - the two root-level undervoltage changes from 26 Nov, in one run:
#   1. flight recorder v2 (SD writes + network per second), via apply-flight-recorder-v2.sh
#   2. dpkg-db-backup moves from 00:00 to 03:30 (drop-in on its timer)
#
# On the laptop:
#   scp raspberry-pi/scripts/{uv-flight-recorder.py,apply-flight-recorder-v2.sh,apply-uv-root-2026-11-26.sh} pi:~/
# On the Pi:
#   sudo bash ~/apply-uv-root-2026-11-26.sh          install
#   sudo bash ~/apply-uv-root-2026-11-26.sh --undo   recorder back to v1, backup timer back to daily
# Do not run it right after an undervoltage event: the recorder restarts and loses its 90 s of history.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
HERE="$(dirname "$(readlink -f "$0")")"
DROP=/etc/systemd/system/dpkg-db-backup.timer.d

if [ "${1:-}" = "--undo" ]; then
  bash "$HERE/apply-flight-recorder-v2.sh" --undo
  rm -rf "$DROP"
  systemctl daemon-reload
  systemctl restart dpkg-db-backup.timer
  echo "backup timer back to daily:"; systemctl list-timers dpkg-db-backup.timer --no-pager | head -2
  exit 0
fi

bash "$HERE/apply-flight-recorder-v2.sh"
mkdir -p "$DROP"
cat > "$DROP/0330.conf" <<'CONF'
# Undervoltage workaround (26 Nov): keep the backup away from the midnight Pi-hole burst.
# Remove with: sudo bash apply-uv-root-2026-11-26.sh --undo
[Timer]
OnCalendar=
OnCalendar=*-*-* 03:30:00
CONF
systemctl daemon-reload
systemctl restart dpkg-db-backup.timer
echo "backup timer:"; systemctl list-timers dpkg-db-backup.timer --no-pager | head -2
