#!/bin/bash
# psu-test-pi.sh - Pi side of the power supply test sequence.
#
# Normally started by scripts/psu-test.sh on the laptop, which copies this file
# to the Pi and runs every test in order. See 16-power-supply-tests.md.
#
# Usage on the Pi:
#   bash psu-test-pi.sh snapshot LABEL
#   bash psu-test-pi.sh precheck
#   bash psu-test-pi.sh run TEST SECONDS [stop|count]
#
# TEST is one of:
#   idle          no extra load (use with "count")
#   cpu1 .. cpu4  N cores busy with sha256sum of /dev/zero (no SD writes)
#   sd            direct-I/O write and read-back of 64 MB chunks in ~/psu-test.bin
#   net-rx        listen on TCP 5201 and drop what the laptop sends
#   net-tx        listen on TCP 5202 and send zeros to the laptop
#   dns           nothing on the Pi; the laptop sends DNS queries to Pi-hole
#   busy          2 cores + sd + net-rx together (the laptop adds DNS queries)
#
# "stop" (default) ends the load at the first undervoltage, then waits for it to
# clear so its length is measured. "count" keeps going and counts events.
# Load runs at nice 19, so Pi-hole keeps priority; nice does not lower the current.
#
# Output: one line starting with RESULT, SNAP or CHECK, comma separated.

set -u
UV=/sys/class/hwmon/hwmon1/in0_lcrit_alarm
TEMP=/sys/class/thermal/thermal_zone0/temp
SDSTAT=/sys/block/mmcblk0/stat
NET=/sys/class/net/eth0/statistics
TMPF=$HOME/psu-test.bin
pids=()

cleanup() {
  for p in "${pids[@]}"; do kill "$p" 2>/dev/null; done
  pkill -P $$ 2>/dev/null
  pkill -f "of=$TMPF" 2>/dev/null; pkill -f "if=$TMPF" 2>/dev/null
  wait 2>/dev/null
  rm -f "$TMPF"
  pids=()
}
trap 'cleanup; echo "stopped"; exit 1' INT TERM HUP

uv_now()   { cat "$UV" 2>/dev/null || echo 0; }
mhz_now()  { echo $(( $(vcgencmd measure_clock arm | cut -d= -f2) / 1000000 )); }
temp_now() { echo $(( $(cat "$TEMP") / 1000 )); }
cpu_tot()  { awk '/^cpu /{b=$2+$3+$4+$7+$8; t=b+$5+$6; print b, t}' /proc/stat; }
sd_sect()  { awk '{print $3, $7}' "$SDSTAT"; }   # sectors read, sectors written
uv_journal_since() { journalctl -k --no-pager --since "@$1" 2>/dev/null | grep -c 'Undervoltage detected'; }

start_load() {
  local test=$1 secs=$2 n
  case $test in
    idle|dns) ;;
    cpu[1-4])
      n=${test#cpu}
      for _ in $(seq 1 "$n"); do nice -n 19 timeout "$secs" sha256sum /dev/zero >/dev/null & pids+=($!); done ;;
    sd)
      ( end=$(( $(date +%s) + secs ))
        while [ "$(date +%s)" -lt "$end" ]; do
          nice -n 19 dd if=/dev/zero of="$TMPF" bs=1M count=64 oflag=direct conv=fsync status=none
          nice -n 19 dd if="$TMPF" of=/dev/null bs=1M iflag=direct status=none
        done
        rm -f "$TMPF" ) & pids+=($!) ;;
    net-rx) timeout "$secs" nc -l 5201 >/dev/null & pids+=($!) ;;
    net-tx) timeout "$secs" nc -l 5202 </dev/zero & pids+=($!) ;;
    busy)
      start_load cpu2 "$secs"; start_load sd "$secs"; start_load net-rx "$secs" ;;
    *) echo "unknown test $test" >&2; exit 2 ;;
  esac
}

