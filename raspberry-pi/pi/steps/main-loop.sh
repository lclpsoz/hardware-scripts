#!/data/data/com.termux/files/usr/bin/bash
# Main phone (Termux): ONE loop for the step counter, the watch (Gadgetbridge) and a battery log. Replaces
# steps-loop.sh and watch-loop.sh, which woke the phone on their own clocks (about 250 wake-ups an hour).
#
# Each round does every job that is due (within 5 s), so the phone wakes once for all of them:
#   sample   the step counter (termux-sensor), queued in ~/.steps-main-queue (same file as steps-loop.sh)
#   battery  one termux-battery-status reading, queued in ~/.main-batt-queue
#   upload   both queues to POST /steps/batch?device=main; the reply carries the plan and the alarms, as before
#   sync     ask Gadgetbridge to fetch from the watch; the watch upload follows (export, read rows, POST /steps/watch)
# Then it waits for the next job with ONE held request, GET /steps/plan?wait=N&sig=..., which the Pi answers early
# when the plan changes (a Walk, an alarm level coming near, the experiment's next hour). No polling.
#
# All intervals come from the Pi (settings on http://steps.lan), so this script never needs editing. From 2026-12-01
# the day pace is slow (upload and watch every 20 min, step counter every 5 min, no wake-lock) and quiet hours are off
# (no jobs but a battery reading every 30 min); a Walk, a run or an alarm level coming near is fast and holds the
# wake-lock. Each battery reading carries the pace's label (day, night, an experiment variant), so /api/exp compares
# the drain. See raspberry-pi/12-sedentary-reminders.md, "Main phone battery".
#
# Away from the Pi (from 2026-12-06): samples and readings queue (about 10 days); after 2 minutes without an answer the
# wake-lock is let go and the retries back off (5 s up to 2 min). When the Pi answers again ("back in reach", also in
# quiet hours) or the scheduler job below finds old samples waiting, everything is sent at once and the watch is synced.
# A Termux job (installed below, ids 41 and 42, every 15 min, one of them on Wi-Fi only) runs `main-loop.sh kick`: it
# starts the loop if it is not running (a dead battery, a killed Termux) and asks a running one to flush old samples.
#
# Install (stops the two old loops and moves their Termux:Boot entries to ~/.termux/boot-old):
#   curl -fsS http://192.168.0.250:8097/main.sh -o ~/main-loop.sh && bash ~/main-loop.sh install
# Back to the old loops: bash ~/main-loop.sh undo
# Home-screen button for `sync`: bash ~/main-loop.sh widget (install does it too), then add the Termux:Widget widget.
# Needs: pkg install sqlite curl termux-api; ~/.steps-env with PI=http://192.168.0.250:8097 and TOKEN=...
# Every Termux command has a timeout and writes to files, not pipes (a hung Termux:API call cannot freeze the loop).
. ~/.steps-env
PKG=nodomain.freeyourgadget.gadgetbridge
DB=~/storage/shared/Download/Gadgetbridge.db
LOG=~/main-loop.log
Q=~/.steps-main-queue
BQ=~/.main-batt-queue
TMPF=${TMPDIR:-/data/data/com.termux/files/usr/tmp}/main-loop.$$
FLUSHF=~/.main-loop.flush        # `kick` creates it to ask the running loop to send its queues now
KICKS=~/main-loop-kick.sh        # what the scheduler jobs run
LK=~/.main-loop.lock            # a folder: mkdir is atomic, so two copies starting together cannot both run
stop_all() {     # every running copy of this loop, and Termux:API calls left hanging by one (a stuck spoken alarm was seen)
  pkill -f 'bash .*main-loop\.sh$'; pkill -f 'termux-tts-speak'; pkill -f 'termux-sensor -s Step Counter -d [0-9]+$'; pkill -f 'libexec/termux-api'; pkill -f '^termux-api Sensor' 2>/dev/null
  timeout -k 1 8 termux-sensor -c > /dev/null 2>&1 < /dev/null   # end Termux:API's sensor stream too (see keeper_kill)
  rm -rf "$LK" ~/.main-loop.pid
}
log() { local ts; printf -v ts '%(%m-%d %H:%M:%S)T' -1; echo "$ts $*" >> "$LOG"; }

sched_jobs() {        # the two scheduler jobs that run `kick`. Registered at every boot too: after the restart of 2026-12-06 13:07
  # both were gone (persisted or not), so the loop, killed after boot, had nothing to start it again.
  printf '#!/data/data/com.termux/files/usr/bin/bash\nexec bash ~/main-loop.sh kick\n' > "$KICKS"; chmod +x "$KICKS"
  termux-job-scheduler --cancel --job-id 41 >/dev/null 2>&1; termux-job-scheduler --cancel --job-id 42 >/dev/null 2>&1
  termux-job-scheduler --job-id 41 --script "$KICKS" --period-ms 900000 --network any --persisted true
  termux-job-scheduler --job-id 42 --script "$KICKS" --period-ms 900000 --network unmetered --persisted true
}
if [ "$1" = jobs ]; then sched_jobs > /dev/null 2>&1; log "boot: scheduler jobs 41 and 42 registered"; exit 0; fi

widget() {     # a home-screen button for `sync` (Termux:Widget lists the scripts in ~/.shortcuts). The terminal waits for a
  # key at the end, so the result can be read before it closes.
  mkdir -p ~/.shortcuts && chmod 700 ~/.shortcuts
  printf '#!/data/data/com.termux/files/usr/bin/bash\nbash ~/main-loop.sh sync\nread -rsn1 -p "-- any key closes --"\n' > ~/.shortcuts/"Sync steps"
  chmod +x ~/.shortcuts/"Sync steps"
  # its icon (Termux:Widget's 1x1 shortcut; the list widget always shows Termux's): the steps.lan staircase with sync
  # arrows, 192 px. Source: raspberry-pi/phone/shortcut-icons/sync-steps.svg. Android keeps a pinned shortcut's icon, so
  # a new icon shows only after the shortcut is removed and added again.
  mkdir -p ~/.shortcuts/icons && chmod 700 ~/.shortcuts/icons      # Termux:Widget wants the icons private and not executable
  base64 -d > ~/.shortcuts/icons/"Sync steps.png" <<< "iVBORw0KGgoAAAANSUhEUgAAAMAAAADACAMAAABlApw1AAAAOVBMVEUAAACtFFesFFeyH1+3LmnJVYbZfKLmk7PQbZfDRXv2uc7qor7APnXsydi+RHnblLPeo73+/v7x1+LyKO7SAAAAAXRSTlMAQObYZgAABNtJREFUeNrt3et2oyAQAGApA6LW6/s/7CabbYKGy4BEmC7zY/f0JE3mk+GipLFpEMHYF8sSTYJguYN08ucMrKQgnn44gZUYxNMPELByg3j6KAErPajn7xEwRlvAGG0BY7QFjNEWMEZbwIgDGCMuYMQFjNEWsArIK/A+l1MGcBCylWYCCKU6nl3geA50qu3vIUyPiuH+UPtdKOB26B/J2wDi+SDPKrDWTa8FGJ7zeoLiRQGedfOK1pAhaI/nFLzXzdC/hTL8dqc/QfICAG9184qOuVsgUxvsAWBJ/haDKTveehvpEsHzBzlaAa3xtzt/K10AeP2grPmbZwFtHH0oITMApBVgS60bcnfk3SDEO0svaK2ZwZC5iA6jKBeDCeDon7ue317fBG+zmLGOhGu1NCCfeBHg0DHdXeBtLIpvAj7Ny+M1lsf/y/NFZ+V4/+bLPbhj0hIJmgCW1RGbfXhoPGM7ZorSzZFNMI2rO2aOBcjQCjqsKaLmAt6vvpBIAGDXETZ11IJCefNfN8ABtHqWP7OC9FfwuRpCNMC6KhxA6rPSv1nB3zH1XhBRQ7AhADMKoGXy91CCwi1xxKlxCBD5rz3HAOCtmEFgDimc6gQ4AKoFush1jd5yHwLgSkjE1rI604tRAIECqICxM40cC1g4CiBjD2T3YcAILBAgA3P4LMD+olaAygjYDuG64lEioJ9gHxx/PlBECfUnTmhk7HDelQfIN4yeASSYyAaeExC7lGAplxJnAKGLMoC335NZAcfltL/yJSRfTp8B6Cc0/k7w4N4vepw8oUkIECE19K9wBvF97pQyJSDoAoMIvwTzcYBeDN5cJHIr51KAwDcBDMEX8S4A6Fl5sukCLwNfA9jt0yjk7PuahiE/AH253HgZuADA/sAK3BVRrdEgO2B/ZEXQIHpvhPAPTiQGHDqn9XTOuqnZdpkBh/HdsrnAHdvikBlwyM0sAPuucp8bcEyuC+gCZjEHV4jkgGM3CKigQb5dDeaiHzdnpAfsj6/xw0KGdcTQim9uaM41LJIAdgKJWUe0qjNewIFxzQLQMxS+QbS91Y1ltOWhxz8ZgD0/OGGqIP3c01Q3r5ZcswF+PnVgXN/w4Vk37jeYMwLuW2S34uCWPuKoGw06ZgU4caglD2oDMg8AyYwAzNQBijhgA+KAoAoqELBw0oBtDjyfuxowOqOfp9A3uBiwAXdFxBtcDUj+ucwKqIAKqIAKqIAKqIAKqIAKqIAK+K0AXjyAw+QKUTiAqz7owk9pgCl0/6gwQPj+XWGA8O2jsgDTRhwQsX9XARVwEjBSB8yMNmDriAPSN8C1gIWTBmwf+eaShIDHN0Es5n+XWX3mq2PSAbaJ5YgKqIAKqICfqIBaQhVQARVQARVQJ7I6E1dABbzi/sXqrujLBsAcuH9RGGAK3v8qCxCxf1cWIOLKc1GAmD99KQoQ8QeEZQHk/wgA6iWUCdCk6sQ9LwkQMYwKVhQgeCKbs92EwzYV99n375CAJsFiblS57gbkvA+Qbzn9EyLfzYwY2TthafmTFlAHNL8E0FRA5vzJCqgDftNdEenfWLOhnj/9e7OSE/y++xPTElC/Rzf1u6RTv09944gv4vlTaIPGF9TzL1zQNKQFDTao518moQkM4umXRWiio4Dkv06kX4DBm94f74qymW1sa8IAAAAASUVORK5CYII="
  chmod 600 ~/.shortcuts/icons/"Sync steps.png"
}
if [ "$1" = widget ]; then widget; echo "added ~/.shortcuts/Sync steps and its icon: add it with Termux:Widget's 1x1 shortcut (the list widget shows no icons)"; exit 0; fi

