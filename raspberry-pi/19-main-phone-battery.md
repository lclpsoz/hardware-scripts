# Main phone battery: Termux investigation (29–30 Nov 2026)

Findings, numbers and the bugs found while making the main phone's Termux loop cheaper. How the loop and the experiment work is in [12-sedentary-reminders.md](12-sedentary-reminders.md#main-phone-loop-and-battery). The devices page views are documented in the owner's private `home-lan` repo (`docs/devices-page.md`). Each deploy and its undo is in [CHANGES.md](CHANGES.md).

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
- **Daytime check (30 Nov, 12:10–20:40, 30 intervals of 10 min with the new loop):** intervals the proxy called "not in use" still ranged from 0 to 537 mAh/h (median 210), against a median of 389 for "in use". So the proxy misses a lot of daytime use (screen on, music, video and the like make few new domains). It is good enough for the settled night hours, where the 30 min settle rule applies, but **do not compare loop settings with daytime data**.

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

### Aligned sync: first results (30 Nov, 12:15–20:40)

Data: `watch_ups.jsonl` records with an `at` field (169 uploads, 178 tries, 175 first tries) and the battery rows (`cj` CPU per job) from the 12:10 deploy on. Walks at 12:45, 14:00, 15:23, 16:35, 18:33 and 20:28; the phone charged 13:24–15:34. Numbers for a future agent to start from:

- **172 of 175 first tries found their minute at once, at every first-try delay.** By the delay actually used (the plan plus 0–1 s of wake-up lag): 1–2 s 45 tries, 0 missed; 3–4 s 37, 1 missed; 5–7 s 48, 1 missed; 8–9 s 45, 1 missed. The 3 misses came within 3 minutes of each other in one Walk (15:22, 15:24, 15:25, with the watch not answering yet), while a 1 s try at 15:23 and an 8 s try at 15:26 in the same Walk worked. So the misses were the watch being late, not the delay. Each retry (at +13 to +19 s) found the minute.
- **The first-try delay does not change the result in this range, so 1 s is as good as 8 s and gets the minute 7 s sooner.** A minute reaches the Pi a median **13 s** after it ends (9 to 27 s; 92 Walk uploads, p90 17 s), against a median 23 s before. Arrival time is the delay plus about 8 s (1 s → 9 s, 5 s → 13 s, 8 s → 16 s).
- **The experiment cannot test anything below about +7 s.** A try is: sync request, a fixed `WSETTLE` wait of 4 s, then the export (mark, request, 2 s wait, read). So even a "1 s" try reads the database about 7 s after the minute ended. The old finding "a minute is ready within about 6 s" is only an upper bound; the true earliest moment is unknown.
- **0 is final, again.** In every snapshot of all uploads, 618 minutes with a counted value (490 of them 0) and none ever showed two different values; the 173 changed minutes in `watch_rows.jsonl` each appear once. Combined with the first study (10 of 10), nothing says a 0 turns into a count later. The newest-rows logging stays on.
- **Walk cost in Termux CPU, per 10 minutes:** 25–31 s in total, against 114 s in the old Walk. Syncs plus exports 18–22 s (old: 106 s). Roughly 1 sync a minute against about 8. At the normal pace it is unchanged, 6.5–8 s per 10 min (about 45 s an hour).
- **Walk CPU is now mostly the two Termux:API calls per minute** (the sync request and the export request each start a JVM, about 1 s of CPU each). The upload job is 2–5 s per 10 min in a Walk. It sometimes reaches 3–9 s outside a Walk (15:14, 18:34), probably because a reminder or alarm near made the phone report faster; not checked.
- **Idle drain with the loop at the normal pace and the wake-lock held: about 50 mAh/h.** 15:44–16:34, the phone left alone after charging: 3985 → 3945 mAh in 50 min. That matches the settled night value (55–60 mAh/h), so **the loop itself is not what drains the phone when it is left alone.** Most of the day's drain (200–600 mAh/h) is phone use.
- **Walk battery cost is not measurable from daytime data.** The five Walk intervals ranged from 90 to 569 mAh/h, inside the noise of the proxy-"idle" intervals (0–537). The "115 mAh in 10 min for the old Walk" and the 65 mAh seen at 12:44–12:54 for the new one were each one interval with unknown phone use and must not be read as a saving. The solid savings are the CPU, the number of syncs and the lower latency.
- **Charging:** 14 % to 80 % between 13:24 and 15:34 at about 275 mAh per 10 min, then the status turned to "not charging" at 80 %, which looks like a charge limit (not checked). Rows taken while charging are left out of drain numbers.
- **The slow-down after 3 unanswered syncs has not triggered yet in real data.** Watch for the loop log line `watch: no answer 3 times, syncing less often`, e.g. after the watch is switched off or far from the phone.

