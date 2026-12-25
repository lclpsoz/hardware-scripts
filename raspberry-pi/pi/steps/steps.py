#!/usr/bin/env python3
"""steps: nags you through ntfy when you sit too long. Standard library only.

The phone posts its cumulative step counter to /steps. If fewer than move_steps
steps happen within move_window_s seconds (30 min), the "sitting" timer keeps running.
Escalation (minutes sitting): level 1 light (ntfy prio 3), 2 mid (4), 3 high (5),
4 constant (prio 5 every repeat_s seconds) until you walk.
A second, smaller "brisk" clock wants brisk_steps within brisk_window_s (300 in 5 min) every brisk_every_min (3 h).
A brisk walk resets both clocks. Its reminders (brisk1-4) come at brisk_every_min plus the gaps between the sitting
levels, with the same alarms as those levels, and stay quiet while the sitting clock is at a level.
Snooze (30/5/1 min, the long ones only while you have not sat too long) MUTES reminders and phone
alarms; the sitting timer keeps counting, and the level reached is sent when the snooze ends.

Presence: the service pings the street phone (found by its Wi-Fi MAC address) every 60 s. This is not
the phone that sends the step reports (that one stays home). If no ping reply has been seen for presence_away_min minutes, you are "away": the sitting
timer is PAUSED and nothing is sent until the phone is seen again.

Settings (editable in the web page, saved to /data/settings.json) start from the
environment variables below. Daily stats are kept in /data/stats.json (30 days),
written every 15 minutes when changed, so the SD card sees very few writes.

Endpoints. Since 2026-12-12 no token is needed: the service is reachable only from the home network and
the tailnet (the owner's choice). A token sent in X-Token or ?t= is still accepted and ignored, so the phone
scripts and the ntfy buttons keep working unchanged. STEPS_REQUIRE_TOKEN=1 turns the check back on.
  GET  /  or /ui              web page
  GET  /steps?steps=N         phone reports its cumulative step counter; the reply says
                              {"next_s": seconds to wait} (normal or walking interval)
  POST /steps/batch?device=main  the main phone's queue of counter samples {"samples": [[unix time, counter], ...]} (one per
                              minute, uploaded every few minutes); the reply is the same as for /steps
  POST /steps/batch?device=street  the street phone's backlog {"samples": [[unix time, counter], ...]}, sent when it is
                              home again; the steps are credited to the minutes they happened in
  POST /steps/watch           the watch loop's per-minute rows {"rows": [[unix time, steps], ...], "through": unix time};
                              the reply says what to do next (since, next_s, sync_s). GET gives the same plan.
  GET  /steps/plan            {"next_s", "sample_s"}: how the main phone loop should pace itself right now (polled between uploads)
  GET  /steps/plan?wait=N&sig=S  main-loop.sh: held until the plan differs from S or N s pass (see main_plan); its
                              uploads send {"loop": "main", "samples": [...], "battery_samples": [...]} and get the plan
  GET  /main.sh               main-loop.sh, the one Termux loop for steps, watch and battery (no token)
  GET  /api/exp?days=14       main phone battery experiment: drain per variant (see EXP_VARIANTS_ALL)
  POST /api/ride              a cycling activity file (FIT, TCX or GPX) as the raw body, up to 4 MB: converted to steps per minute
                              (distance, time and heart rate, see ride.py) and added as the "ride" source; the same ride sent
                              again (or another export of it) replaces its earlier steps; ?for=<id> says which ride it is for. GET /api/rides lists them, GET /api/ride?id=... gives one whole
                              (per-minute steps, speed and heart rate, and hr_zones), GET /api/ride/points?id=... every point of the file and its summary,
                              GET /api/ride/file?id=... downloads the file as it was uploaded (rides sent since 2026-12-25),
                              GET /api/ride/track?id=... the route read from the kept file, for the map picture,
                              GET /api/ride/coach?id=... a text about the ride and the ones before it, to paste into an LLM,
                              POST /api/ride/note?id=... {"effort": 1-10 or null, "note": text} how it felt,
                              POST /api/ride/delete?id=... removes one. The page: /rides.
                              /settings: the main page in settings mode
  POST /walk                  the Walk button: snooze for at least walk_snooze_min (it grows while you keep walking) and run fast mode until walk_idle_s without a step (but at least walk_wait_s after the press)
  POST /snooze?min=15         mute reminders for one of the snooze lengths offered right now
  GET  /resume                cancel the snooze (the timer was never paused)
  GET  /status                small JSON state
  GET  /api/state             everything the page shows
  GET  /api/samples?hours=1   phone reports (time, counter) of the last 1-24 h, thinned to ~900 points
  GET  /phone.sh              the Termux loop script (no token)
  POST /api/settings          JSON body with any settings, validated
  POST /api/pause/reason      {"minutes": 1-60, "reason": "at least five words"}: free pause, also takes the minutes off the sitting clock (log in /data/pauses.jsonl)
  GET  /api/street/subscribe  the street phone's ntfy topic (TOPIC-street) as an app link: trip mode sends reminders there when the street phone moved last
  POST /api/test              {"type": "level2"|"moved"|...} send that notification
  GET  /api/battery?hours=168 street phone (or with &device=main the main phone's, &device=watch the watch's) battery rows [time, percent, charging, temp*10, mA, status, flags, ms, state] (kept in
                              /data/battery.jsonl, 60 days; older rows and old-phone rows have only the first three)
  GET  /api/health            Connections block: age of the last data, level and 24 h strip of the main phone, the watch and the street phone
  GET  /api/pings?hours=3     ping results of the last 1-168 h (kept in /data/pings.jsonl, so a restart keeps them)
  POST /api/debug/steps       {"n": N} fake report with the counter raised by N (hollow dot)
  POST /api/debug/sitting     {"min": M} pretend you have been sitting M minutes
  POST /api/debug/dismiss     the phone dismisses its Clock timers at the next report
  POST /api/alarm             {"say": text, "vol": 10-100} another home service rings a timer on the main phone;
                              {"cancel": true} drops or dismisses it (see ext_alarm)
  POST /api/debug/alarm       {"level": 3} play that level's phone alarm once, at the next report
  GET  /health                no token
"""
import bisect
import copy
import hmac
import re
import ride as ridelib
import json
import math
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

E = os.environ.get
NTFY_URL = E("NTFY_URL", "http://127.0.0.1:2586").rstrip("/")
TOPIC = E("NTFY_TOPIC", "")
TOKEN = E("STEPS_TOKEN", "")
REQUIRE_TOKEN = E("STEPS_REQUIRE_TOKEN", "0") == "1"   # off since 2026-12-12: LAN and tailnet only
PORT = int(E("STEPS_PORT", "8097"))
PUBLIC = E("STEPS_PUBLIC_URL", "http://192.168.0.250:8097")  # used by the snooze buttons
DATA = E("DATA_DIR", "/data")
UI_FILE = E("UI_FILE", "/app/ui.html")
RIDES_FILE = E("RIDES_FILE", "/app/rides.html")
ICON_DIR = E("ICON_DIR", "/app/icons")
MANIFEST = {"name": "Steps reminders", "short_name": "Steps", "start_url": "/", "scope": "/", "display": "standalone",
            "background_color": "#ad1457", "theme_color": "#ad1457",
            "icons": [{"src": f"/icon-{n}.png", "sizes": f"{n}x{n}", "type": "image/png", "purpose": p}
                      for n in (192, 512) for p in ("any", "maskable")]}
PHONE_FILE = E("PHONE_FILE", "/app/phone.sh")
STREET_FILE = E("STREET_FILE", "/app/street.sh")
WATCH_FILE = E("WATCH_FILE", "/app/watch.sh")
MAIN_FILE = E("MAIN_FILE", "/app/main.sh")
KEEP_DAYS = 365
KEEP_REPORTS_H = 24
KEEP_BATT_H = 1440          # street phone battery history: 60 days, about 96 lines a day (60 bytes each)
KEEP_BATT_MAIN_H = 720      # main phone battery history: 30 days (one reading per 10 min, per 5 min in the experiment)
KEEP_BATT_WATCH_H = 720     # watch battery history (Gadgetbridge's BATTERY_LEVEL rows, sent by main-loop.sh): 30 days
KEEP_WATCH_H = 168          # watch uploads and per-minute watch changes: a week, to study how fresh the watch data is
KEEP_USAGE_H = 720          # main phone use from Pi-hole, 5-minute bins: 30 days
PIHOLE_URL = E("PIHOLE_URL", "http://127.0.0.1:8080").rstrip("/")
PIHOLE_PW_FILE = E("PIHOLE_PW_FILE", "/run/pihole/cli_pw")   # Pi-hole writes its API password there (folder mounted read-only)
KEEP_MIN_H = 26             # per-minute step series kept (24 h of watch rows plus a margin)
KEEP_PINGS_H = 168          # a week of pings: about 1,440 lines (60 KB) a day
ARP_FILE = E("ARP_FILE", "/proc/net/arp")


# Main phone battery experiment (main-loop.sh): inside exp_start..exp_end AND quiet hours, each hour runs one variant;
# the order shifts by one every night, so every variant visits every hour. The phone tags its battery readings
# with the variant, and /api/exp compares the drain per variant. Keys: sample = step counter every N s, up = upload
# to the Pi, sync = ask the watch for data and upload its rows, batt = battery reading, lock = hold the Termux
# wake-lock, poll = check the plan every N s (the old way; 0 = one held request the Pi answers when the plan changes).
# 0 turns a job off.
_EB = {"sample": 60, "up": 300, "sync": 300, "batt": 300, "lock": 1, "poll": 0}
EXP_VARIANTS_ALL = [
    ("base", _EB),                                                   # what the day does
    ("poll30", dict(_EB, poll=30)),                                  # plan checked every 30 s, like the two old loops
    ("slow", dict(_EB, sample=180, up=900, sync=900)),
    ("nolock", dict(_EB, lock=0)),
    ("nolock-slow", dict(_EB, sample=180, up=900, sync=900, lock=0)),
    ("nowatch", dict(_EB, sync=0)),                                  # no Gadgetbridge sync: what the watch part costs
    ("sensor5", dict(_EB, sample=300)),                              # step counter read only with the upload
    ("idle", dict(_EB, sample=0, up=0, sync=0)),                     # only battery readings: the floor with the lock
    ("idle-nolock", dict(_EB, sample=0, up=0, sync=0, lock=0)),      # the floor
]
EXP_DEFAULT = ["base", "poll30", "slow", "nolock", "nolock-slow", "nowatch", "idle", "idle-nolock"]   # the first night's set


def _quiet_default():
    a, _, b = E("QUIET_HOURS", "22:00-07:00").partition("-")
    return a or "22:00", b or "07:00"


QS, QE = _quiet_default()
# Every notification the service can send. {min} = minutes sitting, {snooze} = snooze minutes,
# {stale} = phone-silent limit, {steps} = steps counted. Priorities: 1 min, 2 low (silent),
# 3 default, 4 high, 5 max. repeat_s (levels only): 0 = send once, else repeat while the level lasts.
NOTIF_DEFAULTS = {
    # Levels 1-4 also have a phone alarm: alarm_mode off | timer (a 1-second Clock-app timer labelled with
    # alarm_text) | speech (text-to-speech); alarm_volume in % of the alarm stream; alarm_repeat_s = at most
    # one alarm per this many seconds. {min} = minutes sitting, {time} = clock time in the label.
    "level1": {"title": "Stand up", "msg": "Sitting for {min} min. Walk a bit.", "prio": 3, "repeat_s": 0,
               "alarm_mode": "off", "alarm_text": "\U0001F6B6 Stand up, {min} min sitting", "alarm_volume": 20, "alarm_repeat_s": 300},
    "level2": {"title": "Move now", "msg": "Sitting for {min} min. Walk a bit.", "prio": 4, "repeat_s": 300,
               "alarm_mode": "off", "alarm_text": "\U0001F6B6 Walk a bit, {min} min sitting", "alarm_volume": 25, "alarm_repeat_s": 300},
    "level3": {"title": "MOVE NOW", "msg": "Sitting for {min} min. Get up and walk.", "prio": 5, "repeat_s": 120,
               "alarm_mode": "timer", "alarm_text": "\U0001F6B6 Walk soon: sitting {min} min", "alarm_volume": 25, "alarm_repeat_s": 180},
    "level4": {"title": "MOVE NOW", "msg": "{min} min without moving. Get up!", "prio": 5,
               "repeat_s": int(E("REPEAT_S", "20")),
               "alarm_mode": "timer", "alarm_text": "\U0001F6B6 Time to walk! Sitting {min} min", "alarm_volume": 50, "alarm_repeat_s": 60},
    # Brisk clock (brisk_steps in brisk_window_s every brisk_every_min): {since} = time since the last brisk walk,
    # {goal} = steps, {win} = window minutes. Priority and repeat are their own; the phone alarm (mode, volume, gap)
    # is the one of the sitting level with the same number, with this alarm_text.
    "brisk1": {"title": "Brisk walk", "msg": "{since} without a brisk walk: {goal} steps in {win} min.", "prio": 3, "repeat_s": 0,
               "alarm_text": "\U0001F45F Brisk walk, {since} since the last"},
    "brisk2": {"title": "Brisk walk now", "msg": "{since} without a brisk walk: {goal} steps in {win} min.", "prio": 4, "repeat_s": 300,
               "alarm_text": "\U0001F45F Brisk walk now, {since}"},
    "brisk3": {"title": "BRISK WALK NOW", "msg": "{since} without a brisk walk. {goal} steps in {win} min, now.", "prio": 5, "repeat_s": 120,
               "alarm_text": "\U0001F45F Brisk walk soon: {since}"},
    "brisk4": {"title": "BRISK WALK NOW", "msg": "{since} without a brisk walk. Walk {goal} steps in {win} min!", "prio": 5, "repeat_s": 60,
               "alarm_text": "\U0001F45F Brisk walk! {since} since the last"},
    "brisk_moved": {"title": "Brisk walk done", "msg": "{steps} steps in {win} min. Both clocks reset.", "prio": 4},
    "moved": {"title": "Good", "msg": "Moved enough, timer reset. You can stop walking.", "prio": 4},
    # "on": False = not sent (2026-12-22, too many messages): a tapped button's notification turns into a ✅ one (confirm), and the level
    # reached is sent right after a snooze ends. Keep the types: an unknown one in settings.json voids all saved texts.
    "snoozed": {"title": "Snoozed", "msg": "Snoozed {snooze} min. Reminders are muted, the sitting timer keeps counting ({min} min now).", "prio": 1, "on": False},
    # After the loud phase of level 4 (loud_limit_min) all sound stops and this quiet one repeats instead.
    "giveup": {"title": "Still sitting", "msg": "{min} min without moving. Sounds are paused until you move.", "prio": 2, "repeat_s": 900},
    "snooze_end": {"title": "Snooze ended", "msg": "Snooze over, you have been sitting {min} min.", "prio": 2, "on": False},
    # Street phone battery: sent when an upload shows it at or below battery_warn_pct and unplugged; repeat_s = min gap.
    "battery": {"title": "Charge the street phone", "msg": "Street phone battery is at {battery}%. Plug it in.", "prio": 4, "repeat_s": 840},
    # Street phone answers the Pi's pings (it is home) but its job has sent nothing for street_silent_min (Doze holds it back).
    "street_silent": {"title": "Street phone sent no data", "msg": "Street phone is home but has sent nothing for {hours} h (battery was {battery}%). Open Termux once to wake its job.", "prio": 4, "repeat_s": 7200},
    # The main phone sends samples but its counter has not moved for main_flat_h while the watch or street phone walked:
    # its step keeper was restarted (rk in the plan) and the counter still did not move.
    "main_flat": {"title": "Main phone counts no steps", "msg": "The main phone counted no steps for {hours} h while the watch or street phone counted {other}. Its step keeper was restarted and it still counts nothing: check Termux on it.", "prio": 3, "repeat_s": 3600},
    # The main phone's readings show its step keeper alive but without one block of termux-sensor output for an hour (kb=0):
    # the listener is deaf, and the phone's own restart (after 30 min of that) did not help.
    "keeper_deaf": {"title": "Main phone step keeper deaf", "msg": "The main phone's step keeper has heard nothing from the step counter for {hours} h, and restarting it did not help. Open Termux on the main phone, or restart the phone.", "prio": 3, "repeat_s": 3600},
    # Gadgetbridge's watchdog opened the app and asked it to connect to the watch, and the watch data stayed old: the link
    # is down in a way the phone cannot fix (Bluetooth off on the main phone, or the watch out of reach). repeat_s = min gap.
    "watch_link": {"title": "Watch not syncing", "msg": "The watch's newest data is {hours} h old and Gadgetbridge could not reconnect to it. Check that Bluetooth is on on the main phone, or tap Connect in Gadgetbridge.", "prio": 3, "repeat_s": 10800},
    # The watchdog opened Gadgetbridge twice or more in 6 h and its export was still not rewritten: the app itself is stuck
    # (the connect step only runs once the export works, so watch_link never comes for this).
    "watch_export": {"title": "Gadgetbridge stuck", "msg": "Gadgetbridge on the main phone stopped saving the watch data ({hours} h old), and opening it {tries} times did not help. Open it on the main phone and check that it runs.", "prio": 3, "repeat_s": 10800},
    "silent": {"title": "Main phone silent", "msg": "No step data from the main phone for {gap} min; reminders paused. It is out of the house, off, or Termux stopped.", "prio": 3, "repeat_s": 1800},
}
TAGS = {"level1": "walking", "level2": "warning", "level3": "rotating_light", "level4": "rotating_light",
        "moved": "tada", "snoozed": "zzz",
        "brisk1": "athletic_shoe", "brisk2": "athletic_shoe,warning", "brisk3": "athletic_shoe,rotating_light", "brisk4": "athletic_shoe,rotating_light",
        "brisk_moved": "tada,athletic_shoe", "snooze_end": "alarm_clock", "giveup": "hourglass_flowing_sand", "silent": "warning", "battery": "battery", "street_silent": "warning", "main_flat": "warning", "keeper_deaf": "warning", "watch_link": "warning", "watch_export": "warning"}
DEFAULTS = {
    "enabled": True,
    "levels_min": [float(x) for x in E("LEVELS_MIN", "50,60,70,80").split(",")],
    "move_steps": int(E("MOVE_STEPS", "200")),
    "move_window_s": int(E("MOVE_WINDOW_S", "1800")),     # 30 min from 2026-12-08 (the 5-min goal became the brisk clock)
    "brisk_on": True,                                   # the brisk clock: brisk_steps within brisk_window_s ...
    "brisk_steps": 300,
    "brisk_window_s": 300,
    "brisk_every_min": 180,                             # ... at least this often (its first reminder; the others follow the sitting level gaps)
    "stale_min": int(E("STALE_S", "1800")) // 60,
    "quiet_enabled": True,
    "quiet_start": QS,
    "quiet_end": QE,
    # snooze buttons: [minutes, offered only while sitting under this many minutes (0 = always)]
    "snooze_opts": [[30, 90], [5, 110]],
    "phone_alarm": True,                # master switch for the phone alarms of the levels
    "alarm_ring_s": 600,                # how long a Clock timer rings by itself (Clock app: 10 min); only used when no Clock app is named
    "loud_limit_min": 30,               # level 4 stays loud this long (0 = no limit), then only the quiet notification
    "backoff_max_s": 900,               # level 4 phone alarms double their wait each time, up to this many seconds
    "notif_backoff_max_s": 120,         # level 4 notifications double their wait each time, up to this many seconds
    "alarm_package": "",                # Clock app that gets the timer request (blank = the phone's choice), e.g. com.google.android.deskclock
    "notif": NOTIF_DEFAULTS,
    "report_idle_s": int(E("REPORT_IDLE_S", "1200")),   # how often the phone uploads its queued samples normally (20 min from 2026-12-01, for the battery)
    "report_walk_s": int(E("REPORT_WALK_S", "10")),     # ... while you are walking
    "walk_spm": int(E("WALK_SPM", "20")),               # steps per minute that count as walking
    "walk_snooze_min": 5,                               # the Walk button snoozes this long ...
    "walk_upload_s": 30,                                # ... and the phones upload this often while it is active
    "walk_sync_s": 8,                                   # ... and tells the watch loop a Walk is on: main-loop.sh only checks it is under 60 s and then
                                                        # syncs once a minute, 1 s after the minute ends, retrying at +5, +10, +20 s (from 2026-11-30)
    "walk_wait_s": 120,                                 # after the press, Walk waits at least this long for a first step (the watch reports whole minutes, so its first step shows up late)
    "walk_idle_s": 180,                                 # Walk ends after this long without a step (counted from the press until the first step).
                                                        # 180 from 2026-12-06 (was 90): the watch hands over a minute ~10 s after it ends, so one minute
                                                        # with 0 steps mid-walk ended a 90-s Walk before the next minute could arrive
    "day_pause_steps": 10000,                           # "Pause for the day" is offered once today's steps reach this
    "reward_step_steps": 100,                           # after the goal, every this many more steps earn pause time ...
    "reward_step_s": 120,                               # ... and each must come within this long of the previous one
    "reward_min_per_step": 2,                           # minutes of pause earned per step block
    "bank_cap_min": 180,                                # the pause bank never holds more than this
    "outing_base_per_h": 300,                           # outside: steps per hour of the outing that earn nothing
    "outing_min_min": 20,                               # outings shorter than this earn nothing
    "goal_celebrate_s": 60,                             # the "Goal reached!" celebration on the web page stays this long
    "ride_ref_kmh": 16,                                 # cycling to steps: this average speed ...
    "ride_ref_hr_pct": 60,                              # ... and this share of the heart-rate reserve count as the reference effort ...
    "ride_spm": 110,                                    # ... worth this many steps a minute (harder or easier scales it)
    "ride_max_spm": 150,                                # no minute of a ride counts more than this
    "light_steps": 150,                                 # Light mode after a ride: the goal of both clocks drops to this
                                                        # (never raises it) ...
    "light_tiers": [[10000, 48], [6000, 36], [3000, 24], [1000, 12]],   # ... for this many hours after the ride ENDED, by
                                                        # the ride's steps (the first tier it reaches; under the last = none)
    "ride_group_gap_min": 60,                           # rides starting within this many minutes of the previous one's end count as ONE
                                                        # activity for Light mode (steps added up, window from the last end); 0 = off
    "ride_bank_pct": 50,                                # a ride puts this % of its moving minutes in the pause bank (50 = 1 min per 2) ...
    "ride_bank_max_min": 60,                            # ... at most this many per ride (still under bank_cap_min) ...
    "ride_bank_fresh_h": 24,                            # ... and only when it is uploaded within this many hours of its end (since 2026-12-12)
    "hr_rest": 60,                                      # resting and maximum heart rate (bpm) for the reserve
    "hr_max": 185,
    "watch_every_s": 1200,                              # watch loop: sync and upload this often normally (20 min from 2026-12-01)
    "main_sample_s": 300,                               # main phone: read its step counter this often between uploads (each read is a
                                                        # Termux:API call; a Walk or an alarm near reads it at every upload)
    "step_keeper": True,                                # main phone: one long-lived listener keeps its step sensor on (without it the counter
                                                        # froze for hours between slow reads, 2026-12-06); off = one read per sample, as before
    "main_lock_idle": False,                            # main phone: hold the wake-lock at the normal pace too (else only when fast:
                                                        # a Walk, a run, just after one, or an alarm level coming near)
    "night_off": True,                                  # main phone in quiet hours: no step samples, uploads or watch syncs, no
                                                        # wake-lock (a Walk still works), and no "silent" alarm or red health for it
    "night_batt_s": 1800,                               # ... but a battery reading this often (0 = none), sent with the morning upload
    "main_batt_s": 600,                                 # main phone loop: battery reading this often (0 = off)
    "exp_on": False,                                    # main phone battery experiment (EXP_VARIANTS_ALL), only inside quiet hours (off 2026-12-01: night_off)
    "exp_start": "22:00",                               # ... from this time
    "exp_end": "06:00",                                 # ... to this time, one variant per hour
    "exp_variants": list(EXP_DEFAULT),    # which variants rotate (in this order)
    "exp_skip_min": 15,                                 # the first minutes of each hour do not count (the change settles)
    "exp_settle_min": 30,                               # nor this long after the phone was in use (Pi-hole)
    "usage_domains": 5,                                 # "in use" = this many different domains in 5 minutes (quiet nights: 1-4)
    # names that never mean the owner is using the phone: Gmail and Chat background sync (5-6 names at once), push,
    # network checks, NTP and Android's DNS probes after a reconnect (the nightly 03:42 one). A regular expression.
    "usage_ignore": r"-pa\.googleapis\.com$|^(inbox|mail|chat|mtalk)\.google\.com$|^connectivitycheck\.|ntp\.org$|"
                    r"^time\.(android|google)\.com$|\.onion$|^www\.goo+gle\.com$|^\*|^opcode$|ssiloc\.com$|^api\.account\.samsung\.com$",
    "presence_enabled": True,                           # pause the timer while the phone is not on the home network
    "presence_name": E("PRESENCE_NAME", "Street phone"),
    "presence_mac": E("PRESENCE_MAC", "").lower(),      # the street phone's Wi-Fi address (its IP changes); empty = presence check off
    "presence_ip": E("PRESENCE_IP", ""),                # optional extra address to try first
    "presence_every_s": 60,                             # ping the phone this often
    "main_away_min": 15,                                # main phone: no request from it and no ping answer for this long while the street
                                                        # phone is home = it left the house on its own: pause the timer, no silent alarm (0 = off)
    "main_flat_h": 3,                                   # main phone sends samples but its counter has not moved for this long (day hours)
    "main_flat_steps": 800,                             # while the watch or street phone counted at least this many: restart its step keeper,
                                                        # and notify if that happens twice in a row (0 h = off)
    "street_silent_min": 120,                           # street phone home (answers pings) but no upload for this long: notify (0 = off)
    "battery_warn_pct": 40,                             # street phone: warn at or below this battery % (when not charging)
    "presence_away_min": 8,                             # no ping reply for this long = away
    "trip_mode": False,                                 # on a trip the home network is not there: presence is ignored (never away), the timer runs from the steps you carry
    "trip_auto_off_min": 10,                            # trip mode ends by itself once the presence phone has answered the Pi's pings for this long (0 = never)
    "health_main_late_min": 30, "health_main_bad_min": 50,       # Connections block: orange / red when the main phone's last step sample is this old (20 min uploads)
    "health_watch_late_min": 30, "health_watch_bad_min": 60,     # the watch's newest minute (20 min syncs)
    "health_street_late_min": 30, "health_street_bad_min": 240,  # the street phone's last ping answer or sample
}
WALK_HOLD_S = 60      # keep reporting fast this long after the last walking seen
SET = copy.deepcopy(DEFAULTS)

