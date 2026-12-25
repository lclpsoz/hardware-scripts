# Cycling rides in the steps service

The rides page (`steps.lan/rides`, the bike circle in the top right of the steps page) takes a ride file and turns it into steps for the minutes you rode. The steps go to the ride's own time, not the upload time: a ride from days ago lands on that day. They count like any other source (a minute counts the larger of main phone, street phone, watch and ride), appear in the charts and the day totals, and reset the sitting timer to the end of the ride when it ended after your last movement.

## Files

- **FIT** is the best format: every record has time, distance, speed and heart rate. Bike computers and apps (iGPSport included) export it. Check the app's export or share menu for "FIT" or "original file".
- **TCX** works (time, distance, heart rate). **GPX** works too; distance is then computed from the positions, and heart rate is read when the file has it.
- Up to 4 MB, rides up to 10 years old. Every ride is kept until you delete it (until 2026-12-25: 60 days, at most 100 rides). Upload from the page (pick several files at once: each is sent in turn and stays its own ride), or `curl --data-binary @ride.fit http://steps.lan/api/ride`.

## Pause minutes for a ride (since 2026-12-12)

A ride also puts minutes in the pause bank, the same bank that runs and outings fill, spent with the Pause button on the steps page (no reason needed). It earns `ride_bank_pct` (50) % of its moving minutes, at most `ride_bank_max_min` (60) per ride, and only when it is uploaded within `ride_bank_fresh_h` (24) hours of its end, so old rides sent later do not fill the bank. Sending the same ride again adds nothing. The bank cap (`bank_cap_min`, 180) still applies. The upload message says how many minutes went in; the bank log shows them as `ride`. Settings → Cycling holds the three numbers. Code: `ride_bank()` in `steps.py`, test `test_ride_bank.py`.

