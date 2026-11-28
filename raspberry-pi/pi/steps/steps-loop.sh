#!/data/data/com.termux/files/usr/bin/bash
# Termux loop: sample the phone's step counter every minute and upload the queue to the Pi, forever.
# The Pi's reply says how long to wait before the next report (normal and "while walking"
# intervals are settings on http://steps.lan) and whether to sound the alarm (last reminder
# level; type, phrase and volume are settings on the page), so this script never needs editing.
# Needs ~/.steps-env with PI=http://192.168.0.250:8097 and TOKEN=...
# Fetched from the Pi: curl -fsS http://192.168.0.250:8097/phone.sh -o ~/steps-loop.sh
# Every step has a timeout (one stuck Termux command must not freeze the loop) and what it does
# is written to ~/steps-loop.log (kept under about 200 KB).
. ~/.steps-env
LOG=~/steps-loop.log
log() { echo "$(date +%H:%M:%S) $*" >> "$LOG"; }

dismiss_timers() {
  # $1 = Clock app package. Dismisses the ringing timers (and clears the stopped ones from the list).
  # Without a package Android asks which Clock app to use, so it is skipped then.
  if [ -z "$1" ]; then log "dismiss skipped: no Clock app set on the page"; return; fi
  timeout 15 am start -p "$1" -a android.intent.action.DISMISS_TIMER >> "$LOG" 2>&1
  log "dismiss timers (app: $1) rc=$?"
}

alarm() {
  # $1 = phrase, $2 = volume in percent of the alarm stream's maximum, $3 = "timer" or "speech",
  # $4 = Clock app package for the timer (empty = the phone's choice)
  # (all three come from the Pi). Both kinds ring on the ALARM volume, so they are heard with the
  # ringer silent; only a Do Not Disturb that blocks alarms mutes them.
  say=${1:-Time to walk}; pct=${2:-50}; mode=${3:-timer}; pk=${4:-}
  mx=$(timeout 10 termux-volume 2>/dev/null | tr -d ' \n' | grep -o '"stream":"alarm","volume":[0-9]*,"max_volume":[0-9]*' | grep -o '[0-9]*$')
  if [ -n "$mx" ]; then
    v=$(( mx * pct / 100 )); [ "$v" -lt 1 ] && v=1
    timeout 10 termux-volume alarm "$v" >/dev/null 2>&1; log "alarm volume $v of $mx rc=$?"
  else
    log "alarm volume: no alarm stream found in termux-volume output"
  fi
  if [ "$mode" = "speech" ]; then
    timeout 5 termux-vibrate -f -d 600 >/dev/null 2>&1 &
    log "speaking: $say"
    timeout 25 termux-tts-speak -s ALARM "$say" >> "$LOG" 2>&1
    log "tts rc=$? (124 = timed out)"
  else
    # Clear the previous timers first so they never pile up (needs the Clock app set on the page).
    if [ -n "$pk" ]; then dismiss_timers "$pk"; sleep 1; fi
    # A 1-second timer in the Clock app, labelled with the phrase. Rings like any timer.
    # Needs Termux to have "Display over other apps" (Android blocks starting it from the background).
    if [ -n "$pk" ]; then
      timeout 15 am start -p "$pk" -a android.intent.action.SET_TIMER --ei android.intent.extra.alarm.LENGTH 1 \
        --es android.intent.extra.alarm.MESSAGE "$say" --ez android.intent.extra.alarm.SKIP_UI true >> "$LOG" 2>&1
    else
      timeout 15 am start -a android.intent.action.SET_TIMER --ei android.intent.extra.alarm.LENGTH 1 \
        --es android.intent.extra.alarm.MESSAGE "$say" --ez android.intent.extra.alarm.SKIP_UI true >> "$LOG" 2>&1
    fi
    log "timer '$say' requested (app: ${pk:-default}) rc=$? (124 = timed out)"
  fi
}

