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
# `bash ~/street-steps.sh exp "label"` / `exp off`: battery experiment mode (see below). `signal on|off`: mobile signal strength.
# `bash ~/street-steps.sh sync` does one run now (sample + battery + upload) and says what happened on screen and as a toast:
#   the button for a trip, see street-setup.sh. After a walk it makes the Pi credit the steps at once instead of at the next 15-minute job.
# `bash ~/street-steps.sh battopt` opens Android's battery exemption list (Doze defers the job otherwise).
# `bash ~/street-steps.sh probe` and `probe2` send nothing and queue nothing: they print what this phone offers (see below).
. ~/.steps-env
Q=~/.steps-queue
LOG=~/street-steps.log
log() { echo "$(date +%m-%d\ %H:%M:%S) $*" >> "$LOG"; }
SYNC=0; [ "$1" = sync ] && SYNC=1
say() { [ "$SYNC" = 1 ] && { echo "$*"; termux-toast "$*" 2>/dev/null; }; return 0; }     # only a manual sync talks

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

# Experiment mode: to measure what a setting costs. `exp wifi-only` marks every reading from now on with that label and
# reads Wi-Fi, mobile data, network type and notifications on every run instead of hourly (about 3 s per run, so use it
# for a few hours, not for good: it switches itself off after 12 h). Change the phone's settings, run `exp <new label>`,
# and leave the phone alone (screen off, not charging). `exp off` ends it, `exp` shows the state.
if [ "$1" = exp ]; then
  case "$2" in
    off) rm -f ~/.batt-exp ~/.batt-slow; echo "experiment mode off" ;;
    "") [ -e ~/.batt-exp ] && echo "experiment on, label: $(cat ~/.batt-exp)" || echo "experiment off" ;;
    *) lb=$(echo "$2" | tr -c 'A-Za-z0-9_.+-' '_' | cut -c1-30); echo "$lb" > ~/.batt-exp; rm -f ~/.batt-slow
       echo "experiment on, label: $lb (every reading now carries it; ends by itself after 12 h)" ;;
  esac
  exit 0
fi

# Signal strength: `signal on` adds the mobile signal (dBm of the cell the phone is on) to the hourly readings.
# Android only gives it to apps that may read the location, so Termux:API needs the Location permission: the
# test call below makes Android ask for it now, while you are looking, instead of at some random hour.
if [ "$1" = signal ]; then
  if [ "$2" = on ]; then
    touch ~/.batt-cell
    echo "Asking Android now. Allow Location for Termux:API if it asks (only while using the app is enough)."
    timeout -k 2 15 termux-telephony-cellinfo | head -c 400; echo
  else rm -f ~/.batt-cell; echo "signal reading off"; fi
  exit 0
fi

# Battery exemption: run by hand. While the phone sits idle with the screen off, Android's Doze holds back every
# job of an app that is "optimised", even with Wi-Fi connected, and releases them together when the phone is used
# (the street phone went 1 to 4 hours between runs, with the Pi's pings answered all along). This opens Android's
# list of battery-optimisation exemptions; set Termux and Termux:API to "Don't optimise".
if [ "$1" = battopt ]; then
  echo "Opening Android's battery optimisation list. In it:"
  echo "  1. tap the filter at the top ('Not optimised') and choose 'All apps'"
  echo "  2. open Termux, choose 'Don't optimise' (Allow), then Done"
  echo "  3. do the same for Termux:API"
  echo "Samsung also has: Settings > Battery > Background usage limits: take Termux and Termux:API off 'Sleeping apps'"
  echo "and 'Deep sleeping apps', and put them in 'Never sleeping apps'."
  am start -a android.settings.IGNORE_BATTERY_OPTIMIZATION_SETTINGS > /dev/null 2>&1 || echo "could not open it: Settings > Apps > Termux > Battery > Unrestricted"
  exit 0
fi

