# Main phone battery: Termux investigation (29–30 Nov 2026)

Findings, numbers and the bugs found while making the main phone's Termux loop cheaper. How the loop and the experiment work is in [12-sedentary-reminders.md](12-sedentary-reminders.md#main-phone-loop-and-battery). The devices page views are in [16-devices-page.md](16-devices-page.md). Each deploy and its undo is in [CHANGES.md](CHANGES.md).

## Starting point

- **29 Nov, afternoon:** in Android's Device care, *Termux:Boot* was the top battery user, at 4.5 % of the 23 % used since the last charge (about 34 mAh an hour). The owner saw it on par with a 30-minute Claude call plus 30 minutes of Instagram.
- **Cause, estimated from the scripts:** two loops on their own clocks, under a `termux-wake-lock` held all the time.
  - `steps-loop.sh`: a step sample every 60 s and a plan check about every minute.
  - `watch-loop.sh`: a plan check every 30 s and a watch sync every 5 min.
  - Together about 250 wake-ups an hour. Each `termux-*` and `am` call starts a Java process.
- **30 Nov, morning:** Device care named *Termux:API* instead: 3.7 % of 30 % over 10 h (about 18 mAh an hour), with 1 h 38 min of CPU, 6 h 20 min of wake-lock and 20,386 Wi-Fi packets.
  - Termux and its plugins are shown under one name, so the label changes between days. *Termux:API* may also be counted on its own (see below).
  - The first 2 h 50 min of those 10 h were still the old loops.

## What was built

- **`main-loop.sh`** replaces both loops. Each round runs every job that is due. The wait between rounds is one request that the Pi holds open and answers when the plan changes, so the phone doesn't poll. A battery reading is taken every 10 min.
- **Night experiment, 22:00–06:00, inside quiet hours:**
  - One variant per hour, with the order shifting by one hour each night.
  - It counts only settled time: not the first 15 min of an hour, and not from 30 min before any phone use to its end.
  - Phone use comes from Pi-hole (below). Results are at `/api/exp`.
- **Measurements in each battery reading:**
  - the charge counter in mAh;
  - time the phone was suspended;
  - wake-ups;
  - CPU per job;
  - Termux:API call times, timeouts, late watch exports and leftover calls.
- **devices.lan, main phone page:**
  - the battery plot with periods, as for the street phone;
  - a drain chart: 5-minute bars, a 30-minute average, the experiment hours, phone use from Pi-hole and temperature, each part can be hidden;
  - the experiment tables.

## Findings

### Watch data freshness

From 249 watch uploads, 28–29 Nov:
- **The current minute is already in Gadgetbridge's database when the loop reads it.** The newest minute was a median 27 s old at upload (90th percentile 60 s, maximum 76 s).
- **The watch does not lag.** In normal mode every upload had a newer minute. In fast mode (40 s apart), 30 % of uploads had none, which is just two uploads landing in the same minute.
- **The felt "about one minute late" comes from our side:** whole-minute rows plus the upload interval.
- **Not answered yet: whether a minute is corrected after it first arrives.** A first look said "never", but that was wrong: `minutes.jsonl` is rewritten on every restart, which erases corrections. `watch_rows.jsonl` (every changed minute, kept a week) now answers it, together with the late-export count.

### Night 1 (29→30 Nov)

Counted drain per variant, median of 5-minute steps, after the rules above:

| Hour | Variant | Median mAh/h | Note |
| --- | --- | --- | --- |
| 00 | nolock-slow | – | phone in use for most of the hour |
| 01 | nowatch | 240 | still settling after use |
| 02 | idle | 119 | settling ends around 02:30 |
| 03 | idle-nolock | – | phone in use at 03:40 |
| 04 | base | 60 | one 536 mAh/h spike at 04:55, battery at 34.8 °C, no use seen |
| 05 | poll30 | 60 | |

- **The time of night mattered more than the variant.** Plain per-hour averages ranked the variants in the order they ran: the cheapest one (poll30) was simply last.
- **After the phone is used, the drain needs about 90 minutes to settle**, as Android goes into deep sleep. Use stopped around 01:00; the drain fell from about 250 to 130 mAh/h by 02:00 and about 100 by 02:40.
  - Switching variants inside a quiet stretch (03:00, 04:00, 05:00) showed nothing.
  - So hour-long blocks are kept, with the settling time left out. 30-minute blocks would mostly measure settling.
- **When settled, the full normal pace costs about 60 mAh/h for the whole phone** (about 1.2 %/h): wake-lock held, a step sample every minute, the watch every 5 min.
- **Spikes of 400–650 mAh/h, 5 to 25 min long**, lined up with phone use in Pi-hole (00:35–00:55, 03:40). Some came with no use at all (04:55), probably Android or app background jobs. The median rate is used because one spike can't move it.
- **Releasing the wake-lock didn't let the phone sleep much:** it was still awake about half the time, so something else keeps it up.
- **Night total:** 925 mAh from 23:43 to 06:00, about 147 mAh/h on average.

