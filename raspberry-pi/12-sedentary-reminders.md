# Sedentary reminders (steps)

A small container, `steps`, nags you through ntfy when your phone's step counter shows you have not walked for a while. It runs next to the notification setup in 11-notifications (own topic, own port; it does not touch the ntfy or alerts containers).

## How it works

- The main phone **samples** its cumulative step counter every 60 s in a Termux loop ([pi/steps/steps-loop.sh](pi/steps/steps-loop.sh)), queues the samples in a file (24 h kept, so nothing is lost while the Pi is unreachable) and **uploads** the queue to `POST /steps/batch?device=main` every 5 min. **The Pi answers each upload with `next_s` (when to upload next) and `sample_s`**: 5 min and 60 s normally, 30 s during a Walk (below), and 20 s from 2 min before an alarm level. Between uploads the loop polls `GET /steps/plan` (a few bytes) so a Walk is noticed within a minute. All intervals are settings on the web page; the loop never needs editing. `GET /steps?steps=N` still works for a single sample.
- **Three step sources are merged per minute** (the watch is described below). Each source gives steps per minute, the series is stored for 26 h in `~/steps/data/minutes.jsonl`, and **a minute counts the larger of its sources**, so a walk seen by the phone and the watch is counted once. The day and hour totals on the page follow this merged series. Counter samples are credited to the minutes they happened in, in proportion to the time in each (the street phone's 15-minute samples are spread over their 15 minutes).
- "Moved" means at least 200 steps within 5 minutes in the merged series. That resets the sitting timer, **to the end of that walk**: steps that arrive late (the watch syncs every few minutes, the street phone only at home) count for when they happened, so a walk 20 minutes ago that you only learn about now leaves the timer at 20 min, and a reminder for sitting you had already stopped is not sent (one that was already sent stays sent). Steps taken **while away** (the ping logic below) do reset it once you are home and they are known (a walk outside is movement), but to the moment you got back, because the time out is not sitting either. Steps during an away period that is still running wait until you are back.
- Escalation by minutes sitting, with a rising sound (all of it editable on the page, defaults below):

  | Level | Sitting | ntfy priority | Sound | Repeats |
  | --- | --- | --- | --- | --- |
  | 1 | 50 min | 2 (low) | none, only in the notification tray | once |
  | 2 | 60 min | 3 (default) | the app's default sound | every 5 min |
  | 3 | 70 min | 4 (high) | sound and vibration | every 2 min |
  | 4 | 80 min and up | 5 (max) | loudest; plus the phone alarm below | every 20 s |

  Android lets you give each priority its own sound (Settings → Apps → ntfy → Notifications): soft for 3, a clear two-tone for 4, the alarm tone for 5, with Do Not Disturb override on 5.
- **Phone alarm per level.** Every level has its own phone alarm (a master switch turns them all off): a type (*off*, *Clock timer* or *spoken*), a label or phrase, a volume (% of the alarm stream's maximum) and an *at most once every* interval, so the earlier levels can be quieter and rarer than the last. Defaults: levels 1 and 2 off; **level 3** a timer at 25 % at most every 3 min (`🚶 Walk soon: sitting {min} min`); **level 4** a timer at 50 % at most every minute (`🚶 Time to walk! Sitting {min} min`). A new level sounds at once; the same level repeats after its interval. The *Test* button of a level sends its notification **and** its alarm.
  - The Pi's reply to a phone report says `"alarm": 1` with the level, type, label and volume. The Termux loop sets the alarm stream to that percentage and then either asks the Clock app for a 1-second timer labelled with the text (`am start -a android.intent.action.SET_TIMER --ei android.intent.extra.alarm.LENGTH 1 --es android.intent.extra.alarm.MESSAGE "..." --ez android.intent.extra.alarm.SKIP_UI true`; it rings like any timer until dismissed, so each request makes a new timer and the interval matters; Android needs *Display over other apps* for Termux; verified on the owner's phone) or vibrates and speaks the phrase (`termux-tts-speak -s ALARM`, emojis dropped).
  - **Timer volume is up to the Clock app.** The Pi sets the phone's *alarm* volume, which the spoken alarm and Google's Clock follow, but some Clock apps play timers at a volume of their own, set inside the app (the owner's Samsung Clock seems to). The setting *Clock app for the timers* names the app (an Android package name, for example `com.google.android.deskclock`); the loop then adds `-p <package>` to the timer request, since Android has no global choice of timer app.
  - Labels can have emojis and `{min}` (minutes sitting) and `{time}` (clock time); quotes and backslashes are not allowed.
  - The phone can only react when it reports, so from 2 minutes before the first level with an alarm the phone is asked to report every 20 s.
- **Buttons.** Every reminder has **Walk**, **5 min** and **30 min**; the long snoozes go away as you sit longer: 30 min only below 90 min of sitting (1 h 30), 5 min below 110 (1 h 50). These limits are settings. The page shows the same buttons.
- **Walk button.** It snoozes for 5 min (setting) **and** starts fast mode: the phone samples and uploads every 30 s and the watch loop asks the watch for data every 8 s and uploads every 30 s, so your steps are seen within about a minute and a real 200-step walk resets the timer. Fast mode **ends 90 s after your last step**; if no step comes, 90 s after the press. All four numbers are settings. There is no automatic detection of walking on purpose: steps seen in a 5-minute block do not say you are walking now, so only the button starts fast mode. The page shows the ones currently offered, and the Pi refuses a snooze that is not offered. Every snooze (and Walk) only **mutes** reminders and phone alarms for its length: the sitting timer keeps counting, and when the snooze ends the level reached by then is sent at once (a 30 min snooze at 100 min sitting ends in the loud level). Real walking during a snooze still resets the timer. The page shows the mode as *reminders muted* and the muted stretch as a hatched band on the bar. Only being away from home pauses the timer. **Only one snooze exists at a time**: pressing a snooze or Walk while another is running replaces it (no "ended" notification for the replaced one; old notifications keep their buttons, but each press just replaces the current snooze). A **Walk** mute lasts at least the 5 min and then **keeps growing while you keep walking**: it ends when fast mode ends, 90 s after your last step.
- **Notifications.** Each type has its own title, message, priority and (for levels) repeat interval on the page, with a **Test** button: the four levels, "Moved enough, timer reset", snoozed, snooze ended and phone silent. Texts can use `{min}`, `{snooze}`, `{steps}` and `{stale}`. "Moved enough" is sent when you walk enough while a reminder was active; it is priority 4 like level 2 (sound and a pop-up over other apps, so you can stop walking), with the timers dismissed at the same moment.
- No reminders from 22:00 to 07:00 (America/Sao_Paulo), and none while the phone has been silent for 30 min (you get one low-priority notice).

All numbers are settings. They start from the optional values in `~/steps/config.env` (`LEVELS_MIN`, `REPEAT_S` for level 4, `MOVE_STEPS`, `QUIET_HOURS`) and are changed in the web page below, which wins once saved.

## Web page: http://steps.lan

Shows the sitting timer with the reminder levels, the mode (watching, snoozed, quiet hours, no phone data), snooze buttons, today's steps, reminders, longest sitting and how many times you got up, steps per hour, the last 14 days, and every setting (levels, step threshold and window, quiet hours, snooze lengths and when they are offered, the text, priority and repeat of every notification with a Test button, on/off).

- The page asks for the `STEPS_TOKEN` once and keeps it in the browser. The settings are saved in `~/steps/data/settings.json` and apply at once.
- Stats are kept for a year in `~/steps/data/stats.json` and written at every phone report (and every 15 minutes).
- **Steps in the window** (under *Steps per hour today*): a bar of the steps counted in the moving window (200 in 5 min by default, from the settings) with a striped part showing where the current pace (steps per minute over the last ~90 s) takes a full window. Green means the pace is at least 15% above the needed `goal / window` (40 steps/min by default), orange means barely above it, red means too slow; the headline gives the time to finish at this pace. When the goal is hit the card shows a glow and confetti for 30 s (`goal_age_s` in `/api/state`, which also carries `win_steps`, `win_goal`, `win_s`, `pace_spm`). The pace needed is the steady-state one because the window rolls.
- **Follow my walking** (Settings, desktop browsers only, on by default, stored per browser in `localStorage`): when the service reports walking, the page scrolls to put *Steps in the window* in the middle of the screen; 10 s after the walking flag ends (it is held 60 s after the last walking report) it scrolls back to the top. It does nothing while the tab is hidden or while you are editing a setting.
- **Phone data** (2 h by default, with a 1 h / 2 h / 3 h / 12 h / 24 h switch; long ranges are thinned to about 900 points): *Steps per minute* shows the merged steps per minute of all sources (a minute counts the larger of phone, street phone and watch, the same series the sitting timer uses; one bar per minute up to 2 h, wider buckets for longer ranges) against the moving rate (green bars count as moving), and *When the phone reported* plots one dot per report with the step counter value, red bands where reports were missing for 6 min or more, and a table of the last 8 reports. A counter that drops means the phone restarted.
- Every report (time and counter value) is kept for 24 hours in `~/steps/data/reports.jsonl`: one line per report, written as it arrives, so a crash or restart of the container loses nothing (tested with `kill -9` and a half-written last line). There is no fsync per report (with reports every 10 s that would wear the SD card), so a power cut can lose the last few seconds. Stats are written at most once a minute. A third value `1` marks a point added by hand; it is drawn as a hollow dot and never counts as the phone reporting. The sitting timer is kept in `state.json` (with a `saved_at` time) and restored on start however old it is; it is dropped only if the service itself was down longer than the phone-silent limit (for example the Pi was off for hours).
- **Debug tools** (collapsed, at the bottom): *Add steps* sends a fake phone report with the counter raised by N (drawn as a hollow dot, so walking detection and the timer reset run for real), and *Set sitting time* pretends you have been sitting M minutes so the reminder levels fire without waiting, (the Test button of each level plays that level's phone alarm). Both act on the live service.
- The card on [home.lan](http://home.lan) shows whether it answers.

## Desktop notifications

The switch is the first card on the page. It is saved in the browser (so each computer chooses for itself) and the browser asks for permission when it is turned on. The page itself raises the notifications, so it has to be open in a tab (it may be in the background; a small worker keeps the 10 s check running while the tab is hidden). Escalation follows the phone's levels and each level's *Repeat every* setting:

| Level | Desktop |
| --- | --- |
| 1 | silent pop-up that closes itself after 15 s |
| 2 | pop-up with the system sound, closes after 30 s |
| 3 | stays until closed, with sound, two soft beeps from the page and a flashing tab title |
| 4 | the same with three louder beeps; repeats back off like on the phone, and after the loud phase (*Level 4 stays loud for*) only a silent *Still sitting* pop-up repeats |

Moving, a snooze, going away or quiet hours close the pop-up and clear the title; moving shows a silent "Good". Clicking a notification brings the page to the front. The four *Try* buttons preview each level; *Beep from the page* turns the beeps off. Texts are the ones of the levels in the Notifications settings.

**Browsers only allow notifications on https or localhost, and `steps.lan` is plain http.** Chrome/Edge: `chrome://flags/#unsafely-treat-insecure-origin-as-secure`, add `http://steps.lan`, enable, relaunch. Firefox and Safari have no working switch (Firefox ignored `dom.webnotifications.allowinsecure` = true when tested, 2026-11-23); they need https. The card has a collapsible *Not working?* section next to the switch with these steps (and a note for macOS and Windows notification settings); it opens by itself when the browser refuses. With no tab open nothing is sent, because a push without a page needs a service worker and https.

## Files

| File | Purpose |
| --- | --- |
| [pi/steps/steps.py](pi/steps/steps.py) | The service (standard library only) |
| [pi/steps/ui.html](pi/steps/ui.html) | The web page |
| [pi/steps/docker-compose.yml](pi/steps/docker-compose.yml) | Container: 32 MB, 0.15 CPU, read-only |
| `~/steps/config.env` (Pi only) | `NTFY_TOPIC` and `STEPS_TOKEN`, both secret |
| [pi/steps/steps-loop.sh](pi/steps/steps-loop.sh) | The Termux loop; the Pi serves it at `http://192.168.0.250:8097/phone.sh` |
| [pi/steps/watch-loop.sh](pi/steps/watch-loop.sh) | The Termux loop for the watch; served at `/watch.sh` |
| [phone/steps-report.sh](phone/steps-report.sh) | One-shot version of the same, for testing |

## Endpoints

Token in `X-Token` or `?t=`. `/steps?steps=N`, `POST /steps/batch?device=main|street` (JSON `{"samples": [[time, counter], ...]}`), `POST /steps/watch` and `GET /steps/watch` (rows and plan), `GET /steps/plan`, `POST /walk`, `POST /snooze?min=5` (only lengths offered right now), `/resume`, `/status`, `/api/state`, `POST /api/settings`, `POST /api/test` (JSON `{"type": "level2"}`), `POST /api/debug/steps`, `POST /api/debug/sitting`, `POST /api/debug/dismiss` and `POST /api/debug/alarm` (JSON `{"n": N}` and `{"min": M}`); `/`, `/health`, `/phone.sh`, `/street.sh` and `/watch.sh` need no token.

## Phone setup

1. Install the ntfy app, add the server `http://ntfy.lan`, subscribe to the `steps` topic, and in the topic settings let max priority override Do Not Disturb. The street phone's own messages (battery low, phone silent) go to a second topic, the steps topic plus `-phone`; subscribe to that one too and name it "Street phone".
2. Install Termux and Termux:API, run `pkg install termux-api curl`, and put `PI=http://192.168.0.250:8097` and `TOKEN=...` in `~/.steps-env`.
3. Check `termux-sensor -l` lists a step counter and that `bash steps-report.sh` makes `/status` show your steps. Verified on the owner's phone (a Samsung): the sensor is called `Step Counter` and a read takes about 2 s.
4. For the watch, also run the watch loop (see *Watch* below): `pkg install sqlite`, `curl -fsS http://192.168.0.250:8097/watch.sh -o ~/watch-loop.sh`, and start it like the step loop (`nohup bash ~/watch-loop.sh >/dev/null 2>&1 &`, plus a Termux:Boot line).
5. Install the loop and start it on boot (Termux:Boot app):
   `curl -fsS http://192.168.0.250:8097/phone.sh -o ~/steps-loop.sh && mkdir -p ~/.termux/boot && printf '#!/data/data/com.termux/files/usr/bin/sh\ntermux-wake-lock\nnohup bash ~/steps-loop.sh >/dev/null 2>&1 &\n' > ~/.termux/boot/steps-loop && chmod +x ~/.termux/boot/steps-loop`
   Start it now: `pkill -f steps-report; termux-wake-lock; nohup bash ~/steps-loop.sh >/dev/null 2>&1 &`
   Exempt Termux and Termux:Boot from battery optimisation.

## If the phone loop misbehaves

The loop writes what it does to `~/steps-loop.log` on the phone (kept under about 200 KB): each report with the Pi's reply, and for an alarm the volume it set, the phrase and the exit code of the text-to-speech command (124 = it hung and was stopped after 25 s). Every Termux command has a timeout, so one stuck command cannot freeze the loop. Look with `tail -20 ~/steps-loop.log`; run it in the foreground with `bash -x ~/steps-loop.sh` to see every command. The Pi side shows when the phone last reported on `steps.lan` (Phone data).

## Away from home (phone presence)

The phone's Wi-Fi stays on at home, and the Pi pings it every 60 s (`presence_every_s`; the Pi pinging costs the phone less battery than the phone sending). The phone is found by its Wi-Fi MAC address (`presence_mac`), because its IP changes (it changed once): the Pi tries the address it last had, the optional `presence_ip`, and every address its neighbour table lists for that MAC, and a reply only counts if the table shows the phone's MAC for that address. The phone that sends the step reports is **a different phone** (the main one, which stays home), so its reports do not count as presence; only pings to the street phone do.

- **Away** = no ping answer for `presence_away_min` (default 8) minutes. The sitting timer is then **paused from the last time the phone was seen**: reminders and phone alarms stop and the Clock timers are dismissed at the next report. When the phone is back the timer **carries on from the same value** (not reset). A snooze active at that moment ends when you leave.
- The state is kept in `state.json`, so a restart keeps you away until the next ping answers.
- Every ping is kept for a week in `~/steps/data/pings.jsonl` (about 60 KB a day, no fsync, thinned on the page for long ranges), so a restart does not empty the chart.
- The page shows a banner and a grayed timer while away, and a *Phone at home* card with the last ping, the answered/missed pings of the last 1 to 12 h and the last 6 results. `GET /api/pings?hours=3` gives the data. Settings are on the page (name, MAC, address to try first, ping interval, minutes before away).
- Needs the phone's Wi-Fi on at home and `ping` in the container (the Alpine image has it; it works as uid 1000 because of the host's `ping_group_range`). Phones in power-save answer slowly (about 300 ms) and may miss a ping, which is why one miss is not enough to be away.

### Steps from the street phone

The street phone (also yours) does no looping and holds no wake-lock. Android's job scheduler starts [pi/steps/street-steps.sh](pi/steps/street-steps.sh) (installed by [pi/steps/street-setup.sh](pi/steps/street-setup.sh)): one job every 15 min on any network, and one every 15 min only on an unmetered network (Wi-Fi), which Android runs soon after the phone joins the home Wi-Fi, so nothing polls for Wi-Fi. Each run appends `time counter` to `~/.steps-queue` and tries to send the whole queue in one `POST /steps/batch?device=street`; out of the house the send fails quickly and the samples wait (up to about a week).

- The Pi credits the steps between samples to the day and hour they happened (15-minute detail), keeps the last counter in `street.json` and shows today's street steps and the last upload on the *Phone at home* card.
- **Walking outside only counts in the totals.** The steps are credited to the minutes they happened in, but the sitting timer is paused while you are away and carries on from the same value when you are back (see the logic above); only steps taken at home reset it. If both phones and the watch are on you, a minute counts the largest, not the sum.
- **Battery warning**: each upload also carries the phone's battery (see *Battery state* below; the newest reading drives the warning). At or below `battery_warn_pct` (40) and not charging, the Pi sends the `battery` notification to the main phone, at most once per its `repeat_s` (840 s, so about every upload, roughly 15 min on the home Wi-Fi), never in quiet hours. The last value shows in `/api/state` (`presence.street.battery`). Each reading is kept 60 days in `battery.jsonl` (`GET /api/battery`) and drawn as a 7-day plot at the bottom of the web page (charging readings in green, dashed line at the warning level, the last reading's temperature, current and switches written under it). To change the phone's script: `curl -fsS http://192.168.0.250:8097/street.sh -o ~/street-steps.sh`.
- **Battery state (to find out why the battery drains)**: on every run (every 15 min, also while out) the street phone takes one reading and queues it in `~/.batt-queue` next to the step sample; the whole backlog goes to the Pi with the next upload (`battery_samples`), so outings are no longer a blind spot. The battery call was already made on every run, so the extras are two `settings list` calls and a few `grep`s (the script measures them and logs `state read in N ms`; no extra wake-ups, loops or network). Each row in `battery.jsonl` is `[time, percent, charging, temperature*10, mA, status, flags, ms]`:
  - `temperature*10` is the battery temperature in tenths of a degree; `mA` is `termux-battery-status`'s current divided by 1000 (the sign convention depends on the phone, and it is taken while the job has the CPU awake, so it overstates idle drain: compare readings, do not trust the absolute value). `status` is one letter: C charging, D discharging, N not charging, F full.
  - `flags` are letter and digit pairs, `-` when the phone does not answer: `w` Wi-Fi, `b` Bluetooth, `d` mobile data, `a` airplane mode, `l` location (0 off, 1-3 modes), `n` NFC, `p` battery saver, `z` do-not-disturb, `s` Wi-Fi scanning while Wi-Fi is off, `e` Bluetooth scanning while Bluetooth is off. Example: `w1b0d1a0l3n-p0z0s1e1`.
  - Only these fixed switches are sent. Nothing that names a network, device, account or place leaves the phone, and the Pi accepts nothing but the fields above (checked one by one).
  - Not collected on purpose: mobile signal and Wi-Fi strength (each is another Android call), per-app usage and screen state (Android gives them only to `dumpsys`, which needs a one-time `adb shell pm grant com.termux android.permission.DUMP` from a computer; the probe says whether it works), and Quick Share (no standard switch; the probe lists keys that may hold it).
  - **Probe**: `bash ~/street-steps.sh probe` on the phone sends and stores nothing. It prints the battery fields, how many settings the phone lets Termux read, candidate keys about sharing, scanning, hotspot and sync (values only, keys that look like a name, address or account are left out), and whether screen state is readable. Run it once after updating the script; if a Quick Share or other key shows up, add it to the `flags` list in the script.
  - **Probe 2**: `bash ~/street-steps.sh probe2` tries every no-root route to see switches, traffic, screen state and wake-ups (per-key `settings get`, `getprop`, network interfaces and traffic counters, rfkill, backlight, power supply, wake-up sources, `dumpsys`, Termux:API calls), prints how long each takes, masks MAC and IP addresses, and copies the result to the clipboard. On the first street phone `settings list` returned only 3 keys, so the flags stayed `-`; probe 2 decides which route replaces it.
  - Phones that still run the old script keep working: the Pi falls back to the single `battery` field.
- Presence is still only the Pi's ping, which costs the phone almost nothing (the Wi-Fi chip answers; a phone sending would have to wake the CPU and radio).
- Setup on the phone: install Termux and Termux:API from F-Droid, `pkg install termux-api curl`, put `PI=` and `TOKEN=` in `~/.steps-env`, then `curl -fsS http://192.168.0.250:8097/street.sh -o ~/street-steps.sh` and run `bash ~/street-setup.sh` (it fetches the script and schedules both jobs). Leave Termux's battery setting on *Optimized* (not *Restricted*), or the jobs may never run. Check `tail ~/street-steps.log`.

## Watch (Gadgetbridge)

The watch is the main step source. Its Huawei per-minute rows live in Gadgetbridge's database on the main phone ([gadgetbridge/README.md](../gadgetbridge/README.md)); [pi/steps/watch-loop.sh](pi/steps/watch-loop.sh) (the Pi serves it at `/watch.sh`) runs in Termux next to the step loop: it asks Gadgetbridge to fetch from the watch (`ACTIVITY_SYNC`), exports the database, reads the rows newer than what the Pi has and sends them to `POST /steps/watch` as `{"rows": [[time, steps], ...], "through": newest time}` (rows with 0 steps are left out; `through` shows the data is fresh).

- **The Pi keeps the watermark.** Its reply carries `since` (10 minutes before the newest minute it holds, at most 24 h back), so the phone asks for nothing it already sent, a restart of Termux or the Pi loses nothing, and the 10-minute overlap catches rows that changed. A row replaces the watch's value for its minute, so re-sending does nothing. Rows older than 24 h are ignored.
- **Pace**: every 5 min normally (`watch_every_s`), 8 s sync and 30 s upload during a Walk. The loop looks at `GET /steps/watch` every 30 s while it waits, so a Walk is noticed quickly.
- **Away**: steps the watch records while you are out only reach the Pi when the phone and watch are back in range; they are credited to the minutes they happened in and do not reset the timer (see above).
- The page has a **Watch and sources** card: last upload, how old the newest watch minute is (a red pill after 1 h without an upload), and today's steps by source.
- Verify after setting up: `tail ~/watch-loop.log` on the phone shows `sent rows since ...` with `kept` and `added`.
- Unknown until tried on the real watch: whether the current, unfinished minute is already in the database (if not, the first step of a Walk shows up about a minute late, and the 90 s without a step rule can end fast mode early; raise *Walk ends after* if it does).

## Long periods (phone left at home)

If nobody moves for hours, level 4 would repeat forever (with the first settings: 180 ntfy sounds and about 54 timers per hour, about 1,400 notifications and 420 timers over a 9-hour day). The rules below prevent it (settings on the page):

- **A Clock timer keeps ringing until the Clock app stops it** (the owner's Clock app: 10 minutes, a setting inside the Clock app that the Pi cannot change), and every timer request makes a new timer, so they pile up. When no Clock app is named on the page they cannot be cleared, so a new timer then waits *Timer ring time* (default 600 s) after the previous one, whatever the level. With a Clock app named they are cleared instead (next rule) and the alarm interval alone decides, which also fits you having dismissed the timer yourself.
- **Timers are dismissed** from the phone so they cannot pile up: the loop runs `am start -p <clock app> -a android.intent.action.DISMISS_TIMER` before starting a new timer, and the Pi asks it to dismiss them (once, in its reply to the next report) when you walk enough, press a snooze, quiet hours begin, you press the debug button, or the loud phase of level 4 ends. This needs *Clock app for the timers* set on the page (verified with `com.google.android.deskclock`): without a package name Android asks which Clock app to use, so dismissal is skipped.
- **Level 4 backs off**: each repeat waits twice as long as the last, notifications up to *Notification waits grow up to* (default 120 s) and phone alarms up to *Alarm waits grow up to* (default 900 s).
- **Level 4 stays loud for 30 minutes** (*Level 4 stays loud for*, 0 = no limit). After that the phone alarms and loud notifications stop, and only the quiet *Still sitting* notification (priority 2, every 15 min, editable under Notifications) repeats until you move. Moving enough and then sitting again re-arms everything.

Simulated with a fake clock and the owner's settings, a 9-hour day away gives 25 loud notifications (8 from levels 1-3 and 17 in the 30 loud minutes of level 4), 29 quiet ones and 8 timers (3 at level 3, 5 at level 4, each replacing the previous) with a Clock app named, or 3 timers at least 10 minutes apart without one, instead of about 1,390 notifications and 420 timers. The loud phase restarts if the `steps` container is restarted.

## Lock screen

Whether a notification shows on the lock screen is decided by Android, per ntfy priority (each priority is a separate notification category). Priorities 1 and 2 are *silent* and are hidden on the lock screen when Android's *Hide silent notifications* is on; when the phone's sound mode is vibrate or mute, ordinary sound notifications count as silent too. So the defaults avoid priorities 1 and 2 for reminders: level 1 is priority 3, level 2 is 4, levels 3 and 4 are 5 (the confirmations are still 1 and 2). Check Settings → Notifications → Lock screen notifications (show content, *Hide silent notifications* off) and Apps → ntfy → Notifications → each category (lock screen: show, pop-up on). The Clock timer's own ring screen also appears over the lock screen.

## Backup and durability

- The laptop's daily backup ([scripts/backup-pi.sh](scripts/backup-pi.sh), run by the `pi-backup` timer) includes `~/steps`: the code, `config.env` (the secrets, so keep the backup folder private) and all the data. Restore: copy the folder back to `~` on the Pi and run `docker compose up -d`.
- At most one day of data is lost if the SD card dies, nothing if only the container or the Pi restarts or loses power.
- The first start after a restart takes about 45 seconds (0.15 CPU on a 600 MHz Pi), and phone reports sent in that window are refused. The loop sends the next one at its next interval.

## Limits

- Only the phone is measured: if you leave it on the desk while walking, you get reminders anyway (press a snooze, or carry it).
- The port is plain HTTP on the LAN, protected by the token only.
- Undo: `cd ~/steps && docker compose down`.