# Probe 2: run by hand. Tries every way a plain Termux (no root) may have to see switches, traffic, screen state and
# wake-ups, and prints what each route answers and how long it takes, so the cheap ones can go in the 15-minute run.
# Sends and stores nothing; the result is copied to the clipboard to paste back. MAC and IP addresses are masked.
# It lists no SSID, operator, account or device id: only the fields named below.
if [ "$1" = probe2 ]; then
  OUT=~/probe2.txt
  SYS=/system/bin            # Termux's PATH leaves this out: dumpsys, service and content looked "not found" for that reason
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
    a=$(date +%s%N); v=$(timeout 3 $SYS/settings get "${k%%:*}" "${k#*:}" 2>&1 < /dev/null | head -c 80 | head -n 1)
    echo "$k = ${v:-(empty)} [$(( ($(date +%s%N) - a) / 1000000 )) ms]"
  done
  run "content provider (bluetooth_on)" $SYS/content query --uri content://settings/global/bluetooth_on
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
  run "dumpsys list" $SYS/dumpsys -l
  run "dumpsys power" sh -c "$SYS/dumpsys power | grep -E 'mWakefulness=|mScreenOn|Permission Denial|Wake Locks' | head -4"
  run "dumpsys bluetooth_manager" sh -c "$SYS/dumpsys bluetooth_manager | head -4"
  run "dumpsys wifi" sh -c "$SYS/dumpsys wifi | grep -m3 -E 'Wi-Fi is|mWifiEnabled|Permission Denial'"
  run "cmd list" sh -c 'cmd -l | head -3'
  run "cmd wifi status" sh -c 'cmd wifi status | head -3'
  run "service list (bluetooth and wifi lines)" sh -c "$SYS/service list | grep -iE 'bluetooth|wifi' | head -4"
  run "cmd bluetooth_manager get-state" cmd bluetooth_manager get-state
  run "settings adb_enabled, by absolute path" $SYS/settings get global adb_enabled
  run "dumpsys jobscheduler (Termux lines)" sh -c "$SYS/dumpsys jobscheduler | grep -m6 -i termux"
  echo "adb: usb config $(getprop persist.sys.usb.config), state $(getprop sys.usb.state), adbd $(getprop init.svc.adbd)"
  echo "== J. Termux:API calls (each starts a Java process: note the ms)"
  run "wifi connection" sh -c 'termux-wifi-connectioninfo | grep -E "supplicant_state|rssi|link_speed|frequency|ssid_hidden"'
  run "telephony" sh -c 'termux-telephony-deviceinfo | grep -E "\"(data_state|data_activity|network_type|sim_state|phone_type|network_roaming)\""'
  run "notifications (app names only)" sh -c 'termux-notification-list | grep -o "\"packageName\": *\"[^\"]*\"" | sort | uniq -c | sort -nr | head -12'
  echo "== K. why the 15-minute job may be late (Doze, standby bucket, exemptions)"
  run "standby bucket, Termux (10 active, 20 working set, 30 frequent, 40 rare, 45 restricted)" am get-standby-bucket com.termux
  run "standby bucket, Termux:API" am get-standby-bucket com.termux.api
  run "deviceidle deep" cmd deviceidle get deep
  run "deviceidle light" cmd deviceidle get light
  run "battery-optimisation allowlist (Termux lines)" sh -c 'cmd deviceidle whitelist | grep -i termux'
  run "scheduled jobs" termux-job-scheduler -p
  echo "-- last runs of this script (street-steps.log)"; tail -n 14 "$LOG" 2>/dev/null | cut -c1-70
  echo "== end"
  } 2>&1 | sed -E 's/([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}/MAC/g; s/[0-9]{1,3}(\.[0-9]{1,3}){3}/IP/g' | tee "$OUT"
  termux-clipboard-set < "$OUT" 2>/dev/null && echo ">> copied to the clipboard: paste it back (also saved in $OUT)"
  exit 0
fi

# One run at a time. When Android releases held-back jobs it starts 3 or 4 copies in the same second; they fought over
# the step sensor ("no step counter reading") and each woke the phone for nothing. The first one runs, the others
# stop at once (a copy of the same minute adds nothing). A lock older than 3 minutes is left over from a killed run.
LK=~/.street-run.lock
if ! mkdir "$LK" 2>/dev/null; then
  if [ -n "$(find "$LK" -maxdepth 0 -mmin +3 2>/dev/null)" ]; then rmdir "$LK" 2>/dev/null; mkdir "$LK" 2>/dev/null || exit 0
  else log "skipped: another run is in progress"; say "Sync: another run is in progress, try again in a moment"; exit 0; fi
