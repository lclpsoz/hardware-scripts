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
# `bash ~/street-steps.sh probe` and `probe2` send nothing and queue nothing: they print what this phone offers (see below).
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

# Probe 2: run by hand. Tries every way a plain Termux (no root) may have to see switches, traffic, screen state and
# wake-ups, and prints what each route answers and how long it takes, so the cheap ones can go in the 15-minute run.
# Sends and stores nothing; the result is copied to the clipboard to paste back. MAC and IP addresses are masked.
# It lists no SSID, operator, account or device id: only the fields named below.
if [ "$1" = probe2 ]; then
  OUT=~/probe2.txt
  rd() { if [ -e "$1" ]; then v=$(timeout 2 head -c 160 "$1" 2>/dev/null | head -n 1); echo "$1 = ${v:-(unreadable or empty)}"; fi; }
  run() { l=$1; shift; a=$(date +%s%N); o=$(timeout -k 1 8 "$@" 2>&1 < /dev/null | head -n 6 | cut -c1-120)
          echo "-- $l [$(( ($(date +%s%N) - a) / 1000000 )) ms]"; [ -n "$o" ] && echo "$o"; }
  {
  echo "== A. identity"
  echo "android $(getprop ro.build.version.release) sdk $(getprop ro.build.version.sdk) $(getprop ro.product.model) kernel $(uname -r) uid $(id -u)"
  echo "== B. settings read one key at a time (the list command gave only 3 keys)"
  for k in global:bluetooth_on global:wifi_on global:mobile_data global:airplane_mode_on global:low_power global:zen_mode \
           global:wifi_scan_always_enabled global:ble_scan_always_enabled global:nfc_on secure:location_mode secure:nfc_on \
           secure:bluetooth_on secure:nearby_sharing_enabled secure:nearby_share_enabled global:data_roaming system:screen_off_timeout; do
    a=$(date +%s%N); v=$(timeout 3 settings get "${k%%:*}" "${k#*:}" 2>&1 < /dev/null | head -c 80 | head -n 1)
    echo "$k = ${v:-(empty)} [$(( ($(date +%s%N) - a) / 1000000 )) ms]"
  done
  run "content provider (bluetooth_on)" content query --uri content://settings/global/bluetooth_on
  echo "== C. system properties (getprop), only radio and service state"
  run "getprop total" sh -c 'getprop | wc -l'
  getprop 2>/dev/null | grep -E '^\[(bluetooth|wlan|wifi|nfc|dhcp\.wlan0|init\.svc\.[a-z_.-]*(bluetooth|wpa|wifi|nfc|hotspot|tether)|gsm\.(network\.type|sim\.state)|sys\.usb\.state|persist\.(bluetooth|sys\.usb|vendor\.bluetooth|vendor\.wifi))' \
    | grep -viE 'mac|addr|serial|imei|ssid|operator|dns|iccid|number|hostname|gateway|server|ipaddress|domain' | head -40
  echo "== D. network interfaces and traffic (bytes since boot)"
  for d in /sys/class/net/*; do echo "$(basename "$d") $(cat "$d/operstate" 2>/dev/null) $(cat "$d/carrier" 2>/dev/null)"; done
  [ -r /proc/net/dev ] && awk 'NR > 2 { printf "%s rx %s tx %s\n", $1, $2, $10 }' /proc/net/dev | head -12 || echo "/proc/net/dev not readable"
  rd /proc/net/wireless
  echo "== E. radios (rfkill) and Bluetooth"
  for r in /sys/class/rfkill/rfkill*; do [ -e "$r" ] && echo "$(basename "$r") $(cat "$r/type" 2>/dev/null) state=$(cat "$r/state" 2>/dev/null)"; done
  ls /sys/class/bluetooth 2>&1 | head -3
  echo "== F. screen"
  for p in /sys/class/backlight/*/brightness /sys/class/backlight/*/actual_brightness /sys/class/backlight/*/bl_power \
           /sys/class/leds/lcd-backlight/brightness /sys/class/graphics/fb0/blank /sys/class/graphics/fb0/power_state \
           /sys/class/lcd/panel/actual_mask_brightness; do rd "$p"; done
  echo "== G. power supply (battery, charger, wireless)"
  for d in /sys/class/power_supply/*; do
    echo "# $(basename "$d")"
    for f in status current_now current_avg voltage_now temp capacity charge_counter cycle_count health charge_type online present time_to_full_now; do rd "$d/$f"; done
  done 2>&1 | sed 's#/sys/class/power_supply/##' | head -60
  echo "== H. wake-ups and kernel state"
  rd /proc/uptime; rd /proc/loadavg; rd /sys/power/wake_lock; rd /sys/power/wakeup_count; rd /proc/wakelocks
  rd /sys/kernel/wakeup_reasons/last_resume_reason; rd /sys/kernel/wakeup_reasons/last_suspend_time
  run "debugfs wakeup_sources" sh -c 'head -n 3 /sys/kernel/debug/wakeup_sources'
  echo "wakeup sources readable: $(ls /sys/class/wakeup 2>/dev/null | wc -l); most active (name, count, total ms):"
  for w in /sys/class/wakeup/wakeup*; do [ -r "$w/name" ] && echo "$(cat "$w/name" 2>/dev/null | cut -c1-30) $(cat "$w/active_count" 2>/dev/null) $(cat "$w/total_time_ms" 2>/dev/null)"; done | sort -k2 -nr | head -8
  echo "cpu freq kHz: $(for c in /sys/devices/system/cpu/cpu[0-7]; do cat "$c/cpufreq/scaling_cur_freq" 2>/dev/null || echo off; done | tr '\n' ' ')"
  echo "thermal:"; for z in /sys/class/thermal/thermal_zone[0-5]; do echo "$(cat "$z/type" 2>/dev/null) $(cat "$z/temp" 2>/dev/null)"; done
  echo "== I. Android services from the shell (all fail without the DUMP grant, see docs)"
  run "dumpsys list" dumpsys -l
  run "dumpsys power" sh -c 'dumpsys power | grep -E "mWakefulness=|mScreenOn|Permission Denial|Wake Locks" | head -4'
  run "dumpsys bluetooth_manager" sh -c 'dumpsys bluetooth_manager | head -4'
  run "dumpsys wifi" sh -c 'dumpsys wifi | grep -m3 -E "Wi-Fi is|mWifiEnabled|Permission Denial"'
  run "cmd list" sh -c 'cmd -l | head -3'
  run "cmd wifi status" sh -c 'cmd wifi status | head -3'
  run "service list (bluetooth and wifi lines)" sh -c 'service list | grep -iE "bluetooth|wifi" | head -4'
  echo "== J. Termux:API calls (each starts a Java process: note the ms)"
  run "wifi connection" sh -c 'termux-wifi-connectioninfo | grep -E "supplicant_state|rssi|link_speed|frequency|ssid_hidden"'
  run "telephony" sh -c 'termux-telephony-deviceinfo | grep -E "\"(data_state|data_activity|network_type|sim_state|phone_type|network_roaming)\""'
  run "notifications (app names only)" sh -c 'termux-notification-list | grep -o "\"packageName\": *\"[^\"]*\"" | sort | uniq -c | sort -nr | head -12'
  echo "== end"
  } 2>&1 | sed -E 's/([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}/MAC/g; s/[0-9]{1,3}(\.[0-9]{1,3}){3}/IP/g' | tee "$OUT"
  termux-clipboard-set < "$OUT" 2>/dev/null && echo ">> copied to the clipboard: paste it back (also saved in $OUT)"
  exit 0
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