# `steps` and `sync` are for checking by hand. Never use `termux-sensor` by hand while the loop runs: Termux:API has one
# listener for every call, a second call takes the step keeper's sensor and switches it off when it ends.
if [ "$1" = steps ]; then        # what the phone counts now (the keeper's file, no sensor call) and the Pi's day, with times
  ts() { printf '%(%m-%d %H:%M:%S)T' "${1:--1}"; }
  echo "== $(ts) (phone time)"
  if pgrep -f 'termux-sensor -s Step Counter -d [0-9]+$' > /dev/null; then echo "step keeper: running"; else echo "step keeper: NOT running (bash ~/main-loop.sh sync starts the loop if it is down)"; fi
  if read -r v c b m 2>/dev/null < ~/.main-loop.steps && [[ $v =~ ^[0-9]+$ ]]; then
    [[ $m =~ ^[1-9][0-9]*$ ]] || m=$(stat -c %Y ~/.main-loop.steps 2>/dev/null || echo "$EPOCHSECONDS")
    echo "step counter: $v, last change at $(ts "$m") ($(( EPOCHSECONDS - m )) s ago; counts from the phone's last restart; ${c:-?} changes and ${b:-?} sensor blocks since the keeper started)"
  else echo "step counter: no value yet (none comes until the first step after the keeper started)"; fi
  if r=$(curl -fsS -m 8 --connect-timeout 4 -H "X-Token: $TOKEN" "$PI/status" 2>&1); then
    a=; [[ $r =~ \"last_sample_age_s\":\ *([0-9]+) ]] && a=${BASH_REMATCH[1]}
    n=; [[ $r =~ \"steps\":\ *([0-9]+) ]] && n=${BASH_REMATCH[1]}
    t=${r#*\"sources_today\": \{}; echo "Pi today at $(ts): ${t%%\}*}"
    [ -n "$a" ] && echo "Pi's last sample from this phone: ${n:-?} at $(ts $(( EPOCHSECONDS - a ))) ($a s ago)"
  else echo "Pi not reachable at $(ts): ${r:0:100}"; fi
  exit 0
fi
if [ "$1" = sync ]; then         # ask the running loop to send everything now (a fresh step sample included) and show it
  printf '== %(%m-%d %H:%M:%S)T sync asked\n' -1
  op=$(cat "$LK/pid" 2>/dev/null)
  if ! { [ -n "$op" ] && kill -0 "$op" 2>/dev/null; }; then echo "main-loop was not running: starting it"; rm -rf "$LK"; nohup bash ~/main-loop.sh > /dev/null 2>&1 & sleep 3; fi
  n=$(wc -l < "$LOG" 2>/dev/null || echo 0); : > "$FLUSHF"; echo "sending (up to 45 s)..."
  for i in $(seq 60); do sleep 1; tail -n +$(( n + 1 )) "$LOG" 2>/dev/null | grep -qE " sent [0-9]+ samples|Pi not reachable" && break; done
  tail -n +$(( n + 1 )) "$LOG" | grep -E "flush|sent|watch: |not reachable" | tail -n 4     # log lines carry their time
  exec bash ~/main-loop.sh steps
fi

if [ "$1" = install ]; then
  mkdir -p ~/.termux/boot ~/.termux/boot-old
  for f in ~/.termux/boot/*; do
    [ -f "$f" ] && [ "$(basename "$f")" != main-loop ] || continue
    if grep -qE 'steps-loop\.sh|watch-loop\.sh' "$f"; then
      echo "== moving $f to ~/.termux/boot-old/ (it started an old loop). It held:"; cat "$f"
      mv "$f" ~/.termux/boot-old/
    fi
  done
  # no termux-wake-lock here (from 2026-12-02): the loop takes and drops the lock itself, only for the fast modes
  printf '#!/data/data/com.termux/files/usr/bin/sh\nbash ~/main-loop.sh jobs\nnohup bash ~/main-loop.sh >/dev/null 2>&1 &\n' > ~/.termux/boot/main-loop
  chmod +x ~/.termux/boot/main-loop
  pkill -f 'steps-loop\.sh'; pkill -f 'watch-loop\.sh'
  stop_all
  sleep 1
  termux-wake-unlock   # a lock left from before (one unlock always releases Termux's lock); the loop takes its own when needed
  nohup bash ~/main-loop.sh >/dev/null 2>&1 &
  # the street phone's trick: Android's job scheduler starts a small script every 15 min (id 41, any network) and soon
  # after the phone joins Wi-Fi (id 42). Only these two ids are touched.
  sched_jobs
  widget
  echo "main-loop started; it starts on boot too, and Android's job scheduler restarts it if it dies. Watch it: tail -f ~/main-loop.log"
  exit 0
fi
if [ "$1" = undo ]; then
  stop_all; rm -f ~/.termux/boot/main-loop "$KICKS" ~/.shortcuts/"Sync steps" ~/.shortcuts/icons/"Sync steps.png"
  termux-job-scheduler --cancel --job-id 41 >/dev/null 2>&1; termux-job-scheduler --cancel --job-id 42 >/dev/null 2>&1
  for f in ~/.termux/boot-old/*; do [ -f "$f" ] && mv "$f" ~/.termux/boot/ && echo "restored $(basename "$f")"; done
  termux-wake-lock
  for s in steps-loop.sh watch-loop.sh; do [ -f ~/"$s" ] && nohup bash ~/"$s" >/dev/null 2>&1 & done
  echo "old loops started again"
  exit 0
fi

if [ "$1" = kick ]; then       # run by the scheduler jobs, never by hand
  op=$(cat "$LK/pid" 2>/dev/null)
  if [ -n "$op" ] && kill -0 "$op" 2>/dev/null && grep -q main-loop "/proc/$op/cmdline" 2>/dev/null; then
    # running: ask for a flush when step samples have waited 25 min or more (a normal upload leaves none that old), so the
    # night's empty queue and the slow day pace cost nothing
    [ -s "$Q" ] && read -r qt _ < "$Q" && [[ $qt =~ ^[0-9]+$ ]] && [ $(( EPOCHSECONDS - qt )) -ge 1500 ] \
      && curl -fsS -m 6 --connect-timeout 3 -H "X-Token: $TOKEN" "$PI/steps/plan?wait=0&sig=kick" > /dev/null 2>&1 && : > "$FLUSHF"
    exit 0
  fi
  rm -rf "$LK"
  log "kick: the loop was not running, starting it"
  nohup bash ~/main-loop.sh >/dev/null 2>&1 &
  exit 0
fi

# One copy only (Termux:Boot plus a manual start would make two; on 2026-11-30 a second copy was found running).
if ! mkdir "$LK" 2>/dev/null; then
  op=$(cat "$LK/pid" 2>/dev/null)
  if [ -n "$op" ] && kill -0 "$op" 2>/dev/null && grep -q main-loop "/proc/$op/cmdline" 2>/dev/null; then
    echo "main-loop already runs (pid $op)"; exit 0
  fi
  rm -rf "$LK"; mkdir "$LK" 2>/dev/null || { echo "another copy is starting"; exit 0; }   # left over from a killed copy
fi
echo $$ > "$LK/pid"
trap 'rm -f "$TMPF" "$TMPF.wg"; keeper_kill; [ "$(cat "$LK/pid" 2>/dev/null)" = $$ ] && rm -rf "$LK"' EXIT

# ---- reading the Pi's JSON without starting a process: pn = number, pt = text, into the variable named by $3
pn() { local re="\"$2\": *(-?[0-9]+)"; [[ $1 =~ $re ]] && printf -v "$3" '%s' "${BASH_REMATCH[1]}"; }
pt() { local re="\"$2\": *\"([^\"]*)\""; [[ $1 =~ $re ]] && printf -v "$3" '%s' "${BASH_REMATCH[1]}"; }

defaults() {      # the slow day pace until the Pi says otherwise, and when it has not answered for an hour (away from home:
  # uploads queue, the watch data stays in Gadgetbridge's database until the next upload at home)
  up_s=1200; sample_s=300; sync_s=1200; batt_s=600; poll_s=0; want_lock=0; newlabel=; keep=1
}
defaults
label=; have_lock=; sig=; since=0; plan_at=0; syncs=; sl=0; nw=0; fallback=1   # 1: the defaults are in force already
gbdead=0; gbold=0; last_heal=0; HEALS=; healrec=     # Gadgetbridge watchdog (heal_gb)
down=0; down_since=0; bo=5; flush=0; elock=0; AWAY_LOCK_S=${AWAY_LOCK_S:-120}     # the Pi out of reach: first failure, back-off, flush request
# ---- day instrumentation, sent with each battery reading: na = Termux:API calls since the last reading (the Termux:API
# app's CPU, about 92 % of what Android charges to Termux, grows with them), lh = seconds the wake-lock was held,
# gm = the watch's address was found in Gadgetbridge's export (1/0, for the connect step; the address is never sent)
NA=0; LH=0; lock_since=0; GM=-

# ---- CPU per job, sent with each battery reading as cj (sample, battery, upload, sync, watch, wait; 1/100 s).
# /proc/$$/stat holds this shell's time plus that of every command it waited for (curl, sqlite3, the termux-* and am
# clients); reading it starts no process. The Termux:API app's own CPU cannot be read: on the owner's phone it runs
# as another Android user, so Termux cannot see its /proc entry (checked 2026-11-30).
CJ=(0 0 0 0 0 0)
# ---- Termux:API health, sent with each battery reading (all from shell built-ins, no extra process or wake-up):
# tm = longest step-counter call (ms), longest Gadgetbridge `am` call (ms), calls stopped by their timeout, watch
# exports not finished when the database was read; lo = Termux:API calls still alive when no call should be running
# (a hung spoken alarm stayed for hours on 2026-11-30); ap = the Termux:API app's pid and CPU ticks if this phone
# lets Termux see it (probably not: it seems to run as another Android user), else "-".
TM=(0 0 0 0); MARK=~/.main-loop.export-mark; LO=0; AP=-
tcall() {         # run a command, keep its duration in TMS (ms) and count it if its timeout stopped it
  local a=${EPOCHREALTIME//[.,]/} rc
  "$@"; rc=$?
  TMS=$(( (${EPOCHREALTIME//[.,]/} - a) / 1000 ))
  { [ "$rc" -eq 124 ] || [ "$rc" -eq 137 ]; } && TM[2]=$(( TM[2] + 1 ))
  return "$rc"
}
procs() {         # LO and AP from /proc (only this Android user's processes are visible). read reports a failure
  local p c f n=0 # at the end of cmdline, which has no newline, so only the text it got is checked
  AP=-
  for p in /proc/[0-9]*; do
    c=; read -r c 2>/dev/null < "$p/cmdline"; [ -n "$c" ] || continue
    case $c in
      com.termux.api*) read -r -a f 2>/dev/null < "$p/stat" && AP="${p#/proc/},$(( f[13] + f[14] ))" ;;
      *"Step Counter"*) ;;                                                  # the step keeper (or a window read) is meant to run
      *termux-api*|*termux-sensor*|*termux-tts*|*termux-battery*|*termux-volume*) n=$(( n + 1 )) ;;
    esac
  done
  LO=$n
}
cpu() { local f; read -r -a f < /proc/$$/stat; ticks=$(( f[13] + f[14] + f[15] + f[16] )); }
job() { local _ji=$1 _ja _jr; shift; cpu; _ja=$ticks; "$@"; _jr=$?; cpu; CJ[_ji]=$(( CJ[_ji] + ticks - _ja )); return "$_jr"; }   # _-names: the jobs see these (bash scoping)
last_samp=0; last_batt=0; last_up=0
# ---- the step keeper (from 2026-12-06). Android's step counter counts only while some app listens to it. On the street
# phone Samsung's context engine asks for its pedometer and a system listener (FaultDetector) holds the step counter all
# day (seen with `adb shell dumpsys sensorservice`, 12-06); on this phone (A35) that engine is switched off by Samsung and
# the shell cannot switch it on, so nothing listened and reads every 20 min returned the same number for hours (2402 from
# 08:44 to 12:19 on 12-06). So the loop holds that one listener itself, like the street phone's system does: one
# long-lived `termux-sensor` (no wake-lock: events wait in the sensor hub while the phone sleeps and arrive when it wakes),
# a bash reader writes "value changes" to $KP when the value changes, and sample() reads that file with no Termux:API call.
# The Pi sets keep=0 at night, and rk=<id> asks for one restart (it saw no main steps for hours while the watch walked).
# Nothing else may call termux-sensor while it runs: Termux:API has one listener for all calls, and a second call
# replaces the keeper's sensor (SensorAPI.java, clearSensorValues).
KP=~/.main-loop.steps; LASTN=~/.main-loop.lastn; KD=2000; KPID=0; KPSTART=0; KPOFF=0; keep=1; rk=0; rk_done=-1; KFAST=0; KR=0; KC0=-1
KB0=-1; KBL=0; KBT=0; KDEAF=1800   # blocks: count at the last reading, at the last deaf check and when it last moved
keeper_reader() { # termux-sensor on stdin: Termux:API writes the whole readout every KD ms of awake time, a block that
  # starts with a line "{" ("{}" before the first value), also when the value is the same. After each block $KP gets
  # "value changes blocks time-of-last-change" (builtins only; awk would wait for a full buffer on a pipe and see
  # nothing). The block count shows the listener is alive: the deaf keepers of 12-06 got no output at all.
  local l f=0 v=-1 c=0 b=0 tv=0
  read -r v _ _ tv 2>/dev/null < "$KP"; [[ $v =~ ^[0-9]+$ ]] || v=-1; [[ $tv =~ ^[0-9]+$ ]] || tv=0
  while read -r l; do
    if [ "$l" = '{' ] || [ "$l" = '{}' ]; then
      b=$(( b + 1 )); printf '%s %s %s %s\n' "$v" "$c" "$b" "$tv" > "$KP"
    elif [[ $l == *'"values"'* ]]; then f=1
    elif [ "$f" = 1 ] && [[ $l =~ ([0-9]+) ]]; then
      f=0; [ "${BASH_REMATCH[1]}" = "$v" ] && continue
      v=${BASH_REMATCH[1]}; c=$(( c + 1 )); tv=$EPOCHSECONDS; printf '%s %s %s %s\n' "$v" "$c" "$b" "$tv" > "$KP"
    fi
  done
}
keeper_deaf() {   # 0 = alive but deaf: no block from termux-sensor for KDEAF s. A working keeper gets one every KD ms of
  # awake time, and the loop alone keeps the phone awake for some of every held request; the deaf keepers of 12-06 were
  # found by the Pi's flat-counter check only 3-6 h later
  local b=
  read -r _ _ b _ 2>/dev/null < "$KP"
  if [[ $b =~ ^[0-9]+$ ]] && [ "$b" != "$KBL" ]; then KBL=$b; KBT=$EPOCHSECONDS; return 1; fi
  [ $(( EPOCHSECONDS - KBT )) -ge "$KDEAF" ]
}
keeper_kill() {   # also any keeper left by a killed loop. Then Termux's own cleanup: killing the client does not end the
  # stream inside Termux:API, and while that old stream exists a new keeper gets no output at all (SensorAPI.java makes a
  # new writer only when none exists; seen 12-06 14:17 and 14:24: step events arrived, the keeper heard nothing)
  pkill -f 'termux-sensor -s Step Counter -d [0-9]+$' 2>/dev/null; pkill -f 'termux-api Sensor.*Step Counter' 2>/dev/null
  timeout -k 1 8 termux-sensor -c > /dev/null 2>&1 < /dev/null
  [ "$KPID" -gt 0 ] && kill "$KPID" 2>/dev/null; KPID=0; KC0=-1; KB0=-1   # $KP stays: the counter only goes up (until a phone
  # restart), so its last value is right until the new keeper hears a step (a sync right after a reinstall sent an older one)
}
keeper_alive() { [ "$KPID" -gt 0 ] && kill -0 "$KPID" 2>/dev/null; }
keeper_ctl() {
  if [ "$plan_at" -gt 0 ] && [ "$rk" != "$rk_done" ]; then   # the Pi asks for a restart: each id once, the first plan only notes it
    [ "$rk_done" != -1 ] && [ "$rk" -gt 0 ] && keeper_alive && { keeper_kill; log "step keeper restarted: the Pi saw no steps from this phone for hours"; KR=$(( KR + 1 )); }
    rk_done=$rk
  fi
  if [ "$keep" = 1 ] && [ "$EPOCHSECONDS" -ge "$KPOFF" ]; then
    if keeper_alive; then
      keeper_deaf || return
      log "step keeper deaf: no output from termux-sensor for $(( (EPOCHSECONDS - KBT) / 60 )) min, restarting it"; KR=$(( KR + 1 ))
    elif [ "$KPID" -gt 0 ]; then
      KR=$(( KR + 1 ))
      if [ $(( EPOCHSECONDS - KPSTART )) -lt 120 ]; then KFAST=$(( KFAST + 1 )); else KFAST=0; fi
      log "step keeper died after $(( EPOCHSECONDS - KPSTART )) s"
      if [ "$KFAST" -ge 3 ]; then KFAST=0; KPOFF=$(( EPOCHSECONDS + 3600 )); keeper_kill; log "step keeper died 3 times within 2 min of starting: single reads for an hour"; return; fi
    fi
    keeper_kill
    local v= tv=      # the new keeper's counts start at 0, so the readings never take the old one's for its own
    read -r v _ _ tv 2>/dev/null < "$KP" && [[ $v =~ ^[0-9]+$ ]] && printf '%s 0 0 %s\n' "$v" "${tv:-0}" > "$KP"
    ( termux-sensor -s "Step Counter" -d "$KD" 2>/dev/null < /dev/null | keeper_reader ) > /dev/null 2>&1 &
    KPID=$!; KPSTART=$EPOCHSECONDS; KBL=0; KBT=$EPOCHSECONDS; log "step keeper started (pid $KPID)"
  elif keeper_alive || [ "$KPID" -gt 0 ]; then
    # its newest value goes to the Pi first (a file read and one upload): the night plan has no sample or upload, so the
    # evening's last steps waited in $KP for the morning and went into the 07:00 minute (a gap over an hour)
    keeper_alive && { job 0 sample; last_samp=$EPOCHSECONDS; job 2 upload; last_up=$EPOCHSECONDS; }
    [ "$keep" = 1 ] && [ "$EPOCHSECONDS" -ge "$KPOFF" ] && keeper_alive && return   # that upload's plan wants it after all (a walk)
    keeper_kill; log "step keeper stopped (plan keep=$keep)"
  fi
}
KNV=-1; KNT=0; KNQ=0   # keeper_note: the value it saw last, when, and the time of the last row it (or sample) queued
keeper_note() {   # after each held request (the phone is awake for it anyway): queue the keeper's value when it changed,
  # and the value seen before it, so the Pi places the steps within about a minute instead of spreading them evenly over
  # the 20 min between samples (12-06: a walk carried with the watch merged to 1535, phone 1069, watch 1025). No wake-up
  # or sensor call of its own, and nothing is queued while the count stands still.
  local n
  keeper_alive || { KNV=-1; return; }
  { read -r n _ 2>/dev/null < "$KP" && [[ $n =~ ^[0-9]+$ ]]; } || return
  if [ "$KNV" -ge 0 ] && [ "$n" != "$KNV" ]; then
    [ "$KNQ" != "$KNT" ] && echo "$KNT $KNV" >> "$Q"         # the steps began after this one
    echo "$EPOCHSECONDS $n" >> "$Q"; echo "$n" > "$LASTN"; KNQ=$EPOCHSECONDS
  fi
  KNV=$n; KNT=$EPOCHSECONDS
}

apply_plan() {    # $1 = a reply of the Pi that holds a plan (it has "sig"); returns 1 if it does not
  local s=
  pt "$1" sig s || return 1
  sig=$s; plan_at=$EPOCHSECONDS; fallback=0
  if [ "$down_since" -gt 0 ]; then       # the Pi answers again after being out of reach
    [ $(( EPOCHSECONDS - down_since )) -ge "$AWAY_LOCK_S" ] && { flush=1; log "back in reach after $(( (EPOCHSECONDS - down_since) / 60 )) min ($down failures): sending everything now"; }
    down=0; down_since=0
  fi
  bo=5
  pn "$1" next_s up_s; pn "$1" sample_s sample_s; pn "$1" sync_s sync_s
  pn "$1" batt_s batt_s; pn "$1" poll_s poll_s; pn "$1" lock want_lock; pn "$1" since since; pn "$1" keep keep; pn "$1" rk rk
  newlabel=; pt "$1" exp newlabel
  home_widget "$1"
  return 0
}

# The home-screen widget (phone/widget/app, package lan.steps.widget): the Pi's replies carry its numbers (w_*). They go
# to the app with one `am broadcast` (about 1 s of CPU), only when something shows a change, so it adds no wake-up:
# a new mode or sitting start at once; steps today and in the last hour at most every WG_SLOW s (every WG_WALK s in a
# Walk), since the last hour moves every minute after a walk. The app counts the sitting minutes itself between them.
# Off: touch ~/.main-loop.nowidget
WGP=lan.steps.widget
WG_SLOW=300; WG_WALK=60
wg_start=0; wg_bstart=0; wg_fast=; wg_slow=; wg_at=0; wg_off=0
home_widget() {
  [ -e ~/.main-loop.nowidget ] && return
  [ "$EPOCHSECONDS" -lt "$wg_off" ] && return          # the app did not answer: try again in an hour
  local md= sit= run= lv= td= h1= lu= bs=-1 bv= st bst fast slow
  pt "$1" w_md md || return; pn "$1" w_sit sit; pn "$1" w_run run; pt "$1" w_lv lv; pn "$1" w_td td; pn "$1" w_h1 h1
  pn "$1" w_lu lu                                      # Light mode after a ride ends at this time (0 = off)
  pn "$1" w_bs bs; pt "$1" w_bv bv                     # brisk clock: seconds since the last brisk walk (-1 = off), its reminder minutes
  st=$(( EPOCHSECONDS - ${sit:-0} )); bst=$(( bs < 0 ? -1 : EPOCHSECONDS - bs ))
  fast="$md $run $lv ${lu:-0} $bv"; slow="$td $h1"
  if [ "$fast" = "$wg_fast" ] && [ $(( st - wg_start )) -le 90 ] && [ $(( wg_start - st )) -le 90 ] \
     && [ $(( bst - wg_bstart )) -le 90 ] && [ $(( wg_bstart - bst )) -le 90 ]; then
    [ "$slow" = "$wg_slow" ] && return
    [ $(( EPOCHSECONDS - wg_at )) -lt $([ "$md" = walk ] && echo $WG_WALK || echo $WG_SLOW) ] && return
  fi
  local rc
  timeout -k 2 12 am broadcast -n "$WGP/.Update" -a "$WGP.UPDATE" -f 32 --es md "$md" --ei sit "${sit:-0}" --ei run "${run:-1}" \
    --es lv "$lv" --ei td "${td:-0}" --ei h1 "${h1:-0}" --ei lu "${lu:-0}" --ei bs "$bs" --es bv "$bv" > "$TMPF.wg" 2>&1 < /dev/null; rc=$?
  # Termux's own `am` sends without waiting ("Broadcast sent without waiting for result", no result code; seen
  # 2026-12-08, when an earlier check for "result=1" paused the widget for an hour after every update). So only a failed
  # or hung `am` counts as an error, and only that pauses the widget for an hour.
  if [ "$rc" != 0 ] || ! grep -qE 'Broadcast (sent|completed)' "$TMPF.wg" || grep -qiE 'error|exception' "$TMPF.wg"; then
    log "widget: am broadcast failed (rc $rc), next try in 1 h: $(tr '\n' ' ' < "$TMPF.wg" | cut -c1-160)"; wg_off=$(( EPOCHSECONDS + 3600 ))
  fi
  wg_start=$st; wg_bstart=$bst; wg_fast=$fast; wg_slow=$slow; wg_at=$EPOCHSECONDS
}

calc_lock() {      # the lock wanted, but not while the Pi has been out of reach for AWAY_LOCK_S (no fast mode away from home)
  elock=$want_lock
  [ "$down_since" -gt 0 ] && [ $(( EPOCHSECONDS - down_since )) -ge "$AWAY_LOCK_S" ] && elock=0
}
pi_fail() { down=$(( down + 1 )); [ "$down_since" = 0 ] && down_since=$EPOCHSECONDS; }
set_lock() {
  calc_lock
  [ "$elock" = "$have_lock" ] && return
  if [ "$elock" = 1 ]; then timeout -k 2 15 termux-wake-lock > /dev/null 2>&1 < /dev/null; lock_since=$EPOCHSECONDS
  else
    timeout -k 2 15 termux-wake-unlock > /dev/null 2>&1 < /dev/null
    [ "$lock_since" -gt 0 ] && LH=$(( LH + EPOCHSECONDS - lock_since )); lock_since=0
  fi
  have_lock=$elock; log "wake-lock $([ "$elock" = 1 ] && echo held || echo released)$([ "$elock" != "$want_lock" ] && echo ' (Pi out of reach)')"
}

# ---- jobs
sample() {
  # With the step keeper running: its file, no Termux:API call. Until its first value (usually at once, else with the first
  # step) the last value sent stands in, so the Pi does not take a still phone for a silent one. Without it (quiet hours, or it keeps dying): a window read, up to 3 events in
  # at most 5 s, keeping the LAST value (the first is the sensor's cached value, stale on this phone).
  local c= n= a re='.*"values": *\[[^0-9]*([0-9]+)'
  if keeper_alive; then
    { read -r n _ 2>/dev/null < "$KP" && [[ $n =~ ^[0-9]+$ ]]; } || { read -r n 2>/dev/null < "$LASTN" && [[ $n =~ ^[0-9]+$ ]]; } || return
    echo "$EPOCHSECONDS $n" >> "$Q"; echo "$n" > "$LASTN"
    KNV=$n; KNT=$EPOCHSECONDS; KNQ=$EPOCHSECONDS             # keeper_note goes on from this row
    return
  fi
  a=${EPOCHREALTIME//[.,]/}
  timeout -k 1 5 termux-sensor -s "Step Counter" -d 200 -n 3 > "$TMPF" 2>/dev/null < /dev/null; NA=$(( NA + 1 ))   # 124 = no more events, normal at rest
  TMS=$(( (${EPOCHREALTIME//[.,]/} - a) / 1000 ))
  [ "$TMS" -gt "${TM[0]}" ] && TM[0]=$TMS
  read -r -d '' c < "$TMPF"
  if [[ $c =~ $re ]]; then n=${BASH_REMATCH[1]}; echo "$EPOCHSECONDS $n" >> "$Q"; echo "$n" > "$LASTN"
  else log "no step counter value (termux-sensor gave: ${c:0:120})"; fi
}

batt() {          # one reading, tagged with the experiment label in force ($label) and what happened since the last one
  local c= pct= pl=0 tmp= cur= st= plug= v= ca= cy= cc= cs= cn= x ms t0=${EPOCHREALTIME//[.,]/} B=/sys/class/power_supply/battery ul=0
  procs                                                                    # before the call: nothing should be running
  # Stuck-lock guard (from 2026-12-02): on 2 Dec Termux's notification said "wake lock held" while the loop had wanted no
  # lock since the evening; the phone stopped suspending at 03:42 and stayed awake (with Wi-Fi at full power) until
  # morning, about 400 mAh. Something outside the loop takes that lock. So when the phone did not suspend at all since
  # the last reading (5 min or more ago) and no lock is wanted, release Termux's lock again: one unlock always releases
  # it, and with no lock held it does nothing. ul:1 in the reading marks it (also when the screen was simply on).
  if [ "$want_lock" = 0 ] && [ "$have_lock" = 0 ] && [ "$sl" -eq 0 ] && [ $(( EPOCHSECONDS - ${bprev:-$EPOCHSECONDS} )) -ge 300 ]; then
    timeout -k 2 15 termux-wake-unlock > /dev/null 2>&1 < /dev/null; ul=1
    log "no suspend since the last reading and no lock wanted: Termux wake-lock released again"
  fi
  bprev=$EPOCHSECONDS
  tcall timeout -k 2 10 termux-battery-status > "$TMPF" 2>/dev/null < /dev/null; NA=$(( NA + 1 ))
  read -r -d '' c < "$TMPF"
  pn "$c" percentage pct
  if [ -z "$pct" ]; then log "no battery reading (termux-battery-status gave: ${c:0:120})"; return; fi
  pt "$c" status st; pt "$c" plugged plug
  # plugged = on a charger, also when Samsung's battery protection holds it at 80 % and it is not charging
  if [ -n "$plug" ]; then [ "$plug" != UNPLUGGED ] && pl=1; else case $st in CHARGING|FULL) pl=1 ;; esac; fi
  local re='"temperature": *(-?[0-9]+)(\.([0-9]))?'
  [[ $c =~ $re ]] && tmp=$(( ${BASH_REMATCH[1]} * 10 + ${BASH_REMATCH[3]:-0} ))
  pn "$c" current cur; [ -n "$cur" ] && cur=$(( cur / 1000 ))                 # uA -> mA
  pn "$c" voltage v; pn "$c" current_average ca; pn "$c" cycle cy
  pn "$c" charge_counter cc; [ -n "$cc" ] && cc=$(( cc / 1000 ))             # uAh -> mAh
  [ -r $B/charge_counter ] && read -r cs 2>/dev/null < $B/charge_counter      # raw, free if this phone allows it
  [ -r $B/current_now ] && read -r cn 2>/dev/null < $B/current_now
  ms=$(( (${EPOCHREALTIME//[.,]/} - t0) / 1000 ))                          # the battery call only; the motion read below is extra
  # No accelerometer read here (the `mv` motion check of 2026-12-06 was removed the same day): Termux:API's sensor service is shared
  # and keeps state across calls, and the accelerometer's events showed up in a step-counter test run alongside the loop.
  # the keeper for the battery comparison: kp alive (1/0), kr restarts since the last reading, ke value changes since the
  # last reading (step events that reached it), ka seconds since its last value change (- = no value yet), kb blocks
  # from termux-sensor since the last reading (one every KD ms of awake time; 0 for a whole reading = deaf, the Pi warns)
  local kp=0 ke=0 kb=- ka=- kv kc kn kt
  if keeper_alive; then
    kp=1
    if read -r kv kc kn kt 2>/dev/null < "$KP" && [[ $kc =~ ^[0-9]+$ ]]; then
      [ "$KC0" -ge 0 ] && [ "$kc" -ge "$KC0" ] && ke=$(( kc - KC0 )); [ "$KC0" -lt 0 ] && ke=$kc; KC0=$kc
      if [[ $kn =~ ^[0-9]+$ ]]; then
        kb=0; [ "$KB0" -ge 0 ] && [ "$kn" -ge "$KB0" ] && kb=$(( kn - KB0 )); [ "$KB0" -lt 0 ] && kb=$kn; KB0=$kn
      fi
      [[ $kt =~ ^[0-9]+$ ]] && [ "$kt" -gt 0 ] && ka=$(( EPOCHSECONDS - kt ))
    fi
  fi
  local cj="${CJ[*]}" tm="${TM[*]}"
  [ "$have_lock" = 1 ] && [ "$lock_since" -gt 0 ] && { LH=$(( LH + EPOCHSECONDS - lock_since )); lock_since=$EPOCHSECONDS; }
  x="v:${v:--};ca:${ca:--};cc:${cc:--};cy:${cy:--};cs:${cs:--};cn:${cn:--};lb:${label:--};lk:${have_lock:--};sl:$sl;nw:$nw;cj:${cj// /,};tm:${tm// /,};lo:$LO;ap:$AP;na:$NA;lh:$LH;gm:$GM;ul:$ul;kp:$kp;kr:$KR;ke:$ke;ka:$ka;kb:$kb"
  echo "$EPOCHSECONDS $pct $pl ${tmp:--} ${cur:--} ${st:0:1} - $ms $x" >> "$BQ"
  sl=0; nw=0; CJ=(0 0 0 0 0 0); TM=(0 0 0 0); NA=0; LH=0; KR=0
}

alarm() {
  # $1 = phrase, $2 = volume in percent of the alarm stream's maximum, $3 = "timer" or "speech",
  # $4 = Clock app package for the timer (empty = the phone's choice). Same as steps-loop.sh.
  say=${1:-Time to walk}; pct=${2:-50}; mode=${3:-timer}; pk=${4:-}
  mx=$(timeout -k 2 10 termux-volume 2>/dev/null | tr -d ' \n' | grep -o '"stream":"alarm","volume":[0-9]*,"max_volume":[0-9]*' | grep -o '[0-9]*$')
  if [ -n "$mx" ]; then
    v=$(( mx * pct / 100 )); [ "$v" -lt 1 ] && v=1
    timeout -k 2 10 termux-volume alarm "$v" >/dev/null 2>&1; log "alarm volume $v of $mx rc=$?"
  else
    log "alarm volume: no alarm stream found in termux-volume output"
  fi
  if [ "$mode" = "speech" ]; then
    timeout -k 2 5 termux-vibrate -f -d 600 >/dev/null 2>&1 &
    log "speaking: $say"
    timeout -k 2 25 termux-tts-speak -s ALARM "$say" >> "$LOG" 2>&1
    log "tts rc=$? (124 = timed out)"
  else
    if [ -n "$pk" ]; then dismiss_timers "$pk"; sleep 1; fi
    if [ -n "$pk" ]; then
      timeout -k 2 15 am start -p "$pk" -a android.intent.action.SET_TIMER --ei android.intent.extra.alarm.LENGTH 1 \
        --es android.intent.extra.alarm.MESSAGE "$say" --ez android.intent.extra.alarm.SKIP_UI true >> "$LOG" 2>&1
    else
      timeout -k 2 15 am start -a android.intent.action.SET_TIMER --ei android.intent.extra.alarm.LENGTH 1 \
        --es android.intent.extra.alarm.MESSAGE "$say" --ez android.intent.extra.alarm.SKIP_UI true >> "$LOG" 2>&1
    fi
    log "timer '$say' requested (app: ${pk:-default}) rc=$? (124 = timed out)"
  fi
}

dismiss_timers() {
  if [ -z "$1" ]; then log "dismiss skipped: no Clock app set on the page"; return; fi
  timeout -k 2 15 am start -p "$1" -a android.intent.action.DISMISS_TIMER >> "$LOG" 2>&1
  log "dismiss timers (app: $1) rc=$?"
}

upload() {        # both queues in one request; the reply is the plan, and an alarm or a dismissal when due
  local cnt=0 bcnt=0 s= b= r pk= say= vol= mode= a=0 d=0
  [ -s "$Q" ] && cnt=$(wc -l < "$Q"); [ "$cnt" -gt 1000 ] && cnt=1000     # the rest goes next time
  [ -s "$BQ" ] && bcnt=$(wc -l < "$BQ"); [ "$bcnt" -gt 100 ] && bcnt=100
  [ "$cnt" -gt 0 ] && s=$(head -n "$cnt" "$Q" | awk '{printf "%s[%s,%s]", (NR>1?",":""), $1, $2}')
  [ "$bcnt" -gt 0 ] && b=$(head -n "$bcnt" "$BQ" | awk 'function j(x) { return x == "-" ? "null" : x }
    { printf "%s[%s,%s,%s,%s,%s,\"%s\",\"%s\",%s,\"%s\"]", (NR > 1 ? "," : ""), $1, $2, $3, j($4), j($5), $6, $7, j($8), $9 }')
  if r=$(curl -fsS -m 15 --connect-timeout 4 -X POST -H "X-Token: $TOKEN" -H "Content-Type: application/json" \
         -d "{\"loop\":\"main\",\"samples\":[$s],\"battery_samples\":[$b]}" "$PI/steps/batch?device=main" 2>&1); then
    [ "$cnt" -gt 0 ] && { tail -n +$((cnt + 1)) "$Q" > "$Q.tmp"; mv "$Q.tmp" "$Q"; }       # sent: drop exactly that
    [ "$bcnt" -gt 0 ] && { tail -n +$((bcnt + 1)) "$BQ" > "$BQ.tmp"; mv "$BQ.tmp" "$BQ"; }
    apply_plan "$r"
    log "sent $cnt samples, $bcnt battery readings; plan $sig"
    pt "$r" pkg pk; pn "$r" alarm a; pn "$r" dismiss d
    if [ "$a" = 1 ]; then
      pt "$r" say say; pn "$r" vol vol; pt "$r" mode mode
      alarm "$say" "$vol" "$mode" "$pk"
    elif [ "$d" = 1 ]; then
      dismiss_timers "$pk"
    fi
  else
    pi_fail
    log "Pi not reachable, $cnt samples and $bcnt battery readings kept: ${r:0:120}"
  fi
  # never let the queues grow without end while the Pi is away (about two days of samples, a week of readings)
  [ "$cnt" -ge 1000 ] && { tail -n 2900 "$Q" > "$Q.tmp"; mv "$Q.tmp" "$Q"; }
  [ "$bcnt" -ge 100 ] && { tail -n 1500 "$BQ" > "$BQ.tmp"; mv "$BQ.tmp" "$BQ"; }
}

sync_watch() {    # ask Gadgetbridge to fetch the activity data from the watch (0x00000001 = activity)
  tcall timeout -k 2 15 am broadcast -a "$PKG.command.ACTIVITY_SYNC" -e dataTypesHex 0x00000001 "$PKG" > /dev/null 2>&1 < /dev/null
  [ "$TMS" -gt "${TM[1]}" ] && TM[1]=$TMS
  syncs="${syncs:+$syncs,}$EPOCHSECONDS"; sms="${sms:+$sms,}$TMS"; nsync=$(( ${nsync:-0} + 1 ))    # when, and how long (ms)
  if [ "$nsync" -gt 100 ]; then syncs=$EPOCHSECONDS; sms=$TMS; nsync=1; fi   # the Pi was away a long time: keep it small
}

# ---- the watch, aligned to the minute (from 2026-11-30, see raspberry-pi/19-main-phone-battery.md)
# The watch hands over a minute's steps once, whole, a few seconds after the minute ends; a running minute only has
# an empty row. So instead of syncing every 8 s, the loop syncs once just after a minute ends and checks that minute:
#   a value (0 included) -> done, upload, wait for the next aligned minute
#   still only the empty row -> try again 5, 10 and 20 s after the first try (in a Walk) or 30 s after it (normally)
# Every minute in a Walk (the Pi's sync_s under 60 s), else every sync_s/60 minutes. How long after the minute's end
# to try first is an experiment: 1, 3, 5 or 8 s in turn, and every attempt is logged (att) for the Pi. When 3 aligned
# syncs in a row get no answer from the watch (not even the running minute's empty row), the loop syncs only every
# 5 minutes (every 15 at the normal pace) until it answers again.
OFFS=(1); WSETTLE=4   # first try 1 s after the minute (1 Dec: 61 of 61 tries at 1-2 s found it; the 1/3/5/8 rotation ended)
wnext=0; wpace=; wtry=0; wmin=0; wfirst=0; wans=0; wmiss=0; att=; natt=0
plan_watch() {    # the next aligned try: after the end of the next minute that is a multiple of the interval
  local every=$(( sync_s < 60 ? 1 : (sync_s + 30) / 60 )) m
  [ "$wmiss" -ge 3 ] && every=$(( every < 5 ? 5 : every * 3 ))
  m=$(( EPOCHSECONDS / 60 + 1 )); m=$(( (m + every - 1) / every * every ))     # minute boundary, counted in minutes
  wmin=$(( m * 60 - 60 )); wfirst=$(( m * 60 + ${OFFS[$(( m % ${#OFFS[@]} ))]} )); wnext=$wfirst; wtry=0; wans=0
}
export_read() {   # export Gadgetbridge's database and read it: rows (steps since the Pi's watermark), snap, through, dbst
  : > "$MARK"; mk=$EPOCHSECONDS                                            # the export must be newer than this
  tcall timeout -k 2 15 am broadcast -a "$PKG.command.TRIGGER_EXPORT" "$PKG" > /dev/null 2>&1 < /dev/null
  [ "$TMS" -gt "${TM[1]}" ] && TM[1]=$TMS
  sleep 2
  rows=; snap=; through=0; dbst=0,0; bat=
  if [ ! -f "$DB" ]; then log "no database at $DB (set Gadgetbridge's automatic export)"; return 1; fi
  if [ "$MARK" -nt "$DB" ]; then TM[3]=$(( TM[3] + 1 )); gbdead=$(( gbdead + 1 )); else gbdead=0; fi   # the export is older than the request: data may be late, and Gadgetbridge may not be listening
  [ "$since" -gt 0 ] && rows=$(sqlite3 -readonly -separator ',' "$DB" \
    "select TIMESTAMP, STEPS from HUAWEI_ACTIVITY_SAMPLE where SOURCE=11 and STEPS>0 and TIMESTAMP>=$since order by TIMESTAMP" 2>>"$LOG" \
    | awk -F, 'NF==2 {printf "%s[%s,%s]", (n++?",":""), $1, $2}')
  # the newest rows, empty and zero-step ones included (sync study: a minute changing after it arrived would show here);
  # the first row's time is "through"
  snap=$(sqlite3 -readonly -separator ',' "$DB" \
    "select TIMESTAMP, coalesce(SOURCE,-1), coalesce(STEPS,-1) from HUAWEI_ACTIVITY_SAMPLE order by TIMESTAMP desc limit 10" 2>>"$LOG" \
    | awk -F, 'NF==3 {printf "%s[%s,%s,%s]", (n++?",":""), $1, $2, $3}')
  through=${snap#[}; through=${through%%,*}; [[ $through =~ ^[0-9]+$ ]] || through=0
  # the watch's battery: Gadgetbridge's newest BATTERY_LEVEL rows (since 2026-12-12; the Pi keeps only the new ones)
  bat=$(sqlite3 -readonly -separator ',' "$DB" \
    "select TIMESTAMP, LEVEL from BATTERY_LEVEL order by TIMESTAMP desc limit 12" 2>/dev/null \
    | awk -F, 'NF==2 && $1 ~ /^[0-9]+$/ && $2 ~ /^[0-9]+$/ {printf "%s[%s,%s]", (n++?",":""), $1, $2}')
  dbst=$(stat -c '%Y,%s' "$DB" 2>/dev/null); [[ $dbst =~ ^[0-9]+,[0-9]+$ ]] || dbst=0,0   # export time and size
  return 0
}
gb_mac() {        # the watch's Bluetooth address from Gadgetbridge's export: the device that wrote the newest step rows, or
  # the only device, into $mac (the caller's variable). Used for the connect request only; it is never logged, stored or
  # sent. Sets GM (found 1/0).
  local m
  mac=; m=$(sqlite3 -readonly "$DB" "select coalesce((select IDENTIFIER from DEVICE where _id = (select DEVICE_ID from \
HUAWEI_ACTIVITY_SAMPLE order by TIMESTAMP desc limit 1)), (select IDENTIFIER from DEVICE where (select count(*) from DEVICE) = 1))" 2>>"$LOG")
  if [[ $m =~ ^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$ ]]; then GM=1; mac=$m; else GM=0; fi
}
heal_gb() {       # Gadgetbridge watchdog: it stopped rewriting its export (Android froze or killed it, seen 2026-11-30 and 12-01
  # overnight) or the watch data is old although the export still works. Open the app, go back to the launcher, sync and
  # export again, and report whether the export came back. If the watch data is still old, the watch link is down (on
  # 12-01 opening the app brought the export back but not the link): ask Gadgetbridge to connect to the watch (its
  # Bluetooth Intent API, switched on by the owner 12-01), sync and export once more. At most once every 20 min and
  # 4 times in 6 h.
  local kind=0 n=0 t keep= ok=0 cn=0 mac
  [ "$gbdead" -ge 2 ] && kind=1
  [ "$kind" = 0 ] && [ "$gbold" -ge 2 ] && kind=2
  [ "$kind" = 0 ] && return
  [ $(( EPOCHSECONDS - last_heal )) -ge 1200 ] || return
  for t in $HEALS; do [ $(( EPOCHSECONDS - t )) -lt 21600 ] && { n=$(( n + 1 )); keep="$keep $t"; }; done
  HEALS=$keep
  [ "$n" -lt 4 ] || return
  last_heal=$EPOCHSECONDS; HEALS="$HEALS $last_heal"
  log "gadgetbridge: ${gbdead} exports not rewritten, data ${gbold} tries old (kind $kind): opening the app"
  tcall timeout -k 2 20 am start -p "$PKG" -a android.intent.action.MAIN -c android.intent.category.LAUNCHER > /dev/null 2>&1 < /dev/null
  sleep 12
  tcall timeout -k 2 15 am start -a android.intent.action.MAIN -c android.intent.category.HOME > /dev/null 2>&1 < /dev/null
  sync_watch; sleep "$WSETTLE"
  job 4 export_read
  [ "$MARK" -nt "$DB" ] || ok=1
  if [ "$ok" = 1 ] && [ $(( EPOCHSECONDS - through )) -gt 1200 ]; then
    gb_mac
    if [ -n "$mac" ]; then
      tcall timeout -k 2 15 am broadcast -a "$PKG.BLUETOOTH_CONNECT" -e EXTRA_DEVICE_ADDRESS "$mac" "$PKG" > /dev/null 2>&1 < /dev/null
      log "gadgetbridge: watch data still old after opening it, asked it to connect to the watch"
      sleep 20; sync_watch; sleep "$WSETTLE"
      job 4 export_read
      cn=1; [ $(( EPOCHSECONDS - through )) -le 1200 ] && cn=2
    else
      cn=-1; log "gadgetbridge: no watch address in its export, connect step skipped"
    fi
    mac=
  fi
  [ "$ok" = 1 ] && { gbdead=0; gbold=0; }
  healrec="${healrec:+$healrec,}[$last_heal,$kind,$ok,$n,$cn]"
  [ "${#healrec}" -gt 600 ] && healrec=               # the Pi was away a long time: keep it small
  log "gadgetbridge: after opening it the export was $([ "$ok" = 1 ] && echo rewritten || echo 'still not rewritten'), data through ${through:-0}"
}
send_watch() {    # the rows the Pi does not have, and the study fields
  local r
  if [ "$since" -le 0 ]; then log "watch: no plan from the Pi yet, rows wait"; return; fi
  if r=$(curl -fsS -m 15 --connect-timeout 4 -X POST -H "X-Token: $TOKEN" -H "Content-Type: application/json" \
         -d "{\"rows\":[$rows],\"through\":$through,\"syncs\":[$syncs],\"sms\":[$sms],\"snap\":[$snap],\"db\":[$mk,$dbst],\"att\":[$att],\"heal\":[$healrec],\"bat\":[$bat]}" "$PI/steps/watch" 2>&1); then
    pn "$r" since since
    log "watch: sent rows since $since (data through $through): ${r:0:160}"
    syncs=; sms=; nsync=0; att=; natt=0; healrec=
  else
    pi_fail
    log "watch: Pi not reachable, rows kept in Gadgetbridge's database: ${r:0:120}"
  fi
}
watch_try() {     # one aligned try: sync, give the data time to come, export, look for the minute that just ended
  local t0=$EPOCHSECONDS found=0 ans=0 walk=$(( sync_s < 60 )) gaps
  job 3 sync_watch
  sleep "$WSETTLE"
  if job 4 export_read; then
    if [ "$through" -gt 0 ] && [ $(( t0 - through )) -gt 1200 ]; then gbold=$(( gbold + 1 )); else gbold=0; fi
    heal_gb
    [[ $snap =~ \[$wmin,11,[0-9]+\] ]] && found=1                           # a value, 0 included (an empty row is -1)
    [ "$through" -ge $(( t0 / 60 * 60 )) ] && ans=1                         # the running minute's row came: the watch answered
  fi
  wtry=$(( wtry + 1 )); [ "$ans" = 1 ] && wans=1
  att="${att:+$att,}[$wmin,$(( t0 - wmin - 60 )),$wtry,$found,$ans]"; natt=$(( natt + 1 ))
  [ "$natt" -gt 60 ] && { att=; natt=0; }                                  # the Pi was away a long time
  if [ "$walk" = 1 ]; then gaps=(5 10 20); else gaps=(30); fi
  if [ "$found" = 1 ] || [ "$wtry" -gt "${#gaps[@]}" ]; then
    job 4 send_watch
    if [ "$wans" = 1 ]; then wmiss=0; else wmiss=$(( wmiss + 1 )); [ "$wmiss" = 3 ] && log "watch: no answer 3 times, syncing less often"; fi
    plan_watch
  else
    wnext=$(( wfirst + ${gaps[$(( wtry - 1 ))]} ))                         # not there yet: try again soon
  fi
}

watch_flush() {   # after an absence (also in quiet hours): fetch what the watch holds and send what the Pi lacks
  [ "$since" -gt 0 ] || return
  job 3 sync_watch; sleep "$WSETTLE"
  if job 4 export_read; then job 4 send_watch; else log "flush: no watch export, the next aligned sync will do"; fi
  [ "$sync_s" -gt 0 ] && plan_watch
}

nap() {           # sleep; time beyond what was asked = the phone was suspended (sleep stops while it is)
  local a=$EPOCHSECONDS o
  sleep "$1"
  o=$(( EPOCHSECONDS - a - $1 )); [ "$o" -gt 1 ] && sl=$(( sl + o ))
}

HOLD_MAX=45
wait_for() {      # $1 = seconds until the next job
  local d=$1 t0=$EPOCHSECONDS old=$sig r tt gone left h a
  if [ "$poll_s" -gt 0 ]; then                        # the old way (experiment variant poll30): check every poll_s
    while :; do
      left=$(( t0 + d - EPOCHSECONDS )); [ "$left" -le 0 ] && return
      nap $(( left < poll_s ? left : poll_s ))
      [ $(( t0 + d - EPOCHSECONDS )) -le 0 ] && return
      r=$(curl -fsS -m 6 --connect-timeout 3 -H "X-Token: $TOKEN" "$PI/steps/plan?wait=0&sig=$sig" 2>/dev/null) \
        && apply_plan "$r" && [ "$sig" != "$old" ] && return
    done
  elif [ "$d" -ge 8 ]; then
    # Held requests last at most HOLD_MAX s of awake time, then the loop asks again. A long hold (up to 15 min) dies
    # silently when the phone suspends and Wi-Fi drops its connection: the Pi answers into a dead socket and curl
    # waits out its whole timeout, so a Walk press or an unlocked phone changed nothing for up to 20 min (2026-12-02).
    # Suspended time does not count for curl or sleep, so short holds cost nothing while the phone sleeps.
    while :; do
      keeper_note                                      # after each held request (and nap): the count, if it moved
      left=$(( t0 + d - EPOCHSECONDS )); [ "$left" -le 0 ] && return
      [ -e "$FLUSHF" ] && return                       # `kick` found old samples waiting
      # the step keeper died (Android stopped the Termux:API app: Google's backup did at 13:43 on 12-06, while charging):
      # back to the main round now, which starts it again, instead of after up to 20 min without a listener
      [ "$keep" = 1 ] && [ "$KPID" -gt 0 ] && ! keeper_alive && return
      h=$(( left < HOLD_MAX ? left : HOLD_MAX ))
      if [ "$h" -lt 8 ]; then nap "$h"; continue; fi
      a=$EPOCHSECONDS
      if r=$(curl -fsS -m $(( h + 10 )) --connect-timeout 4 -w '\n%{time_total}' -H "X-Token: $TOKEN" \
             "$PI/steps/plan?wait=$h&sig=$sig" 2>/dev/null); then
        tt=${r##*$'\n'}; r=${r%$'\n'*}; tt=${tt%[.,]*}
        if [[ $tt =~ ^[0-9]+$ ]]; then gone=$(( EPOCHSECONDS - a - tt )); [ "$gone" -gt 1 ] && sl=$(( sl + gone )); fi
        apply_plan "$r" && { [ "$sig" != "$old" ] || [ "$flush" = 1 ]; } && return
      else
        # Pi away or the connection broke: do not spin. Back off 5, 10, 20 ... 120 s (a walk through the shops used to
        # cost about 12 wake-ups a minute); the first answer resets it (apply_plan)
        pi_fail
        h=$bo; [ "$h" -gt "$left" ] && h=$left
        nap "$h"; bo=$(( bo * 2 > 120 ? 120 : bo * 2 ))
      fi
    done
  else
    nap "$d"
  fi
}

keeper_kill      # a keeper left by a loop that was killed hard
log "main-loop started (pid $$)"
[ -f "$DB" ] && { gb_mac; mac=; }   # check once that the connect step would find the watch (GM in the battery readings)
SLACK=5           # a job due within this many seconds runs now, with the others
due() { [ "$2" -gt 0 ] && [ $(( now + SLACK - $1 )) -ge "$2" ]; }
while :; do
  now=$EPOCHSECONDS; nw=$(( nw + 1 )); it=$(( ${it:-0} + 1 ))
  if [ $(( it % 100 )) = 1 ] && [ -f "$LOG" ] && [ "$(stat -c %s "$LOG" 2>/dev/null || echo 0)" -gt 200000 ]; then tail -n 400 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"; fi
  if [ $(( now - plan_at )) -gt 3600 ] && [ "$fallback" = 0 ]; then
    defaults; fallback=1; log "no plan from the Pi for an hour: slow day pace, no wake-lock"
  fi
  if [ "$newlabel" != "$label" ]; then      # experiment hour changes: close the old one with a reading, open the new
    [ "$batt_s" -gt 0 ] && [ "$last_batt" -gt 0 ] && job 1 batt
    log "experiment: ${label:-none} -> ${newlabel:-none}"
    label=$newlabel
    set_lock
    # 1 s apart: the Pi keeps one reading per second. last_batt stays, so later readings stay in step with the other jobs.
    [ "$batt_s" -gt 0 ] && [ "$last_batt" -gt 0 ] && { sleep 1; job 1 batt; }
  fi
  set_lock
  keeper_ctl
  if [ "$sync_s" -gt 0 ]; then                                             # the watch first, on time
    if [ "$wpace" != "$sync_s" ]; then                                    # a Walk started or ended: plan anew, but when the
      # pace slows (a Walk ended) the try already planned for the minute in progress still runs: the walk's last minute
      # comes at once, and steps in it start the Walk again. On 12-06 the Walk ended at 17:04:02 and the try due at
      # 17:04:01 (60 steps) was dropped for the next 20-min slot.
      if [ -n "$wpace" ] && [ "$sync_s" -gt "$wpace" ] && [ $(( wnext - EPOCHSECONDS )) -le 65 ]; then wpace=$sync_s
      else wpace=$sync_s; plan_watch; fi
    fi
    [ "$EPOCHSECONDS" -ge "$wnext" ] && watch_try
  else wpace=; fi
  due "$last_samp" "$sample_s" && { job 0 sample; last_samp=$now; }
  due "$last_batt" "$batt_s" && { job 1 batt; last_batt=$now; }
  due "$last_up" "$up_s" && { job 2 upload; last_up=$now; }
  [ -e "$FLUSHF" ] && { rm -f "$FLUSHF"; flush=1; log "flush asked (scheduler job: old samples waiting, or \`main-loop.sh sync\`)"; }
  if [ "$flush" = 1 ]; then flush=0; job 0 sample; last_samp=$EPOCHSECONDS; job 2 upload; last_up=$EPOCHSECONDS; watch_flush; fi
  # an upload brought a new experiment hour or wake-lock: apply it now (nothing else is due again yet)
  calc_lock
  { [ "$newlabel" != "$label" ] || [ "$elock" != "$have_lock" ]; } && continue
  next=900
  for p in "$last_samp:$sample_s" "$last_batt:$batt_s" "$last_up:$up_s"; do
    i=${p#*:}; [ "$i" -gt 0 ] || continue
    w=$(( ${p%:*} + i - EPOCHSECONDS )); [ "$w" -lt "$next" ] && next=$w
  done
  [ "$sync_s" -gt 0 ] && { w=$(( wnext - EPOCHSECONDS )); [ "$w" -lt "$next" ] && next=$w; }
  [ "$next" -lt 1 ] && next=1
  job 5 wait_for "$next"
done