fi
trap 'rmdir "$LK" 2>/dev/null' EXIT

# Output goes to a file, not a $(...) pipe: if termux-sensor hangs, its children could keep a pipe open and
# block the shell forever; -k makes sure it is killed.
TMP=$(mktemp)
timeout -k 2 20 termux-sensor -s "Step Counter" -n 1 > "$TMP" 2>/dev/null < /dev/null
n=$(grep -A2 '"values"' "$TMP" | grep -oE '[0-9]+(\.[0-9]+)?' | head -1 | cut -d. -f1)
rm -f "$TMP"
[ -n "$n" ] && echo "$(date +%s) $n" >> "$Q" || { log "no step counter reading"; say "Sync: no step counter reading"; }

# Battery and phone state: read on every run, queued in $BQ as
#   "time pct plugged temp*10 mA status flags ms x"      ("-" = the phone did not say)
# x is a ";" list of key:value. Every run it carries what the battery call gives for free: v voltage (mV), ca average
# current, cc charge counter (mAh, finer than the percent), cy charge cycles. About once an hour (the Termux:API calls
# start a Java process each, about 1 s) it also carries: w Wi-Fi state and wr its signal (dBm), ds mobile data state,
# da its activity, nt network type, ap apps that show a notification (a foreground service is one; Termux is left out),
# sg mobile signal in dBm (only after `signal on`). Every run, from a system property: gt network type ("Unknown" in
# airplane mode), and lb the experiment label while `exp` is on (then everything is read every run).
# flags: always "-" now. NFC was read from nfc.initialized, which stays true with NFC switched off, so it was wrong and
# is gone. The Android settings (Bluetooth, location, NFC...) are not readable on this phone, see the docs.
# Output goes to files, not pipes, for the same hang reason as the sensor above.
BQ=~/.batt-queue
BT=$(mktemp)
timeout -k 2 10 termux-battery-status > "$BT" 2>/dev/null < /dev/null
pct=$(grep -oE '"percentage": *[0-9]+' "$BT" | grep -oE '[0-9]+$')
grep -qE '"status": *"(CHARGING|FULL)"' "$BT" && plugged=true || plugged=false
tmp=$(grep -oE '"temperature": *-?[0-9.]+' "$BT" | grep -oE -- '-?[0-9.]+$' | awk '{printf "%d", $1 * 10}')
cur=$(grep -oE '"current": *-?[0-9]+' "$BT" | grep -oE -- '-?[0-9]+$' | awk '{printf "%d", $1 / 1000}')
stc=$(grep -oE '"status": *"[A-Z_]+"' "$BT" | grep -oE '"[A-Z_]+"$' | cut -c2)
jn() { grep -oE "\"$1\": *-?[0-9]+" "$BT" | grep -oE -- '-?[0-9]+$' | head -1; }
volt=$(jn voltage); cavg=$(jn current_average); cyc=$(jn cycle)
ccn=$(jn charge_counter | awk '{ if ($1 != "") printf "%d", $1 / 1000 }')
rm -f "$BT"
t0=$(date +%s%N)
gt=$(getprop gsm.network.type 2>/dev/null | tr -c 'A-Za-z0-9,\n' '_' | head -c 24)
x="v:${volt:--};ca:${cavg:--};cc:${ccn:--};cy:${cyc:--};gt:${gt:--}"
EXPF=~/.batt-exp; every=3300; lb=
if [ -e "$EXPF" ]; then
  if [ -n "$(find "$EXPF" -maxdepth 0 -mmin +720 2>/dev/null)" ]; then rm -f "$EXPF"; else every=0; lb=$(cat "$EXPF"); x="$x;lb:$lb"; fi
