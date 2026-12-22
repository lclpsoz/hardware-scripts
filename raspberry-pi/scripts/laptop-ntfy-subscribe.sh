#!/bin/bash
# Sends "tap to subscribe" messages so the phone adds the main topics on the laptop's ntfy server
# (the fallback for the Pi's, see 23-laptop-ntfy.md). Run on the laptop, no sudo:
#     bash raspberry-pi/scripts/laptop-ntfy-subscribe.sh
# Each message goes to the same topic on the Pi's server (which the phone already follows) and carries an
# ntfy:// link to that topic on the laptop server, by the laptop's Tailscale address: no Pi DNS needed, at
# home or away (the phone's Tailscale must be on). Topics come from ~/.config/pi-ops/config, never printed.
set -euo pipefail
echo "laptop ntfy: phone subscribe links"
CONF=${PI_OPS_CONFIG:-$HOME/.config/pi-ops/config}
topic=$(grep -E '^NTFY_TOPIC=' "$CONF" | cut -d= -f2- | tr -d "'\"")
[ -n "$topic" ] || { echo "no NTFY_TOPIC in $CONF" >&2; exit 1; }
ts=$(tailscale ip -4 2>/dev/null | head -1)
[ -n "$ts" ] || { echo "no Tailscale address on this laptop (tailscale up?)" >&2; exit 1; }
echo "  laptop server: http://$ts:2586"
curl -sf -m 5 "http://127.0.0.1:2586/v1/health" >/dev/null || { echo "the laptop ntfy does not answer on port 2586: start it first" >&2; exit 1; }
PI_ADDR=${PI_ADDR:-192.168.0.250}
send() {   # $1 topic, $2 display name
  python3 -I - "$PI_ADDR" "$1" "$2" "$ts" <<'PY'
import json, sys, urllib.parse, urllib.request
pi, topic, name, ts = sys.argv[1:5]
link = f"ntfy://{ts}:2586/{topic}?secure=false&display={urllib.parse.quote(name)}"
msg = {"topic": topic, "title": f"Tap to add '{name}'",
       "message": "Second home server, on the laptop. It only gets messages when the Pi's server cannot be reached.",
       "click": link, "actions": [{"action": "view", "label": "Subscribe", "url": link, "clear": True}], "tags": ["link"]}
req = urllib.request.Request(f"http://{pi}/", data=json.dumps(msg).encode(),
                             headers={"Content-Type": "application/json", "Host": "ntfy.lan"})
urllib.request.urlopen(req, timeout=10).read()
PY
  echo "  sent: $2"
}
send "$topic" "Pi (laptop)"
send "$topic-network" "Network (laptop)"
echo "done. On the phone: tap each message, then Subscribe. Private projects send their own link."
