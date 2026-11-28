#!/data/data/com.termux/files/usr/bin/bash
# Main phone (Termux): keep Gadgetbridge's copy of the watch's data fresh and send the per-minute step rows to the Pi.
# The Pi's reply says how often to do it, so this script never needs editing: every 5 min normally, and while the
# Walk button is active it asks the watch every 8 s and uploads every 30 s (settings on http://steps.lan).
# Needs: pkg install sqlite curl; Gadgetbridge with the Intent API on and the automatic export set to
# Download/Gadgetbridge.db (see gadgetbridge/README.md); ~/.steps-env with PI=http://192.168.0.250:8097 and TOKEN=...
# Fetched from the Pi: curl -fsS http://192.168.0.250:8097/watch.sh -o ~/watch-loop.sh
# Do not run it together with gadgetbridge/phone/gb-sync-report.sh: both ask the watch for data.
. ~/.steps-env
PKG=nodomain.freeyourgadget.gadgetbridge
DB=~/storage/shared/Download/Gadgetbridge.db
LOG=~/watch-loop.log
log() { echo "$(date +%m-%d\ %H:%M:%S) $*" >> "$LOG"; }

sync_s=300; up_s=300; since=0; last_up=0
while true; do
  start=$(date +%s)
  [ -f "$LOG" ] && [ "$(wc -c < "$LOG")" -gt 100000 ] && { tail -n 200 "$LOG" > "$LOG.tmp"; mv "$LOG.tmp" "$LOG"; }
  # 1. ask Gadgetbridge to fetch the activity data from the watch (0x00000001 = activity; without it nothing happens)
  timeout 15 am broadcast -a "$PKG.command.ACTIVITY_SYNC" -e dataTypesHex 0x00000001 "$PKG" >/dev/null 2>&1
  # 2. when an upload is due: export the database, read the rows the Pi does not have yet, send them
  if [ $((start - last_up)) -ge "$up_s" ]; then
    if [ "$sync_s" -gt 20 ]; then sleep 15; else sleep 4; fi          # time for the data to arrive from the watch
    timeout 15 am broadcast -a "$PKG.command.TRIGGER_EXPORT" "$PKG" >/dev/null 2>&1
    sleep 2
    if [ "$since" -eq 0 ]; then
      r=$(curl -fsS -m 10 --connect-timeout 4 -H "X-Token: $TOKEN" "$PI/steps/watch" 2>&1) \
        && since=$(printf '%s' "$r" | grep -oE '"since": *[0-9]+' | grep -oE '[0-9]+$')
      [ -z "$since" ] && since=0
    fi
    if [ ! -f "$DB" ]; then
      log "no database at $DB (set Gadgetbridge's automatic export)"
    elif [ "$since" -gt 0 ]; then
      rows=$(sqlite3 -readonly -separator ',' "$DB" \
        "select TIMESTAMP, STEPS from HUAWEI_ACTIVITY_SAMPLE where SOURCE=11 and STEPS>0 and TIMESTAMP>=$since order by TIMESTAMP" 2>>"$LOG" \
        | awk -F, 'NF==2 {printf "%s[%s,%s]", (n++?",":""), $1, $2}')
      through=$(sqlite3 -readonly "$DB" "select coalesce(max(TIMESTAMP),0) from HUAWEI_ACTIVITY_SAMPLE" 2>>"$LOG")
      if r=$(curl -fsS -m 15 --connect-timeout 4 -X POST -H "X-Token: $TOKEN" -H "Content-Type: application/json" \
             -d "{\"rows\":[$rows],\"through\":${through:-0}}" "$PI/steps/watch" 2>&1); then
        last_up=$(date +%s)
        log "sent rows since $since (data through ${through:-0}): $r"
        w=$(printf '%s' "$r" | grep -oE '"next_s": *[0-9]+' | grep -oE '[0-9]+$'); [ -n "$w" ] && up_s=$w
        w=$(printf '%s' "$r" | grep -oE '"sync_s": *[0-9]+' | grep -oE '[0-9]+$'); [ -n "$w" ] && sync_s=$w
        w=$(printf '%s' "$r" | grep -oE '"since": *[0-9]+' | grep -oE '[0-9]+$'); [ -n "$w" ] && since=$w
      else
        log "Pi not reachable, rows kept in Gadgetbridge's database: $r"
        since=0                    # ask the Pi again next time
      fi
    fi
  fi
  # wait for the next cycle, in slices of 30 s, looking at the Pi's plan each time so a Walk is noticed quickly
  while :; do
    left=$(( sync_s - ($(date +%s) - start) ))
    [ "$left" -le 0 ] && break
    sleep $(( left < 30 ? left : 30 ))
    [ $(( sync_s - ($(date +%s) - start) )) -le 0 ] && break
    r=$(curl -fsS -m 6 --connect-timeout 3 -H "X-Token: $TOKEN" "$PI/steps/watch" 2>/dev/null) || continue
    w=$(printf '%s' "$r" | grep -oE '"next_s": *[0-9]+' | grep -oE '[0-9]+$'); [ -n "$w" ] && up_s=$w
    w=$(printf '%s' "$r" | grep -oE '"sync_s": *[0-9]+' | grep -oE '[0-9]+$'); [ -n "$w" ] && sync_s=$w
  done
done
