#!/bin/bash
# psu-test.sh - run the power supply test sequence from the laptop.
#
# Usage: bash raspberry-pi/scripts/psu-test.sh LABEL [TESTS]
#   LABEL  short name of the supply, e.g. generic or official
#   TESTS  comma-separated subset, default: idle,cpu,sd,net-rx,net-tx,dns,busy
#
# Copies psu-test-pi.sh to the Pi, takes a snapshot, then runs each test.
# Every load test stops at the first undervoltage. Results are appended to
# raspberry-pi/data/power-supply-tests/DATE-LABEL.csv and printed at the end.
# Expect ntfy undervoltage alerts while it runs on a weak supply.
# See raspberry-pi/16-power-supply-tests.md for what each test means.
#
# Knobs (environment): IDLE_S=600 STEP_S=60 TEST_S=60 REST_S=30 DNS_QPS=12

set -u
here=$(cd "$(dirname "$0")" && pwd)
label=${1:?usage: psu-test.sh LABEL [TESTS]}
tests=${2:-idle,cpu,sd,net-rx,net-tx,dns,busy}
IDLE_S=${IDLE_S:-600} STEP_S=${STEP_S:-60} TEST_S=${TEST_S:-60} REST_S=${REST_S:-30} DNS_QPS=${DNS_QPS:-12}
pihost=$(ssh -G pi | awk '/^hostname /{print $2}')
outdir="$here/../data/power-supply-tests"
out="$outdir/$(date +%F-%H%M)-$label.csv"
mkdir -p "$outdir"
jobs_pids=()
stop_helpers() {
  for p in "${jobs_pids[@]}"; do kill "$p" 2>/dev/null; done
  pkill -f "psu-dns-load.py $pihost" 2>/dev/null; pkill -f "nc $pihost 520" 2>/dev/null
  wait 2>/dev/null; jobs_pids=()
}
trap 'stop_helpers; ssh pi "pkill -f psu-test-pi.sh; rm -f ~/psu-test.bin"; echo stopped; exit 1' INT TERM

ssh pi 'cat > ~/psu-test-pi.sh' < "$here/psu-test-pi.sh"
pirun() { ssh pi "bash ~/psu-test-pi.sh $*" | tee -a "$out"; }
has() { [[ ",$tests," == *",$1,"* ]]; }
rest() { echo "  rest ${REST_S}s"; sleep "$REST_S"; }

# laptop-side helpers. The Pi listener comes up after the ssh handshake, which can
# take a few seconds, so retry the connection until it is accepted or time is up.
nc_retry() {  # seconds port direction(send|recv)
  local end=$(( SECONDS + $1 - 2 ))
  while (( SECONDS < end )); do
    if [ "$3" = send ]; then timeout $(( end - SECONDS )) nc "$pihost" "$2" </dev/zero >/dev/null 2>&1
    else timeout $(( end - SECONDS )) nc "$pihost" "$2" </dev/null >/dev/null 2>&1; fi
    [ $? -eq 1 ] || break   # 1 = refused (listener not up yet); 124 = ran until timeout
    sleep 0.3
  done
}
send_zeros() { nc_retry "$1" 5201 send & jobs_pids+=($!); }
recv_zeros() { nc_retry "$1" 5202 recv & jobs_pids+=($!); }
dns_load()   { (sleep 1; python3 "$here/psu-dns-load.py" "$pihost" "$DNS_QPS" "$(( $1 - 3 ))" \
                 | sed "s/^DNS,/DNS,test=$2,/" | tee -a "$out") & jobs_pids+=($!); }

echo "# power supply test, label=$label, tests=$tests, $(date -Iseconds)" | tee -a "$out"
pirun snapshot "$label"
check=$(pirun precheck)
if [[ $check != *ok=yes* ]]; then
  echo "Precheck failed (busy job, high load, low disk or undervoltage right now). Wait and retry."; exit 1
fi

if has idle; then
  echo "idle ${IDLE_S}s (counts events, no load)"
  pirun run idle "$IDLE_S" count; rest
fi
if has cpu; then
  for n in 1 2 3 4; do
    echo "cpu$n ${STEP_S}s"
    r=$(pirun run "cpu$n" "$STEP_S" stop); echo "$r"
    rest
    [[ $r == *result=UNDERVOLTAGE* ]] && { echo "  cpu steps stop at $n core(s)"; break; }
  done
fi
for t in sd net-rx net-tx dns busy; do
  has "$t" || continue
  echo "$t ${TEST_S}s"
  case $t in
    net-rx) send_zeros "$TEST_S" ;;
    net-tx) recv_zeros "$TEST_S" ;;
    dns)    dns_load "$TEST_S" dns ;;
    busy)   send_zeros "$TEST_S"; dns_load "$TEST_S" busy ;;
  esac
  pirun run "$t" "$TEST_S" stop
  stop_helpers
  rest
done
pirun snapshot "$label-end"

echo; echo "Saved to $out"; echo
grep -E '^(RESULT|DNS)' "$out" | sed 's/^RESULT,//; s/^DNS,/  dns: /' | tr ',' ' '