#### What I believed that these hours changed

1. *"Syncing 1 s after the minute reads the minute at +1 s."* No: it reads at about +7 s (fixed waits). The shortest first-try delay is therefore not the real floor.
2. *"The largest remaining Walk cost is the upload job."* I said that after a first look at one row; the sync and export calls are about 20 of the 27 s in a Walk. The upload job is the second item.
3. *"A Walk now costs 65 mAh against 115 mAh."* Both were single intervals mixed with phone use; there is no battery result for the change yet.
4. *"Daytime idle drain is about 90–140 mAh/h."* From 12:14 to 12:44, which had some use. A quiet stretch (15:44–16:34) shows about 50 mAh/h.
5. *"The Pi-hole proxy tells idle from use."* At night yes; in the daytime it misses a lot (above).
6. *"The Walk CPU would drop from about 10 min to about 2 min an hour."* It dropped from about 11 to about 3 min an hour (27 s per 10 min).

## Review of nights 1–2 and the watch stalls (1 Dec, morning)

Data: `/api/exp?days=14`, `battery_main.jsonl`, `usage_main.jsonl`, `watch_ups.jsonl` and the main phone's Pi-hole queries, 29 Nov 23:43 to 1 Dec 09:15. Night 2 (30 Nov → 1 Dec) is the first one with the four-variant set.

### The experiment

- **Night 2 used 1025 mAh from 22:00 to 06:00** (48 % → 27 %), about 128 mAh/h. Night 1 was about 147 mAh/h.
- **The median per variant cannot separate the variants.** The charge counter moves in 5 mAh steps, so a 5-minute step is a multiple of 60 mAh/h (0, 60, 120, …). Every median came out at 59–60. Use the clean-time total (`mah_per_h`), not `median`.
- **Most of the night "use" bins are Gmail and Google Chat syncing in the background, not the owner.** They are the same 5–6 names each time (`taskassist-pa`, `appsgrowthpromo-pa`, `appsgenaiserver-pa`, `inbox.google.com`, `chat.google.com`, `*-signaler-pa`), so they pass the 5-domain threshold. With the 30 min settle rule they removed about half of night 2. Of the eight night-2 bins marked as use, only 22:50 (Discover thumbnails) looks like a person.
- **Recount offline with those background names ignored** (and 03:35–04:05 left out, see below), clean hours and drain per variant over both nights:

| Variant | Lock | Clean h | mAh/h | Hours used |
| --- | --- | --- | --- | --- |
| idle-nolock | no | 1.6 | 54 | 30/22, 30/03, 01/02 |
| poll30 | yes | 0.7 | 67 | 30/05 |
| sensor5 | yes | 1.5 | 98 | 01/00, 01/04 |
| nolock | no | 1.4 | 106 | 01/01 (52), 01/05 (spike at 05:48, likely a pick-up) |
| base | yes | 1.6 | 113 | 30/04, 30/23, 01/03 |
| idle | yes | 0.7 | 117 | 30/02 |

- **First hint, not a result: the wake-lock may cost about 50–60 mAh/h at night.** With it held the phone never suspends (asleep 0 %), and idle-with-lock (117) is about twice idle-without (54). Against it: base and poll30 on night 1 between 04:00 and 06:00 were 60–67 with the lock held. Those hours fell inside the night-1 watch stall (watch link down), so the watch's Bluetooth link may be the other factor. Each cell has one or two hours, so more nights are needed.
- **`sensor5` cannot be measured with the battery.** It saves about 5 s of CPU an hour (the `sample` job, 6.3 → 1.3 s/h), which is far under the counter's 5 mAh step.
- **Without the lock the loop's timing slips.** In `nolock` hours the readings came 4–7 min apart instead of exactly 5. At night, in quiet hours, nothing depends on it. In the day the reminders and the aligned watch sync do.