# The loop SAMPLES the counter every 60 s (30 s while a Walk is active; the Pi says so in `sample_s`) and queues
# "time counter" lines in ~/.steps-main-queue (24 h kept), so the Pi gets minute-by-minute data even though it
# only UPLOADS every `next_s` seconds (5 min normally, 30 s during a Walk, 20 s near an alarm level). When the Pi
# cannot be reached the queue just keeps growing and is sent with the next upload.
Q=~/.steps-main-queue
sample_s=60; up_s=300; last_up=0
while true; do
  if [ -f "$LOG" ] && [ "$(wc -c < "$LOG")" -gt 200000 ]; then tail -n 300 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"; fi
  out=$(timeout 20 termux-sensor -s "Step Counter" -n 1 2>/dev/null)
  n=$(printf '%s' "$out" | grep -A2 '"values"' | grep -oE '[0-9]+(\.[0-9]+)?' | head -1 | cut -d. -f1)
  now=$(date +%s)
  if [ -n "$n" ]; then
    echo "$now $n" >> "$Q"
    tail -n 2900 "$Q" > "$Q.tmp" && mv "$Q.tmp" "$Q"
  else
    log "no step counter value (termux-sensor gave: $out)"
  fi
  if [ -s "$Q" ] && [ $((now - last_up)) -ge "$up_s" ]; then
    cnt=$(wc -l < "$Q"); [ "$cnt" -gt 1500 ] && cnt=1500     # the Pi takes at most 2000 rows per upload; the rest goes next time
    body=$(head -n "$cnt" "$Q" | awk 'BEGIN{printf "{\"samples\":["} {printf "%s[%s,%s]", (NR>1?",":""), $1, $2} END{print "]}"}')
    if reply=$(curl -fsS -m 15 --connect-timeout 4 -X POST -H "X-Token: $TOKEN" -H "Content-Type: application/json" \
               -d "$body" "$PI/steps/batch?device=main" 2>&1); then
      tail -n +$((cnt + 1)) "$Q" > "$Q.tmp"; mv "$Q.tmp" "$Q"      # sent: drop exactly what was sent
      last_up=$now
      log "sent $cnt samples (last $n) reply=$reply"
      w=$(printf '%s' "$reply" | grep -oE '"next_s": *[0-9]+' | grep -oE '[0-9]+$')
      [ -n "$w" ] && up_s=$w
      w=$(printf '%s' "$reply" | grep -oE '"sample_s": *[0-9]+' | grep -oE '[0-9]+$')
      [ -n "$w" ] && sample_s=$w
      pk=$(printf '%s' "$reply" | grep -oE '"pkg": *"[^"]*"' | sed 's/^"pkg": *"//; s/"$//')
      if printf '%s' "$reply" | grep -qE '"alarm": *1'; then
        say=$(printf '%s' "$reply" | grep -oE '"say": *"[^"]*"' | sed 's/^"say": *"//; s/"$//')
        pct=$(printf '%s' "$reply" | grep -oE '"vol": *[0-9]+' | grep -oE '[0-9]+$')
        mode=$(printf '%s' "$reply" | grep -oE '"mode": *"[a-z]+"' | grep -oE '[a-z]+"$' | tr -d '"')
        alarm "$say" "$pct" "$mode" "$pk"
      elif printf '%s' "$reply" | grep -qE '"dismiss": *1'; then
        dismiss_timers "$pk"
      fi
    else
      log "Pi not reachable, $cnt samples kept: $reply"
    fi
  fi
  if [ -s "$Q" ] && [ $((now - last_up)) -lt "$up_s" ]; then
    # no upload this round: a cheap look at the Pi's pace, so a Walk (fast mode) is noticed within a minute
    r=$(curl -fsS -m 6 --connect-timeout 3 -H "X-Token: $TOKEN" "$PI/steps/plan" 2>/dev/null)
    w=$(printf '%s' "$r" | grep -oE '"next_s": *[0-9]+' | grep -oE '[0-9]+$'); [ -n "$w" ] && up_s=$w
    w=$(printf '%s' "$r" | grep -oE '"sample_s": *[0-9]+' | grep -oE '[0-9]+$'); [ -n "$w" ] && sample_s=$w
  fi
  sleep "$sample_s"
done
