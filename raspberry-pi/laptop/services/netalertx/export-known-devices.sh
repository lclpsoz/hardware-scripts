#!/usr/bin/env bash
# Sends NetAlertX's device list (MAC, name, group) to the Pi, so the Pi's alerts container can tell a known
# device from a new one. Writes ~/ops-state/known-devices.json on the Pi. No IPs are sent.
# Called by services/netprobe/run.sh at most every 30 min; safe to run by hand.
# Docs: ../../../15-focus-blocking.md (Watching it)
SERVICE=${SERVICE:-netalertx-export}
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=../../lib/common.sh
. "$HERE/../../lib/common.sh"

json=$(docker exec -i netalertx python3 - <<'PY' 2>/dev/null
import json, sqlite3, time
c = sqlite3.connect("file:/data/db/app.db?mode=ro", uri=True)
rows = [{"mac": m.lower(), "name": n or "", "group": g or ""} for m, n, g in
        c.execute("select devMac, devName, devGroup from Devices where devMac like '%:%'")]
print(json.dumps({"ts": int(time.time()), "devices": rows}))
PY
) || { log "NetAlertX is not running; nothing exported"; exit 0; }
[ -n "$json" ] || exit 0
printf '%s' "$json" | pi "mkdir -p ~/ops-state && cat > ~/ops-state/.known.tmp && mv ~/ops-state/.known.tmp ~/ops-state/known-devices.json" \
  && log "exported $(printf '%s' "$json" | python3 -c 'import sys,json;print(len(json.load(sys.stdin)["devices"]))') devices to the Pi"