### CPU per job (30 Nov, 08:00–08:20, normal pace)

The loop and the commands it runs use about 45 s of CPU an hour:

| Job | Seconds per hour |
| --- | --- |
| Watch export and database read | about 15 |
| Watch sync requests (`am broadcast`) | about 11 |
| Waiting for the Pi | about 7 |
| Step samples, Termux side | about 6 |
| Upload | about 3 |

During a Walk the cost jumps: the watch sync runs every 8 s, and the 10 minutes before 08:42 on 30 Nov used 63.6 s of CPU for syncs alone (about 0.85 s per `am broadcast`), about 6 minutes of CPU an hour while fast mode lasts. Worth a look if Walks are long or frequent: fewer syncs (every 15–20 s), or skip a sync when the last one brought nothing new.

First Termux:API health reading (30 Nov, 08:46): step-counter call 1.9 s, `am` call 0.85 s, no timeouts, no late exports, no leftover calls, and the Termux:API app not visible to Termux (`ap:-`, now with the fixed lookup), which supports it running as another Android user.

Android's 1 h 38 min over 10 h (about 10 min an hour) is far more than that. Most of it is probably inside the Termux:API app, which Termux can't measure (below).

### Phone use from Pi-hole

- **Termux can't see whether the screen is on** without a one-time adb grant. DNS queries are a good stand-in: apps in use make many of them.
- Measured per 5 minutes, leaving out `.lan` names and reverse lookups:
  - a quiet night has 1–4 different domains (background sync);
  - real use has 5 or more (up to 41).
- **The Pi finds the phone's address from the phone's own requests**, so no address is stored anywhere.
- **Limit:** queries that the router relays over IPv6 are logged as the router, so a little use can be missed.

### The 02:34 boundary on the devices page

- The street phone's period rules work on whole percent. With a reading every 5 minutes, one 1 % step looks like 12 %/h, so it counts as heavy use, and those moments are merged when less than 20 minutes apart.
- On night 1 that produced "Heavy use 00:33–02:34". The boundary is where the 1 % steps became slow, not a change in the loop.
- The drain chart (charge counter, 5-minute steps) shows the real, gradual change.

## Bugs and problems found