### A nightly event at about 03:42

- **Both nights the phone reconnected to the network at about 03:42** (30 Nov 03:42:56, 1 Dec 03:42:45): in the same second it asked for `connectivitycheck.gstatic.com`, `time.android.com`, four `pool.ntp.org` names, `mtalk.google.com` and a Samsung account name, then Android's DNS probe names (`google.com.onion`, a long `goooo…gle.com`, `opcode`). `time.android.com` from the phone's own address appears at no other time in four days.
- Another Android device on the network does the same around 03:35 every night, and the router (which relays IPv6 queries) shows similar names at 03:38–03:45 on all four nights from 28 Nov. The router and the internet line stayed up (no loss in netq), so it is not a router reboot. It looks like a scheduled job on the phones or a nightly Wi-Fi event.
- **On night 2 the watch link died in that window**: the last good export was 03:40:07, the first one without the new minute 03:45:38. On night 1 the loop did no watch sync from 01:00 to 04:00 (the nowatch, idle and idle-nolock hours), so the "stall from 00:59" only means the last upload before that gap; the break may be the same 03:42 event. On 29 Nov (old loop) the watch went through 03:42 without a stall, so the event does not always break the link.
- It also costs battery: 03:41–04:00 on night 2 ran at 260–1020 mAh/h with no person using the phone, and the use detector counted it as use.

### Android's Termux numbers (1 Dec, 07:46)

