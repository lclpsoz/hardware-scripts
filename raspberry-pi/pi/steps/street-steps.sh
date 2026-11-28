#!/data/data/com.termux/files/usr/bin/bash
# Street phone: log the step counter and send the backlog to the Pi when it is reachable.
# No loop and no wake-lock: Android's job scheduler starts this script (see street-setup.sh), so the
# phone does nothing in between. Out of the house the samples pile up in ~/.steps-queue; on the home
# Wi-Fi they are sent in one request and the Pi credits the steps and resets the sitting timer.
# Needs ~/.steps-env with PI=http://192.168.0.250:8097 and TOKEN=...
# Fetched from the Pi: curl -fsS http://192.168.0.250:8097/street.sh -o ~/street-steps.sh
#
# Every run also takes ONE battery-and-state reading (the battery call was already made on each run, so the
# extras cost two `settings list` calls and a few greps, about a tenth of a second) and queues it in
# ~/.batt-queue next to the step sample. Out of the house the readings pile up like the steps and all reach the Pi
# on the home Wi-Fi, so the battery history no longer has a hole for every outing. Nothing is sent that names a
# network, device or account: only the battery numbers and 0/1/2/3 flags for a fixed list of switches.
#
# `bash ~/street-steps.sh probe` sends nothing and queues nothing: it prints what this phone offers (see probe below).
. ~/.steps-env
Q=~/.steps-queue
LOG=~/street-steps.log
log() { echo "$(date +%m-%d\ %H:%M:%S) $*" >> "$LOG"; }

# Probe: run by hand once. Prints (on screen only, nothing is stored or sent) the battery fields, the switches this
# script reads, which of them the phone answers, and other settings that may matter for battery (sharing, scanning,
# hotspot, sync...). Keys that look like a name, address, account or id are left out.
if [ "$1" = probe ]; then
  echo "== battery call"; termux-battery-status
  SS=$(mktemp); a=$(date +%s%N)
  { settings list global; settings list secure; settings list system; } > "$SS" 2>/dev/null
  echo "== settings read: $(wc -l < "$SS") keys in $(( ($(date +%s%N) - a) / 1000000 )) ms (0 keys = this phone refuses, flags will all be -)"
  echo "== candidate keys (value 0 = off, 1 = on):"
  grep -iE '^[a-z0-9_.]*(share|nearby|quick|beam|bluetooth|ble_|wifi|hotspot|tether|location|nfc|uwb|sync|always|scan|saver|low_power|zen|airplane|mobile|roaming|adaptive|doze|cast|smart|assistant|voice|bixby|aod|always_on|edge|wake)[a-z0-9_.]*=' "$SS" \
    | grep -viE '^[a-z0-9_.]*(name|address|mac|account|email|imei|serial|token|ssid|password|uuid|id)=' | sort | head -150
  echo "== screen state without root (needs a one-time adb grant, see the docs): "
  out=$(timeout 5 dumpsys power 2>&1 | grep -m1 -E 'mWakefulness=|Permission Denial' | cut -c1-120); echo "${out:-not available}"
  rm -f "$SS"; exit 0
fi

# Output goes to a file, not a $(...) pipe: if termux-sensor hangs, its children could keep a pipe open and
# block the shell forever; -k makes sure it is killed.
TMP=$(mktemp)
timeout -k 2 20 termux-sensor -s "Step Counter" -n 1 > "$TMP" 2>/dev/null < /dev/null
n=$(grep -A2 '"values"' "$TMP" | grep -oE '[0-9]+(\.[0-9]+)?' | head -1 | cut -d. -f1)
rm -f "$TMP"
[ -n "$n" ] && echo "$(date +%s) $n" >> "$Q" || log "no step counter reading"