cmd=${1:-}
case $cmd in
snapshot)
  label=${2:-unlabelled}
  boot=$(uptime -s)
  ev_boot=$(journalctl -k -b --no-pager | grep -c 'Undervoltage detected')
  ev_24h=$(journalctl -k --no-pager --since -24h | grep -c 'Undervoltage detected')
  ev_first10=$(journalctl -k -b --no-pager -o short-monotonic | grep 'Undervoltage detected' \
    | sed 's/^\[ *\([0-9.]*\)\].*/\1/' | awk '$1 < 600' | wc -l)
  echo "SNAP,label=$label,time=$(date -Iseconds),boot=$boot,governor=$(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor),mhz=$(mhz_now),temp_c=$(temp_now),$(vcgencmd get_throttled),uv_now=$(uv_now),events_this_boot=$ev_boot,events_last_24h=$ev_24h,events_first_10min_of_boot=$ev_first10,load=$(cut -d' ' -f1-3 /proc/loadavg | tr ' ' '/'),usb=$(lsusb | wc -l)"
  ;;
precheck)
  busy=$(pgrep -l -x 'apt|apt-get|dpkg|unattended-upgr|gzip|zstd|tar|rsync|man-db' | tr '\n' ' ')
  l1=$(cut -d' ' -f1 /proc/loadavg)
  free_mb=$(df -m --output=avail "$HOME" | tail -1)
  ok=yes
  [ -n "$busy" ] && ok=no
  awk -v l="$l1" 'BEGIN{exit !(l > 1.0)}' && ok=no
  [ "$free_mb" -lt 500 ] && ok=no
  [ "$(uv_now)" = 1 ] && ok=no
  echo "CHECK,ok=$ok,load1=$l1,busy_jobs=${busy:-none},free_mb=$free_mb,uv_now=$(uv_now)"
  ;;
run)
  test=${2:?test}; secs=${3:?seconds}; mode=${4:-stop}
  t0=$(date +%s)
  read -r b0 c0 < <(cpu_tot); read -r sr0 sw0 < <(sd_sect)
  rx0=$(cat $NET/rx_bytes); tx0=$(cat $NET/tx_bytes)
  start_load "$test" "$secs"
  first=""; events=0; uvs=0; peak=0; tmax=0; prev=0; ran=0
  for s in $(seq 1 "$secs"); do
    sleep 1; ran=$s
    u=$(uv_now); m=$(mhz_now); t=$(temp_now)
    [ "$m" -gt "$peak" ] && peak=$m
    [ "$t" -gt "$tmax" ] && tmax=$t
    if [ "$u" = 1 ]; then
      uvs=$((uvs + 1))
      [ "$prev" = 0 ] && events=$((events + 1))
      [ -z "$first" ] && first=$s
      if [ "$mode" = stop ]; then break; fi
    fi
    prev=$u
  done
  read -r b1 c1 < <(cpu_tot); read -r sr1 sw1 < <(sd_sect)
  rx1=$(cat $NET/rx_bytes); tx1=$(cat $NET/tx_bytes)
  cleanup
  # in stop mode, measure how long the event lasts once the load is gone (max 30 s)
  if [ "$mode" = stop ] && [ -n "$first" ]; then
    for _ in $(seq 1 30); do sleep 1; [ "$(uv_now)" = 1 ] || break; uvs=$((uvs + 1)); done
  fi
  busy_pct=$(awk -v b=$((b1 - b0)) -v t=$((c1 - c0)) 'BEGIN{printf "%.0f", t ? 100*b/t : 0}')
  mb() { awk -v x="$1" -v d="$2" 'BEGIN{printf "%.0f", x/d}'; }
  result=pass; [ -n "$first" ] && result=UNDERVOLTAGE
  echo "RESULT,test=$test,planned_s=$secs,ran_s=$ran,result=$result,first_uv_s=${first:--},events=$events,uv_s=$uvs,journal_events=$(uv_journal_since "$t0"),peak_mhz=$peak,max_temp_c=$tmax,cpu_busy_pct=$busy_pct,sd_write_mb=$(mb $(( (sw1 - sw0) * 512 )) 1048576),sd_read_mb=$(mb $(( (sr1 - sr0) * 512 )) 1048576),eth_rx_mb=$(mb $((rx1 - rx0)) 1048576),eth_tx_mb=$(mb $((tx1 - tx0)) 1048576),$(vcgencmd get_throttled)"
  ;;
*)
  sed -n '2,30p' "$0"; exit 2 ;;
esac
