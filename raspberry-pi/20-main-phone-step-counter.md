# Main phone step counter: investigation of 6 Dec 2026

The main phone (A35) reported the same step count for hours while the street phone (M54) counted normally. This doc records how it was found over USB, what was built, what else turned up the same day, and what is still open. The setup itself is described in [12-sedentary-reminders.md](12-sedentary-reminders.md#main-phone-loop-and-battery); dated changes are in [CHANGES.md](CHANGES.md).

## Summary

- **Cause:** Android's step counter counts only while some app listens to it. On the street phone, a Samsung system service listens all day. On the main phone, Samsung ships that service switched off, so the counter moved only while a `termux-sensor` read was running: 2402 steps from 08:44 to 12:19, and 17 steps in 2.5 h of shopping on 12-05.
- **Fix:** the phone loop holds one listener itself, the "step keeper" (deployed 13:51). The Pi can ask for a keeper restart and warns when the counter stays flat while the watch counts.
- **Verified:** a walk at 14:32 took the counter from 440 to 555, and the Pi received it. A walk in the next hour gave 1069 steps on the phone against 1025 on the watch, 4 % apart.
- **Same-day fixes:** crediting the counter after a phone restart; a keeper that went deaf after a reinstall; kick jobs that vanished at reboot; a double alarm after a service restart; saved alert settings that the next restart would have rejected; per-device alert icons and titles; an alert when the watch cannot be reconnected.
- **Open:** the keeper's battery cost, which needs 2–3 days off the charger, and an over-count when both the phone and the watch are carried (see [Open](#open)).
- **Evening review:** the changes work. It found 7 problems, two of them worth fixing first: fast mode during street-phone outings costs about 140 mAh an outing, and the evening's last steps are credited at 07:00 the next day (see [Review](#review-of-6-dec-evening)).

## How to look at the phones over USB

Wireless debugging was too much work, so both phones were plugged into the Ubuntu laptop, which has `adb`. On the phone: Developer options → USB debugging. Samsung asks "Allow USB debugging?" only after the cable is unplugged and plugged back in; until then `adb devices` shows nothing or `unauthorized`. Both phones can be connected at once; pick one with `adb -s <serial>`. Serials, MAC addresses and IPs stay out of this repo.

| What | Command | What to look for |
| --- | --- | --- |
| Who holds the step counter | `adb shell dumpsys sensorservice` | `Step Counter (handle=0x01000013, connections=N)`; the connection list (package, `Session Start`); `Previous Registrations` (+/- per app, with times); `Step Counter: last 50 events` |
| Samsung's context engine | `adb shell dumpsys scontext` | Whether anything has the pedometer registered with MOCCA |
| Disabled components | `adb shell dumpsys package com.samsung.android.mcfds` | `disabledComponents` |
| Battery and sensor time per app | `adb shell dumpsys batterystats` | The Termux uid; `Sensor 16777235` is the step counter |
| Termux scheduler jobs | `adb shell dumpsys jobscheduler \| grep com.termux` | `JOB #u0a…/41` and `/42` (the kick jobs) |
| Termux processes | `adb shell ps -A -o PID,STIME,NAME \| grep termux` | `com.termux.api` start time (a restart kills the keeper's stream) |
| Bluetooth | `adb shell settings get global bluetooth_on` | `1` |
| Screenshots | `adb pull /sdcard/DCIM/Screenshots/<file>` | Faster than sending them by KDE Connect |

Termux's home folder cannot be read over adb (`run-as: package not debuggable`), so the loop's own log is read on the phone: `bash ~/main-loop.sh steps` and `bash ~/main-loop.sh sync`, both with times.

**Never run `termux-sensor` by hand on the main phone while the keeper runs**, not even `-n 1` as a test. Use `dumpsys sensorservice` instead (see the next section for why).

## What the dumps showed

- **Street phone:** `com.samsung.android.mcfds` (component `com.samsung.android.ce.ContextEngineSystemService`) asks MOCCA, a thread in `system_server`, for the pedometer. `com.samsung.android.hardware.context.util.FaultDetector` (uid 1000) holds the Step Counter 24/7. One read every 15 min therefore gets the whole count.
- **Main phone:**
  - The same context-engine components are in `disabledComponents`; the receiver is disabled even in the factory image.
  - `adb shell pm enable` is refused with `Shell cannot change component state`, and the phone is not rooted, so this cannot be undone.
  - No FaultDetector, and no other listener, until the keeper.
  - At 14:27 a second system listener appeared, `com.samsung.android.server.wifi.wcm.SemWifiEleStateTracker$WifiPedometerChecker` (uid 1000). It belongs to a Samsung Wi-Fi feature and comes and goes, so it cannot be relied on.
- **Battery baseline before the keeper** (12-06 13:40, since the last full charge): Termux's step-counter time was 8 min over 355 reads; all sensors together used 22.8 of the 2841 mAh the phone used.

## How Termux:API's sensor service behaves

Read from `SensorAPI.java`; every point below was seen on the phone the same day.

- There is one `sensorEventListener` and one output writer for all calls.
- Each new call first runs `clearSensorValues` (unregisters every sensor), then registers its own. A manual `termux-sensor -n 1` therefore replaces the keeper's sensor, and switches it off when it ends.
- A writer is created only when none exists. When the client process dies, the old writer keeps running and its write errors are swallowed. A new keeper then gets no output at all, which happened after the reinstalls of 14:17 and 14:24.
- The listener stops only when the `-n` limit is reached, on `termux-sensor -c`, or when the service is destroyed. The keeper's stop path therefore always ends with `termux-sensor -c`.

## Timeline of 6 Dec

| Time | What happened |
| --- | --- |
| 08:44–12:19 | Main phone counter stuck at 2402; the street phone counts normally |
| Midday | USB adb on both phones; the dumps above |
| 13:07 | Phone restart. Kick jobs 41/42 gone, the loop not running; "phone silent" alarms at 13:35 and 13:40 |
| 13:38–13:51 | Keeper deployed (Pi and phone); walk test: about 100 steps gave 30 events |
| 13:43 | Google's full backup of `com.termux.api` while charging killed Termux:API, and the listener with it. The loop now restarts a dead keeper within one held request |
| 13:51–14:10 | The counter reset after the phone restart (2426 → 232), and the Pi credited 0. Fixed by crediting a lower count after a restart (`RESTART_SPM`, at most 200 steps a minute); the 232 steps were filled in by hand |
| 14:17, 14:24 | Reinstalls left a deaf keeper (the old writer, see above). Fixed with `termux-sensor -c` |
| 14:32–14:35 | Walk: counter 440 → 555; sync sent 555; the Pi's phone total went 268 → 591 |
| 11:50–14:38 | Watch data stuck: the main phone's Bluetooth was off (probably left so by an airplane-mode test). The watchdog's connect step failed at 14:01, 14:20 and 14:36; there was no alert. Turning Bluetooth on brought the missing minutes (the watch keeps its own history) |
| 14:52 | Sync: counter 1301, 153 value changes since the keeper started |
| 15:08 | Deploy: device icons, "Main phone silent", `watch_link` alert, alarm times kept across restarts, broken-pipe noise gone |
| 15:17 | Deploy: saved alert repeats over 1 h accepted at startup |

## Problems found on the Pi side

- **The same alarm twice after a restart:** the "last sent" times lived only in memory. They are now in `state.json`: `stale_told`, `street_silent_told`, `watch_link_told`, `batt_told` and the stuck-counter window.
- **Saved alert settings at risk:** saving one alert's text saves every alert. `street_silent` (7200 s) and `watch_link` (10800 s) were over the 3600 s limit that the startup check applies, and one bad value drops the whole alert block, so the next restart would have silently reset all of them. The 1-hour limit now applies only to the sitting levels. Checked after a restart: everything kept.
- **"Steps: phone silent" said neither which phone nor the real gap:** the saved text was an old default that used `{stale}`, which is always 45. It is now "Main phone silent" with `{gap}`. Each device has its own icon ([11](11-notifications.md#icons), chosen on `pi/ntfy/icons/preview-phones.html`).
- **No warning when the watch cannot be reconnected:** new alert `watch_link`, sent when the watchdog's connect step reports data still old; at most every 3 h, not in quiet hours.
- **BrokenPipe tracebacks** (32 in 30 h): the page's Connections block polls `/api/health` through nginx, and a closed tab dropped the connection. These are now ignored.

## Open

- **Keeper battery cost:** the phone stayed on the laptop's USB all afternoon, so there are 0 clean `keep` hours. After 2–3 days off the charger, compare `/api/exp` `keep` with `day` (`day` baseline: 173 mAh/h over 3.1 clean hours), and `dumpsys batterystats` with the baseline above. See [PENDING](PENDING.md).
- **Over-count when a phone and the watch are both carried:** see [Planned fix](#planned-fix-merge-by-sample-interval) below.
- **Stuck-counter alert and a phone on the desk:** walking around with only the watch looks the same as a broken keeper. The first flat 3 h only restart the keeper, so an alert needs 6 h and repeats at most every 3 h.
- **Keeper off at night:** with `night_off` the Pi sends `keep=0` in quiet hours, so steps between 22:00 and the first morning plan are not counted by the main phone. The watch and street phone still count. The steps of the last minutes before 22:00 are counted but credited at 07:00 the next day ([review, problem 2](#review-of-6-dec-evening)).

## Planned fix: merge by sample interval

Not built yet. The owner agreed on 2026-12-06 that it makes sense and will decide on 2026-12-07, once everything else has run well for a day.

**The problem.** `spread()` gives a phone's counter delta to the minutes since its previous sample, evenly by time. The watch gives real minutes. `put_minute()` keeps the larger source per minute, so the phone's flat spread fills the watch's quiet minutes, and the watch's peaks top the phone's spread:

| 14:20–15:20 on 12-06 | Steps |
| --- | --- |
| Phone | 1069 |
| Watch | 1025 |
| Merged | 1535 (+45 %) |

The street phone has the same problem with its 15-minute samples whenever the watch is also worn.

**The idea.** Within one phone sample interval (t0 to t1, delta d), give the phone's steps the watch's shape instead of a flat one. If the watch counted W steps in that interval and W > 0, the phone's minute m gets round(d × w_m / W). The per-minute max then sums to max(d, W):
- the phone counted more: every phone minute is at least the watch minute, so the total is d;
- the watch counted more: every watch minute is at least the phone minute, so the total is W.

With W = 0 (watch off the wrist, or not synced), keep today's even spread.

**Where in the code.**
1. **Record intervals.** `spread()` records each credited interval `[source, t0, t1, d, minutes given]`. Keep the last 24 h in memory and append them to a new `ivals.jsonl`, rewritten at start like `watch_ups.jsonl`.
2. **Reshape late.** The watch syncs every ~20 min, so the phone's delta usually arrives before the watch minutes of the same interval. When a watch upload moves `through` past an interval's t1, `add_watch()` reshapes that interval: subtract the minutes it gave before, `put_minute()` the new ones, and mark the interval done. When the phone's sample arrives after the watch already covers it (a street sync after an outing), reshape at once in `spread()`.
3. **Boundary minutes.** Edges are not minute-aligned, so the first and last minutes are shared by two intervals. Reshaping each interval's own allocation keeps the sums right; a few steps of rounding at the edges are fine.
4. **Leave alone:** intervals over 1 h (credited to one minute today), the restart crediting (`RESTART_SPM`), and the hand fill.
5. **Side effects.** Minutes change after the fact. `scan_walk()` has already used them (a timer reset is never undone), and the day totals and `src` counts follow through `put_minute()`. Logs should say "reshaped N intervals: merged −X".

**Test before deploying.** Replay `minutes.jsonl` plus the phone reports of 12-05 and 12-06 through old and new code:
- the hour above should come out at about 1070–1100;
- days with no watch, or no phone carried, should not change;
- no minute may go negative.

Then deploy (back up `steps.py` and `minutes.jsonl` first) and compare that day's totals with the watch's own app.

## Review of 6 Dec evening

Every change of 5–6 Dec was checked against:
- the main phone over USB (`dumpsys` sensorservice, jobscheduler, batterystats, wifi, deviceidle, healthconnect);
- the Pi's log and data files;
- Gadgetbridge's database;
- ntfy's message cache.

The review itself changed nothing. **Problems 1–7 were applied the same evening** (Pi 16:27, backups `.bak-review`; the phone part of 2, 3 and 4 needs the install line once). Problem 3 was done as change notes after each held request instead of a shorter sample interval (see below). Problem 8 was not applied.

### Working as intended

- **Code:** the Pi runs the repo's `steps.py`, `main-loop.sh` and `ui.html`, byte for byte.
- **Keeper:** it holds the step counter. sensorservice shows its Termux:API connection since 14:32, with no keeper restarts or hung calls since.
- **Suspend:** the keeper does not keep the phone awake. The step counter is not a wake-up sensor, and the aborted suspends in batterystats come from the modem, Wi-Fi, GNSS and Bluetooth, never from sensors or Termux.
- **Kick jobs and battery optimization:** jobs 41 and 42 are registered and run every 15 min. Termux, Termux:API, Termux:Boot and Gadgetbridge are exempt from battery optimization.
- **Watch data:** the watch minutes on the Pi match Gadgetbridge's database exactly, with 0 differing minutes from 12-05 13:18 to 12-06 15:19.
- **Steps service:** no BrokenPipe tracebacks since the fix. The container uses 30 of its 48 MiB.
- **Street phone:** median 13 min between uploads. Its night gaps are Doze. The 199-min gap of 12-05 sent "street phone silent", as designed.
- **Health Connect:** its own step tracking is on, but no app writes to it and it holds no listener, so it cannot replace the keeper.

### Problems, most important first

| # | Problem | Kind | Change |
| --- | --- | --- | --- |
| 1 | Fast mode for a whole outing with the street phone | battery, about 140 mAh an outing | Pi, one line |
| 2 | Steps from just before 22:00 credited at 07:00 the next day | data, every evening | phone script, a few lines |
| 3 | Over-count: a cheaper first step | data | Pi setting only |
| 4 | Deaf keeper noticed only after 3–6 h; flat check can false-alarm | reliability | phone script and Pi |
| 5 | Alerts sent while the main phone is out arrive all at once | noise | Pi, one header |
| 6 | "Watch not syncing": a false alarm and a missing alarm | alerts | Pi, a few lines |
| 7 | The Pi pings the main phone every minute, also at night | battery, small | Pi, a few lines |
| 8 | Small things | | |

**1. Fast mode for a whole outing with the street phone.**
- **Cause:** `next_report_s()` asks for 20-s reports with the wake-lock in two cases: once the 60-min reminder was sent, or when the timer is 2 min from the first alarm level (70 min). While the street phone is away the timer is frozen, so the phone left at home stays in fast mode until you return. Yet `alarm_active()` never rings while you are away.
- **Evidence, 12-06 09:30–10:10:** the lock was held 1984 s and the phone never suspended. The charge counter fell 245 mAh in 0.62 h, about 395 mAh/h against 173 for a clean day hour. That is about 140 mAh lost on one 40-min outing.
- **When it happens:** every time you leave after the 60-min reminder.
- **Fix:** add `and not S["away"]` to that condition. When you return the plan changes and the held request answers at once, so fast mode resumes at once if it is still due.

**2. Steps from just before 22:00 credited at 07:00 the next day.**
- **Cause:** at the switch to night the plan has `sample_s=0` and `keep=0`, so the loop stops the keeper without a last sample. The keeper's file keeps its newest value, and the first sample in the morning sends it. That gap is over an hour, so `spread()` puts the whole delta into the 07:00 minute.
- **Effect:** up to 20 min of evening steps move to the next day. If the watch was worn they count twice: once as the evening's watch minutes and once as the morning lump. The lump may also reset the sitting timer at 07:00.
- **When it started:** this is new with the keeper (before, those steps were not counted at all). Tonight is the keeper's first night.
- **Fix:** when a new plan turns the keeper off, run `job 0 sample` and `job 2 upload` before `keeper_ctl` stops it.

**3. Over-count: a cheaper first step.**
- **Why it is safe now:** with the keeper a sample is a file read, not a Termux:API call. The loop already wakes at least every 45 s for its held request.
- **Applied differently:** a timed sample would add wake-ups unless its interval is a multiple of the 45-s hold (a model of the loop's timing: 81 held requests an hour now, 83 at 90 s, 117 at 60 s), and it would mean 40 sensor calls an hour whenever the keeper is off. Instead the loop looks at the keeper's file after every held request and queues the value when it changed, with the value seen before it: same 81 wake-ups, about one row a minute while walking, none while still. `main_sample_s` stays 1200.
- **The change first proposed:** `main_sample_s` can go from 1200 to 90 s with no extra wake-ups and no sensor calls. It was raised to 1200 on 12-02 because each sample was a sensor call, and the keeper removed that call.
- **What it gives:** the Pi gets the phone's walk shape at about 1.5-min resolution. That should remove most of the main phone's share of the over-count without the [reshape](#planned-fix-merge-by-sample-interval). The reshape would still be needed for the street phone's 15-min samples when the watch is worn outside.
- **When the keeper is down** (it died 3 times, so single reads for an hour): 90 s means 40 sensor calls in that hour. That is acceptable, or the script can keep 300 s while the keeper is down.
- **Guard for the reshape, if it is built:** when the watch counted far less than the phone in an interval (W much smaller than d, the watch off the wrist for most of it), round(d × w_m / W) packs the phone's whole delta into a few minutes. Reshape only when W ≥ d/2, and cap a minute at about 250 steps.

**4. A deaf keeper is noticed only after 3–6 h, and the flat check can raise false alarms.**
- **Slow:** `main_flat_eval()` needs 3 flat hours while the other sources counted 800 steps, and the alert needs a second such window.
- **False alarms:** it counts the street phone's outing steps as "others counted". So a phone left at home while you walk with the street phone looks like a deaf keeper.
- **What a deaf keeper looks like:** the deaf keepers seen on 12-06 (14:17, 14:24) received nothing at all. A working one gets a block from termux-sensor every 2 s of awake time, even when the value does not change.
- **Proposal:**
  1. The reader counts blocks and writes the count about once a minute.
  2. The battery reading sends it as `kb`.
  3. The loop restarts the keeper when a 10-min reading had no block, and the Pi alerts only on `kb=0`.
  4. First log `kb` for a day off the charger, to see how many blocks a quiet, suspended phone gets in 10 min.
- **Result:** a deaf keeper is found in about 10 min, and a phone on a desk no longer looks broken.

**5. Alerts sent while the main phone is out arrive all at once.**
- **Cause:** ntfy keeps messages for 24 h, and the app fetches what it missed when it reconnects.
- **Evidence:** on 12-05 the main phone was out 18:30–22:05. 13 "MOVE NOW", 2 "Still sitting" and 6 "silent" alerts arrived together on return.
- **Still happening:** since 12-06 `main_away` stops the reminders after 15 min. But "Main phone silent" still goes out every 30 min, by design (away and dead look the same), to the phone that is silent. It is only useful when the phone is home with its loop dead, and then the phone is connected.
- **Fix:** send "silent" with ntfy's `Cache: no` header. A connected phone still gets it at once (the app uses instant delivery). An absent one never gets the backlog.
- **Optional:** do the same for the sitting reminders, which repeat anyway.

**6. "Watch not syncing" (`watch_link`): a false alarm and a missing alarm.**
- **False alarm (a):** there is no away check. Out with the watch and the street phone, the phone at home cannot reach the watch, the connect step fails, and the alert goes out. Not seen yet: on the 12-06 outing the watch stayed home. **Fix:** skip it while `S["away"]`.
- **Missing alarm (b):** when opening Gadgetbridge does not bring its export back (`ok=0` in the heal record), the connect step is skipped, so `watch_link_warn()` is never called. After 4 tries in 6 h the watchdog gives up and no alert is sent. **Fix:** also warn when the export is still dead on the second try (`h[2] == 0 and h[3] >= 1`), with its own text, for example "Gadgetbridge stopped exporting: open it".

**7. The Pi pings the main phone every minute, also at night.**
- **What happens:** `presence_loop()` sends 2 ICMP echoes to the main phone every cycle (60 s), day and night.
- **Why it is not needed:** `main_away_eval()` ignores quiet hours, and the loop's own held requests (at least every 45 s, day and night) already mark the phone as seen.
- **Evidence:** the Wi-Fi wake counter (`dumpsys wifi`, "Wlan Wake Reasons") had 10 ICMP wake-ups among the 112 Wi-Fi wake-ups counted since the 13:07 restart. All of them fell in the short unplugged spells, since the phone does not suspend on USB, which fits about one wake-up per ping.
- **Cost:** probably about 60 wake-ups an hour that do nothing, day and night, on top of the loop's own 80 or so. (A first version of this review said the loop is silent at night. It is not: in quiet hours it still holds requests, as the night readings' `sl` and wait CPU show; only samples, uploads and syncs stop.) Confirm with the measurement under [Still to check](#still-to-check).
- **Fix:** ping the main phone only outside quiet hours, and only when no request came for 5 min.

**8. Small things.**
- **Gap resets from street uploads:** a street upload after main and watch silence restarts the sitting timer. 30 of the 38 "timer reset: step data back after a gap" lines in 40 h came from that. It is harmless, since the timer is held then anyway, but noisy. `add_street()` should not call `note_data()`.
- **Stuck-lock guard on the charger:** it fires every 10 min there, because the phone never suspends on USB (`ul:1` in every reading). Skip it when the last reading was plugged in.
- **Kick jobs at low battery:** jobs 41/42 have `batteryNotLow`, the termux-job-scheduler default. At low battery a killed loop is not restarted until the phone charges. That is probably fine given the battery priority; otherwise use `--battery-not-low false`.
- **`ke` after a restart:** the keeper-event count is wrong once after a keeper restart. The old file's count is read before the new reader writes.
- **Alert label:** the settings page still calls the alert "Phone silent". The message says "Main phone silent".

### Still to check

- **`main_away` has never fired:** the 12:14 airplane-mode test was shorter than 15 min and fell in a bank pause.
  - Test: take the main phone out, or switch its Wi-Fi off, for 20+ min in the day, with the street phone home and no pause.
  - Expect: "main phone away" in the log at 15 min, no reminders, and "main phone back after N min".
- **First keeper night:** check for "step keeper stopped" at 22:00 and "step keeper started" at 07:00, and where the evening's last steps land (problem 2).
- **Keeper battery cost:** needs 2–3 days off the charger (see [Open](#open)).
- **What wakes the phone:**
  - Read `adb shell dumpsys wifi | grep "Wlan Wake Reasons"` before and after a night off the charger, and the kernel wake reasons in `dumpsys batterystats --history`.
  - In the unplugged minutes of 12-06, Wi-Fi woke the phone about 300 times an hour, mostly for Google Play services. The loop's held requests are at most about 80 an hour in the day.
  - ntfy's keepalive is another source.

## Privacy

Device serials, the watch's MAC address and the phones' IPs never go into this repo. The watch address is read at run time on the phone. Raw dumps and screenshots of this day are kept only on the laptop, in `investigations-local/2026-12-06-step-counter/` (ignored by git).
