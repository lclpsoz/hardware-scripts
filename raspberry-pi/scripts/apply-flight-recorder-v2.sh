#!/bin/bash
# apply-flight-recorder-v2.sh - install the flight recorder v2 (adds SD-card writes, eth0 packets and
# per-container write bytes to every sample, and a "nearby" field to every event).
#
# Run ON THE PI with sudo, after copying this script and uv-flight-recorder.py to the Pi's home:
#   scp raspberry-pi/scripts/uv-flight-recorder.py raspberry-pi/scripts/apply-flight-recorder-v2.sh pi:~/
#   ssh pi        # then:   sudo bash ~/apply-flight-recorder-v2.sh          (install)
#                 #         sudo bash ~/apply-flight-recorder-v2.sh --undo   (go back to v1)
# Old events in /var/log/uv-flight/events.jsonl are kept; new lines just have more fields.
# The service restarts: the 90 s of history in RAM is lost, so do not run it right after an event.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
DEST=/usr/local/bin/uv-flight-recorder.py
SRC="$(dirname "$(readlink -f "$0")")/uv-flight-recorder.py"
BAK=$DEST.bak-v1

if [ "${1:-}" = "--undo" ]; then
  [ -f "$BAK" ] || { echo "no backup $BAK"; exit 1; }
  install -m 755 "$BAK" "$DEST"
  systemctl restart uv-flight-recorder.service
  echo "v1 restored"; systemctl is-active uv-flight-recorder.service; exit 0
fi

[ -f "$SRC" ] || { echo "missing $SRC"; exit 1; }
python3 -m py_compile "$SRC"
[ -f "$BAK" ] || cp -p "$DEST" "$BAK"
install -m 755 "$SRC" "$DEST"
systemctl restart uv-flight-recorder.service
sleep 5
systemctl is-active uv-flight-recorder.service
journalctl -u uv-flight-recorder -n 3 --no-pager
echo "installed. Check its CPU with:  top -b -n1 -p \$(pgrep -f uv-flight-recorder) | tail -2"
