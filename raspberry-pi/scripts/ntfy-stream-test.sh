#!/bin/bash
# ntfy-stream-test.sh - check that ntfy messages reach a live subscriber on time.
#
# Run from the laptop:
#   ssh pi 'bash -s' < raspberry-pi/scripts/ntfy-stream-test.sh            # probe + 5 phone messages
#   ssh pi 'bash -s -- 8 15' < raspberry-pi/scripts/ntfy-stream-test.sh    # 8 messages, 15 s apart
#
# 1. Probe: opens a live stream on a throwaway topic, publishes one message and
#    reports whether it arrived, directly (127.0.0.1:2586) and through the proxy
#    (ntfy.lan, the address the phone uses). A healthy proxy delivers in about 1 s.
# 2. Phone test: sends N messages to the "<base>-test" topic (name it "Test" in the
#    app), each stamped with its send time. Compare the stamp with the time the phone
#    shows: a gap of many seconds, or several messages arriving together, means
#    something between the Pi and the app is holding the stream back.
#
# Needs curl only. Sends nothing to any outside service. The topic secret is read from
# ~/alerts/config.env on the Pi and is never printed.

# Mode "matrix" (ssh pi 'bash -s -- matrix' < this script): checks what the phone or the
# watch drops, not the Pi. Sends one message per ntfy priority (1 min ... 5 max), 20 s
# apart, then a burst of 4 messages 1 s apart. Each title says what it is, so note which
# ones reach the ntfy app and which reach the watch (Gadgetbridge).
N=${1:-5}; GAP=${2:-20}
base=$(grep -E '^NTFY_TOPIC=' ~/alerts/config.env | cut -d= -f2- | tr -d '"')
pub() { # $1 title, $2 priority
  curl -sS -f -o /dev/null "http://127.0.0.1:2586/${base}-test" -H "Title: $1" -H "Priority: $2" \
    -d "Sent at $(date +%H:%M:%S.%N | cut -c1-12) by the Pi"
  echo "sent '$1' at $(date +%H:%M:%S)"
}
if [ "$1" = matrix ]; then
  echo "== Priority matrix (20 s apart)"
  for p in 1 2 3 4 5; do pub "Matrix priority $p" $p; sleep 20; done
  echo "== Burst (1 s apart, priority 3)"
  for i in 1 2 3 4; do pub "Burst $i of 4" 3; sleep 1; done
  exit 0
fi
tmp=$(mktemp)

# The Pi's own resolver is not Pi-hole, so ntfy.lan does not resolve here: reach the
# proxy explicitly (nginx on port 80, Host header ntfy.lan).
direct=(); viaproxy=(--resolve ntfy.lan:80:127.0.0.1)

probe() { # $1 = label, $2 = base url, rest = extra curl args
  local t="probe$RANDOM" label=$1 url=$2 got; shift 2
  : > "$tmp"
  curl -sS -N --max-time 7 "$@" "$url/$t/json" > "$tmp" &
  sleep 1.5
  curl -sS -o /dev/null -d x "$@" "$url/$t" || echo "  (publish failed)"
  sleep 5
  if grep -q '"event":"message"' "$tmp"; then got="message delivered"; else got="NOTHING delivered in 5 s"; fi
  echo "probe $label: $got ($(wc -c < "$tmp") bytes received)"
  wait 2>/dev/null
}

echo "== Stream probe"
probe "direct to ntfy " http://127.0.0.1:2586
probe "through proxy  " http://ntfy.lan "${viaproxy[@]}"
rm -f "$tmp"

echo "== Phone test: $N messages, $GAP s apart, topic <base>-test"
for i in $(seq 1 "$N"); do
  curl -sS -f -o /dev/null "http://127.0.0.1:2586/${base}-test" \
    -H "Title: Test $i of $N" -H "Tags: stopwatch" \
    -d "Sent at $(date +%H:%M:%S) by the Pi. Compare with the time the phone shows."
  echo "sent $i/$N at $(date +%H:%M:%S)"
  if [ "$i" -lt "$N" ]; then sleep "$GAP"; fi
done