# Battery and phone state: read on every run, queued in $BQ as "time pct plugged temp*10 mA status flags ms".
# A field the phone does not give is "-". Flags are letter+digit pairs (see docs 12): w Wi-Fi, b Bluetooth, d mobile
# data, a airplane, l location mode, n NFC, p battery saver, z do-not-disturb, s Wi-Fi scanning when off, e Bluetooth
# scanning when off. Output goes to files, not pipes, for the same hang reason as the sensor above.
BQ=~/.batt-queue
BT=$(mktemp)
timeout -k 2 10 termux-battery-status > "$BT" 2>/dev/null < /dev/null
pct=$(grep -oE '"percentage": *[0-9]+' "$BT" | grep -oE '[0-9]+$')
grep -qE '"status": *"(CHARGING|FULL)"' "$BT" && plugged=true || plugged=false
tmp=$(grep -oE '"temperature": *-?[0-9.]+' "$BT" | grep -oE -- '-?[0-9.]+$' | awk '{printf "%d", $1 * 10}')
cur=$(grep -oE '"current": *-?[0-9]+' "$BT" | grep -oE -- '-?[0-9]+$' | awk '{printf "%d", $1 / 1000}')
stc=$(grep -oE '"status": *"[A-Z_]+"' "$BT" | grep -oE '"[A-Z_]+"$' | cut -c2)
rm -f "$BT"
SS=$(mktemp); t0=$(date +%s%N)
{ timeout 5 settings list global; timeout 5 settings list secure; } > "$SS" 2>/dev/null < /dev/null
flags=$(awk -F= 'BEGIN { n = split("w:wifi_on b:bluetooth_on d:mobile_data a:airplane_mode_on l:location_mode n:nfc_on p:low_power z:zen_mode s:wifi_scan_always_enabled e:ble_scan_always_enabled", m, " ") }
  { v[$1] = $2 } END { for (i = 1; i <= n; i++) { split(m[i], kv, ":"); x = v[kv[2]]; if (x !~ /^[0-3]$/) x = "-"; printf "%s%s", kv[1], x } }' "$SS")
ms=$(( ($(date +%s%N) - t0) / 1000000 ))
rm -f "$SS"
if [ -n "$pct" ]; then
  [ "$plugged" = true ] && pl=1 || pl=0
  echo "$(date +%s) $pct $pl ${tmp:--} ${cur:--} ${stc:--} ${flags:--} $ms" >> "$BQ"
  tail -n 500 "$BQ" > "$BQ.tmp" && mv "$BQ.tmp" "$BQ"          # about five days at one reading per 15 min
fi
[ -s "$Q" ] || exit 0
tail -n 700 "$Q" > "$Q.tmp" && mv "$Q.tmp" "$Q"        # keep about a week at one sample per 15 min

cnt=$(wc -l < "$Q")
body=$(head -n "$cnt" "$Q" | awk 'BEGIN{printf "{\"samples\":["} {printf "%s[%s,%s]", (NR>1?",":""), $1, $2} END{print "]}"}')
# The queued battery readings go with the upload. The latest one also goes in the old "battery" field, so a
# Pi that has not been updated yet still gets the percentage and the charging flag.
bcnt=$(wc -l < "$BQ" 2>/dev/null || echo 0)
if [ "$bcnt" -gt 0 ]; then
  bs=$(head -n "$bcnt" "$BQ" | awk 'function j(x) { return x == "-" ? "null" : x }
    { printf "%s[%s,%s,%s,%s,%s,\"%s\",\"%s\",%s]", (NR > 1 ? "," : ""), $1, $2, $3, j($4), j($5), $6, $7, j($8); last = $2; pl = $3 }
    END { printf "\n%s %s\n", last, pl }')
  rows=$(echo "$bs" | head -n 1); lastline=$(echo "$bs" | tail -n 1)
  lpct=${lastline% *}; lpl=${lastline#* }; [ "$lpl" = 1 ] && lplug=true || lplug=false
  body="${body%\}},\"battery\":{\"pct\":$lpct,\"plugged\":$lplug},\"battery_samples\":[$rows]}"
fi
if r=$(curl -fsS -m 10 --connect-timeout 4 -X POST -H "X-Token: $TOKEN" -H "Content-Type: application/json" \
       -d "$body" "$PI/steps/batch?device=street" 2>&1); then
  tail -n +$((cnt + 1)) "$Q" > "$Q.tmp"; mv "$Q.tmp" "$Q"    # sent: drop exactly what was sent
  [ "$bcnt" -gt 0 ] && { tail -n +$((bcnt + 1)) "$BQ" > "$BQ.tmp"; mv "$BQ.tmp" "$BQ"; }
  log "sent $cnt samples, $bcnt battery readings (state read in ${ms:-?} ms): $r"
else
  log "Pi not reachable, $cnt samples kept"
fi
# keep the log small
[ "$(wc -c < "$LOG")" -gt 100000 ] && tail -n 200 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"
exit 0