1. **The old `watch-loop.sh` uploaded every 10 min instead of 5.** Its upload check, `start - last_up >= 300`, missed by a few seconds after each 300 s cycle, so every other sync was wasted. `main-loop.sh` runs any job due within 5 s in the same round.
2. **Street phone battery rows lost their extra fields after a restart.** `load()` kept only 3-item rows. Fixed on 29 Nov; the rows have up to 9 items.
3. **The two readings taken when an experiment hour changes landed in the same second**, and the Pi keeps one reading per second. They are now 1 s apart.
4. **Battery readings drifted off the other jobs' schedule after an hour change** (about 20 s), which cost one extra wake-up every 5 minutes. The reading schedule now stays as it was.
5. **A second copy of the loop and a hung spoken alarm** (found on 30 Nov in the phone's process list).
   - The one-copy check used a pid file that two copies could both pass.
   - `timeout 25 termux-tts-speak` only sent a polite stop; the Termux:API call ignored it and stayed for hours.
   - Fixed: an atomic lock folder; `timeout -k 2` on every Termux call (a hard kill 2 s later); `install` and `undo` stop every copy and any hanging Termux:API call.
6. **My fix for 5 broke uploads for 6 minutes.** The search-and-replace for `timeout N` also turned curl's `--connect-timeout 4` into `--connect-timeout -k 2 4`, so curl refused every request (30 Nov, 08:26–08:32). The phone's queue kept everything.
   - Lesson: anchor such replacements, and test a full round (upload, watch upload, held request), not just start and stop.
7. **Reading `/proc/<pid>/cmdline` with `read` reports a failure**, because the file has no newline at the end. A check written as `read … || continue` skipped every process, so the first Termux:API CPU lookup could never find anything. Fixed by ignoring the status and checking the text read.
8. **Termux:API seems to run as another Android user on the owner's phone.** It wasn't in the process list while one of its calls was running. If so, Termux can't see its CPU; the loop still looks each time (`ap` field).
9. **A wrong early claim:** "watch minutes are never corrected" came from `minutes.jsonl`, which keeps only final values after a restart (see Findings).

## Working notes

- **Other sessions deploy to the same service.** On 30 Nov another session restarted the steps container at 08:21 with its own change. Compare the Pi's files with the repo before each deploy (`ssh pi cat … | diff`), and keep `.bak-*` copies.
- **`pkill -f` and `pgrep -f` patterns match the shell that runs them** when the pattern appears in the same command line. Match an anchored command (`bash .*main-loop\.sh$`) or a pid.
- **The steps token appears in the phone's process list,** in the curl command line. It only works on the home network.

## Walk-mode sync study (30 Nov)

First look, 35 Walk-mode uploads and 135 syncs: only 15 uploads brought new step data, so at most about 11 % of the syncs could have been useful. Minutes appeared a median 13 s after they ended (5 to 30 s) and none of 30 was changed later. If that holds, one sync a few seconds after each minute ends would be as fast with about 87 % fewer syncs. To check it in detail without changing Walk mode, each watch upload now also logs how long each sync request took, the 6 newest database rows including zero-step ones (a partly filled minute completed later becomes visible), and the export's request time, file time and size (what each export costs Gadgetbridge). First study upload (30 Nov, 09:03): the export landed 1 s after the request and the database is only 1.3 MB, so an export is cheap. The newest rows include rows with no step value (NULL, logged as -1) for the current minute and the one before, next to a 0-step row and rows of another source (13); whether those empty rows are filled in later is exactly what the study will show. **First Walk with the study (30 Nov, 09:11–09:25, 13 walking minutes, 29 uploads, 105 syncs):**

- **No partly filled minutes.** While a minute is running, its rows have no step value (NULL). Its count appears once, after the minute ends, as a separate row, and never changes (48, 88, 54, 101, …).
- **0 is a real value, not a placeholder.** The placeholder is the empty row. 10 minutes showed 0 steps and all stayed 0; no minute went from 0 to a count, and every walking minute went from "empty row only" straight to its count (32 uploads, 26 minutes, one Walk: a hint, not proof yet). Even if a 0 were corrected later, nothing would be lost: every upload re-sends the last 10 minutes, so the correction would arrive with the next upload.
- **The watch hands a minute over within about 6 s of its end.** Every export made after a minute ended already had it (0 misses in 13 minutes). The fastest case: minute 09:19 was on the Pi 10 s after it ended, from a single sync 6 s after the end. Whether a sync 1–5 s after the end is enough is not settled.
- **Now: median 23 s from minute end to export (10–29 s).** The delay comes from where the 30 s upload schedule falls, not from the watch.
- **Only 13 of the 105 syncs could have brought new data** (one per minute), so at least 88 % were wasted. 16 of the 29 uploads brought nothing.
- **Cost:** a sync request takes a median 0.96 s (up to 2.1 s). An export lands about 1 s after the request; the database is 1.3 MB.
  - 09:12–09:22, the Termux side used 79.8 s of CPU for syncs, 26.5 s for exports and reads, and 1.7 s for step samples: about 10 min of CPU an hour of Walk, against about 45 s an hour at the normal pace.
  - The battery dropped 115 mAh in those 10 minutes (about 690 mAh an hour) with the phone carried and the screen mostly off. That includes Gadgetbridge's Bluetooth exchange for each sync, which Termux cannot measure.
- **Conclusion:** syncing once a minute, about 6 s after each minute ends, then exporting and uploading right away, would get each minute to the Pi in about 10 s instead of a median 23 s, with 1 sync instead of about 8 per minute. The study logging stays on to check it.

Still not visible from Termux: which single sync brought the data (the database is read only at upload), and Gadgetbridge's own CPU and Bluetooth cost.

### Walk mode aligned to the minute (built 30 Nov)

Decided with the owner: sync once a few seconds after each minute ends and check that minute; 0 counts as final (the newest-rows logging stays to catch a change); retry 5, 10 and 20 s after the first try in a Walk, 30 s at the normal pace; slow down after 3 unanswered syncs. The first-try delay is an experiment (1, 3, 5, 8 s in turn, every try logged) to find the shortest one that works. A retry starts only after the previous try ends (about 7 s with the 4 s wait and the export), so the planned +5 s retry runs at about +7 s. The Pi now answers the held request on time (it checked every 2 s, so the phone could wake up to 2 s late). Tested on the laptop with a fake Gadgetbridge that hands over a minute 3 s after its end: tries at 3 and 5 s found the minute at once, a try at 1 s missed and its retry found it; with no answer, 3 syncs in a row led to the slower pace. One test mistake worth remembering: a loop started with a relative path was not matched by the kill pattern and kept running next to the next test. Deployed on the Pi 30 Nov 12:10 (backups `.bak-aligned`); it runs on the phone once the install line is re-run.

## Open questions and next steps

- **After a few nights with little use**, compare base, sensor5, nolock and idle-nolock in `/api/exp`, then choose the day's pace: wake-lock or not, and whether to read the step counter every minute or only at each 5-minute upload.
- **First-try delay:** after some Walks, read the `at` tries in `watch_ups.jsonl` and keep the shortest delay that finds the minute on the first try, then drop the others.
- **Termux:API's own cost:** watch the call times and leftovers. A direct number needs Android's per-app counters (`dumpsys batterystats`), which needs a one-time adb grant from the laptop.
- **Why the phone stays awake** with the wake-lock released: not known yet.