fi
SLOWF=~/.batt-slow; now=$(date +%s)
if [ $((now - $(cat "$SLOWF" 2>/dev/null || echo 0))) -ge "$every" ]; then
  echo "$now" > "$SLOWF"
  W=$(mktemp)
  timeout -k 2 10 termux-wifi-connectioninfo > "$W" 2>/dev/null < /dev/null
  ws=$(grep -oE '"supplicant_state": *"[A-Z_]+"' "$W" | cut -d'"' -f4); wr=$(grep -oE '"rssi": *-?[0-9]+' "$W" | grep -oE -- '-?[0-9]+$')
  timeout -k 2 10 termux-telephony-deviceinfo > "$W" 2>/dev/null < /dev/null
  ds=$(grep -oE '"data_state": *"[a-z_]+"' "$W" | cut -d'"' -f4); da=$(grep -oE '"data_activity": *"[a-z_]+"' "$W" | cut -d'"' -f4)
  nt=$(grep -oE '"network_type": *"[a-z0-9_]+"' "$W" | cut -d'"' -f4)
  timeout -k 2 10 termux-notification-list > "$W" 2>/dev/null < /dev/null
  ap=$(grep -oE '"packageName": *"[A-Za-z0-9_.]+"' "$W" | cut -d'"' -f4 | grep -v '^com\.termux' | sort -u | head -6 | tr '\n' '+' | sed 's/+$//' | cut -c1-150)
  if [ -e ~/.batt-cell ]; then                # only after `signal on`: needs the Location permission
    timeout -k 2 10 termux-telephony-cellinfo > "$W" 2>/dev/null < /dev/null
    sg=$(tr -d ' \n' < "$W" | sed 's/},{/}\n{/g' | grep '"registered":true' | grep -oE '"dbm":-?[0-9]+' | head -1 | grep -oE -- '-?[0-9]+$')
    x="$x;sg:${sg:--}"
  fi
  rm -f "$W"
  x="$x;w:${ws:--};wr:${wr:--};ds:${ds:--};da:${da:--};nt:${nt:--};ap:${ap:--}"
fi
flags=-
ms=$(( ($(date +%s%N) - t0) / 1000000 ))
if [ -n "$pct" ]; then
  [ "$plugged" = true ] && pl=1 || pl=0
  echo "$(date +%s) $pct $pl ${tmp:--} ${cur:--} ${stc:--} $flags $ms $x" >> "$BQ"
  tail -n 500 "$BQ" > "$BQ.tmp" && mv "$BQ.tmp" "$BQ"          # about five days at one reading per 15 min
fi
[ -s "$Q" ] || { say "Sync: nothing to send"; exit 0; }
tail -n 700 "$Q" > "$Q.tmp" && mv "$Q.tmp" "$Q"        # keep about a week at one sample per 15 min

cnt=$(wc -l < "$Q")
body=$(head -n "$cnt" "$Q" | awk 'BEGIN{printf "{\"samples\":["} {printf "%s[%s,%s]", (NR>1?",":""), $1, $2} END{print "]}"}')
# The queued battery readings go with the upload. The latest one also goes in the old "battery" field, so a
# Pi that has not been updated yet still gets the percentage and the charging flag.
bcnt=$(wc -l < "$BQ" 2>/dev/null || echo 0)
if [ "$bcnt" -gt 0 ]; then
  bs=$(head -n "$bcnt" "$BQ" | awk 'function j(x) { return x == "-" ? "null" : x }
    { printf "%s[%s,%s,%s,%s,%s,\"%s\",\"%s\",%s,\"%s\"]", (NR > 1 ? "," : ""), $1, $2, $3, j($4), j($5), $6, $7, j($8), $9; last = $2; pl = $3 }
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
  cr=$(echo "$r" | grep -oE '"credited": *[0-9]+' | grep -oE '[0-9]+$'); rs=$(echo "$r" | grep -oE '"reset": *[a-z]+' | grep -oE '[a-z]+$')
  say "Synced: $cnt samples sent, ${cr:-0} steps credited$([ "$rs" = true ] && echo ', sitting timer reset')"
else
  log "Pi not reachable, $cnt samples kept"
  say "Pi not reachable, $cnt samples kept. Is Tailscale on?"
fi
# keep the log small
[ "$(wc -c < "$LOG")" -gt 100000 ] && tail -n 200 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"
exit 0
