#!/bin/bash
# ntfy-burst.sh - send COUNT test notifications GAP seconds apart to the "Test" topic.
#
#   bash raspberry-pi/scripts/ntfy-burst.sh COUNT GAP [PRIORITY]
#
#   COUNT     how many messages (default 6)
#   GAP       seconds between them, decimals allowed, e.g. 0.5 or 2 (default 1)
#   PRIORITY  ntfy priority 1 (min) to 5 (max) (default 3)
#
# Examples:   ntfy-burst.sh 6 1        six messages, one second apart
#             ntfy-burst.sh 10 0.5     ten messages, half a second apart
#             ntfy-burst.sh 6 2 4      six messages, two seconds apart, priority 4
#
# Used to see what the phone or the watch (Gadgetbridge) drops when notifications come
# close together. Each title carries its number and gap, each body the send time with
# milliseconds, so you can tell which ones arrived and when. Runs on the laptop (it
# reaches ntfy.lan through Pi-hole); the topic is read from ~/.config/pi-ops/config and
# never printed. Nothing leaves the home network.

COUNT=${1:-6}; GAP=${2:-1}; PRIO=${3:-3}
cfg=${PI_OPS_CONFIG:-$HOME/.config/pi-ops/config}
url=$(grep -E '^NTFY_URL=' "$cfg" 2>/dev/null | cut -d= -f2- | tr -d '"'); url=${url:-http://ntfy.lan}
base=$(grep -E '^NTFY_TOPIC=' "$cfg" 2>/dev/null | cut -d= -f2- | tr -d '"')
[ -n "$base" ] || { echo "no NTFY_TOPIC in $cfg" >&2; exit 1; }
case $COUNT in ''|*[!0-9]*) echo "COUNT must be a whole number" >&2; exit 1;; esac

echo "Sending $COUNT messages, ${GAP}s apart, priority $PRIO, to the Test topic"
for i in $(seq 1 "$COUNT"); do
  curl -sS -f -o /dev/null "$url/${base}-test" \
    -H "Title: Burst $i of $COUNT (gap ${GAP}s)" -H "Priority: $PRIO" \
    -d "Sent at $(date +%H:%M:%S.%3N)" || { echo "message $i failed" >&2; exit 1; }
  echo "sent $i/$COUNT at $(date +%H:%M:%S.%3N)"
  if [ "$i" -lt "$COUNT" ]; then sleep "$GAP"; fi
done