(The owner's choice was 1 minute per 2 ridden, up to 60, within 24 h. An expiry for ride minutes alone was left out: the bank has no expiry for any minute, and one rule for all is simpler.)

## Automatic import: research only (2026-12-12, nothing built)

Today a ride reaches the Pi only by an upload from the rides page. Three ways to make it (more) automatic, for the owner to pick:

1. **Share to Termux (suggested first).** In the iGPSport app, share the ride's .fit to Termux. Termux runs `~/bin/termux-file-editor <file>` for a shared file. A five-line script there would `curl --data-binary @"$1" http://<pi>:8097/api/ride` and show a toast with the answer (steps and pause minutes added). Two taps per ride, no cloud login, nothing new on the Pi, and the main phone already has Termux and the steps scripts. Not fully hands-free.
2. **iGPSport cloud, polled from the Pi.** iGPSport has no public API. Its app talks to its own cloud, and the open-source "intervals.icu Sync" app (Windows and Android) logs in there to pull recent rides as their original .fit. A Pi job could do the same: fully automatic, but it keeps the iGPSport password on the Pi and depends on endpoints that can change without notice.
3. **Through intervals.icu.** Let that sync app (or any route) put rides in intervals.icu, which has a documented API with a personal API key. The Pi then polls intervals.icu for new activities and downloads each original file. Fully automatic and with a stable API, but it needs an intervals.icu account and a third-party app on the phone. Check that the downloaded file keeps the per-second records before relying on it.

No Android folder was found where the iGPSport app leaves its files for other apps, and Android's storage rules keep Termux out of the app's private folder. So a "watch a folder" Termux job is not possible without a manual export step anyway: that is option 1 with more steps.

Sources: [intervals.icu Sync Tools (forum)](https://forum.intervals.icu/t/intervals-icu-sync-tools-free-and-open-source/130444), [request for an iGPSPORT integration (forum)](https://forum.intervals.icu/t/request-to-add-igpsport-integration/91944/56), [TrainingPeaks iGPSport partner page](https://www.trainingpeaks.com/partners/igpsport/).

## How it converts (`pi/steps/ride.py`)

Per minute of riding:

- speed index = average speed in the minute / reference speed (16 km/h)
- heart index = share of heart-rate reserve used, `(hr - rest) / (max - rest)`, / reference effort (60 %)
- steps = steps-a-minute (110) x average of the two indices x moving seconds / 60, at most 150 a minute

So riding at the reference effort is worth 110 steps a minute, harder more, easier less. A minute standing still (under 2.5 km/h) or a pause in the recording (a gap over 30 s with almost no movement) counts nothing. Without heart rate only the speed index is used. All six numbers are in Settings → Cycling (`ride_ref_kmh`, `ride_ref_hr_pct`, `ride_spm`, `ride_max_spm`, `hr_rest`, `hr_max`); the defaults for resting and maximum heart rate are generic, so set your own.

Some exporters write no per-record distance or a wrong speed scale. Then the file's own total distance is used and spread over the speeds, or over the time when the speeds are unusable.

Example: a 16.07 km ride in 56 min at 17 km/h and 146 bpm average gives 6,829 steps (about 121 a minute).

## The rides page

Rides on the left (newest first, with Upload on top), the chosen ride on the right: distance, moving time, average speed, heart rate and steps, then steps a minute, speed and heart rate on one time axis (point at them to read a minute). The heart-rate chart runs from the ride's lowest to its highest heart rate (not from 0, and it says so), with coloured bands for zones 1–5: 50, 60, 70, 80 and 90 % of the reserve between the resting and maximum heart rate in Settings.

Below, **All data from the file**: elapsed and moving time, average and max speed, calories, climb, temperature and pauses (from the file's summary where it has one, else worked out from the points), time in each heart-rate zone, and every channel the file has at full resolution (speed, heart rate, altitude, temperature, distance) on one time axis. Point at it to read every value at that instant; drag across a part to zoom in, double-click or "Zoom out" to go back. Grey bands are pauses. The Pi keeps these points in `data/rides/<id>.json` (about 18 KB for an hour at the iGPSport's 6-second recording); rides uploaded before 2026-12-06 evening need sending once more to get them.

The conversion numbers are in Settings → Cycling (`steps.lan/settings#cycling`). Rides uploaded before 2026-12-06 evening have no per-minute speed or heart rate stored; send the file again to see them.

The bike circle on the steps page shows the time since the last ride **ended** as a draining ring: right after the ride the teal ring is full, and it empties like a clock over 24 hours; after that the circle is grey. Its tooltip says how long ago, the distance and the steps. The steps page keeps the cycling counters (the "Cycling" bar in today's sources, the ride in the chart tooltips).

## Which file to upload

For iGPSport rides, upload the **.fit**. Comparing the three exports of the 20 Nov ride:

| File | Points | Heart rate | Distance | Steps |
| --- | --- | --- | --- | --- |
| .fit (21 KB) | 582 | yes | 16,071 m (from the bike computer) | 6,829 |
| .tcx (218 KB) | the same 582 | yes | the same | 6,829, minute for minute |
| .gpx (41 KB) | 291 | no | 16,007 m (from positions) | 6,507 |

The TCX holds the same data in a file ten times larger, and it is recognised as the same ride (sending it replaces the FIT's steps with identical ones). The GPX has half the points and no heart rate, so it counts on speed alone. Uploading several files of one ride adds nothing: the last one replaces the ride (see below).

## Sending a ride twice

Safe: it replaces the ride and is never counted twice. Its steps are computed again with the current settings, and the effort and note stay. This holds for the very same file and for another export of the same ride (at least 80 % of the time shared and distances within 10 %). A file without heart rate does not silently replace one that has it. A different ride at the same time is refused.

On a ride, **Add its file** (or **Replace file**) sends a file for that ride only: it takes its place if the times overlap at all, and a file of another day is refused instead of becoming a new ride (`POST /api/ride?for=<id>`). Test: `test_ride_again.py`.

**Delete** on the list takes its steps out; the sitting timer is not wound back. Minutes older than 26 h are no longer in the minute series, so deleting an old ride subtracts its steps from the day totals directly.

## Download the original file

The uploaded file is kept as it came in `data/rides/<id>.<fit|tcx|gpx>`, and the **Download** button next to Delete gives it back unchanged (`GET /api/ride/file?id=`), named after the ride's date and time. Rides uploaded before this was added have no file: press **Add its file** on the ride. The file is removed when you delete its ride.

## Map picture

**Make a picture** (the Map card) draws the route and gives a PNG to download, 1620 pixels wide (2580 for Wide), with a preview that follows every choice. The choices are remembered in the browser:

- **Background:** four city maps (light, dark, night blue, city colours), transparent (to put over anything), white, black, two gradients, or your own photo, which never leaves the browser.
- **Shape:** 4:5, square, 9:16, 16:9. **Line:** one colour, or coloured by speed or heart rate with a small scale.
- **Info:** any of date, distance, moving time, average and max speed, climb, average and max heart rate, calories, total time, temperature, steps and effort, plus a title; as a bar at the bottom, big on top, a column at the side, or none.
- **Info place and background:** in its own space, or over the map so the route uses the whole picture. Behind it: automatic, none, a fade or a rounded box, in any colour and opacity; text automatic, white or black.
- **Hide at the start / at the end:** metres to leave out, each on its own (200 by default, 0 hides nothing), so a shared picture does not show where you live. Measured in a straight line from the first and the last point.

It needs the ride's kept file, and one with positions. `GET /api/ride/track?id=` reads the positions from that file each time; they are stored nowhere else. The picture is made in the browser with [MapLibre](https://maplibre.org/) (loaded from jsDelivr with a pinned hash) and [OpenFreeMap](https://openfreemap.org/) (free, no key, OpenStreetMap data). Nothing is loaded from them until the button is pressed; then they see your address and, for the map backgrounds, which area is asked for, not the route. The credit line in the corner is required by the map data's licence. Test: `test_ride_track.py`.

## Effort, note and the text for a coach

Under a ride's charts you can give an **effort** (1 to 10) and a **note** (up to 1000 characters: sleep, pain, wind). They are stored with the ride and stay when its file is sent again.

**Copy for coach** saves them and copies one Markdown text to paste into any LLM, also shown on the page before you paste it. It opens with a short request to act as a cycling coach, then holds: the ride's numbers, effort and note, time in each heart-rate zone, splits (every 1, 2 or 5 km by distance), up to 5 similar past rides (distance within 30 %), up to 10 other recent ones, and weekly totals for 8 weeks. Only rides before the chosen one are used. It holds no positions, because they are never stored outside the original file. Nothing is sent anywhere by the Pi: you do the pasting. Zones depend on the resting and maximum heart rate in Settings → Cycling, so set your own.

Code: `coach_text()` in `ride.py`; `GET /api/ride/coach?id=`, `POST /api/ride/note?id=`; test `test_ride_coach.py`.

## Light mode after a ride

For some hours after a ride **ends** (the ride's own time, not the upload), fewer steps count as moving: `light_steps` (150) instead of 300, both for the sitting clock (in 30 min) and for the brisk walk (in 5 min, see [12](12-sedentary-reminders.md)); the brisk one also starts pause-bank runs. The hours come from the ride's steps, the first tier it reaches (`light_tiers`, editable under Settings → Cycling):

| Ride steps | Light mode |
|---|---|
| 10,000+ | 48 h |
| 6,000+ | 36 h |
| 3,000+ | 24 h |
| 1,000+ | 12 h |
| under 1,000 | none |

**Rides close in time count as one.** A ride that starts at most `ride_group_gap_min` (60) minutes after the previous one ended (or overlaps it) joins its group, and a chain of rides is one group. For Light mode the group's steps are added up, the tier is picked from the sum (two rides of 700 steps give 1,400: 12 h) and the window runs from the **last** ride's end. Only this check is combined: the rides page still lists each ride with its own data, steps and Delete, and nothing about the steps in the series changes. The groups are rebuilt from every stored ride each time, so a ride uploaded later (say 40 minutes after the first) joins the existing group at once: the Light mode, the banner and the walk check use the new sum. Set the gap to 0 (Settings → Cycling) to turn grouping off. Rides further apart do not add up: the window that ends later counts. A Walk works as before and shows as Walk while it runs. The check is per minute, so a ride uploaded late still lowers the goal for the minutes after it ended.

Where it shows:

- **steps.lan:** the bike button becomes a capsule with the ring draining over the window and the hours left; a tag *~~300~~ 150 steps* next to the mode; once per ride a banner (*Nice ride! Light mode for 36 h*) until you tap OK (remembered in the browser). The state's `light` field holds the ride, start, end, hours and goals.
- **Widget:** a teal badge *Light 31h* instead of *Normal* (`w_lu`, the end time, passed by `main-loop.sh` as `--ei lu`; the app counts the hours down).

The options it was chosen from are in `pi/steps/design/light-mode/` (`gen.py` builds `preview.html` from `template.html` with the page's own CSS).

## Pieces

| Piece | What |
| --- | --- |
| `pi/steps/ride.py` | parser (FIT, TCX, GPX; XML read piece by piece to stay within the container's 48 MB), converter, and `details()` for the full-resolution view; stdlib only; `python3 -I ride.py file.fit` prints a summary |
| `pi/steps/steps.py` | fourth source in `mins` (`[main, street, watch, ride]`), `POST /api/ride`, `GET /api/rides`, `GET /api/ride?id=` (with per-minute speed and heart rate), `GET /api/ride/file?id=` (the uploaded file), `POST /api/ride/delete?id=`, `rides.json`, `last_ride` in the state, six settings |
| `pi/steps/test_ride_file.py` | tests of the kept file and its download |
| `pi/steps/test_ride_groups.py` | tests of the grouping, `python3 -I test_ride_groups.py` |
| `pi/steps/rides.html` | the rides page, `/rides` |
| `pi/steps/ui.html` | the bike circle, a "Cycling" bar in today's sources, ride in the chart tooltip |
| proxy `nginx.conf` (in the owner's private `home-lan` repo since 2026-12-19) | `/api/ride` on steps.lan accepts 4 MB (the rest of steps.lan stays at 8k) |
| `pi/steps/docker-compose.yml` | mounts `ride.py` |

Not done: no automatic import (the file is uploaded by hand), and no sport check, so a run uploaded here is converted with the cycling formula.