lock = threading.Lock()
S = {"last_move": time.time(), "snooze_start": 0.0, "snooze_until": 0.0, "snooze_kind": "", "last_sample": 0.0, "walk_until": 0.0, "stats_flush": 0.0, "alarm_test": 0, "last_alarm": 0.0, "last_alarm_level": 0,
     "l4_since": 0.0, "l4_repeat": 0, "l4_alarm_repeat": 0, "quiet_phase": False,
     "timers_out": False, "dismiss": False,
     "street": {"last_t": 0.0, "last_n": None, "uploaded_at": 0.0, "battery": None, "plugged": None, "up_t": 0.0},
     "watch": {"through": 0, "uploaded_at": 0.0, "final": 0},     # newest watch minute received, and when we last heard from the watch loop
     "walk": {"start": 0.0, "last_step": 0.0},        # Walk button: fast mode runs while steps keep coming
     "pause_start": 0.0, "pause_until": 0.0, "pause_free": False, "pause_reason": "", "route": "main",           # pause bank spent: the sitting clock is frozen between these
     "away_log": [],                                   # [[start, end], ...] of past away periods (a walk in one resets the timer to its end)
     "main_seen": time.time(), "main_away": False, "main_away_since": 0.0,
     "main_up": 0.0, "flat_ref": 0.0, "flat_n": 0, "keeper_rk": 0,     # main counter last rose; main_flat_eval's window start, count, restart id
     "kb_zero_since": 0.0, "kb_last_t": 0.0, "kb_ok_t": 0.0, "keeper_deaf_told": 0.0,   # keeper_blocks: first and last deaf reading, last hearing one
     "batt_told": 0.0, "street_silent_told": 0.0, "watch_link_told": 0.0, "watch_export_told": 0.0, "home_since": time.time(), "main_ip": "",
     "away": False, "away_start": 0.0, "trip_home_since": 0.0, "last_home": time.time(), "phone_ip": "", "last_ping": None,
     "brisk_move": time.time(), "brisk_sent": 0, "brisk_repeat": 0.0, "b4_since": 0.0, "b4_repeat": 0, "brisk_quiet": False,   # the brisk clock
     "goal_t": 0.0, "quiet_seen": 0.0, "stale_told": 0.0, "level_sent": 0, "last_repeat": 0.0, "steps": None, "started": time.time()}
# Pause bank (reward.json): minutes earned by walking beyond the goal (runs) and outside (outings), spent as a real pause.
RW = {"bank": 0.0, "cs": 0.0, "run": None, "last": None, "celebrate_t": 0.0, "log": [], "outings": [], "best": {"day": "", "level": 0}}
samples = deque()
stats = {}            # "YYYY-MM-DD" -> day record
stats_dirty = False
mins = {}             # minute (unix time, multiple of 60) -> [main phone, street phone, watch, ride] steps in that minute; the merged value is the max
rides = []            # uploaded cycling activities (rides.json), newest last: id, start, end, steps, and the minutes they were credited to
mins_appended = 0
watch_ups = deque()   # [unix time, newest watch minute] of every watch upload, last 24 h (tells when the watch data was alive)
reports = deque()     # [unix time, counter value(, 1 if added by hand)] of every phone report, last 24 h
reason_log = deque(maxlen=200)   # justified pauses, newest last: {"t", "min", "reason", "sit_before", "sit_after"} (pauses.jsonl)
pings = deque()       # [unix time, 1 if the phone answered else 0, round-trip ms or None, address tried] every presence ping, last 7 days
battery_log = deque()   # [unix time, percent, 1 if charging(, more)] of every reading from the street phone, last 60 days
battery_main = deque()  # the same for the main phone (main-loop.sh), last 30 days
battery_watch = deque() # the watch's battery level [time, percent, 0] from Gadgetbridge's export (since 2026-12-12), last 30 days
wrows_appended = 0      # lines appended to watch_rows.jsonl since it was last rewritten
usage = deque()         # [5-minute bin start, queries, different domains] of the main phone in Pi-hole, last 30 days
pings_appended = 0    # lines appended to pings.jsonl since it was last rewritten
appended = 0          # lines appended to reports.jsonl since it was last rewritten compactly


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