From Device care, since the last charge (30 Nov 15:35, 16 h 10 min, none of it on the charger):
- **Termux: 7.1 % of the battery**, still the top app. That is about 355 mAh, or **22 mAh/h** (Android's own estimate). On 29 Nov, with the old loops, it was about 34 mAh/h.
- **CPU 2 h 44 min, about 10 min an hour.** That is the same rate as the 30 Nov morning reading (1 h 38 min in 10 h), from before the loop fixes.
- **The loop itself measured 12.5 min of CPU in the same 16 h** (`cj`: watch reads 4.2, syncs 3.4, waiting 1.7, uploads 1.6, step samples 1.3, battery 0.2). So **about 92 % of the CPU Android charges to Termux is outside the loop's own processes.** It is most likely in the Termux:API app, which Android shows under the same name and which runs one Java request per `termux-*` call. That cost scales with the number of calls, not with the loop's own CPU.
- The Termux:API calls per hour at the normal pace: the step counter 60 times, the battery reading 6–12 times. The `am` calls are run by the loop and counted in `cj`. So **`sensor5` (step counter every 5 min) may save much more than its 5 s of loop CPU suggests**, and the night battery data cannot show it. Android's CPU counter can.
- Wake-lock 9 h 20 min, 33,323 Wi-Fi packets (about 2,000 an hour, the same as on 30 Nov), no Bluetooth scans, 78 mobile packets.

### The watch sync since 30 Nov 20:40

- **Outside the stall, 87 of 87 first tries found their minute**, at every delay from 1 to 9 s (16 of 16 at 1–2 s). With the earlier 45 of 45, 1 s is safe.
- **All 22 misses were inside the stall** (03:44–08:19), with no answer from the watch at all; every retry missed too.
- **The slow-down worked by itself** during the stall: after 3 unanswered syncs the uploads came every 15 min instead of 5 (item 4 below is answered).
- **The watchdog is on the phone** (`hl` field in each upload) and has not fired since 08:15. Tonight is its first night.

## Changes applied on 1 Dec (about 10:00)

Owner's decision after the review: stop the night experiments, and keep the phone off at night and slow in the day, since only Walk mode needs fresh data. Applied: the 20-min day pace with the step counter every 5 min, no wake-lock outside fast modes, nothing in quiet hours but a battery reading every 30 min, watch sync 1 s after the minute, the watchdog's connect step, Termux:API call and lock-time counters, and the use detector's ignore list with a threshold of 3 ([12](12-sedentary-reminders.md#pace-from-2026-12-01-slow-day-phone-off-at-night), [CHANGES](CHANGES.md)). Items 1, 3, 9, 10 and 12 below are done or replaced by this.

- **Expected Termux:API calls per hour:** about 18 at the day pace (12 step-counter reads and 6 battery readings) and 2 at night, against about 70 before. The watch sync's `am` calls go from 12 to 3 an hour plus retries. If the hidden Termux:API CPU scales with calls, Android's Termux figure should fall clearly.
- **Found while deploying:** Pi-hole's `/api/queries` only searches its in-memory log (about 24 h) unless asked with `disk=true`. The first rebuild of the use bins left everything older empty; the catch-up now reads the database for bins older than 20 h.
- **The corrected detector** (ignore list, 3 names) marks night 1's real use (23:50–00:50) and none of the Gmail bursts or the 03:42 reconnect. On night 2 only 22:50 remains.
- **What to check after a day or two:** Android's Termux % and CPU against 7.1 % and 10 min an hour; `/api/exp` for `day` (with `api_calls_per_h`, `lock_pct`) against `night`; the watchdog's log lines (`connect`) after any stall; `gm:1` in the battery readings (the connect step can find the watch).

## First day with the slow pace (1 Dec 13:42 to 2 Dec 07:11)

Device care at 07:11 (58 % used in 17 h 28 min, 2 h 19 min of it with the screen on) against `battery_main.jsonl`:

- **Termux fell to 2.7 % (was 7.1 %), CPU 52 min (about 3 min an hour, was 10).** The loop's own CPU was 6.3 min, with 464 Termux:API calls. Termux is now fourth, behind WhatsApp 7.4 % (14 min on screen), YouTube 3.9 % and Google Play services 3.5 %. Android still charges Termux about 45 min of CPU that is not the loop's (Termux:API or something else in the same Android user).
- **Termux wake-lock time 3 h 24 min, but the loop held its lock only 1 h 42 min** (`lh`, the fast modes). About 1 h 40 min of lock is not the loop's.
- **Where the battery went** (charge counter):

| Stretch | mAh | mAh/h | What |
| --- | --- | --- | --- |
| 13:42–16:37 | 215 | 72 | light use |
| 16:37–20:00 | 1260 | 370 | phone in use (about a quarter of the battery) |
| 20:00–22:00 | 305 | 150 | some use |
| 22:00–03:23 | 335 | 62 | asleep, normal (`sl` 1200–1600 s of each 30 min) |
| 03:23–07:00 | 625 | 173 | **awake with no use**: `sl` 0 from 03:53 to 07:00 |

- **The phone stopped suspending at about 03:42 and stayed awake until morning**, with no lock wanted by the loop (`lk` 0, no lock change all night) and almost no DNS from it. That is about 400 mAh (8 % of the battery) above the normal night. The same 03:42 network event as on the other nights started it: the street phone at 03:41:19, the main phone at 03:42:56 (connectivity check, `time.android.com`, NTP, `mtalk`), with a burst of many apps (WhatsApp, Play Store downloads, Samsung cloud, banks, shops) through the router. On 30 Nov the phone also stopped sleeping at 03:44 in the `idle-nolock` hour. The street phone's ping times show no change, so they cannot say whether it stayed awake too.
- **Who held it is not known.** Two candidates fit the numbers: WhatsApp (7.4 % with 14 min on screen, about 330 mAh of background, close to the 400 mAh excess; a nightly chat backup would look like this), and Termux (1 h 40 min of lock that is not the loop's; on 1 Dec the phone started sleeping again, partly, right after the loop's 05:00 `termux-wake-unlock`). Android splits wake-lock time between holders, so both can be true.
- **Settled at 07:30–07:51:** Termux's notification said "0 session, wake lock held", so Termux held the lock. WhatsApp had 4 h 25 min in the background, 2.9 million Wi-Fi packets and 50 min of wake-lock (its backup, which the owner sees running long at about 06:00), a separate cost. On the phone: up 11 days (no reboot, so Termux:Boot did not run), the loop's last lock change was "released" at 21:21:04 (the phone slept right after, so it worked), and only one loop runs. Termux's source: the lock is taken only by `termux-wake-lock` (an intent to TermuxService) or the notification button, a single unlock releases it, and it comes with a full-power Wi-Fi lock. What took it at about 03:42 is still unknown. Fix: the loop releases the lock again when the phone did not suspend and no lock is wanted (`ul:1` in the reading), and the boot script takes none.
- **How it was checked:** Device care's detail page of WhatsApp (its "Ativações de bloqueio"), WhatsApp's last backup time, Termux's notification (it says "wake lock held" when Termux holds one), or `adb shell dumpsys batterystats --history` once (wake-lock names and times since the charge).

## Open questions and next steps

Everything below is deployed and running; no code is waiting. The aligned sync went to the Pi at 12:10 on 30 Nov and the phone runs it. The night experiment (22:00–06:00, base, sensor5, nolock, idle-nolock) starts its first night with these settings on 30 Nov.

1. **Set the first-try delay to 1 s** (`OFFS=(1 3 5 8)` in `main-loop.sh`; one value, the other tries stay as retries). Evidence: 45 of 45 tries at 1–2 s found the minute, and 1 s arrives 7 s sooner than 8 s. The rotation could stay a little longer if more proof is wanted, but there is no sign of a difference. Deploy as always: diff the Pi against the repo, back up, ask the owner for permission for that deploy, copy `main-loop.sh` (it is served, no container restart is needed), and the owner re-runs the install line on the phone.
2. **Find the real earliest moment** with a small second experiment: rotate `WSETTLE` (4, 2, 1 s) and the 2 s wait in the export, and log when the read happened and whether the minute was there. Worth about 3–5 s less latency per sync; low priority, since a minute already reaches the Pi in a median 13 s.
3. **Read `/api/exp?days=14` after two or three nights** (first read 1 Dec, see the review above: too few clean hours yet) (blocks are 1 h, the first 15 min and the 30 min after phone use are left out). Choose the day's pace from the nights only: wake-lock or not (`nolock`), reading the step counter every minute or every 5 minutes (`sensor5`). Daytime data cannot decide this (see Phone use from Pi-hole).
4. ~~Test the slow-down once~~: done by the 1 Dec stall (15-minute pace after 3 unanswered syncs).
5. **Walk battery in a controlled way:** carry the phone with the screen off and note the start and end of a Walk; with enough Walks that are free of use, compare intervals. A direct number for Gadgetbridge and Termux:API needs Android's per-app counters (`dumpsys batterystats`), which needs a one-time adb grant from the laptop.
6. **Two Termux:API calls a minute are the remaining Walk cost** (sync request and export request). Ideas, not tried: a sync request that Gadgetbridge itself exports (if it has such an option), or a longer pace in a Walk when the steps are steady (this risks a late minute).
7. **Upload job spikes** (3–9 s per 10 min outside Walks): check whether they match a reminder or alarm near, from the plan signature.
8. **Why the phone stays awake** with the wake-lock released: not known yet.
9. **Ignore background sync names in the use detector** (proposed 1 Dec): a list of names that never mean a person (the Gmail and Chat `*-pa.googleapis.com` set, `inbox`, `mail` and `chat.google.com`, `mtalk`, connectivity checks, NTP, Android's DNS probe names), then rebuild `usage_main.jsonl` from Pi-hole for the experiment nights. Also report the clean-time rate first and drop the quantized median.
10. **Gadgetbridge connect step** (proposed 1 Dec): when the export works but the data stays old, send `am broadcast -a nodomain.freeyourgadget.gadgetbridge.BLUETOOTH_CONNECT -e EXTRA_DEVICE_ADDRESS <mac> nodomain.freeyourgadget.gadgetbridge` (action and extra checked in Gadgetbridge's Intent API docs; needs "Bluetooth Intent API" on in its settings). The loop reads the address at run time from the exported database's `DEVICE` table, so it is never written anywhere. Ship it together with item 1 so the phone needs one install.
11. **Find the 03:42 job on the phone**: Device care → Auto optimization (daily optimize, auto restart) and the Wi-Fi settings are the first places to look.
12. **Experiment set:** keep `sensor5` (see Android's Termux numbers). Better test: run one variant for a whole night (`exp_variants` with one name, e.g. base one night, sensor5 the next, nolock the next). The owner takes a Device care screenshot of Termux at about 22:00 and 06:00, and the change in Termux CPU and % gives each variant's hidden Termux:API cost. Eight hours of one variant also beat 1-hour blocks against the 5 mAh counter steps.