# ---------- persistence ----------
def write_json(name, obj):
    path = os.path.join(DATA, name)
    try:
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(obj, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError as e:
        log("not saved:", name, e)


def read_json(name):
    try:
        with open(os.path.join(DATA, name)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


TOLD_KEYS = ("stale_told", "street_silent_told", "watch_link_told", "batt_told", "flat_ref", "flat_n", "main_up",
             "keeper_deaf_told", "kb_zero_since", "kb_last_t", "kb_ok_t", "watch_export_told")   # alarm gaps survive a restart


def save_state():
    """Snooze and the time of the last movement, so a restart does not reset the sitting timer."""
    write_json("state.json", {"snooze_until": S["snooze_until"], "snooze_kind": S["snooze_kind"],
                              "snooze_start": S["snooze_start"],
                              "last_move": S["last_move"], "brisk_move": S["brisk_move"], "saved_at": time.time(),
                              "away": S["away"], "away_start": S["away_start"], "last_home": S["last_home"],
                              "phone_ip": S["phone_ip"], "away_log": S["away_log"], "main_ip": S["main_ip"],
                              "pause_start": S["pause_start"], "pause_until": S["pause_until"], "pause_free": S["pause_free"],
                              "pause_reason": S["pause_reason"],
                              **{k: S[k] for k in TOLD_KEYS}})


def save_settings():
    write_json("settings.json", SET)


def append_report(rec):
    """One line per report, flushed to disk at once: a crash or power cut loses nothing."""
    global appended
    try:
        with open(os.path.join(DATA, "reports.jsonl"), "a") as f:
            f.write(json.dumps(rec) + "\n")   # no fsync: one per report would wear the SD card
        appended += 1
    except OSError as e:
        log("report not saved:", e)


def append_ping(rec):
    """One line per ping, no fsync (a power cut can lose the last few)."""
    global pings_appended
    try:
        with open(os.path.join(DATA, "pings.jsonl"), "a") as f:
            f.write(json.dumps(rec) + "\n")
        pings_appended += 1
    except OSError as e:
        log("ping not saved:", e)


def compact_pings():
    """Rewrite pings.jsonl with only the pings still kept."""
    global pings_appended
    path = os.path.join(DATA, "pings.jsonl")
    try:
        with open(path + ".tmp", "w") as f:
            for x in pings:
                f.write(json.dumps(x) + "\n")
        os.replace(path + ".tmp", path)
        pings_appended = 0
    except OSError as e:
        log("pings not compacted:", e)


def compact_reports():
    """Rewrite reports.jsonl with only the reports still kept (last 24 h)."""
    global appended
    path = os.path.join(DATA, "reports.jsonl")
    try:
        with open(path + ".tmp", "w") as f:
            for r in reports:
                f.write(json.dumps(r) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(path + ".tmp", path)
        appended = 0
    except OSError as e:
        log("reports not compacted:", e)


def append_watch_up(rec):
    try:
        with open(os.path.join(DATA, "watch_ups.jsonl"), "a") as f:
            f.write(json.dumps(rec) + "\n")
    except OSError as e:
        log("watch upload not saved:", e)


def append_watch_rows(recs, t):
    """Every change the watch data makes to a minute: [upload time, minute, old steps, new steps], in watch_rows.jsonl.
    Shows when each minute first arrived and whether it was corrected later (how fresh the watch data really is).
    Rewritten without lines older than KEEP_WATCH_H every few thousand lines."""
    global wrows_appended
    path = os.path.join(DATA, "watch_rows.jsonl")
    try:
        with open(path, "a") as f:
            f.writelines(json.dumps([int(t)] + r) + "\n" for r in recs)
        wrows_appended += len(recs)
        if wrows_appended >= 5000:
            compact_jsonl("watch_rows.jsonl", t - KEEP_WATCH_H * 3600)
            wrows_appended = 0
    except OSError as e:
        log("watch rows not saved:", e)


def compact_jsonl(name, cut):
    """Rewrite a jsonl file of lists without the lines whose first item (a unix time) is before cut."""
    path = os.path.join(DATA, name)
    keep = []
    try:
        with open(path) as f:
            for line in f:
                try:
                    x = json.loads(line)
                    if isinstance(x, list) and x and isinstance(x[0], (int, float)) and x[0] >= cut:
                        keep.append(line if line.endswith("\n") else line + "\n")
                except ValueError:
                    pass
        with open(path + ".tmp", "w") as f:
            f.writelines(keep)
        os.replace(path + ".tmp", path)
    except OSError:
        pass


def append_min(m, i, v):
    """One line per change to a minute: [minute, source, steps]; the last line for a minute and source wins."""
    global mins_appended
    try:
        with open(os.path.join(DATA, "minutes.jsonl"), "a") as f:
            f.write(json.dumps([m, i, v]) + "\n")       # no fsync, like the reports
        mins_appended += 1
    except OSError as e:
        log("minute not saved:", e)


def compact_mins(t):
    """Drop minutes older than KEEP_MIN_H and rewrite minutes.jsonl from what is left."""
    global mins_appended
    for m in [m for m in mins if m < t - KEEP_MIN_H * 3600]:
        del mins[m]
    path = os.path.join(DATA, "minutes.jsonl")
    try:
        with open(path + ".tmp", "w") as f:
            for m in sorted(mins):
                for i, v in enumerate(mins[m]):
                    if v:
                        f.write(json.dumps([m, i, v]) + "\n")
        os.replace(path + ".tmp", path)
        mins_appended = 0
    except OSError as e:
        log("minutes not compacted:", e)


def flush_stats(force=False):
    global stats_dirty
    S["stats_flush"] = time.time()
    if stats_dirty or force:
        cutoff = time.strftime("%Y-%m-%d", time.localtime(time.time() - KEEP_DAYS * 86400))
        for k in [k for k in stats if k < cutoff]:
            del stats[k]
        write_json("stats.json", stats)
        stats_dirty = False


def load():
    d = read_json("state.json") or {}
    S["snooze_until"] = float(d.get("snooze_until", 0))
    S["snooze_kind"] = d.get("snooze_kind", "")
    S["snooze_start"] = float(d.get("snooze_start", 0))
    for k in TOLD_KEYS:                  # a restart must not repeat an alarm sent minutes before
        if isinstance(d.get(k), (int, float)) and 0 <= d[k] <= time.time():
            S[k] = type(S[k])(d[k])
    S["away_log"] = [[float(a), float(b)] for a, b in (d.get("away_log") or []) if isinstance(a, (int, float)) and isinstance(b, (int, float))][-20:]
    wj = read_json("watch.json")
    if isinstance(wj, dict):
        S["watch"].update({k: wj[k] for k in ("through", "uploaded_at", "final") if isinstance(wj.get(k), (int, float))})
    try:
        with open(os.path.join(DATA, "watch_ups.jsonl")) as f:
            for line in f:
                try:
                    x = json.loads(line)          # [time, through] or, from main-loop.sh, [time, through, kept, changed, syncs]
                    if isinstance(x, list) and len(x) >= 2 and x[0] >= time.time() - KEEP_WATCH_H * 3600:
                        watch_ups.append(x)
                except ValueError:
                    pass
        if watch_ups:                         # rewrite without the old lines
            with open(os.path.join(DATA, "watch_ups.jsonl.tmp"), "w") as f:
                f.writelines(json.dumps(x) + "\n" for x in watch_ups)
            os.replace(os.path.join(DATA, "watch_ups.jsonl.tmp"), os.path.join(DATA, "watch_ups.jsonl"))
    except OSError:
        pass
    rj = read_json("rides.json")
    if isinstance(rj, list):
        rides[:] = [x for x in rj if isinstance(x, dict) and isinstance(x.get("mins"), list) and x.get("id")]
    cut_m = time.time() - KEEP_MIN_H * 3600
    try:
        with open(os.path.join(DATA, "minutes.jsonl")) as f:
            for line in f:
                try:
                    m, i, v = json.loads(line)
                    if m >= cut_m and i in (0, 1, 2, 3) and v >= 0:
                        mins.setdefault(int(m), [0, 0, 0, 0])[i] = int(v)
                except (ValueError, TypeError):
                    pass                  # a half-written last line after a power cut
    except OSError:
        pass
    if mins:
        compact_mins(time.time())
    saved = read_json("settings.json") or {}
    # settings saved before the watch was added: the 1 min snooze became the Walk button, and the old 60 s report
    # interval was only the default (the phone now samples every minute and uploads every 5 min)
    if saved.get("snooze_opts") and [1, 0] in saved["snooze_opts"] and len(saved["snooze_opts"]) > 1:
        saved["snooze_opts"] = [x for x in saved["snooze_opts"] if x != [1, 0]]
    if saved.get("report_idle_s") == 60:
        saved["report_idle_s"] = DEFAULTS["report_idle_s"]
    # settings saved before the brisk clock (2026-12-08): the 5-min goal moved to it, the sitting clock wants 30 min
    if saved and "brisk_steps" not in saved and saved.get("move_window_s") == 300:
        saved["move_window_s"] = DEFAULTS["move_window_s"]
    ok, _ = validate(saved)
    SET.update(ok)
    S["phone_ip"] = str(d.get("phone_ip") or "")
    S["main_ip"] = str(d.get("main_ip") or "")
    if float(d.get("pause_until") or 0) > time.time() and float(d.get("pause_start") or 0) > 0:   # a pause running across a restart
        S["pause_start"], S["pause_until"], S["pause_free"] = float(d["pause_start"]), float(d["pause_until"]), bool(d.get("pause_free"))
        S["pause_reason"] = str(d.get("pause_reason") or "")
    rw = read_json("reward.json")
    if isinstance(rw, dict):
        RW.update({k: rw[k] for k in RW if k in rw})
    if not RW["cs"]:
        RW["cs"] = float(int(time.time()) // 60 * 60)      # steps from before the bank existed earn nothing
    lh = float(d.get("last_home") or 0)
    if 0 < lh <= time.time() and time.time() - lh < 86400:     # when the phone was last seen, so a restart does not give 5 min of grace
        S["last_home"] = lh
    if d.get("away") and float(d.get("away_start") or 0) > 0:      # stay away across a restart; the next ping decides
        S["away"], S["away_start"], S["last_home"] = True, float(d["away_start"]), float(d.get("last_home") or d["away_start"])
        log("restored: away since", time.strftime("%H:%M", time.localtime(S["away_start"])))
    lm, t = d.get("last_move"), time.time()
    try:
        saved = float(d.get("saved_at") or os.path.getmtime(os.path.join(DATA, "state.json")))
    except OSError:
        saved = 0.0
    # Keep the old timer however old it is (you may have sat for an hour). Drop it only when the
    # service itself was down longer than the phone-silent limit (Pi off for hours): then we know nothing.
    if isinstance(lm, (int, float)) and 0 < t - lm and 0 <= t - saved <= SET["stale_min"] * 60:
        S["last_move"] = lm
        bm = d.get("brisk_move")
        S["brisk_move"] = bm if isinstance(bm, (int, float)) and 0 < t - bm else lm
        log("sitting timer restored:", round((t - lm) / 60, 1), "min, brisk", round((t - S["brisk_move"]) / 60, 1), "min")
    else:
        log("sitting timer not restored (service was down", round((t - saved) / 60), "min)")
    rp = []
    try:
        with open(os.path.join(DATA, "reports.jsonl")) as f:
            for line in f:
                try:
                    rp.append(json.loads(line))
                except ValueError:
                    pass                  # a half-written last line after a power cut
    except OSError:
        rp = read_json("reports.json") or []   # older format
    cut = time.time() - KEEP_REPORTS_H * 3600
    good = sorted((x for x in rp if isinstance(x, list) and len(x) in (2, 3) and x[0] >= cut),
                  key=lambda x: x[0])
    reports.extend(good)
    if reports:
        compact_reports()
    real = [x for x in reports if len(x) == 2]       # reports added by hand do not count as the phone
    if real:                                          # a restart must not make the phone look silent
        S["last_sample"], S["steps"] = float(real[-1][0]), real[-1][1]
    try:
        with open(os.path.join(DATA, "pings.jsonl")) as f:
            for line in f:
                try:
                    x = json.loads(line)
                    if isinstance(x, list) and len(x) == 4 and x[0] >= time.time() - KEEP_PINGS_H * 3600:
                        pings.append(x)
                except ValueError:
                    pass                  # a half-written last line after a power cut
    except OSError:
        pass
    if pings:
        compact_pings()
        S["last_ping"] = pings[-1]
    try:
        with open(os.path.join(DATA, "pauses.jsonl")) as f:
            for line in f:
                try:
                    reason_log.append(json.loads(line))
                except ValueError:
                    pass
    except OSError:
        pass
    sj = read_json("street.json")
    if isinstance(sj, dict) and isinstance(sj.get("last_n"), int):
        S["street"].update({k: sj[k] for k in ("last_t", "last_n", "uploaded_at", "battery", "plugged", "up_t") if k in sj})
    # Rows with the extra fields (temperature, mA, state...) have 4 to 9 items. Before 2026-11-30 only 3-item rows were
    # loaded, so after a restart the page lost the extra fields until the file was rewritten.
    for name, dq, keep_h in (("battery.jsonl", battery_log, KEEP_BATT_H), ("battery_main.jsonl", battery_main, KEEP_BATT_MAIN_H),
                             ("battery_watch.jsonl", battery_watch, KEEP_BATT_WATCH_H)):
        try:
            with open(os.path.join(DATA, name)) as f:
                for line in f:
                    try:
                        x = json.loads(line)
                        if (isinstance(x, list) and 3 <= len(x) <= 9 and isinstance(x[0], (int, float))
                                and x[0] >= time.time() - keep_h * 3600):
                            dq.append(x)
                    except ValueError:
                        pass
        except OSError:
            pass
    compact_jsonl("watch_rows.jsonl", time.time() - KEEP_WATCH_H * 3600)
    compact_jsonl("usage_main.jsonl", time.time() - KEEP_USAGE_H * 3600)
    try:
        with open(os.path.join(DATA, "usage_main.jsonl")) as f:
            for line in f:
                try:
                    x = json.loads(line)
                    if isinstance(x, list) and len(x) == 3 and all(isinstance(v, int) for v in x) and (not usage or x[0] > usage[-1][0]):
                        usage.append(x)
                except ValueError:
                    pass
    except OSError:
        pass
    st = read_json("stats.json")
    if isinstance(st, dict):
        stats.update(st)


# ---------- settings ----------
def validate(d):
    """Return (clean dict of valid keys, list of error strings)."""
    out, err = {}, []

    def num(key, lo, hi, cast=int):
        if key in d:
            try:
                v = cast(d[key])
                if not lo <= v <= hi:
                    raise ValueError
                out[key] = v
            except (TypeError, ValueError):
                err.append(f"{key} must be between {lo} and {hi}")

    def hhmm(key):
        if key in d:
            v = str(d[key])
            try:
                h, m = v.split(":")
                if not (0 <= int(h) < 24 and 0 <= int(m) < 60 and len(v) == 5):
                    raise ValueError
                out[key] = v
            except ValueError:
                err.append(f"{key} must look like 07:30")

    for key in ("enabled", "quiet_enabled", "phone_alarm", "presence_enabled", "exp_on", "main_lock_idle", "night_off", "step_keeper", "brisk_on", "trip_mode"):
        if key in d:
            out[key] = bool(d[key])
    num("move_steps", 10, 5000)
    num("light_steps", 10, 5000)
    num("ride_group_gap_min", 0, 720)
    num("brisk_steps", 10, 5000)
    num("brisk_window_s", 60, 3600)
    num("brisk_every_min", 30, 720)
    if "light_tiers" in d:
        try:
            tr = [[int(a), int(b)] for a, b in d["light_tiers"]]
            if not 1 <= len(tr) <= 6 or any(not 1 <= a <= 100000 or not 1 <= b <= 168 for a, b in tr) or [a for a, _ in tr] != sorted({a for a, _ in tr}, reverse=True):
                raise ValueError
            out["light_tiers"] = tr
        except (TypeError, ValueError):
            err.append("light_tiers needs 1-6 pairs [steps, hours], steps 1-100000 from the largest down, hours 1-168")
    num("move_window_s", 60, 3600)
    num("stale_min", 5, 240)
    if "alarm_package" in d:
        pk = str(d["alarm_package"]).strip()
        if re.fullmatch(r"[A-Za-z0-9._]{0,80}", pk):
            out["alarm_package"] = pk
        else:
            err.append("alarm_package must be an Android package name such as com.google.android.deskclock (or empty)")
    num("alarm_ring_s", 10, 1800)
    num("loud_limit_min", 0, 1440)
    num("backoff_max_s", 20, 3600)
    num("notif_backoff_max_s", 20, 3600)
    num("report_idle_s", 5, 3600)
    num("report_walk_s", 2, 120)
    num("walk_spm", 5, 200)
    num("walk_snooze_min", 1, 60)
    num("walk_upload_s", 5, 300)
    num("walk_sync_s", 2, 59)        # must stay under 60: that is how the phone loop knows a Walk is on
    num("walk_idle_s", 30, 600)
    num("walk_wait_s", 30, 600)
    num("goal_celebrate_s", 5, 600)
    num("day_pause_steps", 1000, 100000)
    num("reward_step_steps", 10, 2000)
    num("reward_step_s", 30, 900)
    num("reward_min_per_step", 1, 60)
    num("bank_cap_min", 10, 1440)
    num("ride_bank_pct", 0, 200)
    num("ride_bank_max_min", 0, 180)
    num("ride_bank_fresh_h", 1, 168)
    num("outing_base_per_h", 0, 5000)
    num("outing_min_min", 5, 600)
    num("watch_every_s", 30, 3600)
    num("ride_ref_kmh", 5, 60, float)
    num("ride_ref_hr_pct", 20, 100)
    num("ride_spm", 20, 250)
    num("ride_max_spm", 20, 300)
    num("hr_rest", 30, 100)
    num("hr_max", 120, 230)
    num("main_batt_s", 0, 3600)
    num("main_sample_s", 10, 3600)
    num("night_batt_s", 0, 3600)
    if "usage_ignore" in d:
        try:
            re.compile(str(d["usage_ignore"]))
            out["usage_ignore"] = str(d["usage_ignore"])[:1000]
        except re.error as e:
            err.append(f"usage_ignore is not a valid regular expression: {e}")
    hhmm("exp_start")
    hhmm("exp_end")
    num("exp_skip_min", 0, 50)
    num("exp_settle_min", 0, 240)
    num("usage_domains", 2, 100)
    if "exp_variants" in d:
        v = d["exp_variants"]
        names = [n for n, _ in EXP_VARIANTS_ALL]
        if isinstance(v, list) and 1 <= len(v) <= 12 and all(x in names for x in v):
            out["exp_variants"] = list(v)
        else:
            err.append("exp_variants must be a list of 1-12 of: " + ", ".join(names))
    num("presence_every_s", 10, 300)
    num("presence_away_min", 1, 240)
    num("trip_auto_off_min", 0, 1440)
    for k in ("main", "watch", "street"):
        num(f"health_{k}_late_min", 1, 1440)
        num(f"health_{k}_bad_min", 1, 2880)
    num("battery_warn_pct", 5, 90)
    num("street_silent_min", 0, 10080)
    num("main_flat_h", 0, 24)
    num("main_flat_steps", 100, 20000)
    num("main_away_min", 0, 720)
    if "presence_mac" in d:
        mac = str(d["presence_mac"]).strip().lower()
        if re.fullmatch(r"([0-9a-f]{2}:){5}[0-9a-f]{2}", mac):
            out["presence_mac"] = mac
        else:
            err.append("presence_mac must look like aa:bb:cc:dd:ee:ff")
    if "presence_ip" in d:
        ip = str(d["presence_ip"]).strip()
        if re.fullmatch(r"(\d{1,3}\.){3}\d{1,3}|", ip) and all(int(x) < 256 for x in ip.split(".") if x):
            out["presence_ip"] = ip
        else:
            err.append("presence_ip must be an IPv4 address such as 192.168.0.6 (or empty)")
    if "presence_name" in d:
        nm = str(d["presence_name"]).strip()
        if 1 <= len(nm) <= 40:
            out["presence_name"] = nm
        else:
            err.append("presence_name must be 1-40 characters")
    hhmm("quiet_start")
    hhmm("quiet_end")
    if "levels_min" in d:
        try:
            lv = [float(x) for x in d["levels_min"]]
            if len(lv) != 4 or lv != sorted(lv) or len(set(lv)) != 4 or lv[0] < 1 or lv[3] > 600:
                raise ValueError
            out["levels_min"] = lv
        except (TypeError, ValueError):
            err.append("levels_min needs 4 increasing minutes, each between 1 and 600")
    if "snooze_opts" in d:
        try:
            ops = [[int(m), int(b)] for m, b in d["snooze_opts"]]
            if not 1 <= len(ops) <= 6 or any(not 1 <= m <= 600 or not 0 <= b <= 1000 for m, b in ops):
                raise ValueError
            out["snooze_opts"] = ops
        except (TypeError, ValueError):
            err.append("snooze_opts needs 1-6 pairs: minutes 1-600 and a sitting limit 0-1000 (0 = no limit)")
    if "notif" in d:
        base = copy.deepcopy(SET["notif"])
        try:
            if not isinstance(d["notif"], dict):
                raise ValueError("notif must be an object")
            for typ, v in d["notif"].items():
                if typ not in base or not isinstance(v, dict):
                    raise ValueError(f"unknown notification {typ}")
                for k, lo, hi in (("title", 1, 60), ("msg", 1, 200)):
                    if k in v:
                        txt = str(v[k]).strip()
                        if not lo <= len(txt) <= hi:
                            raise ValueError(f"{typ} {k} must be {lo}-{hi} characters")
                        base[typ][k] = txt
                if "prio" in v:
                    p = int(v["prio"])
                    if not 1 <= p <= 5:
                        raise ValueError(f"{typ} priority must be 1-5")
                    base[typ]["prio"] = p
                if "on" in v and "on" in base[typ]:
                    base[typ]["on"] = bool(v["on"])
                if "alarm_text" in base[typ] and "alarm_text" in v:
                    txt = str(v["alarm_text"]).strip()
                    # emojis allowed; no quotes, backslashes or control characters (the phone script passes it on)
                    if not (1 <= len(txt) <= 60) or re.search(r'["\\`]|[\x00-\x1f]', txt):
                        raise ValueError(f"{typ} alarm label must be 1-60 characters without quotes, backslashes or line breaks")
                    base[typ]["alarm_text"] = txt
                if "alarm_mode" in base[typ]:
                    if "alarm_mode" in v:
                        if v["alarm_mode"] not in ("off", "timer", "speech"):
                            raise ValueError(f"{typ} alarm type must be off, timer or speech")
                        base[typ]["alarm_mode"] = v["alarm_mode"]
                    for k, lo, hi in (("alarm_volume", 10, 100), ("alarm_repeat_s", 10, 3600)):
                        if k in v:
                            x = int(v[k])
                            if not lo <= x <= hi:
                                raise ValueError(f"{typ} {k} must be {lo}-{hi}")
                            base[typ][k] = x
                if "repeat_s" in v and "repeat_s" in base[typ]:
                    r = int(v["repeat_s"])
                    hi = 3600 if typ.startswith(("level", "brisk")) else 86400     # device alerts repeat every few hours
                    if not 0 <= r <= hi:
                        raise ValueError(f"{typ} repeat must be 0-{hi} s (0 = once)")
                    base[typ]["repeat_s"] = r
            out["notif"] = base
        except (TypeError, ValueError) as e:
            err.append(str(e))
    return out, err


# ---------- stats ----------
def day(t=None):
    k = time.strftime("%Y-%m-%d", time.localtime(t or time.time()))
    if k not in stats:
        stats[k] = {"steps": 0, "hourly": [0] * 24, "reminders": [0, 0, 0, 0],
                    "snoozes": {"meeting": 0, "nap": 0}, "moves": 0, "longest_min": 0.0,
                    "src": [0, 0, 0, 0]}
    return stats[k]


def bump(fn):
    global stats_dirty
    fn(day())
    stats_dirty = True


# ---------- notifications ----------
def sitting_min(t=None):
    """Minutes sitting; frozen while away or while a pause from the bank runs. A snooze mutes reminders but the timer keeps counting."""
    t = t or time.time()
    end = S["away_start"] if S["away"] else min(t, S["pause_start"]) if S["pause_start"] else t
    return max(0.0, end - S["last_move"]) / 60


def brisk_min(t=None):
    """Minutes since the last brisk walk; frozen like the sitting timer (away, a bank pause)."""
    t = t or time.time()
    end = S["away_start"] if S["away"] else min(t, S["pause_start"]) if S["pause_start"] else t
    return max(0.0, end - S["brisk_move"]) / 60


def brisk_levels():
    """Minutes of the 4 brisk reminders: brisk_every_min, then the gaps of the sitting levels (180, 190, 200, 210)."""
    lv = SET["levels_min"]
    return [SET["brisk_every_min"] + v - lv[0] for v in lv]


def brisk_passed(t):
    return sum(1 for v in brisk_levels() if (t - S["brisk_move"]) / 60 >= v)


def dur_txt(m):
    """45 min, 3 h 05."""
    m = int(m)
    return f"{m} min" if m < 60 else f"{m // 60} h {m % 60:02d}"


def brisk_note(t):
    """The line main reminders end with: when the brisk walk is due."""
    if not SET["brisk_on"]:
        return ""
    left = brisk_levels()[0] - brisk_min(t)
    return f" \U0001F45F Brisk walk due in {dur_txt(math.ceil(left))}." if left > 0 else f" \U0001F45F Brisk walk overdue {dur_txt(-left)}."


def is_reminder(typ):
    """level1-4 and brisk1-4: they get the snooze buttons."""
    return typ[-1:].isdigit() and typ.startswith(("level", "brisk"))


def avail_snoozes(mins):
    """Snooze lengths offered at this sitting time, longest first: long snoozes disappear as you sit longer."""
    return sorted({m for m, below in SET["snooze_opts"] if not below or mins < below}, reverse=True)


def action_buttons(mins, seq=""):
    """ntfy allows 3 buttons: Walk (a short snooze plus close watching of your steps), then the 2 longest
    snoozes available right now, shortest first. seq = this notification's id, so its button can replace it (confirm)."""
    def mk(label, path):
        return f"http, {label}, {PUBLIC}{path}{'&' if '?' in path else '?'}n={seq}, method=POST, headers.X-Token={TOKEN}"     # no clear: a failure shows ❌️ on the button, a success is replaced by confirm()
    ms = sorted(avail_snoozes(mins)[:2])
    return "; ".join([mk("Walk", "/walk")] + [mk(f"{m} min", f"/snooze?min={m}") for m in ms])


# Messages about the street phone itself (battery, silent) go to their own topic: TOPIC + "-phone".
PHONE_ICONS = {"silent": "steps-main", "main_flat": "steps-main", "keeper_deaf": "steps-main", "street_silent": "steps-street",   # one icon per device
               "battery": "steps-street-battery", "watch_link": "steps-watch", "watch_export": "steps-watch"}
PHONE_TYPES = ("battery", "silent", "street_silent", "main_flat", "keeper_deaf", "watch_link", "watch_export")
# Icon beside each notification (PNG files served by the proxy, sources in pi/ntfy/icons/).
ICON_BASE = E("NTFY_ICON_BASE", "http://ntfy.lan/icons").rstrip("/")
NTFY_PUBLIC_HOST = E("NTFY_PUBLIC_HOST", "ntfy.lan")       # how the phones reach ntfy (for the street phone's subscribe link)
ICON_GOOD = ("moved", "snoozed", "snooze_end")


SHOWN = {}      # type -> (topic suffix, id) of its newest reminder, so a repeat can take its place


def take_down(typ):
    """Remove the last copy of this reminder from the phone, right before a repeat is sent: one notification per level
    instead of a pile. Each copy has its own id on purpose. Re-using the id would update it without a sound (the app
    alerts once per id), and ntfy keeps removals in its cache, so one replayed after a reconnect could remove the
    current copy; this way it only names one that is already gone."""
    suffix, seq = SHOWN.pop(typ, ("", ""))
    if not (TOPIC and seq):
        return
    try:
        urllib.request.urlopen(urllib.request.Request(f"{NTFY_URL}/{TOPIC}{suffix}/{seq}", method="DELETE"), timeout=5).read()
    except Exception as e:  # the old copy just stays; the reminder itself matters more
        log("could not remove the previous reminder:", e)


def confirm(seq, title, msg):
    """A tapped button worked: replace its notification by a silent one with a green check (ntfy tag white_check_mark).
    2 s later, because the app first redraws the old one with its own grey tick and would overwrite ours."""
    if not re.fullmatch(r"s[0-9a-f]{12}", seq or ""):
        return                                            # pressed on the web page, which shows it itself
    suffix = "-street" if route_street() else ""
    for typ in [k for k, v in SHOWN.items() if v[1] == seq]:
        del SHOWN[typ]                                    # it becomes the green check: a later repeat must not remove it
    th = threading.Timer(2, notify, (msg, 2, title, "white_check_mark"), {"topic_suffix": suffix, "icon": "steps-good", "cache": False, "seq": seq})
    th.daemon = True
    th.start()


def new_seq():
    return "s" + os.urandom(6).hex()


def notify(msg, prio=3, title="Move!", tags="walking", mins=None, topic_suffix="", icon="steps-remind", cache=True, seq=""):
    """Send to ntfy. mins is given for reminders: they get the buttons. cache=False: ntfy delivers it only to apps
    connected right now and keeps no copy for later (see uncached)."""
    if not TOPIC:
        log("NO TOPIC, would send:", prio, title, "|", msg)
        return
    h = {"Priority": str(prio), "Title": title, "Tags": tags, "Icon": f"{ICON_BASE}/{icon}.png"}
    if not cache:
        h["Cache"] = "no"
    if mins is not None:
        seq = seq or new_seq()
        h["Actions"] = action_buttons(mins, seq)
    if seq:
        h["X-Sequence-ID"] = seq
    try:
        req = urllib.request.Request(f"{NTFY_URL}/{TOPIC}{topic_suffix}", data=msg.encode(), headers=h, method="POST")
        urllib.request.urlopen(req, timeout=5).read()
    except Exception as e:  # ntfy down: log and carry on
        log("ntfy failed:", e)


def uncached(typ, n):
    """Alerts that repeat while their cause lasts go out without ntfy's cache: a phone out of reach got the whole backlog
    at once when it was back (12-05, 3.5 h out: 13 "MOVE NOW", 2 "Still sitting" and 6 "silent" together). A phone that
    is home gets them at once anyway (the app keeps a connection, instant delivery). "silent" is useful only then: it
    goes to the phone that is silent. Sitting levels sent once (repeat 0) keep the cache."""
    return typ in ("silent", "giveup") or (is_reminder(typ) and n.get("repeat_s", 0) > 0)


def route_street(t=None):
    """Trip mode only: when the street phone's counter rose more recently than the main phone's, the street phone is
    the one in your pocket (the main phone was left in the room). Then sitting reminders go to the street phone's
    ntfy topic (TOPIC-street) instead of the main one, the main phone plays no alarm, and the main phone's
    "counter flat" alert is not sent. Logs when the choice changes."""
    want = "street" if SET["trip_mode"] and S["street"].get("up_t", 0.0) > S["main_up"] else "main"
    if want != S["route"]:
        S["route"] = want
        log("reminders now go to the", want, "phone" + (" (it moved last)" if SET["trip_mode"] else " (trip mode off)"))
    return want == "street"


class _Fmt(dict):
    def __missing__(self, k):
        return "{" + k + "}"


def send(typ, test=False, again=False, **ctx):
    """Send the notification of this type with the texts and priority from the settings, unless it is switched off.
    again = a repeat: it takes the place of the last one of this type (take_down)."""
    n = SET["notif"][typ]
    if not n.get("on", True) and not test:
        return
    mins = sitting_min()
    ctx.setdefault("min", int(mins))
    ctx.setdefault("stale", SET["stale_min"])
    ctx.setdefault("steps", S["steps"] or 0)
    t = time.time()
    if typ.startswith("brisk"):
        ctx.setdefault("since", dur_txt(brisk_min(t)))
        ctx.setdefault("goal", brisk_goal(t))
        ctx.setdefault("win", -(-SET["brisk_window_s"] // 60))
    try:
        msg, title = n["msg"].format_map(_Fmt(ctx)), n["title"].format_map(_Fmt(ctx))
    except (ValueError, IndexError, AttributeError):
        msg, title = n["msg"], n["title"]
    if typ.startswith("level"):
        msg += brisk_note(t)
    suffix, seq = "-phone" if typ in PHONE_TYPES else "-street" if route_street(t) else "", ""
    if again:
        take_down(typ)
    if not test and (is_reminder(typ) or typ == "giveup"):
        seq = new_seq()
        SHOWN[typ] = (suffix, seq)
    notify(msg, n["prio"], title, TAGS.get(typ, "walking"), mins if is_reminder(typ) else None, suffix,
           PHONE_ICONS.get(typ, "steps-phone") if typ in PHONE_TYPES else "steps-good" if typ in ICON_GOOD else "steps-remind",
           cache=not uncached(typ, n), seq=seq)


def alarm_label(code):
    """The timer label / spoken phrase of this alarm (code: n = sitting level n, 10 + n = brisk level n) with {min},
    {since} and {time} filled in. Emojis are dropped for speech."""
    cfg = SET["notif"][f"level{code % 10}"]
    text = SET["notif"][f"brisk{code % 10}"]["alarm_text"] if code > 10 else cfg["alarm_text"]
    ctx = _Fmt(min=int(sitting_min()), since=dur_txt(brisk_min()), time=time.strftime("%H:%M"))
    try:
        txt = text.format_map(ctx)
    except (ValueError, IndexError, AttributeError):
        txt = text
    if cfg["alarm_mode"] == "speech":
        txt = re.sub(r"[^\w .,!?'\-:]", "", txt).strip() or "Time to walk"
    return txt


def alarm_levels():
    """Numbers (1-4) of the levels that have a phone alarm."""
    return [i for i in range(1, 5) if SET["notif"][f"level{i}"]["alarm_mode"] != "off"]


def alarm_cur():
    """The reminder whose phone alarm may sound: n = sitting level n, else 10 + n = brisk level n (the sitting clock
    wins), 0 = none. A brisk level uses the alarm settings of the sitting level with the same number."""
    if S["level_sent"] >= 1:
        return S["level_sent"]
    if SET["brisk_on"] and S["brisk_sent"] >= 1 and not S["brisk_quiet"]:
        return 10 + S["brisk_sent"]
    return 0


def alarm_active(t):
    """True while the current level has a phone alarm and nothing pauses it."""
    snoozed = S["snooze_until"] and t < S["snooze_until"]
    code = alarm_cur()
    return bool(SET["phone_alarm"] and SET["enabled"] and code >= 1 and not snoozed and not S["away"] and not S["pause_start"] and not in_quiet(t)
                and not (code == 4 and S["quiet_phase"])
                and SET["notif"][f"level{code % 10}"]["alarm_mode"] != "off")


def alarm_due(now):
    """Which level's alarm the phone should play on this report (0 = none). Called once per report.
    A new level sounds at once; the same level repeats after its alarm_repeat_s."""
    test, S["alarm_test"] = S["alarm_test"], 0              # a Test button or debug call plays once
    if test:
        S["timers_out"] = True
        return test
    if alarm_active(now) and not route_street(now):         # trip, street phone carried: the main phone stays quiet
        lvl = alarm_cur()
        # never sooner than the timer needs to finish ringing (a Clock timer keeps going until it stops by itself)
        # With a Clock app named the phone dismisses the old timers before each new one, so the alarm interval alone
        # decides (you may well have dismissed it yourself). Without one old timers cannot be cleared and keep ringing
        # for the Clock app's own time, so wait that long.
        floor = 0 if SET["alarm_package"] else SET["alarm_ring_s"] + 10
        base = max(SET["notif"][f"level{lvl % 10}"]["alarm_repeat_s"], floor)
        gap = max(S["l4_alarm_repeat"], base) if lvl == 4 else base
        if floor and S["last_alarm"] and now - S["last_alarm"] < floor:
            return 0                                  # the previous timer may still be ringing, whatever the level
        if lvl != S["last_alarm_level"] or now - S["last_alarm"] >= gap:
            S["last_alarm"], S["last_alarm_level"] = now, lvl
            S["timers_out"] = True
            if lvl == 4:                              # back off: each alarm waits twice as long as the last
                S["l4_alarm_repeat"] = max(base, min(gap * 2, SET["backoff_max_s"]))
            return lvl
    return 0


# A phone alarm asked for by another home service (POST /api/alarm). In memory only and never logged: what it is about
# is not this service's business. It rings in quiet hours, while away and with the step alarms off too: the sender
# decides. The phone's held plan request answers within 2 s, then the phone uploads and gets the alarm in the reply.
EXT_TTL_S = 280         # not fetched by then (phone out of reach): dropped, the sender repeats what still matters
EXT_HOLD_S = 60         # after it rings: no step alarm or dismissal this long, they would silence it
EXT_RANG_S = 900        # a cancel dismisses the phone's timers only if ours rang this recently
EXT = {"alarm": None, "until": 0.0, "rang": 0.0, "dismiss_until": 0.0}


def ext_alarm(body, t):
    """Take a request: a new alarm replaces a waiting one. Caller holds the lock."""
    if body.get("cancel"):
        EXT["alarm"] = None
        if t - EXT["rang"] < EXT_RANG_S:
            EXT.update(rang=0.0, dismiss_until=t + EXT_TTL_S)
        return
    say = re.sub(r'["\\\x00-\x1f]', "", str(body.get("say") or "")).strip()[:80]
    EXT.update(alarm={"say": say or "Reminder", "vol": max(10, min(100, int(body.get("vol", 50))))}, until=t + EXT_TTL_S, dismiss_until=0.0)


def ext_waiting(t):
    """Something for the phone to fetch now: it is asked to report at once."""
    return bool(EXT["alarm"] and t < EXT["until"]) or t < EXT["dismiss_until"]


def ext_take(t):
    """The alarm to ring on this report, once, or None."""
    a, EXT["alarm"] = EXT["alarm"], None
    if a and t < EXT["until"]:
        EXT["rang"] = t
        return a
    return None


def begin_snooze(minutes, kind, t):
    """Start (or replace) a snooze. It mutes reminders and phone alarms; the sitting timer keeps counting."""
    want_dismiss()
    if S["snooze_until"] and t < S["snooze_until"]:
        log("snooze replaced:", S["snooze_kind"], "->", kind, f"({minutes} min)")   # one snooze at a time, no 'ended' for the old one
    S["snooze_start"] = t
    S["snooze_until"], S["snooze_kind"] = t + minutes * 60, kind
    save_state()
    bump(lambda d: d["snoozes"].__setitem__(kind, d["snoozes"].get(kind, 0) + 1))


def in_quiet(t):
    if not SET["quiet_enabled"]:
        return False
    try:
        a, b = SET["quiet_start"], SET["quiet_end"]
        lt = time.localtime(t)
        cur = lt.tm_hour * 60 + lt.tm_min
        s = int(a[:2]) * 60 + int(a[3:])
        e = int(b[:2]) * 60 + int(b[3:])
        if s == e:
            return False
        return (s <= cur < e) if s < e else (cur >= s or cur < e)
    except Exception:
        return False


def want_dismiss():
    """Timers were started on the phone and are no longer wanted: ask the phone to dismiss them at its next report."""
    if S["timers_out"]:
        S["dismiss"], S["timers_out"] = True, False


def reset(t, why):
    want_dismiss()
    S["last_move"] = t
    S["level_sent"] = 0
    S["last_repeat"] = 0.0
    if S["last_alarm_level"] < 10:                  # a brisk alarm stays the last one played
        S["last_alarm_level"] = 0
    S["l4_since"], S["l4_repeat"], S["l4_alarm_repeat"], S["quiet_phase"] = 0.0, 0, 0, False
    save_state()
    log("timer reset:", why)


def reset_brisk(t):
    """A brisk walk ended at t: the brisk clock starts again (the caller resets the sitting clock too)."""
    if S["brisk_sent"]:
        want_dismiss()
    S["brisk_move"] = t
    S["brisk_sent"], S["brisk_repeat"], S["b4_since"], S["b4_repeat"], S["brisk_quiet"] = 0, 0.0, 0.0, 0, False
    if S["last_alarm_level"] > 10:
        S["last_alarm_level"] = 0


# ---------- presence ----------
def presence_probe_on():
    """The Pi pings the presence phone (also during a trip, to notice that you are home again)."""
    return bool(SET["presence_enabled"] and SET["presence_mac"])


def presence_on():
    """Presence pauses the timer. Not on a trip: away from home nobody can ping the phone, so it would count as away for days."""
    return bool(presence_probe_on() and not SET["trip_mode"])


def trip_home_check(t, answered):
    """Trip mode ends by itself when the presence phone has answered pings for trip_auto_off_min in a row (you are home).
    Caller holds the lock."""
    if not SET["trip_mode"] or not answered:
        S["trip_home_since"] = 0.0
        return
    S["trip_home_since"] = S["trip_home_since"] or t
    lim = SET["trip_auto_off_min"] * 60
    if lim and t - S["trip_home_since"] >= lim:
        SET["trip_mode"] = False
        S["trip_home_since"] = 0.0
        save_settings()
        log("trip mode ended by itself:", SET["presence_name"], "answered at home for", SET["trip_auto_off_min"], "min")


def mark_home(t, ip=""):
    """The phone was seen on the home network (a ping reply or a report). Caller holds the lock."""
    S["last_home"] = t
    if ip:
        S["phone_ip"] = ip
    if S["away"]:
        resume_home(t)


def go_away():
    """Nothing seen for presence_away_min: pause the timer from the last time the phone was seen."""
    start = S["last_home"]
    if S["pause_start"]:
        end_pause(max(S["pause_start"], min(start, time.time())))     # being away pauses the timer anyway: the rest goes back to the bank
    if S["snooze_until"]:
        end_snooze(start)                   # the snooze ends here; being away keeps the pause going
    want_dismiss()                          # timers still ringing on the phone are cleared at its next report
    S["away"], S["away_start"] = True, start
    save_state()
    log("away: phone not seen since", time.strftime("%H:%M:%S", time.localtime(start)), "- timer paused at",
        round((start - S["last_move"]) / 60, 1), "min")


def resume_home(t):
    """Back home: the sitting timer carries on from where it stopped (it is not reset)."""
    shift = max(0.0, t - S["away_start"])
    S["away_log"] = [x for x in S["away_log"] if x[1] > t - 2 * 86400][-19:] + [[S["away_start"], t]]
    if S["last_move"] < S["away_start"]:
        S["last_move"] += shift
        for k in ("l4_since", "last_repeat", "last_alarm"):
            if S[k]:
                S[k] += shift
    if S["brisk_move"] < S["away_start"]:
        S["brisk_move"] += shift
        for k in ("b4_since", "brisk_repeat"):
            if S[k]:
                S[k] += shift
    RW["outings"] = [o for o in RW["outings"] if o["e"] > t - 2 * 86400][-9:] + [{"s": S["away_start"], "e": t, "done": False}]
    save_reward()
    S["away"], S["away_start"] = False, 0.0
    S["home_since"] = t
    S["level_sent"] = sum(1 for v in SET["levels_min"] if (t - S["last_move"]) / 60 >= v)   # levels already passed while paused do not sound again
    S["brisk_sent"] = max(S["brisk_sent"], brisk_passed(t))
    S["last_alarm_level"] = alarm_cur()
    save_state()
    log("home again after", round(shift / 60, 1), "min, timer continues at", round((t - S["last_move"]) / 60, 1), "min")


def arp_table():
    """[(ip, mac, complete)] from the host's neighbour table (the container shares the host network)."""
    rows = []
    try:
        with open(ARP_FILE) as f:
            next(f, None)
            for line in f:
                c = line.split()
                if len(c) >= 4:
                    rows.append((c[0], c[3].lower(), c[2] != "0x0"))
    except OSError:
        pass
    return rows


def ping_once(ip):
    """Two ICMP echoes with a 1 s wait each. Returns the average round trip in ms, or None."""
    try:
        r = subprocess.run(["ping", "-c", "2", "-W", "1", ip], capture_output=True, text=True, timeout=8)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    m = re.search(r"= [\d.]+/([\d.]+)/", r.stdout)
    return float(m.group(1)) if m else 0.0


def probe_phone():
    """Ping the phone at the address it had last, then at any other address the neighbour table lists for its MAC.
    A reply only counts if the table then shows the phone's MAC for that address (the address may have been reused)."""
    with lock:
        mac, hint, last = SET["presence_mac"], SET["presence_ip"], S["phone_ip"]
    cands = [x for x in (last, hint) if x]
    cands += [ip for ip, m, ok in arp_table() if m == mac and ok]
    cands += [ip for ip, m, ok in arp_table() if m == mac]
    seen, tried = set(), None
    for ip in cands:
        if ip in seen:
            continue
        seen.add(ip)
        if len(seen) > 4:
            break
        tried = ip
        rtt = ping_once(ip)
        if rtt is not None:
            owner = [m for a, m, ok in arp_table() if a == ip and ok]
            if not owner or owner[0] == mac:
                return ip, rtt
    return tried, None


MAIN_PING_AFTER_S = 300   # ping the main phone only when nothing came from it for this long (presence_loop)


def presence_loop():
    time.sleep(10)
    while True:
        every = 30
        try:
            with lock:
                on, every = presence_probe_on(), SET["presence_every_s"]
            if on:
                ip, rtt = probe_phone()
                t = time.time()
                with lock:
                    rec = [int(t), 1 if rtt is not None else 0, round(rtt, 1) if rtt is not None else None, ip or ""]
                    pings.append(rec)
                    append_ping(rec)
                    S["last_ping"] = rec
                    while pings and pings[0][0] < t - KEEP_PINGS_H * 3600:
                        pings.popleft()
                    if pings_appended >= 1440:
                        compact_pings()
                    if rtt is not None:
                        mark_home(t, ip)
                    trip_home_check(t, rtt is not None)
                # The main phone answers too (Wi-Fi on, even while its loop sleeps). Only after MAIN_PING_AFTER_S without a
                # request from it (its held requests come every 45 s or less and mark it seen), and not in quiet hours
                # (main_away_eval does not look then): every ping wakes it (dumpsys wifi counts ICMP wake-ups).
                with lock:
                    tn = time.time()
                    mip = S["main_ip"] if tn - S["main_seen"] > MAIN_PING_AFTER_S and not in_quiet(tn) else ""
                if mip and ping_once(mip) is not None:
                    S["main_seen"] = time.time()
        except Exception as e:
            log("presence error:", e)
        time.sleep(every)


def street_battery(pct, plugged, t):
    """Old phone script: one reading per upload (so only while home, when you can charge it). Caller holds the lock."""
    save_battery([int(t), pct, int(bool(plugged))], t)
    battery_warn(pct, plugged, t)


def battery_warn(pct, plugged, t):
    """Remember the latest reading and warn the main phone at or below battery_warn_pct unless it is charging or in
    quiet hours, at most once per repeat_s. Caller holds the lock."""
    st = S["street"]
    st["battery"], st["plugged"] = pct, plugged
    write_json("street.json", st)
    gap = SET["notif"]["battery"]["repeat_s"]
    if (pct <= SET["battery_warn_pct"] and not plugged and SET["enabled"] and not in_quiet(t)
            and t - S["batt_told"] >= gap):
        S["batt_told"] = t
        send("battery", battery=pct)
        log("street phone battery", pct, "%: warned")


FLAGS_OK = re.compile(r"^(?:[a-z][0-3-]){1,16}$")
XSTATE_OK = re.compile(r"^[A-Za-z0-9_.:;,+-]{1,260}$")     # key:value;key:value from the phone, see docs 12


def street_battery_samples(rows, t):
    """New phone script: its queue of readings [time, pct, plugged, temp*10, mA, status, flags, ms, state], taken on every run
    (also while out) and sent when it is home. The newest reading drives the warning. Caller holds the lock.
    Returns how many were stored."""
    good = clean_battery_rows(rows, battery_log[-1][0] if battery_log else 0, t)
    for g in good:
        save_battery(g, t)
    if good:
        battery_warn(good[-1][1], bool(good[-1][2]), t)
    return len(good)


def main_battery_samples(rows, t):
    """The main phone's readings (main-loop.sh), same format as the street phone's; kept in battery_main.jsonl, no
    warning (that phone sits at home on the charger's reach). Caller holds the lock. Returns how many were stored."""
    good = clean_battery_rows(rows, battery_main[-1][0] if battery_main else 0, t)
    for g in good:
        save_battery(g, t, battery_main, "battery_main.jsonl", KEEP_BATT_MAIN_H)
        keeper_blocks(g)
    return len(good)


def keeper_blocks(r):
    """The step keeper's heartbeat in a main phone reading (from 2026-12-06): kb = blocks of termux-sensor output since
    the last reading (one every 2 s of awake time, also before the first step), kp = keeper alive. kb=0 with kp=1 means
    the listener sent nothing for a whole reading: deaf. Keeps the first and last deaf reading and the last hearing one
    (keeper_deaf_eval, main_flat_eval). Readings without kb (an older phone script) change nothing. Caller holds the lock."""
    d = xstate(r)
    if d.get("kp") == "0":                       # no keeper (night, or switched off): nothing to judge
        S["kb_zero_since"] = 0.0
        return
    kb = d.get("kb")
    if kb is None or not kb.isdigit():
        return
    if kb == "0":
        S["kb_zero_since"] = S["kb_zero_since"] or float(r[0])
        S["kb_last_t"] = float(r[0])
    else:
        S["kb_zero_since"], S["kb_ok_t"] = 0.0, float(r[0])


def clean_battery_rows(rows, last, t):
    """Check a phone's battery readings [time, pct, plugged, temp*10, mA, status, flags, ms, state]. Fields after the
    third are optional and checked one by one, because this comes from the LAN. Readings not newer than `last` (the
    newest stored) are dropped (a retry after a lost reply). Returns the good rows, oldest first."""
    good = []
    for r in rows:
        if not isinstance(r, list) or len(r) < 3 or not all(isinstance(x, (int, float)) for x in r[:3]):
            continue
        ts, pct, plug = int(r[0]), r[1], int(bool(r[2]))
        if not (last < ts <= t + 60 and 0 <= pct <= 100):
            continue
        ext = [None] * 6
        for i, (v, lim) in enumerate(((3, 1500), (4, 20000))):            # temperature in 0.1 C, current in mA
            if len(r) > v and isinstance(r[v], (int, float)) and abs(r[v]) <= lim:
                ext[i] = int(r[v])
        if len(r) > 5 and isinstance(r[5], str) and re.fullmatch(r"[A-Z]", r[5]):
            ext[2] = r[5]
        if len(r) > 6 and isinstance(r[6], str) and FLAGS_OK.match(r[6]):
            ext[3] = r[6]
        if len(r) > 7 and isinstance(r[7], (int, float)) and 0 <= r[7] < 600000:
            ext[4] = int(r[7])
        if len(r) > 8 and isinstance(r[8], str) and XSTATE_OK.match(r[8]):
            ext[5] = r[8]
        good.append([ts, int(pct), plug] + ext)
    good.sort(key=lambda x: x[0])
    out = []
    for g in good:
        if out and g[0] <= out[-1][0]:                       # two readings with the same second: keep the first
            continue
        while g[-1] is None and len(g) > 3:                  # old-style short rows stay short
            g.pop()
        out.append(g)
    return out


def add_watch_battery(rows, t):
    """The watch's battery readings from Gadgetbridge's export ([[time, level], ...], newest first or not; times in
    seconds or milliseconds). Only readings newer than the last kept one are stored, as [time, percent, 0] (the
    export has no charging flag). Caller holds the lock. Returns how many were kept."""
    if not isinstance(rows, list):
        return 0
    good = []
    for r in rows[:200]:
        try:
            ts, lv = float(r[0]), int(r[1])
        except (TypeError, ValueError, IndexError):
            continue
        if ts > 1e11:
            ts /= 1000
        if 0 <= lv <= 100 and t - KEEP_BATT_WATCH_H * 3600 <= ts <= t + 300:
            good.append([int(ts), lv, 0])
    last = battery_watch[-1][0] if battery_watch else 0
    kept = 0
    for g in sorted(good):
        if g[0] > last:
            save_battery(g, t, battery_watch, "battery_watch.jsonl", KEEP_BATT_WATCH_H)
            last, kept = g[0], kept + 1
    return kept


def save_battery(rec, t, dq=None, name="battery.jsonl", keep_h=KEEP_BATT_H):
    """Keep a battery history in its jsonl file (one line per reading; rewritten when old lines are dropped).
    Default: the street phone's."""
    dq = battery_log if dq is None else dq
    dq.append(rec)
    old = dq and dq[0][0] < t - keep_h * 3600
    while dq and dq[0][0] < t - keep_h * 3600:
        dq.popleft()
    path = os.path.join(DATA, name)
    try:
        if old:
            with open(path + ".tmp", "w") as f:
                f.writelines(json.dumps(x) + "\n" for x in dq)
            os.replace(path + ".tmp", path)
        else:
            with open(path, "a") as f:
                f.write(json.dumps(rec) + "\n")
    except OSError as e:
        log("battery not saved:", e)


# ---------- main phone use, from Pi-hole ----------
# Termux cannot see whether the screen is on, but the phone's apps make DNS queries while it is used. Every 5 minutes
# the Pi-hole API gives the main phone's queries (its address is taken from its own requests to this service), and
# each 5-minute bin keeps [start, queries, different domains]. Local names (.lan, reverse lookups) are left out: the
# loop and the ntfy app make those all the time. On quiet nights a bin has 1-4 domains (background sync); real use
# has more (usage_domains). Queries the router relays over IPv6 show as the router, not the phone, so a little use
# can be missed.
def pihole_api(method, path, sid=None, body=None):
    h = {"Content-Type": "application/json"}
    if sid:
        h["sid"] = sid
    req = urllib.request.Request(PIHOLE_URL + path, method=method, headers=h,
                                 data=json.dumps(body).encode() if body is not None else None)
    with urllib.request.urlopen(req, timeout=30) as r:
        b = r.read()
    return json.loads(b) if b else {}


def use_fetch(ip, t0, t1):
    """The address's queries in [t0, t1) as (time, domain). One login per call (Pi-hole keeps few sessions)."""
    with open(PIHOLE_PW_FILE) as f:
        pw = f.read().strip()
    sid = pihole_api("POST", "/api/auth", body={"password": pw})["session"]["sid"]
    out = []
    try:
        a = t0
        while a < t1:
            b = min(a + 3600, t1)
            q = {"client_ip": ip, "from": a, "until": b, "length": 20000}
            if a < time.time() - 20 * 3600:              # Pi-hole's API only searches its in-memory log (about 24 h) unless
                q["disk"] = "true"                       # told to read its database, which lags up to 5 min (fine this old)
            qs = urllib.parse.urlencode(q)
            d = pihole_api("GET", "/api/queries?" + qs, sid)
            out += [(x["time"], x["domain"]) for x in d.get("queries", [])
                    if (x.get("client") or {}).get("ip") == ip and isinstance(x.get("time"), (int, float))]
            a = b
    finally:
        try:
            pihole_api("DELETE", "/api/auth", sid)
        except Exception:
            pass
    return out


def use_loop():
    """Fill `usage` up to the last complete 5-minute bin (catching up to 48 h after a restart or on the first run)."""
    time.sleep(20)
    while True:
        try:
            ip = S["main_ip"]
            if ip and os.path.exists(PIHOLE_PW_FILE):
                end = int(time.time()) // 300 * 300 - 300            # the last bin surely complete
                start = max(usage[-1][0] + 300 if usage else 0, end - 48 * 3600)
                if start <= end:
                    bins = {}
                    try:
                        ign = re.compile(SET["usage_ignore"]) if SET["usage_ignore"] else None
                    except re.error:
                        ign = None
                    for ts, dom in use_fetch(ip, start, end + 300):
                        if not isinstance(dom, str) or dom.endswith((".lan", ".arpa", ".local")) or (ign and ign.search(dom)):
                            continue
                        k = int(ts) // 300 * 300
                        if start <= k <= end:
                            bins.setdefault(k, []).append(dom)
                    new = [[k, len(bins.get(k, ())), len(set(bins.get(k, ())))] for k in range(start, end + 1, 300)]
                    with lock:
                        usage.extend(new)
                        while usage and usage[0][0] < time.time() - KEEP_USAGE_H * 3600:
                            usage.popleft()
                    with open(os.path.join(DATA, "usage_main.jsonl"), "a") as f:
                        f.writelines(json.dumps(x) + "\n" for x in new)
        except Exception as e:
            log("phone use from Pi-hole failed:", e)
        time.sleep(300)


# ---------- per-minute steps from three sources ----------
def put_minute(m, i, v, add=False):
    """Set (or add to) source i's steps in minute m (0 main phone, 1 street phone, 2 watch). The day and hour totals
    always equal the merged series, where a minute counts the larger of its sources, so a walk seen by the phone
    and the watch is counted once. Caller holds the lock. Returns how much the merged series changed."""
    global stats_dirty
    row = mins.setdefault(m, [0, 0, 0, 0])
    old_total, old_i = max(row), row[i]
    row[i] = max(0, old_i + v) if add else max(0, v)
    if row[i] == old_i:
        return 0
    append_min(m, i, row[i])
    delta = max(row) - old_total
    rec = day(m)
    src = rec.setdefault("src", [0, 0, 0, 0])
    src.extend([0] * (4 - len(src)))                    # days saved before the ride source had three
    src[i] += row[i] - old_i
    if i == 1:
        rec["street"] = rec.get("street", 0) + row[i] - old_i
    rec["steps"] += delta
    rec["hourly"][time.localtime(m).tm_hour] += delta
    stats_dirty = True
    return delta


def restarted(n0, n1):
    """True when a counter that went from n0 to n1 began again at 0 (the phone restarted). A small drop is an old reading
    sent late, not a restart: on 2026-12-23 the main phone's went 83627 -> 83619 -> 83627 and the whole 83619 was counted."""
    return n1 < n0 / 2


def spread(i, t0, n0, t1, n1, restart_counts=False):
    """Credit the steps between two counter samples to the minutes they happened in, in proportion to the time in
    each minute (a 15-minute street sample is spread over its 15 minutes). A much lower counter means the phone
    restarted (see restarted): its new value counts if restart_counts. A slightly lower one counts nothing. A gap over an hour is credited to
    the minute it ended in, since nothing says when. Returns the steps credited."""
    d = n1 - n0 if n1 >= n0 else (n1 if restart_counts and restarted(n0, n1) else 0)
    if d <= 0:
        return 0
    if t1 <= t0 or t1 - t0 > 3600:
        put_minute(int(t1) // 60 * 60, i, d, add=True)
        return d
    given, cum, m = 0, 0.0, int(t0) // 60 * 60
    while m < t1:
        cum += d * (min(t1, m + 60) - max(t0, m)) / (t1 - t0)
        want = d if m + 60 >= t1 else int(cum + 0.5)
        if want > given:
            put_minute(m, i, want - given, add=True)
            given = want
        m += 60
    return d


def data_age_ref():
    """When we last heard from any step source (the main phone's reports or the watch loop)."""
    return max(S["last_sample"], S["watch"]["uploaded_at"])


def note_data(t):
    """Called when a source delivers: after a long silence of all sources, the timer starts again."""
    last = data_age_ref()
    if last and t - last > SET["stale_min"] * 60:
        reset(t, "step data back after a gap")


def find_walk(t, since, win_s, goal, lw):
    """The newest walk in the merged per-minute series after `since`: goal(minute end, light windows) steps within
    win_s. Returns (end, steps) or None. The end is the walk's last minute; a walk that ended while away counts from the
    return home. Minutes of the away period still running are ignored."""
    w = max(1, -(-win_s // 60))
    lo = -(-int(since) // 60) * 60                       # first minute that lies fully after `since`
    cur = [(S["away_start"], t + 120)] if S["away"] else []
    val = {m: max(r) for m, r in mins.items()
           if lo <= m <= t and not any(a < m + 60 and m < b for a, b in cur)}
    for m in sorted((m for m, v in val.items() if v > 0), reverse=True):
        win = [k for k in range(m - (w - 1) * 60, m + 60, 60) if val.get(k)]
        total = sum(val[k] for k in win)
        if total >= goal(m + 59, lw):                   # the goal when the window's last minute ends (Light mode after a ride)
            end = min(max(win) + 60, t)
            for a, b in S["away_log"]:
                if a <= end <= b:                        # the walk ended while away: it counts from the return
                    end = min(b, t)
            return end, total
    return None


def scan_walk(t):
    """Look for walks in the merged per-minute series. A brisk walk (brisk_steps within brisk_window_s) resets both
    clocks; a slower one (move_steps within move_window_s) only the sitting clock. Each clock is reset to the END of the
    walk, so steps that arrive late (the watch syncs every few minutes, the street phone only at home) still count for
    when they happened, and a reminder for sitting you had already stopped is never sent. Minutes before the clock's
    last reset and minutes of the away period still running (the timer is paused then) are ignored. Steps of past away
    periods count: a walk outside is movement. Caller holds the lock. Returns True if a clock was reset."""
    if not SET["enabled"]:
        return False
    run_eval(t)
    outing_eval(t)
    lw = light_windows()
    hit = False
    if SET["brisk_on"]:
        f = find_walk(t, S["brisk_move"], SET["brisk_window_s"], brisk_goal, lw)
        if f:
            end, total = f
            wb = -(-SET["brisk_window_s"] // 60)
            note = "brisk_moved" if S["brisk_sent"] >= 1 else "moved" if S["level_sent"] >= 1 and end > S["last_move"] else ""
            bump(lambda d: d.__setitem__("brisk", d.get("brisk", 0) + 1))
            S["goal_t"] = t
            reset_brisk(end)
            if end > S["last_move"]:
                bump(lambda d: d.__setitem__("moves", d["moves"] + 1))
                reset(end, f"brisk walk: {total} steps in {wb} min ending {time.strftime('%H:%M', time.localtime(end))}")
            else:
                save_state()
                log("brisk clock reset:", total, "steps ending", time.strftime('%H:%M', time.localtime(end)))
            if note:
                send(note, steps=total, win=wb)
            hit = True
    f = find_walk(t, S["last_move"], SET["move_window_s"], move_goal, lw)
    if f:
        end, total = f
        if S["level_sent"] >= 1:
            send("moved", steps=total)
        bump(lambda d: d.__setitem__("moves", d["moves"] + 1))
        if not SET["brisk_on"]:
            S["goal_t"] = t
        # brisk levels passed while the sitting clock was ringing do not sound now (like after a pause), and its repeat
        # waits a full gap: the walk that reset the sitting clock may be the start of the brisk one
        S["brisk_sent"], S["brisk_repeat"] = max(S["brisk_sent"], brisk_passed(t)), t
        reset(end, f"{total} steps in {SET['move_window_s'] // 60} min ending {time.strftime('%H:%M', time.localtime(end))}")
        hit = True
    if hit:
        while len(samples) > 1:
            samples.popleft()
    return hit


def add_street(rows):
    """The street phone sends its backlog of [time, counter] samples when it is home again. The steps between
    samples are credited to the minutes they happened in. Whether they reset the sitting timer is decided by
    scan_walk: a walk taken while away resets the timer to the moment you were back home. Caller holds the lock.
    Returns (steps credited, timer reset)."""
    t = time.time()
    st = S["street"]
    note_data(t)
    good = sorted({(int(a), int(b)) for a, b in rows if 0 < a <= t + 60 and b >= 0})
    good = [x for x in good if x[0] > st["last_t"]]
    total, pt, pn = 0, st["last_t"], st["last_n"]
    for ts, n in good:
        if pn is not None:
            c = spread(1, pt, pn, ts, n, restart_counts=True)
            if c > 0:
                st["up_t"] = max(st.get("up_t", 0.0), float(ts))      # the street phone moved: see route_street
            total += c
        pt, pn = ts, n
    if good:
        st["last_t"], st["last_n"] = float(good[-1][0]), good[-1][1]
    st["uploaded_at"] = t
    write_json("street.json", st)
    did = scan_walk(t)
    log("street phone:", len(good), "samples,", total, "steps credited" + (", timer reset" if did else ""))
    return total, did


def add_watch(rows, through, t, syncs=None, study=None):
    """The watch loop sends the per-minute step rows it read from Gadgetbridge's database: [[time, steps], ...]
    and `through`, the newest minute the database holds (rows with 0 steps are left out). Rows overwrite the
    watch's value for their minute, so sending the same rows again (the loop re-sends the last few minutes)
    changes nothing. main-loop.sh also sends `syncs`, the times it asked Gadgetbridge to fetch from the watch since
    its last upload. Logged for the freshness study: every upload in watch_ups.jsonl as [time, through, rows kept,
    minutes changed, syncs], and every changed minute in watch_rows.jsonl. Caller holds the lock.
    Returns (rows kept, steps added to the merged series)."""
    note_data(t)
    kept, added, changed = 0, 0, []
    for ts, v in rows:
        ts, v = int(ts), int(v)
        if not (t - 24 * 3600 <= ts <= t + 120 and 0 <= v <= 400):
            continue
        m = ts // 60 * 60
        old = mins.get(m, (0, 0, 0))[2]
        added += put_minute(m, 2, v)
        if v != old:
            changed.append([m, old, v])
        kept += 1
        if v > 0:
            S["walk"]["last_step"] = max(S["walk"]["last_step"], min(m + 60, t))
    W = S["watch"]
    W["through"] = max(W["through"], min(int(through), int(t) + 120))
    W["final"] = max(W.get("final", 0), min(final_minute(rows, study), int(t)))
    W["uploaded_at"] = t
    write_json("watch.json", W)
    rec = [int(t), W["through"]]
    if isinstance(syncs, list):
        sy = sorted({int(x) for x in syncs if isinstance(x, (int, float)) and t - 7200 <= x <= t + 60})[-100:]
        rec += [kept, len(changed), sy]
        if isinstance(study, dict):                     # main-loop.sh's sync study, see clean_study
            st_ = clean_study(study)
            for h in st_.get("hl", []):
                log("gadgetbridge watchdog:", time.strftime("%H:%M:%S", time.localtime(h[0])), "opened the app because",
                    "the export was not rewritten" if h[1] == 1 else "the watch data was old", "-> export",
                    "back" if h[2] else "still not rewritten", "(attempt", h[3] + 1, "in 6 h)",
                    {0: "", 1: "-> asked it to connect, data still old", 2: "-> asked it to connect, data fresh again",
                     -1: "-> connect step skipped, no watch address"}.get(h[4] if len(h) > 4 else 0, ""))
                if len(h) > 4 and h[4] == 1:
                    watch_link_warn(t)
                elif len(h) > 3 and h[2] == 0 and h[3] >= 1:       # export still dead on the second try or later
                    watch_export_warn(t, h[3] + 1)
            if st_:
                rec.append(st_)
    watch_ups.append(rec)
    append_watch_up(rec)
    if changed:
        append_watch_rows(changed, t)
    while watch_ups and watch_ups[0][0] < t - KEEP_WATCH_H * 3600:
        watch_ups.popleft()
    scan_walk(t)
    log("watch:", kept, "rows,", added, "steps added to the merged series, data through",
        time.strftime("%H:%M", time.localtime(W["through"])))
    return kept, added


RIDE_MAX_AGE_D = 3650        # rides older than this are refused (a wrong clock). Uploaded rides are kept for good since 2026-12-25
RIDE_NOTE_MAX = 1000         # characters in a ride's note
RIDE_DIR = os.path.join(DATA, "rides")   # <id>.json: every point and the summary of a ride (ride.details), for the rides page


def ride_file(rid):
    return os.path.join(RIDE_DIR, rid + ".json") if re.fullmatch(r"[0-9a-f]{12}", rid or "") else None


RIDE_TYPES = {"fit": "application/vnd.ant.fit", "tcx": "application/vnd.garmin.tcx+xml", "gpx": "application/gpx+xml"}


def ride_orig(rid):
    """(path, extension) of the file a ride was uploaded as, or None (rides sent before the files were kept)."""
    base = ride_file(rid)
    for ext in RIDE_TYPES if base else ():
        path = base[:-len("json")] + ext
        if os.path.exists(path):
            return path, ext
    return None


def ride_remove_files(rid):
    """Remove a ride's stored points and its uploaded file."""
    orig = ride_orig(rid)
    for path in (ride_file(rid), orig and orig[0]):
        try:
            if path:
                os.remove(path)
        except OSError:
            pass


def ride_save_orig(rid, raw):
    """Keep the uploaded file as it came, for the download on the rides page. A ride has one: sent again in another
    format, the new file takes the place of the old one."""
    path = ride_file(rid)[:-len("json")] + ridelib.kind(raw)
    prev = ride_orig(rid)
    with open(path + ".tmp", "wb") as f:
        f.write(raw)
    os.replace(path + ".tmp", path)
    if prev and prev[0] != path:
        os.remove(prev[0])


def hr_zones():
    """Lower bounds of heart-rate zones 1-5: 50, 60, 70, 80 and 90 % of the reserve between resting and maximum."""
    return [round(SET["hr_rest"] + p * (SET["hr_max"] - SET["hr_rest"])) for p in (.5, .6, .7, .8, .9)]


def ride_forget(rec):
    """Take a ride's steps out of the series. A minute already dropped from `mins` (older than KEEP_MIN_H) is taken
    out of its day's totals directly, assuming the ride was the larger source there. Caller holds the lock."""
    for m, n in rec["mins"]:
        if m in mins:
            put_minute(m, 3, 0)
        else:
            d = day(m)
            d["steps"] = max(0, d["steps"] - n)
            d["hourly"][time.localtime(m).tm_hour] = max(0, d["hourly"][time.localtime(m).tm_hour] - n)
            d["src"].extend([0] * (4 - len(d["src"])))
            d["src"][3] = max(0, d["src"][3] - n)


def same_ride(a, b):
    """True when two files are recordings of one ride: they share at least 80 % of the longer one's time and their
    distances differ by at most 10 % (another export of it, or one cut a little shorter)."""
    both = min(a["end"], b["end"]) - max(a["start"], b["start"])
    return (both >= 0.8 * max(a["end"] - a["start"], b["end"] - b["start"], 1)
            and abs(a["dist_m"] - b["dist_m"]) <= 0.1 * max(a["dist_m"], b["dist_m"]))


def add_ride(raw, t, target=None):
    """A cycling activity file (FIT, TCX or GPX, see ride.py) becomes the minutes of the "ride" source. The same ride
    (same start, end and distance) sent again replaces its earlier steps, so settings can be tuned and the file sent
    once more. Like every source, a minute counts the larger of the sources. scan_walk then resets the sitting timer
    to the end of the ride if it ended after the last movement. Caller holds the lock. Returns the ride record
    (with `replaced`: True if it was sent before, and `added`: how much the merged series grew) or raises
    ridelib.RideError. Another recording of a stored ride (same_ride) takes its place too, unless it would lose the heart
    rate; any other overlap is refused (the ride source holds one value per minute). target: the id of the ride this file
    is for (the button on that ride): it replaces that one if they overlap at all, and never becomes a new ride."""
    r = ridelib.from_bytes(raw, SET)
    if r["end"] > t + 3600:
        raise ridelib.RideError("the ride ends in the future")
    if r["start"] < t - RIDE_MAX_AGE_D * 86400:
        raise ridelib.RideError(f"the ride is older than {RIDE_MAX_AGE_D} days")
    old = next((x for x in rides if x["id"] == r["id"]), None)
    clashes = [x for x in rides if x["id"] != r["id"] and x["start"] < r["end"] and r["start"] < x["end"]]
    if target and target not in [x["id"] for x in clashes + [r]]:
        raise ridelib.RideError("this file is another ride: " + time.strftime("%d/%m/%Y %H:%M", time.localtime(r["start"])) +
                                f", {r['dist_m'] / 1000:.1f} km. Use Upload rides for it")
    if not old and len(clashes) == 1 and (target or same_ride(r, clashes[0])):
        if target or r["avg_hr"] or not clashes[0]["avg_hr"]:
            old, clashes = clashes[0], []
        else:
            raise ridelib.RideError("this ride is already here with heart rate, which this file does not have. To use the file "
                                    "anyway, open the ride and press Replace file")
    if clashes:                     # a different ride at the same time: one value per minute, so refuse
        clash = clashes[0]
        raise ridelib.RideError("it overlaps the ride of " + time.strftime("%d/%m/%Y %H:%M", time.localtime(clash["start"])) +
                                f" ({clash['dist_m'] / 1000:.1f} km) already uploaded; delete that one first to use this file instead")
    if old:
        ride_forget(old)
        if old["id"] != r["id"]:
            ride_remove_files(old["id"])
    det = r.pop("_details")
    try:
        os.makedirs(RIDE_DIR, exist_ok=True)
        with open(ride_file(r["id"]) + ".tmp", "w") as f:
            json.dump(det, f, separators=(",", ":"))
        os.replace(ride_file(r["id"]) + ".tmp", ride_file(r["id"]))
        ride_save_orig(r["id"], raw)
    except OSError as e:
        log("ride details or file not saved:", e)
    r["added"] = sum(put_minute(m, 3, n) for m, n in r["mins"])
    r["replaced"] = bool(old)
    r["up"] = int(t)
    r.update({k: old[k] for k in ("effort", "note") if old and k in old})      # the owner's words outlive a new upload
    rides[:] = sorted([x for x in rides if x["id"] != r["id"] and x is not old] + [r], key=lambda x: x["start"])
    write_json("rides.json", rides)
    r["bank"] = ride_bank(r, old, t)
    scan_walk(t)
    flush_stats()
    log(f"ride {r['id']}:", r["sport"], f"{r['dist_m'] / 1000:.1f} km,", r["steps"], "steps,", r["added"], "added to the merged series" + (" (replaced the earlier upload)" if old else ""))
    return r


def ride_note(rec, d):
    """The owner's effort (1 to 10) and note for a ride. Returns an error text or None. Caller holds the lock."""
    effort, note = d.get("effort"), d.get("note")
    if effort is not None and (type(effort) is not int or not 1 <= effort <= 10):
        return "effort must be 1 to 10"
    if note is not None and (not isinstance(note, str) or len(note) > RIDE_NOTE_MAX):
        return f"the note must be a text of at most {RIDE_NOTE_MAX} characters"
    rec["effort"], rec["note"] = effort, (note or "").strip()
    write_json("rides.json", rides)
    return None


def ride_bank(r, old, t):
    """Pause-bank minutes for a ride: ride_bank_pct of its moving minutes, at most ride_bank_max_min, only for a ride
    uploaded within ride_bank_fresh_h of its end and only the first time (sending the same ride again keeps what it
    earned and adds nothing). They go in the same bank as runs and outings and are spent with the Pause button.
    Caller holds the lock. Returns the minutes added."""
    if old:
        r["banked"] = old.get("banked", 0)
        return 0
    if t - r["end"] > SET["ride_bank_fresh_h"] * 3600:
        r["banked"] = 0
        return 0
    mins = min(r["moving_s"] / 60 * SET["ride_bank_pct"] / 100, SET["ride_bank_max_min"])
    got = bank_add(mins, "ride", f"{r['dist_m'] / 1000:.1f} km, {round(r['moving_s'] / 60)} min", t) if mins > 0 else 0
    r["banked"] = got
    if got:
        save_reward()
        write_json("rides.json", rides)
    return got


def last_ride():
    """The ride that ended last (by its own time, not the upload), for the page's rides shortcut."""
    r = max(rides, key=lambda x: x["end"], default=None)
    return {"end": r["end"], "dist_m": r["dist_m"], "steps": r["steps"]} if r else None


def light_hours(steps):
    """Hours of Light mode a ride of this many steps earns (the first tier it reaches), 0 if none."""
    return next((h for lo, h in SET["light_tiers"] if steps >= lo), 0)


def ride_groups():
    """Rides that follow each other closely, as one activity for Light mode: a ride starting at most ride_group_gap_min
    minutes after the previous one ended (or overlapping it) joins its group, so a chain of rides is one group. Returns
    dicts with start, end, steps, dist_m (sums), ride (id of the group's last ride) and n (rides in it). The rides
    themselves stay separate everywhere else."""
    gap = SET["ride_group_gap_min"] * 60
    out = []
    for r in sorted(rides, key=lambda x: x["start"]):
        g = out[-1] if out else None
        if g and gap > 0 and r["start"] - g["end"] <= gap:
            g["end"] = max(g["end"], r["end"])
            g["steps"] += r["steps"]
            g["dist_m"] += r["dist_m"]
            g["ride"] = r["id"]
            g["n"] += 1
        else:
            out.append({"start": r["start"], "end": r["end"], "steps": r["steps"], "dist_m": r["dist_m"], "ride": r["id"], "n": 1})
    return out


def light_windows():
    """[start, until, group] of each activity's Light mode window: from its end, for light_hours of its combined steps."""
    return [(g["end"], g["end"] + light_hours(g["steps"]) * 3600, g) for g in ride_groups() if light_hours(g["steps"])]


def move_goal(t, wins=None, base=None):
    """Steps in move_window_s that reset the sitting clock at time t: light_steps inside a ride's Light window (never
    more than move_steps), else move_steps. base: another goal (brisk_goal). Pass light_windows() when calling it for
    many minutes."""
    base = SET["move_steps"] if base is None else base
    wins = light_windows() if wins is None else wins
    return min(base, SET["light_steps"]) if any(a <= t < b for a, b, _ in wins) else base


def brisk_goal(t, wins=None):
    """Steps in brisk_window_s that reset the brisk clock (and both clocks), lower in Light mode."""
    return move_goal(t, wins, SET["brisk_steps"])


def light_info(t):
    """The Light mode running at t, or None: the window that ends last wins (windows of separate activities do not add up; close rides are one activity, see ride_groups).
    For the page (capsule, banner, goal tag) and the widget."""
    w = max((x for x in light_windows() if x[0] <= t < x[1]), key=lambda x: x[1], default=None)
    if not w:
        return None
    a, b, r = w
    return {"ride": r["ride"], "rides": r["n"], "start": a, "until": b, "hours": round((b - a) / 3600), "left_s": round(b - t),
            "steps": r["steps"], "dist_m": r["dist_m"], "goal": min(SET["move_steps"], SET["light_steps"]), "normal": SET["move_steps"]}


def del_ride(rid):
    """Remove a ride's steps. The sitting timer is not wound back. Caller holds the lock. False if there is no such ride."""
    rec = next((x for x in rides if x["id"] == rid), None)
    if not rec:
        return False
    ride_forget(rec)
    rides.remove(rec)
    ride_remove_files(rid)
    write_json("rides.json", rides)
    flush_stats()
    log("ride", rid, "deleted:", rec["steps"], "steps taken out")
    return True


def final_minute(rows, study):
    """The newest watch minute whose count is final. A minute's row is empty while it runs and its count (0 included)
    arrives once, after it ends, and never changes later. So the newest minute with a count is final: any row with
    steps, or a zero-step row from the study snapshot (`snap`: [minute, source, steps], steps -1 = empty). `through`
    can be a running minute with an empty row, so it is not used."""
    best = 0
    for r in rows:
        try:
            if int(r[1]) > 0:
                best = max(best, int(r[0]) // 60 * 60)
        except (TypeError, ValueError, IndexError):
            pass
    sn = clean_study(study).get("sn", []) if isinstance(study, dict) else []
    for m, src, v in sn:
        if src == 11 and v >= 0:
            best = max(best, m // 60 * 60)
    return best


def clean_study(d):
    """The sync study fields of a watch upload (main-loop.sh), checked because they come from the LAN, as a small dict
    stored as the 6th item of the upload's line in watch_ups.jsonl:
      sm  how long each `am broadcast` sync request took (ms), in the order of the syncs list
      sn  the newest rows of Gadgetbridge's export, zero-step rows included: [[minute, source, steps], ...]. Logged on
          every upload, they show a minute that appears empty or partly filled and is completed later.
      db  [when the export was requested, the export file's modification time, its size in bytes]
      at  the aligned tries since the last upload: [[minute, seconds after its end, try number, the minute was there
          (0/1), the watch answered (0/1)], ...] (from 2026-11-30: one sync just after a minute ends, retried if needed)"""
    out = {}
    ints = lambda v, n: isinstance(v, list) and len(v) <= n and all(isinstance(x, int) and abs(x) < 2 ** 40 for x in v)
    if ints(d.get("sms"), 120):
        out["sm"] = d["sms"]
    sn = d.get("snap")
    if isinstance(sn, list) and len(sn) <= 20 and all(isinstance(r, list) and len(r) == 3 and ints(r, 3) for r in sn):
        out["sn"] = sn
    if ints(d.get("db"), 3) and len(d["db"]) == 3:
        out["db"] = d["db"]
    at = d.get("att")
    if isinstance(at, list) and len(at) <= 60 and all(isinstance(r, list) and len(r) == 5 and ints(r, 5) for r in at):
        out["at"] = at
    hl = d.get("heal")
    if isinstance(hl, list) and len(hl) <= 40 and all(isinstance(r, list) and len(r) in (4, 5) and ints(r, 5) for r in hl):
        out["hl"] = hl           # Gadgetbridge watchdog: [time, why (1 export not rewritten, 2 data old), export came back (0/1),
                                 # tries this 6 h, connect step (0 not needed, 1 sent but data still old, 2 sent and fresh again,
                                 # -1 no watch address in the export; missing before 12-01)]
    return out


def watch_plan(t):
    """What the watch loop should do next: how often to ask the watch for data (sync_s), how often to upload
    (next_s), and from when to send rows. Rows are re-sent from 10 minutes before the newest one we hold."""
    # Only the Walk button starts fast mode. Until 2026-12-08 a detected run did too, so a routine sync that brought
    # walking steps switched the phone and watch to fast mode without being asked (and the pill still said Normal).
    fast = walk_active(t)
    return {"ok": True, "since": max(S["watch"]["through"] - 600, int(t) - 24 * 3600),
            "next_s": SET["walk_upload_s"] if fast else SET["watch_every_s"],
            "sync_s": SET["walk_sync_s"] if fast else SET["watch_every_s"], "walk": int(fast)}


def hm(s):
    return int(s[:2]) * 60 + int(s[3:])


def exp_variant(t):
    """(name, params, slot start) of the experiment variant running now, or None."""
    if not SET["exp_on"] or not in_quiet(t):
        return None
    lt = time.localtime(t)
    cur, s, e = lt.tm_hour * 60 + lt.tm_min, hm(SET["exp_start"]), hm(SET["exp_end"])
    into = (cur - s) % 1440                           # minutes since the window opened
    if s == e or into >= (e - s) % 1440:
        return None
    start = int(t) - lt.tm_sec - into * 60            # when the window opened tonight
    night = (start + lt.tm_gmtoff) // 86400
    vs = SET["exp_variants"] or EXP_DEFAULT
    name = vs[(into // 60 + night) % len(vs)]
    p = dict(EXP_VARIANTS_ALL)[name]
    return name, p, start + into // 60 * 3600


def night_off(t):
    """Quiet hours with the main phone's jobs off (night_off): its silence is expected."""
    return bool(SET["night_off"]) and in_quiet(t)


def main_plan(t):
    """Everything main-loop.sh needs to pace itself: upload (next_s), step sample (sample_s), watch sync and its upload
    (sync_s, wup_s), battery reading (batt_s), wake-lock (lock), plan polling (poll_s, 0 = held request), experiment
    label (exp), and where the watch rows should start (since). `sig` changes whenever any of them does, so the
    phone's held GET /steps/plan?wait=N&sig=... returns at once when a Walk starts or the variant changes.
    A Walk or an alarm level coming near (fast) always wins: it holds the wake-lock and reads the step counter at
    every upload. Otherwise the slow day pace (label "day", or "keep" with step_keeper on; no wake-lock unless main_lock_idle) or, in quiet hours with
    night_off, nothing but a battery reading every night_batt_s (label "night"). Labels go into the battery readings."""
    nxt = next_report_s(t)
    wp = watch_plan(t)
    fast = bool(wp["walk"]) or nxt < SET["report_idle_s"]
    p = {"next_s": nxt, "sample_s": min(SET["main_sample_s"], nxt), "sync_s": wp["sync_s"], "wup_s": wp["next_s"],
         "batt_s": SET["main_batt_s"], "lock": 1 if fast or SET["main_lock_idle"] else 0, "poll_s": 0,
         "keep": 1 if SET["step_keeper"] else 0, "rk": S["keeper_rk"],
         "exp": "" if fast else "keep" if SET["step_keeper"] else "day"}     # the battery label: "keep" days compare with the "day" ones before
    if not fast and night_off(t):
        p.update(next_s=0, sample_s=0, sync_s=0, wup_s=0, batt_s=SET["night_batt_s"], lock=0, exp="night", keep=0)
    v = exp_variant(t)
    if v and not fast:
        name, e, _ = v
        p.update(next_s=e["up"], sample_s=e["sample"], sync_s=e["sync"], wup_s=e["sync"], batt_s=e["batt"],
                 lock=e["lock"], poll_s=e["poll"], exp=name)
    p["sig"] = "_".join(str(p[k]) for k in ("next_s", "sample_s", "sync_s", "wup_s", "batt_s", "lock", "poll_s", "exp", "keep", "rk"))
    p["since"] = wp["since"]
    return p


def xstate(r):
    """The key:value state field of a battery row as a dict ("-" values left out)."""
    d = {}
    if len(r) > 8 and isinstance(r[8], str):
        for kv in r[8].split(";"):
            k, _, v = kv.partition(":")
            if v and v != "-":
                d[k] = v
    return d


def fnum(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


CPU_JOBS = ("sample", "battery", "upload", "sync", "watch", "wait")     # order of main-loop.sh's `cj` field


def exp_summary(t, days):
    """Drain per experiment variant from the main phone's battery readings.
    A block is a run of readings with the same label, unplugged, no gap over 20 min. Each step between two readings
    counts as clean unless it starts in the first exp_skip_min of its block (the change settling) or the phone was in
    use (a Pi-hole bin with usage_domains or more domains) from exp_settle_min before the step to its end. Drain is
    the charge counter's drop (mAh); `mah_per_h` uses clean steps only, `median` is the median of their rates (one
    spike cannot move it), `all_mah_per_h` uses every step. CPU (seconds per hour) comes from the phone's `cj` (the
    loop and its commands, per job) and `ap` (the Termux:API app, pid and total ticks) and is counted on every step:
    the phone's use does not change it."""
    dom, settle, skip = SET["usage_domains"], SET["exp_settle_min"] * 60, SET["exp_skip_min"] * 60
    busy = [u[0] for u in usage if u[2] >= dom]

    def used(a, b):                                    # a bin in use overlapping [a - settle, b]
        i = bisect.bisect_left(busy, a - settle - 300)
        return i < len(busy) and busy[i] < b

    blocks, cur = [], None
    for r in battery_main:
        if r[0] < t - days * 86400:
            continue
        x = xstate(r)
        lb = x.get("lb", "")
        if r[2] or not lb:
            cur = None
            continue
        if cur and cur["lb"] == lb and r[0] - cur["rows"][-1][0][0] <= max(1200, 2 * SET["night_batt_s"]):
            cur["rows"].append((r, x))
        else:
            cur = {"lb": lb, "rows": [(r, x)]}
            blocks.append(cur)
    out, per = [], {}
    for bl in blocks:
        rows, t0 = bl["rows"], bl["rows"][0][0][0]
        tot = {"h": 0.0, "mah": 0.0, "ch": 0.0, "cmah": 0.0, "uh": 0.0, "sh": 0.0, "sl": 0.0, "nw": 0, "rates": [],
               "cpu": [0.0] * len(CPU_JOBS), "api": 0.0, "cpu_h": 0.0, "api_h": 0.0, "na": 0, "lh": 0.0, "na_h": 0.0}
        for (r0, x0), (r1, x1) in zip(rows, rows[1:]):
            dt = r1[0] - r0[0]
            if dt <= 0:
                continue
            c0, c1 = fnum(x0.get("cc")), fnum(x1.get("cc"))
            d = c0 - c1 if c0 is not None and c1 is not None else None
            h = dt / 3600
            tot["h"] += h
            tot["sl"] += fnum(x1.get("sl")) or 0
            tot["nw"] += int(fnum(x1.get("nw")) or 0)
            if d is not None:
                tot["mah"] += d
            if r0[0] < t0 + skip:
                tot["sh"] += h
            elif used(r0[0], r1[0]):
                tot["uh"] += h
            elif d is not None:
                tot["ch"] += h
                tot["cmah"] += d
                if dt >= 120:
                    tot["rates"].append(d / h)
            cj = [fnum(v) for v in x1.get("cj", "").split(",")] if x1.get("cj") else []
            if len(cj) == len(CPU_JOBS) and None not in cj:
                tot["cpu"] = [a + b / 100 for a, b in zip(tot["cpu"], cj)]
                tot["cpu_h"] += h
            if fnum(x1.get("na")) is not None and fnum(x1.get("lh")) is not None:   # from 2026-12-01
                tot["na"] += int(fnum(x1["na"]))
                tot["lh"] += fnum(x1["lh"])
                tot["na_h"] += h
            a0, a1 = x0.get("ap", "").split(","), x1.get("ap", "").split(",")
            if len(a0) == 2 and len(a1) == 2 and a0[0] == a1[0] and fnum(a0[1]) is not None and fnum(a1[1]) is not None:
                tot["api"] += max(0, fnum(a1[1]) - fnum(a0[1])) / 100
                tot["api_h"] += h
        rates = sorted(tot["rates"])
        rec = {"label": bl["lb"], "start": t0, "end": rows[-1][0][0], "hours": round(tot["h"], 2),
               "mah": round(tot["mah"]), "clean_hours": round(tot["ch"], 2),
               "mah_per_h": round(tot["cmah"] / tot["ch"], 1) if tot["ch"] >= 0.25 else None,
               "median": round(rates[len(rates) // 2], 1) if rates else None,
               "use_hours": round(tot["uh"], 2), "skip_hours": round(tot["sh"], 2),
               "pct_drop": rows[0][0][1] - rows[-1][0][1],
               "asleep_pct": round(100 * tot["sl"] / (tot["h"] * 3600)) if tot["h"] else None, "wakes": tot["nw"],
               "cpu_s_per_h": {j: round(v / tot["cpu_h"], 1) for j, v in zip(CPU_JOBS, tot["cpu"])} if tot["cpu_h"] else None,
               "api_s_per_h": round(tot["api"] / tot["api_h"], 1) if tot["api_h"] else None, "readings": len(rows),
               "api_calls_per_h": round(tot["na"] / tot["na_h"], 1) if tot["na_h"] else None,
               "lock_pct": round(100 * tot["lh"] / (tot["na_h"] * 3600)) if tot["na_h"] else None}
        out.append(rec)
        g = per.setdefault(bl["lb"], {"blocks": 0, "h": 0.0, "mah": 0.0, "ch": 0.0, "cmah": 0.0, "uh": 0.0, "rates": [],
                                      "sl": 0.0, "nw": 0, "cpu": [0.0] * len(CPU_JOBS), "cpu_h": 0.0, "api": 0.0, "api_h": 0.0,
                                      "na": 0, "lh": 0.0, "na_h": 0.0})
        g["blocks"] += 1
        for k in ("h", "mah", "ch", "cmah", "uh", "sl", "nw", "cpu_h", "api", "api_h", "na", "lh", "na_h"):
            g[k] += tot[k]
        g["rates"] += tot["rates"]
        g["cpu"] = [a + b for a, b in zip(g["cpu"], tot["cpu"])]
    summary = {}
    for lb, g in per.items():
        rates = sorted(g["rates"])
        summary[lb] = {"blocks": g["blocks"], "hours": round(g["h"], 1), "clean_hours": round(g["ch"], 1), "use_hours": round(g["uh"], 1),
                       "mah_per_h": round(g["cmah"] / g["ch"], 1) if g["ch"] >= 0.25 else None,
                       "median": round(rates[len(rates) // 2], 1) if rates else None,
                       "all_mah_per_h": round(g["mah"] / g["h"], 1) if g["h"] else None,
                       "asleep_pct": round(100 * g["sl"] / (g["h"] * 3600)) if g["h"] else None,
                       "wakes_per_h": round(g["nw"] / g["h"]) if g["h"] else None,
                       "cpu_s_per_h": {j: round(v / g["cpu_h"], 1) for j, v in zip(CPU_JOBS, g["cpu"])} if g["cpu_h"] else None,
                       "api_s_per_h": round(g["api"] / g["api_h"], 1) if g["api_h"] else None,
                       "api_calls_per_h": round(g["na"] / g["na_h"], 1) if g["na_h"] else None,
                       "lock_pct": round(100 * g["lh"] / (g["na_h"] * 3600)) if g["na_h"] else None}
    return {"now": int(t), "days": days, "variants": list(SET["exp_variants"]), "all_variants": [n for n, _ in EXP_VARIANTS_ALL],
            "skip_min": SET["exp_skip_min"], "settle_min": SET["exp_settle_min"], "domains_in_use": dom,
            "summary": summary, "blocks": out}


def walk_active(t):
    """The Walk button was pressed and steps keep coming: the phones and the watch loop run in fast mode.
    It ends walk_idle_s after the last step, but not before walk_wait_s after the press (the watch only reports whole
    minutes, so its first step can take that long to show up)."""
    return bool(S["walk"]["start"] and t < walk_end())


def walk_end():
    """When the running Walk ends: walk_idle_s after the last step, but at least walk_wait_s after the press."""
    w = S["walk"]
    return max(w["start"] + SET["walk_wait_s"], w["last_step"] + SET["walk_idle_s"])


def add_sample(n, manual=False):
    """One report of the main phone's counter, now. Returns how many seconds to wait before the next upload."""
    return add_samples([[time.time(), n]], manual)


RESTART_SPM = 200    # most steps per minute believed for a main phone counter that went down (a restart)


def add_samples(rows, manual=False):
    """The main phone's counter samples [[time, counter], ...] (the loop samples every 60 s and uploads the queue
    every few minutes). The steps between samples go to the minutes they happened in. manual=True marks a report
    made from the debug tools (drawn as a hollow dot). Returns how many seconds the phone should wait before
    the next upload."""
    global appended
    t = time.time()
    with lock:
        note_data(t)
        good = sorted({(int(a), int(b)) for a, b in rows if 0 < a <= t + 60 and b >= 0})
        good = [x for x in good if x[0] > S["last_sample"]]
        for ts, n in good:
            reports.append([ts, n, 1] if manual else [ts, n])
            append_report(reports[-1])
            pt, pn = S["last_sample"], S["steps"]
            if pn is not None and pt:
                # A lower counter: the phone restarted and its counter began again at 0. From 2026-12-06 its new value counts
                # (as for the street phone), if it is at most RESTART_SPM steps per minute since the last sample (a bad
                # reading cannot add thousands). Before, nothing counted: fine when it sampled every minute, but with
                # 20-min samples and the step keeper the steps from the restart to the first sample were lost (230 on 12-06).
                fresh = restarted(pn, n) and n <= RESTART_SPM * max(1.0, (ts - pt) / 60)
                if spread(0, pt, pn, ts, n, restart_counts=fresh) or n > pn:
                    S["walk"]["last_step"] = max(S["walk"]["last_step"], float(ts))
                    S["main_up"], S["flat_n"] = float(ts), 0
                if n < pn:                          # phone rebooted (counter restarted) or an old reading
                    samples.clear()
                    log("main phone counter went down", pn, "->", n, "(restart): counted" if fresh else
                        "(restart): not counted, too many for the time" if restarted(pn, n) else "(old reading): not counted")
            samples.append((ts, n))
            while samples and samples[0][0] < ts - SET["move_window_s"]:
                samples.popleft()
            S["last_sample"], S["steps"], S["stale_told"] = float(ts), n, 0.0
        while reports and reports[0][0] < t - KEEP_REPORTS_H * 3600:
            reports.popleft()
        if appended >= 720:
            compact_reports()
        if mins_appended >= 3000:
            compact_mins(t)
        scan_walk(t)
        return next_report_s(t)


def next_report_s(t):
    n = SET["walk_upload_s"] if walk_active(t) else SET["report_walk_s"] if t < S["walk_until"] else SET["report_idle_s"]
    snoozed = (S["snooze_until"] and t < S["snooze_until"]) or S["pause_start"]
    first = (alarm_levels() or [0])[0]
    # the alarm can only sound when the phone reports: ask for fresh reports from 2 min before the first alarm level.
    # Not while away: the alarm never rings then (alarm_active), and the timer frozen near a level kept the phone left at
    # home in fast mode for the whole outing (12-06 09:30-10:10: wake-lock all along, about 140 mAh). On the return the
    # plan changes and the held request answers at once.
    if (first and SET["phone_alarm"] and SET["enabled"] and not snoozed and not S["away"] and not in_quiet(t) and not S["quiet_phase"]
            and (S["level_sent"] >= first - 1 or sitting_min(t) >= SET["levels_min"][first - 1] - 2
                 or (SET["brisk_on"] and (S["brisk_sent"] >= first - 1 or brisk_min(t) >= brisk_levels()[first - 1] - 2)))):
        n = min(n, 20)
    if ext_waiting(t):
        n = min(n, 10)
    return n


def end_snooze(t):
    """A snooze only MUTES reminders and phone alarms; the sitting timer kept counting, so the level reached
    meanwhile is sent by the next tick."""
    S["snooze_until"], S["snooze_kind"], S["snooze_start"] = 0.0, "", 0.0
    save_state()

# ---------- pause bank: runs, outings, pause ----------
def save_reward():
    write_json("reward.json", RW)


def bank_add(mins, kind, note, t):
    """Put earned minutes in the bank (up to the cap) and log them. Caller holds the lock."""
    room = max(0.0, SET["bank_cap_min"] - RW["bank"])
    got = round(min(mins, room), 1)
    RW["bank"] = round(RW["bank"] + got, 1)
    RW["log"] = (RW["log"] + [[int(t), kind, got, note]])[-30:]
    log("bank +", got, "min:", kind, note, "-> bank", RW["bank"])
    return got


def best_level(t):
    """The highest level of a finished run today (the run in progress does not count, it is what tries to beat it)."""
    b = RW["best"]
    return b["level"] if b["day"] == time.strftime("%Y-%m-%d", time.localtime(t)) else 0


def note_best(level, t):
    """A run ended at `level`: keep it if it is the best of its day. Caller holds the lock."""
    d = time.strftime("%Y-%m-%d", time.localtime(t))
    b = RW["best"]
    if b["day"] != d:
        b["day"], b["level"] = d, 0
    b["level"] = max(b["level"], level)


def run_eval(t):
    """Runs: the brisk goal (brisk_steps in brisk_window_s, light_steps in Light mode) starts a run, then every reward_step_steps more must come within
    reward_step_s of the previous target. Each block of steps earns reward_min_per_step minutes for the bank. The merged
    per-minute series is replayed from `cs` (steps before it were already used by an ended run, so no step pays twice),
    which keeps late data (watch syncs, a restart) right. A run only ends once a source reported after its deadline.
    Minutes while away are ignored (outings are paid separately). Caller holds the lock."""
    if not SET["enabled"]:
        return
    w = max(1, -(-SET["brisk_window_s"] // 60))
    step, gap = SET["reward_step_steps"], SET["reward_step_s"]
    lw = light_windows()
    now_m = int(t) // 60 * 60
    m = max(-(-int(RW["cs"]) // 60) * 60, now_m - 24 * 3600)
    ar = [(a, b) for a, b in S["away_log"]] + ([(S["away_start"], t + 3600)] if S["away"] else [])
    fresh = data_age_ref()
    W = S["watch"]
    old = json.dumps([RW["cs"], RW["run"], RW["last"], RW["best"]])
    inherit = RW["run"]["credited"] if RW["run"] else 0
    run, recent, cs = None, [], RW["cs"]
    gain = 0.0
    celebrate = RW["celebrate_t"]
    while m <= now_m:
        away = any(a < m + 60 and m < b for a, b in ar)
        v = 0 if away else max(mins.get(m, [0]))
        if run is None:
            recent = [] if away else (recent + [v])[-w:]
            goal = brisk_goal(m + 59, lw)                    # lower in Light mode after a ride
            if sum(recent) >= goal:
                run = {"m0": m, "total": sum(recent), "level": 0, "target": goal + step, "deadline": m + 60 + gap, "credited": inherit}
                inherit = 0
                celebrate = max(celebrate, min(t, m + 60))
        else:
            if away:
                RW["last"] = {"level": run["level"], "total": run["total"], "end_t": m}
                note_best(run["level"], m)
                cs, run, recent = m + 60, None, []
            else:
                run["total"] += v
                lv0 = run["level"]
                while run["total"] >= run["target"]:
                    run["level"] += 1
                    run["target"] += step
                    run["deadline"] = m + 60 + gap
                if run["level"] > lv0:
                    celebrate = max(celebrate, min(t, m + 60))
                elif m + 60 >= run["deadline"]:
                    # The watch delivers minute m about 70 s after it ends, while the phone reports every 30 s: a phone
                    # report alone must not close a run. While the watch is active, wait until it holds a minute after m.
                    watch_late = t - W["uploaded_at"] < 240 and W["through"] < m + 60
                    if m + 60 <= t and fresh >= m + 60 and not watch_late:
                        d = run["level"] - run["credited"]
                        if d > 0:
                            gain += d * SET["reward_min_per_step"]
                        RW["last"] = {"level": run["level"], "total": run["total"], "end_t": m + 60}
                        note_best(run["level"], m + 60)
                        cs, run, recent = m + 60, None, []
                    else:
                        break                # the data of this minute may not have arrived yet: decide later
        m += 60
    if run:
        d = run["level"] - run["credited"]
        if d > 0:
            gain += d * SET["reward_min_per_step"]
            run["credited"] = run["level"]
    RW["run"], RW["cs"], RW["celebrate_t"] = run, cs, celebrate
    if gain > 0:
        lvl = run["level"] if run else RW["last"]["level"]
        bank_add(gain, "run", f"level {lvl}", t)
    if gain > 0 or json.dumps([RW["cs"], RW["run"], RW["last"], RW["best"]]) != old:
        save_reward()


def outing_eval(t):
    """An outing (a past away period) earns reward_min_per_step minutes for every reward_step_steps beyond
    outing_base_per_h steps per hour, once, when the steps of the street phone arrived (it uploads when home again).
    Caller holds the lock."""
    todo = [o for o in RW["outings"] if not o["done"] and t >= o["e"] + 120]
    for o in todo:
        up = max(S["street"]["uploaded_at"], S["watch"]["uploaded_at"])
        if up < o["e"] and t < o["e"] + 1800:
            continue                                   # the steps from outside have not arrived yet
        hours = (o["e"] - o["s"]) / 3600
        o["done"] = True
        RW["cs"] = max(RW["cs"], o["e"])
        if hours * 60 < SET["outing_min_min"]:
            continue
        steps = sum(max(r) for k, r in mins.items() if o["s"] - 60 < k < o["e"])
        units = max(0, int((steps - SET["outing_base_per_h"] * hours) // SET["reward_step_steps"]))
        o["steps"], o["units"] = steps, units
        if units:
            bank_add(units * SET["reward_min_per_step"], "outing", f"{int(hours * 60)} min out, {steps} steps", t)
            RW["celebrate_t"] = t
        else:
            log("outing", int(hours * 60), "min,", steps, "steps: nothing earned")
        save_reward()


def begin_pause(m, t):
    """Spend m minutes of the bank as a real pause: the sitting clock freezes, nothing is sent. Caller holds the lock."""
    want_dismiss()
    if S["snooze_until"]:
        end_snooze(t)
    if S["pause_start"]:
        end_pause(t)                                   # one pause at a time: the rest of the old one goes back first
    RW["bank"] = round(RW["bank"] - m, 1)
    S["pause_start"], S["pause_until"], S["pause_free"] = t, t + m * 60, False
    RW["log"] = (RW["log"] + [[int(t), "pause", -m, "paused"]])[-30:]
    save_reward()
    save_state()
    log("pause from the bank:", m, "min, bank", RW["bank"])


def begin_day_pause(t):
    """Pause for the rest of the day (until local midnight), free: offered once today's steps reach day_pause_steps."""
    want_dismiss()
    if S["snooze_until"]:
        end_snooze(t)
    if S["pause_start"]:
        end_pause(t)
    lt = time.localtime(t)
    S["pause_start"], S["pause_until"], S["pause_free"] = t, time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday + 1, 0, 0, 0, 0, 0, -1)), True
    RW["log"] = (RW["log"] + [[int(t), "day", 0, "paused for the day"]])[-30:]
    save_reward()
    save_state()
    log("pause for the day until", time.strftime("%H:%M", time.localtime(S["pause_until"])), "- steps today", day(t)["steps"])


REASON_MIN_WORDS, REASON_MAX_MIN = 5, 60


def begin_reason_pause(m, reason, t):
    """A pause of m minutes (1 to REASON_MAX_MIN) with a written reason, free, as often as needed (each one needs a new
    reason). It also takes m minutes off the sitting and brisk clocks at the start (not below 0), so a long pause
    does not end straight back at a loud level. Caller holds the lock."""
    want_dismiss()
    if S["snooze_until"]:
        end_snooze(t)
    if S["pause_start"]:
        end_pause(t)
    before = sitting_min(t)
    S["last_move"] = min(t - 1, S["last_move"] + m * 60)     # 1 s before now, so end_pause still shifts it by the pause
    S["brisk_move"] = min(t - 1, S["brisk_move"] + m * 60)
    S["level_sent"] = sum(1 for v in SET["levels_min"] if (t - S["last_move"]) / 60 >= v)
    S["pause_start"], S["pause_until"], S["pause_free"], S["pause_reason"] = t, t + m * 60, True, reason
    rec = {"t": int(t), "min": m, "reason": reason, "sit_before": round(before, 1), "sit_after": round(sitting_min(t), 1)}
    reason_log.append(rec)
    try:
        with open(os.path.join(DATA, "pauses.jsonl"), "a") as f:
            f.write(json.dumps(rec) + "\n")
    except OSError as e:
        log("pause reason not saved:", e)
    RW["log"] = (RW["log"] + [[int(t), "reason", 0, reason[:80]]])[-30:]
    save_reward()
    save_state()
    log("pause with a reason:", m, "min, sitting", rec["sit_before"], "->", rec["sit_after"], "min |", reason)


def end_pause(t, refund=True):
    """The pause is over (or ended by hand): the sitting clock carries on from where it froze, minutes not used go back
    to the bank. Caller holds the lock."""
    if not S["pause_start"]:
        return
    stop = min(t, S["pause_until"])
    shift = max(0.0, stop - S["pause_start"])
    if S["last_move"] < S["pause_start"]:
        S["last_move"] += shift
        for k in ("l4_since", "last_repeat", "last_alarm"):
            if S[k]:
                S[k] += shift
    if S["brisk_move"] < S["pause_start"]:
        S["brisk_move"] += shift
        for k in ("b4_since", "brisk_repeat"):
            if S[k]:
                S[k] += shift
    if refund and S["pause_until"] > t and not S["pause_free"]:
        RW["bank"] = round(min(SET["bank_cap_min"], RW["bank"] + (S["pause_until"] - t) / 60), 1)
        save_reward()
    S["pause_start"], S["pause_until"], S["pause_free"], S["pause_reason"] = 0.0, 0.0, False, ""
    S["level_sent"] = sum(1 for v in SET["levels_min"] if (t - S["last_move"]) / 60 >= v)
    S["brisk_sent"] = max(S["brisk_sent"], brisk_passed(t))
    S["last_alarm_level"] = alarm_cur()
    save_state()


def reward_state(t):
    R, run = RW, RW["run"]
    out = {"bank_min": R["bank"], "cap_min": SET["bank_cap_min"], "step": SET["reward_step_steps"], "step_s": SET["reward_step_s"],
           "min_per_step": SET["reward_min_per_step"], "log": R["log"][-8:][::-1], "best_level": best_level(t),
           "run": None, "last": R["last"], "celebrate_age_s": round(t - R["celebrate_t"]) if R["celebrate_t"] else None,
           "day_pause": {"steps_needed": SET["day_pause_steps"], "steps_today": day(t)["steps"], "available": day(t)["steps"] >= SET["day_pause_steps"]},
           "reasons": list(reason_log)[-10:][::-1], "reason_max_min": REASON_MAX_MIN, "reason_min_words": REASON_MIN_WORDS,
           "pause": {"active": bool(S["pause_start"]), "kind": "reason" if S["pause_reason"] else "day" if S["pause_free"] else "bank",
                     "reason": S["pause_reason"], "left_s": max(0, round(S["pause_until"] - t)) if S["pause_start"] else 0,
                     "total_s": round(S["pause_until"] - S["pause_start"]) if S["pause_start"] else 0}}
    if run:
        out["run"] = {"level": run["level"], "total": run["total"], "target": run["target"], "seg": run["total"] - (run["target"] - SET["reward_step_steps"]),
                      "left_s": max(0, round(run["deadline"] - t)), "credited_min": run["credited"] * SET["reward_min_per_step"]}
    return out


def note_main(ip):
    """A request came from the main phone (its loop, wherever its address is now): it is on the home network."""
    S["main_ip"] = ip
    S["main_seen"] = time.time()


def main_away_eval(t):
    """The main phone has not been heard for main_away_min (no request, no ping answer) while the street phone is home:
    you took the main phone out alone (12-05: three and a half hours in shops, sitting-timer alarms kept ringing for a
    person who was walking). Returns True while it is away; tick then holds the sitting timer (the "phone silent" alarm
    still follows at stale_min: an away phone and a dead one look the same). Not in quiet hours (the phone is suspended then), and not while the street phone is away
    (that already pauses the timer). Caller holds the lock."""
    limit = SET["main_away_min"] * 60
    if not limit or not S["main_ip"] or not presence_on() or S["away"] or not SET["enabled"] or in_quiet(t):
        if S["main_away"]:
            S["main_away"] = False
        return False
    gone = t - max(S["main_seen"], S["quiet_seen"]) > limit      # after quiet hours it gets the full time again
    if gone and not S["main_away"]:
        S["main_away"], S["main_away_since"] = True, S["main_seen"]
        log("main phone away: nothing heard since", time.strftime("%H:%M:%S", time.localtime(S["main_seen"])),
            "- sitting timer held")
    elif not gone and S["main_away"]:
        S["main_away"] = False
        log("main phone back after", round((t - S["main_away_since"]) / 60), "min")
    return S["main_away"]


def watch_link_warn(t):
    """The watchdog's connect step failed (data still old): only a person can fix it (2026-12-06: Bluetooth was left off
    for 3 h). Not while away: the watch is then most likely on your wrist, out of the home phone's reach. Not in quiet
    hours; at most once every repeat_s. Caller holds the lock."""
    if not SET["enabled"] or S["away"] or in_quiet(t) or t - S["watch_link_told"] < SET["notif"]["watch_link"]["repeat_s"]:
        return
    S["watch_link_told"] = t
    hours = round((t - S["watch"]["through"]) / 3600, 1) if S["watch"]["through"] else "?"
    send("watch_link", hours=hours)
    log("watch link down (connect step failed), data", hours, "h old: warned")


def watch_export_warn(t, tries):
    """The watchdog opened Gadgetbridge again (try `tries` in 6 h) and its export was still not rewritten: the app is
    stuck in a way the phone cannot fix. Not in quiet hours; at most once every repeat_s. Caller holds the lock."""
    if not SET["enabled"] or in_quiet(t) or t - S["watch_export_told"] < SET["notif"]["watch_export"]["repeat_s"]:
        return
    S["watch_export_told"] = t
    hours = round((t - S["watch"]["through"]) / 3600, 1) if S["watch"]["through"] else "?"
    send("watch_export", hours=hours, tries=tries)
    log("gadgetbridge export still dead after", tries, "tries, data", hours, "h old: warned")


def street_silent_eval(t):
    """The street phone answers the Pi's pings (home, Wi-Fi on) yet nothing has arrived from it for street_silent_min:
    its job is being held back (Doze) or Termux was killed. The wait counts from the later of its last upload and its
    return home (it queues while out), so an outing never triggers this. Not in quiet hours; repeats every repeat_s
    until an upload arrives. Caller holds the lock."""
    limit = SET["street_silent_min"] * 60
    if not limit or not presence_on() or S["away"] or not SET["enabled"] or in_quiet(t):
        return
    ref = max(S["street"]["uploaded_at"], S["home_since"])
    if t - ref < limit or t - S["street_silent_told"] < SET["notif"]["street_silent"]["repeat_s"]:
        return
    S["street_silent_told"] = t
    send("street_silent", hours=round((t - ref) / 3600), battery=S["street"]["battery"] if S["street"]["battery"] is not None else "?")
    log("street phone home but silent for", round((t - ref) / 3600, 1), "h: warned")


KEEPER_DEAF_S = 3000   # deaf readings spanning this long (6 readings 10 min apart, about an hour of silence) send keeper_deaf


def keeper_deaf_eval(t):
    """The main phone's readings show its step keeper alive but without one block of termux-sensor output for about an
    hour (keeper_blocks). The phone restarts a keeper that heard nothing for 30 min by itself, so that did not help.
    Judged on the readings' own times (no readings, for a phone away or off, prove nothing). Day hours only, at most
    every repeat_s. Caller holds the lock."""
    z = S["kb_zero_since"]
    if not z or not SET["step_keeper"] or not SET["enabled"] or in_quiet(t) or S["kb_last_t"] - z < KEEPER_DEAF_S:
        return
    if t - S["keeper_deaf_told"] < SET["notif"]["keeper_deaf"]["repeat_s"]:
        return
    S["keeper_deaf_told"] = t
    send("keeper_deaf", hours=round((S["kb_last_t"] - z) / 3600 + 1 / 6, 1))
    log("main phone step keeper deaf since about", time.strftime("%H:%M", time.localtime(z - 600)), ": warned")


def main_flat_eval(t):
    """The main phone keeps sending samples, but its counter has not risen for main_flat_h while the watch or the street
    phone counted main_flat_steps: its step keeper (main-loop.sh) is probably not listening any more. Ask the phone for
    a restart (plan key rk), and notify when it happens twice in a row (the restart did not help). The phone left on a
    desk while you walk with the watch looks the same, so the first time is silent, and there is no alert while the
    phone's readings show its keeper hearing termux-sensor (kb > 0 within the hour, see keeper_blocks): then the counter
    is flat because the phone was not carried. Day hours only. Caller holds the lock."""
    lim = SET["main_flat_h"] * 3600
    if not lim or not SET["step_keeper"] or not SET["enabled"] or in_quiet(t) or S["main_away"] or route_street(t):
        return                                          # (trip, street phone carried: the main phone is flat because it was left behind)
    if not S["last_sample"] or t - S["last_sample"] > 1800:     # not sending at all: the "silent" alarm covers that
        return
    ref = max(S["main_up"], S["flat_ref"], S["quiet_seen"], S["started"])
    if t - ref < lim:
        return
    other = sum(max(v[1], v[2]) for m, v in list(mins.items()) if ref <= m < t)
    if other < SET["main_flat_steps"]:
        return
    S["flat_ref"], S["flat_n"], S["keeper_rk"] = t, S["flat_n"] + 1, int(t)
    since = max(S["main_up"], S["quiet_seen"], S["started"])
    hears = t - S["kb_ok_t"] < 3600
    log("main phone counter flat for", round((t - since) / 3600, 1), "h while the others counted", other,
        "- asked for a step keeper restart (time", S["flat_n"], ")" + (": its keeper hears, no alert" if hears else ""))
    if S["flat_n"] >= 2 and not hears:
        send("main_flat", hours=round((t - since) / 3600, 1), other=other)


def tick():
    t = time.time()
    with lock:
        street_silent_eval(t)
        main_flat_eval(t)
        keeper_deaf_eval(t)
        if S["pause_start"] and t >= S["pause_until"]:
            end_pause(t, refund=False)
            log("pause from the bank over, sitting", round(sitting_min(t), 1), "min")
        run_eval(t)
        outing_eval(t)
        if presence_on():
            if not S["away"] and t - S["last_home"] > SET["presence_away_min"] * 60:
                go_away()
            if S["away"]:
                want_dismiss()
                return                       # away: paused, nothing is sent
        elif S["away"]:
            resume_home(t)                   # presence switched off while away
        if S["pause_start"]:
            want_dismiss()
            return                           # a bank pause: the clock is frozen, nothing is sent
        if S["snooze_until"]:
            if S["snooze_kind"] == "walk" and walk_active(t):       # a Walk snooze lasts as long as the walk
                w = S["walk"]
                S["snooze_until"] = max(S["snooze_until"], walk_end())
            if t < S["snooze_until"]:
                return                       # muted: the timer keeps counting, nothing is sent
            end_snooze(S["snooze_until"])
            log("snooze ended, sitting", round((t - S["last_move"]) / 60, 1), "min")
            send("snooze_end")
            return
        if not SET["enabled"] or in_quiet(t):
            want_dismiss()
            S["quiet_seen"] = t                         # the morning's first data may come late (night_off): see below
            S["last_move"] = t
            S["level_sent"] = 0
            reset_brisk(t)                              # the brisk clock starts with the day too
            return
        gone = main_away_eval(t)          # silent for main_away_min while the street phone is home: out alone, or off (a dead battery)
        stale = bool(data_age_ref() and t - max(data_age_ref(), S["quiet_seen"]) > SET["stale_min"] * 60)
        if gone or stale:
            S["last_move"] = t
            S["level_sent"] = 0
            reset_brisk(t)
            if stale and t - S["stale_told"] >= SET["notif"]["silent"]["repeat_s"]:     # the alarm still comes: away and dead look the same       # again every repeat_s (30 min) until data returns
                S["stale_told"] = t
                send("silent", gap=round((t - data_age_ref()) / 60))
            return
        mins = (t - S["last_move"]) / 60
        if mins > day(t)["longest_min"]:
            day(t)["longest_min"] = round(mins, 1)
            global stats_dirty
            stats_dirty = True
        lv = SET["levels_min"]
        lvl = 0
        for i in range(3, -1, -1):
            if mins >= lv[i]:
                lvl = i + 1
                break
        if not lvl:
            return brisk_tick(t)                     # the brisk clock only speaks while the sitting clock is quiet
        cfg = SET["notif"][f"level{lvl}"]
        if lvl > S["level_sent"]:                    # first time this level is reached
            S["level_sent"] = lvl
            S["last_repeat"] = t
            if lvl == 4:                             # the open-ended level: start the back-off clock
                S["l4_since"], S["l4_repeat"], S["l4_alarm_repeat"], S["quiet_phase"] = t, cfg["repeat_s"], 0, False
            bump(lambda d: d["reminders"].__setitem__(lvl - 1, d["reminders"][lvl - 1] + 1))
            send(f"level{lvl}", min=int(mins))
        elif lvl == 4:
            limit = SET["loud_limit_min"] * 60
            if S["quiet_phase"]:
                gap = SET["notif"]["giveup"]["repeat_s"]
                if gap and t - S["last_repeat"] >= gap:
                    S["last_repeat"] = t
                    send("giveup", again=True, min=int(mins))
            elif limit and S["l4_since"] and t - S["l4_since"] >= limit:
                S["quiet_phase"], S["last_repeat"] = True, t       # enough noise: only quiet notifications from now
                want_dismiss()                                       # and the last timer stops ringing
                log("level 4 loud phase over, sounds stop until you move")
                send("giveup", min=int(mins))
            elif S["l4_repeat"] and t - S["last_repeat"] >= S["l4_repeat"]:
                S["last_repeat"] = t
                send("level4", again=True, min=int(mins))
                S["l4_repeat"] = min(S["l4_repeat"] * 2, max(SET["notif_backoff_max_s"], cfg["repeat_s"]))
        elif cfg["repeat_s"] and t - S["last_repeat"] >= cfg["repeat_s"]:
            S["last_repeat"] = t
            send(f"level{lvl}", again=True, min=int(mins))


def brisk_tick(t):
    """Brisk reminders: the same steps as the sitting levels (send once, repeat, level 4 doubles its gap and goes quiet
    after loud_limit_min). Caller holds the lock; called only while the sitting clock is under its first level."""
    if not SET["brisk_on"]:
        return
    if sum(max(r) for m, r in mins.items() if t - 120 <= m <= t) >= 2 * SET["walk_spm"]:
        return                                       # walking right now: maybe the brisk walk, no nagging in the middle of it
    bm = (t - S["brisk_move"]) / 60
    lv = brisk_levels()
    lvl = next((i + 1 for i in range(3, -1, -1) if bm >= lv[i]), 0)
    if not lvl:
        return
    cfg = SET["notif"][f"brisk{lvl}"]
    if lvl > S["brisk_sent"]:
        S["brisk_sent"], S["brisk_repeat"] = lvl, t
        if lvl == 4:
            S["b4_since"], S["b4_repeat"], S["brisk_quiet"] = t, cfg["repeat_s"], False
        send(f"brisk{lvl}")
    elif lvl == 4:
        limit = SET["loud_limit_min"] * 60
        if S["brisk_quiet"]:
            return
        if limit and S["b4_since"] and t - S["b4_since"] >= limit:
            S["brisk_quiet"] = True                  # enough noise: silent until the next brisk walk
            want_dismiss()
            log("brisk level 4 loud phase over, quiet until a brisk walk")
        elif S["b4_repeat"] and t - S["brisk_repeat"] >= S["b4_repeat"]:
            S["brisk_repeat"] = t
            send("brisk4", again=True)
            S["b4_repeat"] = min(S["b4_repeat"] * 2, max(SET["notif_backoff_max_s"], cfg["repeat_s"]))
    elif cfg["repeat_s"] and t - S["brisk_repeat"] >= cfg["repeat_s"]:
        S["brisk_repeat"] = t
        send(f"brisk{lvl}", again=True)


def loop():
    n = 0
    while True:
        try:
            tick()
            n += 1
            if n % 180 == 0:          # every 15 minutes
                with lock:
                    flush_stats()
                    save_state()
        except Exception as e:
            log("tick error:", e)
        time.sleep(5)


# ---------- state for the web page ----------
def presence_state(t):
    on = presence_on()
    lp = S["last_ping"]
    recent = [x for x in pings if x[0] >= t - 3600]
    return {"enabled": on, "name": SET["presence_name"], "mac": SET["presence_mac"],
            "trip": bool(SET["trip_mode"]), "trip_auto_off_min": SET["trip_auto_off_min"], "route": "street" if route_street(t) else "main",
            "street_up_age_s": round(t - S["street"]["up_t"]) if S["street"].get("up_t") else None,
            "trip_home_min": round((t - S["trip_home_since"]) / 60, 1) if S["trip_home_since"] else 0,
            "state": "off" if not on else "away" if S["away"] else "home",
            "ip": S["phone_ip"], "away_min": SET["presence_away_min"], "every_s": SET["presence_every_s"],
            "seen_age_s": round(t - S["last_home"]), "away_since": S["away_start"] if S["away"] else 0,
            "away_for_min": round((t - S["away_start"]) / 60, 1) if S["away"] else 0,
            "last_ping": lp, "ok_1h": sum(x[1] for x in recent), "n_1h": len(recent),
            "main": {"away": S["main_away"], "seen_age_s": round(t - S["main_seen"]), "away_min": SET["main_away_min"],
                     "away_since": S["main_away_since"] if S["main_away"] else 0,
                     "counter_up_age_s": round(t - S["main_up"]) if S["main_up"] else None, "flat_restarts": S["flat_n"],
                     "keeper_rk": S["keeper_rk"]},
            "street": {"upload_age_s": round(t - S["street"]["uploaded_at"]) if S["street"]["uploaded_at"] else None,
                       "counter": S["street"]["last_n"], "battery": S["street"]["battery"], "plugged": S["street"]["plugged"], "steps_today": (day(t).get("src", []) + [0, 0, 0, 0])[1]}}


def minutes_view(hours, t):
    """The merged per-minute series for the page: [minute, phone, street, watch, merged] for every minute with steps,
    and the gaps where no source was alive (no phone report and no watch upload for a while). Caller holds the lock."""
    t0 = t - hours * 3600
    rows = [[m, v[0], v[1], v[2], max(v), v[3]] for m, v in sorted(mins.items()) if t0 - 60 <= m <= t and max(v) > 0]
    gap = 3 * max(SET["report_idle_s"], SET["watch_every_s"], 120)
    alive = sorted([x[0] for x in reports if x[0] >= t0 - gap] + [x[0] for x in watch_ups if x[0] >= t0 - gap]
                   + ([S["street"]["uploaded_at"]] if S["street"]["uploaded_at"] >= t0 - gap else []))
    gaps, prev = [], t0
    for a in alive + [t]:
        if a - prev > gap:
            gaps.append([max(prev, t0), a])
        prev = max(prev, a)
    return {"now": int(t), "hours": hours, "minutes": rows, "gaps": [[int(a), int(b)] for a, b in gaps], "gap_s": gap}


def watch_state(t):
    W = S["watch"]
    up = W["uploaded_at"]
    return {"seen": bool(up), "upload_age_s": round(t - up) if up else None,
            "through_age_s": round(t - W["through"]) if W["through"] else None,
            "stale": bool(up and t - up > 3600), "steps_today": (day(t).get("src", []) + [0, 0, 0, 0])[2]}


def health_view(t):
    """Connections block: for the main phone, the watch and the street phone, how old their last data is, a level
    (ok / warn / bad / off) and the last 24 h as runs: {s, e, v, why}, oldest first, v 0 data came (green), 1 gap (red),
    3 unknown or expected silence (grey, not an alarm). A data point covers the time up to 1.5 x the interval that
    device runs at now (+1 min), so slower uploads are no gaps. Caller holds the lock."""
    N, SL = 1440, 60
    t0 = int(t // SL) * SL - (N - 1) * SL
    quiet_exp = exp_variant(t) is not None            # the battery experiment may switch sampling or the watch off for an hour
    rest = night_off(t) or (SET["night_off"] and t - S["quiet_seen"] < 1800)
    hm_ = lambda x: time.strftime("%H:%M", time.localtime(x))
    def dur(sec):
        m = round(sec / 60)
        return f"{m} min" if m < 90 else f"{m // 60} h {m % 60} min" if m % 60 else f"{m // 60} h"
    def why_off(c, key, floor):
        """Why silence at time c is expected, or None. The night experiment switches sampling (sample) or the watch
        sync (sync) off for an hour, and night_off switches both off in quiet hours."""
        if night_off(c):
            return "night off: sampling and sync are paused in quiet hours"
        ev = exp_variant(c)
        if ev and ev[1].get(key, 1) <= floor and (floor or ev[1].get(key, 1) == 0):
            return "battery experiment (" + str(ev[0]) + "): this job is switched off for the hour"
        return None
    def build(points, first, tol, every, what, off_key=None, off_floor=0, gap_v=1, gap_note=""):
        """One state per minute from the data points (sorted times), merged into runs."""
        pts = [p for p in points if p >= t0 - tol]
        runs, i = [], 0
        for k in range(N):
            c = t0 + k * SL + SL // 2
            while i < len(pts) and pts[i] <= c:
                i += 1
            last = pts[i - 1] if i else None
            if first is None or c < first:
                v, key, w = 3, "unk", "nothing recorded yet at this time"
            elif last is not None and c - last <= tol:
                v, key, w = 0, "ok", None
            else:
                w = why_off(c, off_key, off_floor) if off_key else None
                v, key = (3, "off") if w else (gap_v, "gap")
                if not w:
                    w = gap_note
            if runs and runs[-1]["_k"] == (v, key, w if key != "gap" else ""):
                runs[-1]["e"] = t0 + (k + 1) * SL
            else:
                runs.append({"s": t0 + k * SL, "e": t0 + (k + 1) * SL, "v": v, "_k": (v, key, w if key != "gap" else ""), "_w": w})
        out = []
        for r in runs:
            n = sum(1 for p in pts if r["s"] - tol <= p < r["e"]) if r["v"] == 0 else 0
            lastb = max([p for p in pts if p < r["s"] + SL // 2] or [None], key=lambda x: x or 0)
            if r["v"] == 0:
                why = f"{what} came ({n} in this period)" + (f", on average every {dur((r['e'] - r['s']) / n)}" if n > 1 else "") + f"; a gap is flagged after {dur(tol)}"
            elif r["v"] == 1:
                why = f"no {what} for {dur(r['e'] - r['s'] + tol)}" + (f", last one at {hm_(lastb)}" if lastb else "") + f" (expected within {dur(tol)})"
                if r["_w"]:
                    why += ". " + r["_w"]
            else:
                why = r["_w"]
            out.append({"s": int(r["s"]), "e": int(r["e"]), "v": r["v"], "why": why})
        return out
    def lvl(age, late, bad, extra=0):
        if age is None:
            return "off"
        late, bad = max(late, extra), max(bad, 2 * extra)
        return "bad" if age > bad * 60 else "warn" if age > late * 60 else "ok"
    devs = []
    # main phone: every step report; a report covers 1.5 x the upload interval
    rep = sorted(x[0] for x in reports)
    first = rep[0] if rep else None
    age = round(t - rep[-1]) if rep else None
    ev_ = SET["report_idle_s"]
    devs.append({"id": "main", "name": "Main phone", "sub": "step samples", "age_s": age,
                 "level": lvl(age, SET["health_main_late_min"], SET["health_main_bad_min"], 10 ** 5 if rest else 65 if quiet_exp else 0),
                 "runs": build(rep, first, 1.5 * ev_ + 60, ev_, "step reports", "sample", 0, 1, "")})
    # watch: an upload counts as alive when its newest minute was fresh at that moment
    lim = SET["health_watch_late_min"] * 60
    wup = sorted(x[0] for x in watch_ups if x[0] - x[1] <= lim)
    first = watch_ups[0][0] if watch_ups else None
    thr = S["watch"]["through"]
    age = round(t - thr) if thr else None
    ev_ = SET["watch_every_s"]
    devs.append({"id": "watch", "name": "Watch", "sub": "newest minute", "age_s": age,
                 "level": lvl(age, SET["health_watch_late_min"], SET["health_watch_bad_min"], 10 ** 5 if rest else 65 if quiet_exp else 0),
                 "runs": build(wup, first, 1.5 * ev_ + 60, ev_, "watch uploads with fresh minutes", "sync", 0, 1, "")})
    # street phone: answered pings and its own uploads; being out of range is normal, so it shows grey, not red
    on = presence_on()
    ans = [x[0] for x in pings if x[1]]
    up = S["street"]["uploaded_at"]
    lastp = max(ans[-1:] + [up])
    age = round(t - lastp) if lastp and on else None
    pts = sorted(ans + ([up] if up else []))
    ev_ = SET["presence_every_s"]
    if on:
        sruns = build(pts, pings[0][0] if pings else None, 3 * ev_ + 60, ev_, "ping answers", None, 0, 3, "no answer: the phone is out of range or off the home Wi-Fi")
    else:
        sruns = [{"s": int(t0), "e": int(t0 + N * SL), "v": 3, "why": "trip mode: presence is ignored" if SET["trip_mode"] else "presence check is off"}]
    devs.append({"id": "street", "name": SET["presence_name"], "sub": "last ping answered", "age_s": age,
                 "level": lvl(age, SET["health_street_late_min"], SET["health_street_bad_min"]), "runs": sruns})
    return {"now": int(t), "t0": int(t0), "t1": int(t0 + N * SL), "devices": devs}


def sources_today(t):
    """Today's steps by source (the merged total is the larger of them per minute, so it is below the sum)."""
    p, s_, w, r = (day(t).get("src", []) + [0, 0, 0, 0])[:4]
    return {"phone": p, "street": s_, "watch": w, "ride": r, "total": day(t)["steps"]}


def window_info(t):
    """Progress towards the brisk goal inside its rolling window (the page's pace coach: win_*), and towards the
    sitting clock's goal (main_*), plus the pace (steps/min), from ALL sources: the merged per-minute series for the
    window counts, and for the pace the larger of the main phone's pace over the last ~90 s (finer, from its counter)
    and the merged steps of the last 3 minutes (the watch only has whole minutes).
    Only minutes after each clock's last reset count, like the checks."""
    def count(since, win_s):
        lo = -(-int(since) // 60) * 60
        return sum(max(r) for m, r in mins.items() if m >= lo and m + 60 > t - win_s and m <= t)
    done = count(S["brisk_move"], SET["brisk_window_s"])
    pace = None
    if len(samples) >= 2:
        last_t, last_n = samples[-1]
        ref = next(((a, b) for a, b in samples if last_t - a <= 90), None)
        if ref and last_t - ref[0] >= 10 and t - last_t <= 90:
            pace = round(max(0, last_n - ref[1]) / (last_t - ref[0]) * 60, 1)
    if t - data_age_ref() <= 150 or walk_active(t):          # a source is reporting fresh data
        recent = sum(max(r) for m, r in mins.items() if m + 60 > t - 180 and m <= t) / 3
        pace = round(max(pace or 0, recent), 1) if (pace is not None or recent or walk_active(t)) else None
    return {"win_steps": done, "win_goal": brisk_goal(t), "win_s": SET["brisk_window_s"], "pace_spm": pace,
            "main_steps": count(S["last_move"], SET["move_window_s"]), "main_goal": move_goal(t), "main_s": SET["move_window_s"],
            "goal_age_s": round(t - S["goal_t"]) if S["goal_t"] else None}


def last_step_t(t):
    """When the newest step in the merged per-minute series happened, or None. Sources only give whole minutes (the
    watch) or counter samples spread over their span (phones), so the minute is the resolution: a step in minute m is
    taken to be at its end, capped at now (the same rule as the Walk button). Zero-step reports and uploads do not move it."""
    best = max((m for m, r in mins.items() if m <= t and max(r) > 0), default=None)
    return None if best is None else min(best + 60, t)


TL_S = 510            # the watch timeline in the UI shows this many seconds up to now


def watch_timeline(t):
    """What the watch tile needs. A watch minute arrives whole after it ends (see final_minute), so every block is final
    and there is no partial one; the time after the newest final minute is simply not handed over yet. Returns the age
    of the end of the newest block with steps, its clock minute, the blocks of the last TL_S seconds as
    [seconds since the block began, steps, "HH:MM"] up to the newest final minute, and the lag: how long ago the newest
    final minute ended (the watch keeps up while this stays under about a minute and a half)."""
    W = S["watch"]
    fin = int(W.get("final") or 0) or (int(W["through"]) // 60 * 60 - 60 if W["through"] else 0)   # before the first upload that knows `final`
    if fin <= 0:
        return None, None, [], None
    best = max((m for m, r in mins.items() if r[2] > 0 and m <= fin), default=None)
    blocks = [[round(t - m), mins.get(m, (0, 0, 0))[2], time.strftime("%H:%M", time.localtime(m))]
              for m in range(int(t - TL_S) // 60 * 60, fin + 1, 60)]
    return ((None if best is None else round(t - (best + 60))), (None if best is None else time.strftime("%H:%M", time.localtime(best))),
            blocks, max(0, round(t - (fin + 60))))


def phone_step_age(t):
    """Seconds since the newest step of the two phones (a step in minute m counts at its end, capped at now)."""
    best = max((m for m, r in mins.items() if m <= t and max(r[0], r[1]) > 0), default=None)
    return None if best is None else round(t - min(best + 60, t))


def cur_mode(t):
    stale = bool(data_age_ref() and t - data_age_ref() > SET["stale_min"] * 60)
    snoozed = bool(S["snooze_until"] and t < S["snooze_until"])
    return ("off" if not SET["enabled"] else "away" if S["away"] else "paused" if S["pause_start"] else "snoozed" if snoozed else "quiet" if in_quiet(t)
            else "no-data" if stale or not data_age_ref() else "watching")


def widget_info(t):
    """The main phone's home-screen widget (phone/widget/app), sent with main-loop.sh's replies: mode ("walk" while a
    Walk runs), sitting seconds and whether they still count (the app keeps counting them itself), the reminder levels
    (its bar fills towards the next one), steps today and in the last 60 min, when Light mode ends (0 = not on; the
    app counts its hours down), and the brisk clock: seconds since the last brisk walk (-1 = off) and its 4 reminder
    minutes (its thin bar fills towards the first). Not part of the plan's sig."""
    h1 = sum(max(r) for m, r in mins.items() if m + 60 > t - 3600 and m <= t)
    li = light_info(t)
    return {"w_md": "walk" if walk_active(t) else cur_mode(t), "w_sit": round(sitting_min(t) * 60), "w_lu": int(li["until"]) if li else 0,
            "w_run": 0 if S["away"] or S["pause_start"] else 1, "w_lv": ",".join(f"{v:g}" for v in SET["levels_min"]),
            "w_td": int(day(t)["steps"]), "w_h1": int(h1),
            "w_bs": round(brisk_min(t) * 60) if SET["brisk_on"] else -1, "w_bv": ",".join(f"{v:g}" for v in brisk_levels())}


def state(t):
    quiet = in_quiet(t)
    snoozed = bool(S["snooze_until"] and t < S["snooze_until"])
    mode = cur_mode(t)
    mins = sitting_min(t)
    return {
        "mode": mode, "sitting_min": round(mins, 1), "level": S["level_sent"],
        "steps": S["steps"], "last_sample_age_s": round(t - S["last_sample"]) if S["last_sample"] else None,
        "snooze_left_min": round(max(0, S["snooze_until"] - t) / 60, 1), "snooze_from_min": round(max(0.0, S["snooze_start"] - S["last_move"]) / 60, 1) if snoozed and S["snooze_start"] else None, "snooze_kind": S["snooze_kind"],
        "snooze_available": avail_snoozes(mins), "alarm": alarm_active(t), "quiet_phase": bool(S.get("quiet_phase")),
        "quiet_now": quiet, "uptime_min": round((t - S["started"]) / 60),
        "walking": walk_active(t) or t < S["walk_until"], "report_every_s": next_report_s(t), "presence": presence_state(t),
        "walk": {"active": walk_active(t),
                 "left_s": max(0, round(walk_end() - t)) if walk_active(t) else 0},
        "watch": watch_state(t), "sources_today": sources_today(t), "reward": reward_state(t),
        "data_age_s": round(t - max(data_age_ref(), S["street"]["uploaded_at"])) if max(data_age_ref(), S["street"]["uploaded_at"]) else None,
        "last_step_age_s": None if last_step_t(t) is None else round(t - last_step_t(t)),
        "phone_step_age_s": phone_step_age(t), "watch_tl_s": TL_S,
        "last_ride": last_ride(), "light": light_info(t),
        "brisk": {"on": SET["brisk_on"], "min": round(brisk_min(t), 1), "level": S["brisk_sent"], "levels": brisk_levels(),
                  "quiet": S["brisk_quiet"], "goal": brisk_goal(t), "win_s": SET["brisk_window_s"]},
        **dict(zip(("watch_age_s", "watch_last_block", "watch_blocks", "watch_lag_s"), watch_timeline(t))),
        **window_info(t)}


def full_state():
    t = time.time()
    with lock:
        days = sorted(stats)[-14:]
        return {"status": state(t), "settings": SET, "defaults": DEFAULTS, "today": day(t),
                "history": [dict(stats[k], date=k) for k in days], "now": time.strftime("%H:%M")}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, body, ctype="application/json", download=None):
        b = body if isinstance(body, bytes) else (json.dumps(body, ensure_ascii=False) + "\n").encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        if download:                                        # the browser saves it under this name
            self.send_header("Content-Disposition", f'attachment; filename="{download}"')
        try:
            self.end_headers()
            self.wfile.write(b)
        except (BrokenPipeError, ConnectionResetError):     # the client left first (a closed page tab via nginx): nothing to do
            self.close_connection = True

    def phone_reply(self, nxt, mainloop=False):
        """The answer to the main phone's upload: when to upload next, and an alarm or a timer dismissal if due."""
        with lock:
            if time.time() - S["stats_flush"] >= 60:      # at most once a minute
                flush_stats()
            now = time.time()
            ext = ext_take(now) if mainloop else None
            held = now - EXT["rang"] < EXT_HOLD_S         # another service's timer is ringing: leave it alone
            due = 0 if held else alarm_due(now)
            ext_dismiss = mainloop and now < EXT["dismiss_until"]
            if ext_dismiss:
                EXT["dismiss_until"] = 0.0
            nxt = min(nxt, next_report_s(now))            # fast reports as the alarm levels near
            out = {"ok": True, "next_s": nxt, "sample_s": min(60, nxt), "alarm": int(bool(due or ext)), "pkg": SET["alarm_package"]}
            if mainloop:                                  # main-loop.sh: the whole plan (it may be an experiment variant)
                out.update(main_plan(now))
                out.update(widget_info(now))              # and its home-screen widget's numbers
            if S["dismiss"] and not held:
                out["dismiss"], S["dismiss"] = 1, False       # once: the phone dismisses the timers we started
            if ext_dismiss:
                out["dismiss"] = 1
            if ext:
                out.update(level=0, mode="timer", say=ext["say"], vol=ext["vol"])
            if due:
                cfg = SET["notif"][f"level{due % 10}"]
                out.update(level=due % 10, mode=cfg["alarm_mode"], say=alarm_label(due), vol=cfg["alarm_volume"])
        return self.reply(200, out)

    def body_json(self, limit=4096):
        n = int(self.headers.get("Content-Length") or 0)
        if n > limit:
            raise ValueError
        return json.loads(self.rfile.read(n) or b"{}")

    def body_raw(self, limit):
        n = int(self.headers.get("Content-Length") or 0)
        if n > limit:
            raise ValueError("too big")
        return self.rfile.read(n)

    def handle_any(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        if u.path == "/health":
            return self.reply(200, {"ok": True})
        if u.path in ("/", "/ui", "/rides", "/settings"):     # /settings is the same page in settings mode
            try:
                with open(RIDES_FILE if u.path == "/rides" else UI_FILE, "rb") as f:
                    return self.reply(200, f.read(), "text/html; charset=utf-8")
            except OSError:
                return self.reply(404, {"error": "no ui"})
        if u.path == "/manifest.webmanifest":   # makes the browser's "install app" use the page's icon
            return self.reply(200, MANIFEST, "application/manifest+json")
        if u.path in ("/icon-192.png", "/icon-512.png"):
            try:
                with open(os.path.join(ICON_DIR, u.path[1:]), "rb") as f:
                    return self.reply(200, f.read(), "image/png")
            except OSError:
                return self.reply(404, {"error": "no icon"})
        if u.path == "/street.sh":       # the street phone's job script; holds no secrets
            try:
                with open(STREET_FILE, "rb") as f:
                    return self.reply(200, f.read(), "text/plain; charset=utf-8")
            except OSError:
                return self.reply(404, {"error": "no script"})
        if u.path == "/watch.sh":        # the Gadgetbridge watch loop; holds no secrets
            try:
                with open(WATCH_FILE, "rb") as f:
                    return self.reply(200, f.read(), "text/plain; charset=utf-8")
            except OSError:
                return self.reply(404, {"error": "no script"})
        if u.path in ("/phone.sh", "/main.sh"):   # the Termux loops (old and new); hold no secrets
            try:
                with open(PHONE_FILE if u.path == "/phone.sh" else MAIN_FILE, "rb") as f:
                    return self.reply(200, f.read(), "text/plain; charset=utf-8")
            except OSError:
                return self.reply(404, {"error": "no script"})
        if REQUIRE_TOKEN:
            tok = self.headers.get("X-Token") or (q.get("t") or [""])[0]
            if not TOKEN or not hmac.compare_digest(tok, TOKEN):
                return self.reply(403, {"error": "forbidden"})
        try:
            if u.path == "/steps":
                return self.phone_reply(add_sample(int(float(q["steps"][0]))))
            if u.path == "/steps/batch" and self.command == "POST":
                dev = (q.get("device") or [""])[0]
                if dev not in ("street", "main"):
                    return self.reply(400, {"error": "device must be street or main"})
                body = self.body_json(131072)          # samples plus, from main-loop.sh, battery readings
                rows = body["samples"]
                if not isinstance(rows, list) or len(rows) > 2000:
                    return self.reply(400, {"error": "samples must be a list of up to 2000 [time, counter]"})
                if dev == "main":                  # the main phone's queue; the reply is the same as for /steps
                    note_main(self.client_address[0])      # for its Pi-hole queries (use_loop) and presence; the address can change
                    bs = body.get("battery_samples")       # main-loop.sh only
                    if isinstance(bs, list) and len(bs) <= 700:
                        with lock:
                            main_battery_samples(bs, time.time())
                    return self.phone_reply(add_samples(rows), mainloop=body.get("loop") == "main")
                with lock:
                    total, did = add_street(rows)
                    bs = body.get("battery_samples")   # new phone script: its queue of readings, see street_battery_samples
                    b = body.get("battery")        # old phone script: {"pct": 0-100, "plugged": bool}
                    if isinstance(bs, list) and len(bs) <= 700:
                        street_battery_samples(bs, time.time())
                    elif isinstance(b, dict) and isinstance(b.get("pct"), (int, float)) and 0 <= b["pct"] <= 100:
                        street_battery(int(b["pct"]), bool(b.get("plugged")), time.time())
                    flush_stats()
                return self.reply(200, {"ok": True, "credited": total, "reset": did})
            if u.path == "/steps/plan":              # cheap check between uploads: has the pace changed (a Walk)?
                if "sig" in q:
                    note_main(self.client_address[0])
                if "sig" not in q:                   # steps-loop.sh: answer at once
                    with lock:
                        nxt = next_report_s(time.time())
                    return self.reply(200, {"ok": True, "next_s": nxt, "sample_s": min(60, nxt)})
                # main-loop.sh: held request. Answered as soon as the plan differs from the phone's `sig`, or after `wait`
                # seconds (wall clock: a sleeping phone is woken by the answer). Checked every 2 s.
                sig = q["sig"][0]
                end = time.time() + max(0, min(900, int((q.get("wait") or ["0"])[0])))
                while True:
                    with lock:
                        p = main_plan(time.time())
                    if p["sig"] != sig or time.time() >= end:
                        with lock:
                            w = widget_info(time.time())    # the widget's numbers ride along; never a reason to answer
                        return self.reply(200, dict(p, ok=True, **w))
                    time.sleep(min(2, max(0.05, end - time.time())))   # wake the phone on time, not up to 2 s late
            if u.path == "/steps/watch":
                if self.command == "POST":
                    body = self.body_json(65536)
                    rows = body["rows"]
                    if not isinstance(rows, list) or len(rows) > 3000:
                        return self.reply(400, {"error": "rows must be a list of up to 3000 [time, steps]"})
                    note_main(self.client_address[0])
                    with lock:
                        kept, added = add_watch(rows, body.get("through", 0), time.time(), body.get("syncs"),
                                                {k: body.get(k) for k in ("sms", "snap", "db", "att", "heal")})
                        if body.get("bat"):
                            add_watch_battery(body["bat"], time.time())
                        flush_stats()
                        return self.reply(200, dict(watch_plan(time.time()), kept=kept, added=added))
                with lock:
                    return self.reply(200, watch_plan(time.time()))
            if u.path == "/walk":
                with lock:
                    now = time.time()
                    m = SET["walk_snooze_min"]
                    begin_snooze(m, "walk", now)
                    S["walk"]["start"] = now
                    send("snoozed", snooze=m)
                    confirm((q.get("n") or [""])[0], "Walk started", "Reminders are muted while you walk.")
                    log("walk pressed: snoozed", m, "min, fast mode for at least", SET["walk_wait_s"], "s, then until", SET["walk_idle_s"], "s without a step")
                return self.reply(200, {"snoozed_min": m, "next_s": SET["walk_upload_s"]})
            if u.path == "/snooze":
                m = int((q.get("min") or [0])[0])
                with lock:
                    now = time.time()
                    ok = avail_snoozes(sitting_min(now))
                    if m not in ok:
                        return self.reply(400, {"error": f"{m} min is not available at this sitting time",
                                                "available": ok})
                    begin_snooze(m, "snooze", now)
                    send("snoozed", snooze=m)
                    confirm((q.get("n") or [""])[0], f"Snoozed {m} min",
                            "Reminders are muted until " + time.strftime("%H:%M", time.localtime(now + m * 60)) + ".")
                return self.reply(200, {"snoozed_min": m})
            if u.path == "/resume":
                with lock:
                    if S["snooze_until"]:
                        end_snooze(time.time())          # the timer carries on, it is not reset
                return self.reply(200, {"ok": True})
            if u.path == "/api/pause" and self.command == "POST":
                m = int(self.body_json()["minutes"])
                with lock:
                    now = time.time()
                    if S["away"]:
                        return self.reply(400, {"error": "the timer is already paused while away"})
                    if not 1 <= m <= int(RW["bank"] + (round((S["pause_until"] - now) / 60) if S["pause_start"] else 0)):
                        return self.reply(400, {"error": f"you can pause from 1 to {int(RW['bank'])} min"})
                    begin_pause(m, now)
                return self.reply(200, {"ok": True, "bank_min": RW["bank"]})
            if u.path == "/api/pause/day" and self.command == "POST":
                with lock:
                    now = time.time()
                    if S["away"]:
                        return self.reply(400, {"error": "the timer is already paused while away"})
                    if day(now)["steps"] < SET["day_pause_steps"]:
                        return self.reply(400, {"error": f"needs {SET['day_pause_steps']} steps today, you have {day(now)['steps']}"})
                    begin_day_pause(now)
                return self.reply(200, {"ok": True})
            if u.path == "/api/street/subscribe":
                if not TOPIC:
                    return self.reply(404, {"error": "no ntfy topic set"})
                host = NTFY_PUBLIC_HOST
                return self.reply(200, {"topic": TOPIC + "-street", "app": f"ntfy://{host}/{TOPIC}-street?secure=false",
                                        "web": f"http://{host}/{TOPIC}-street"})
            if u.path == "/api/pause/reason" and self.command == "POST":
                b = self.body_json()
                m, reason = int(b["minutes"]), " ".join(str(b.get("reason", "")).split())[:300]
                if not 1 <= m <= REASON_MAX_MIN:
                    return self.reply(400, {"error": f"a pause with a reason is 1 to {REASON_MAX_MIN} min; for longer, pause again with a new reason when it ends"})
                if len(reason.split()) < REASON_MIN_WORDS:
                    return self.reply(400, {"error": f"write the reason in at least {REASON_MIN_WORDS} words"})
                with lock:
                    now = time.time()
                    if S["away"]:
                        return self.reply(400, {"error": "the timer is already paused while away"})
                    begin_reason_pause(m, reason, now)
                    left = round(sitting_min(now), 1)
                return self.reply(200, {"ok": True, "sitting_min": left})
            if u.path == "/api/pause/end" and self.command == "POST":
                with lock:
                    end_pause(time.time())
                return self.reply(200, {"ok": True, "bank_min": RW["bank"]})
            if u.path == "/status":
                with lock:
                    return self.reply(200, state(time.time()))
            if u.path == "/api/state":
                return self.reply(200, full_state())
            if u.path == "/api/samples":
                h = max(1, min(KEEP_REPORTS_H, int((q.get("hours") or [3])[0])))
                t = time.time()
                gap, out, last = h * 3600 / 900, [], 0   # about 900 points at most
                with lock:
                    rows = [x for x in reports if x[0] >= t - h * 3600]
                for i, x in enumerate(rows):
                    if i == len(rows) - 1 or len(x) == 3 or x[0] - last >= gap:
                        out.append(x)
                        last = x[0]
                return self.reply(200, {"now": int(t), "hours": h, "samples": out})
            if u.path == "/api/minutes":
                h = max(1, min(24, int((q.get("hours") or [3])[0])))
                with lock:
                    return self.reply(200, minutes_view(h, time.time()))
            if u.path == "/api/health":
                with lock:
                    return self.reply(200, health_view(time.time()))
            if u.path == "/api/pings":
                h = max(1, min(KEEP_PINGS_H, int((q.get("hours") or [3])[0])))
                t = time.time()
                with lock:
                    rows = [x for x in pings if x[0] >= t - h * 3600]
                if len(rows) > 900:                    # thin the answered ones, keep every miss
                    k = len(rows) // 900 + 1
                    rows = [x for i, x in enumerate(rows) if not x[1] or i % k == 0 or i == len(rows) - 1]
                return self.reply(200, {"now": int(t), "hours": h, "pings": rows})
            if u.path == "/api/battery":                 # ?device=main for the main phone, ?device=watch for the watch (default: street)
                dev = (q.get("device") or [""])[0]
                dq, keep = {"main": (battery_main, KEEP_BATT_MAIN_H), "watch": (battery_watch, KEEP_BATT_WATCH_H)}.get(dev, (battery_log, KEEP_BATT_H))
                h = max(1, min(keep, int((q.get("hours") or [168])[0])))
                t = time.time()
                with lock:
                    rows = [x for x in dq if x[0] >= t - h * 3600]
                return self.reply(200, {"now": int(t), "hours": h, "warn": SET["battery_warn_pct"], "battery": rows})
            if u.path == "/api/usage":                   # main phone use from Pi-hole: [bin start, queries, domains] per 5 min
                h = max(1, min(KEEP_USAGE_H, int((q.get("hours") or [48])[0])))
                t = time.time()
                with lock:
                    rows = [x for x in usage if x[0] >= t - h * 3600]
                return self.reply(200, {"now": int(t), "hours": h, "domains_in_use": SET["usage_domains"],
                                        "settle_min": SET["exp_settle_min"], "known": bool(S["main_ip"]), "bins": rows})
            if u.path == "/api/exp":                     # the main phone battery experiment, drain per variant
                d = max(1, min(30, int((q.get("days") or [14])[0])))
                with lock:
                    return self.reply(200, exp_summary(time.time(), d))
            if u.path == "/api/ride" and self.command == "POST":
                try:
                    raw = self.body_raw(4 << 20)
                except ValueError:
                    return self.reply(413, {"error": "file over 4 MB"})
                with lock:
                    try:
                        r = add_ride(raw, time.time(), (q.get("for") or [None])[0])
                    except ridelib.RideError as e:
                        return self.reply(400, {"error": str(e)})
                return self.reply(200, {k: v for k, v in r.items() if k not in ("mins", "detail")})
            if u.path == "/api/ride" and self.command == "GET":     # one ride whole: minutes and per-minute speed and heart rate
                with lock:
                    rec = next((x for x in rides if x["id"] == (q.get("id") or [""])[0]), None)
                    if not rec:
                        return self.reply(404, {"error": "no such ride"})
                    return self.reply(200, dict(rec, hr_zones=hr_zones(), has_points=os.path.exists(ride_file(rec["id"])),
                                                file=(ride_orig(rec["id"]) or (None, None))[1]))
            if u.path == "/api/ride/points":       # every point of a ride and its summary, as stored at upload
                path = ride_file((q.get("id") or [""])[0])
                try:
                    with open(path, "rb") as f:
                        return self.reply(200, f.read())
                except (OSError, TypeError):
                    return self.reply(404, {"error": "no points for this ride: send its file again"})
            if u.path in ("/api/ride/file", "/api/ride/track"):     # the file as it was uploaded; the route in it
                with lock:
                    rec = next((x for x in rides if x["id"] == (q.get("id") or [""])[0]), None)
                    orig = rec and ride_orig(rec["id"])
                if not orig:
                    return self.reply(404, {"error": "no file for this ride: send it again to keep it"})
                try:
                    with open(orig[0], "rb") as f:
                        raw = f.read()
                except OSError:                             # the ride was deleted just now
                    return self.reply(404, {"error": "no file for this ride"})
                if u.path == "/api/ride/track":
                    try:
                        return self.reply(200, {"track": ridelib.track(raw)})
                    except ridelib.RideError as e:
                        return self.reply(400, {"error": str(e)})
                return self.reply(200, raw, RIDE_TYPES[orig[1]],
                                  time.strftime("ride-%Y-%m-%d-%H%M.", time.localtime(rec["start"])) + orig[1])
            if u.path == "/api/rides":
                with lock:
                    return self.reply(200, {"now": int(time.time()), "rides": [{k: v for k, v in x.items() if k not in ("mins", "detail")} for x in reversed(rides)]})
            if u.path == "/api/ride/coach":        # a text to paste into an LLM
                with lock:
                    snap, zones, rest, top = [dict(x) for x in rides], hr_zones(), SET["hr_rest"], SET["hr_max"]
                rec = next((x for x in snap if x["id"] == (q.get("id") or [""])[0]), None)
                if not rec:
                    return self.reply(404, {"error": "no such ride"})
                try:
                    with open(ride_file(rec["id"])) as f:
                        det = json.load(f)
                except (OSError, ValueError):               # no points kept: the text goes without zones and splits
                    det = None
                return self.reply(200, {"text": ridelib.coach_text(rec, det, snap, zones, rest, top)})
            if u.path == "/api/ride/note" and self.command == "POST":
                d = self.body_json(8192)
                with lock:
                    rec = next((x for x in rides if x["id"] == (q.get("id") or [""])[0]), None)
                    if not rec:
                        return self.reply(404, {"error": "no such ride"})
                    err = ride_note(rec, d) if isinstance(d, dict) else "bad request"
                    return self.reply(400, {"error": err}) if err else self.reply(200, {"ok": True, "effort": rec["effort"], "note": rec["note"]})
            if u.path == "/api/ride/delete" and self.command == "POST":
                with lock:
                    ok = del_ride((q.get("id") or [""])[0])
                return self.reply(200 if ok else 404, {"ok": ok})
            if u.path == "/api/settings" and self.command == "POST":
                ok, err = validate(self.body_json(65536))   # the full settings form is over 4 KiB (notification texts)
                if err:
                    return self.reply(400, {"errors": err})
                with lock:
                    SET.update(ok)
                    save_settings()
                log("settings changed:", ok)
                return self.reply(200, {"ok": True, "settings": SET})
            if u.path == "/api/debug/steps" and self.command == "POST":
                n = int(self.body_json()["n"])
                if not 1 <= n <= 20000:
                    return self.reply(400, {"errors": ["n must be between 1 and 20000"]})
                with lock:
                    base = S["steps"] if S["steps"] is not None else (reports[-1][1] if reports else 0)
                add_sample(base + n, manual=True)
                with lock:
                    flush_stats()
                log("debug: added", n, "steps, counter now", base + n)
                return self.reply(200, {"ok": True, "counter": base + n})
            if u.path == "/api/debug/sitting" and self.command == "POST":
                m = float(self.body_json()["min"])
                if not 0 <= m <= 600:
                    return self.reply(400, {"errors": ["min must be between 0 and 600"]})
                with lock:
                    S["last_move"] = time.time() - m * 60
                    S["level_sent"], S["last_repeat"] = 0, 0.0
                    save_state()
                log("debug: sitting timer set to", m, "min")
                return self.reply(200, {"ok": True})
            if u.path == "/api/debug/dismiss" and self.command == "POST":
                with lock:
                    S["dismiss"] = True
                log("debug: the phone will dismiss its timers at the next report")
                return self.reply(200, {"ok": True})
            if u.path == "/api/alarm" and self.command == "POST":     # another home service; not logged on purpose
                body = self.body_json()
                with lock:
                    ext_alarm(body, time.time())
                return self.reply(200, {"ok": True})
            if u.path == "/api/debug/alarm" and self.command == "POST":
                lvl = int(self.body_json().get("level", 4))
                if lvl not in alarm_levels():
                    return self.reply(400, {"errors": [f"level {lvl} has its phone alarm off"]})
                with lock:
                    S["alarm_test"] = lvl
                    S["walk_until"] = time.time() + 60    # fast reports so it plays soon
                log("debug: phone alarm of level", lvl, "will play at the next report")
                return self.reply(200, {"ok": True})
            if u.path == "/api/test" and self.command == "POST":
                typ = str(self.body_json().get("type", ""))
                if typ not in SET["notif"]:
                    return self.reply(400, {"errors": ["unknown notification type"]})
                alarm = False
                with lock:
                    send(typ, test=True, snooze=5)
                    if is_reminder(typ) and SET["phone_alarm"] and int(typ[5:]) in alarm_levels():
                        S["alarm_test"] = int(typ[5:]) + (10 if typ.startswith("brisk") else 0)   # the phone plays this level's alarm too
                        S["walk_until"] = time.time() + 60         # fast reports so it plays soon
                        alarm = True
                return self.reply(200, {"ok": True, "alarm": alarm})
        except (KeyError, ValueError, IndexError, TypeError):
            return self.reply(400, {"error": "bad request"})
        self.reply(404, {"error": "not found"})

    do_GET = do_POST = handle_any


def shutdown(*_):
    with lock:
        flush_stats(True)
        save_state()
    sys.exit(0)


if __name__ == "__main__":
    load()
    signal.signal(signal.SIGTERM, shutdown)
    threading.Thread(target=loop, daemon=True).start()
    threading.Thread(target=presence_loop, daemon=True).start()
    threading.Thread(target=use_loop, daemon=True).start()
    log("steps listening on", PORT, "topic set:", bool(TOPIC))
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
