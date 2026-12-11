# Pending things

What is still open on the Pi and the laptop-side services, in priority order. Updated 2026-12-06. Finished work is in [CHANGES.md](CHANGES.md); background and evidence are in the numbered docs.

## 1. Needs the owner now

| Item | What to do |
| --- | --- |
| ~~Run the root script (apt limit + faster power.lan)~~ | **Already applied on 2026-11-21** (checked 2026-12-11: apt drop-ins in place, CPU quota 30%, power.lan answers in 6 ms). Do not run it again: the staged `~/root-changes/uv-web.py` is older than the installed one. To lift the apt limit later: `sudo bash ~/apply-apt-limit-and-uvweb.sh --undo` (only removes the apt drop-ins). |
| **Steps review fixes: phone install, then check (2026-12-06)** | Fixes 1-7 of the review are on the Pi since 16:27 ([20](20-main-phone-step-counter.md#review-of-6-dec-evening), [CHANGES](CHANGES.md)). Run the install line on the main phone once (fixes 2, 3 and the phone half of 4). Then check: battery readings carry `kb` (blocks per 10 min while the phone sleeps: sets how safe the 30-min deaf restart is); the first keeper night (`step keeper stopped` at 22:00 after a last upload); change rows in `reports.jsonl` during a walk; and test `main_away` (main phone out 20+ min in the day, street phone home). |
| **Check the Gadgetbridge watchdog** | Its connect step is in (2026-12-01) and, from 2026-12-06, a failed connect sends "Watch not syncing" ([12](12-sedentary-reminders.md#watch-gadgetbridge)). Check `ssh pi 'docker logs steps \| grep -E "watchdog\|watch link"'` and the red gaps in the watch strip of the Connections block on steps.lan. |
| NetAlertX "new device" alert | Enabled but not yet seen working: it fires when the next unknown device joins. Tell me if it doesn't. |
| NetAlertX on the laptop (2026-11-26) | Watch for a week: scans after the laptop wakes, the "new device" alert still works (now sent from the laptop), `netalertx.lan` while it is off. The Pi copy stays stopped; remove it (container, volume, `~/netalertx`) after a week of good use. The daily backup now takes the NetAlertX volume from the laptop. |

## 2. Wanted by the owner (done, watch it)

- **Steps over-count when a phone and the watch are both carried (decide 2026-12-07)**: the merged series took 1535 for a walk the phone counted as 1069 and the watch as 1025. Planned fix, not built: reshape each phone sample interval to the watch's minutes ([20](20-main-phone-step-counter.md#planned-fix-merge-by-sample-interval)). The owner will decide on 12-07 if everything else ran well. From 12-06 16:27 the main phone sends its keeper's value after each held request when it changed (review problem 3), which should remove most of its share: compare the merged total with the watch on the next walk carried with both before building the reshape, which may then be needed only for the street phone.
- **Main phone step keeper battery (from 2026-12-06)**: the keeper holds the step counter all day on the main phone, which lacks Samsung's own listener ([12](12-sedentary-reminders.md)). After 2-3 days off the charger, read `/api/exp` for `keep` against the earlier `day` rows, and `adb shell dumpsys batterystats` for Termux's `Sensor 16777235` time against the baseline in doc 12. If it costs too much, set `step_keeper` to false through `/api/settings` (it is not on the page).
- **Main phone battery (Termux)**: from 2026-12-01 slow day pace (20 min), nothing at night, wake-lock only when fast, night experiment stopped ([12](12-sedentary-reminders.md#pace-from-2026-12-01-slow-day-phone-off-at-night)). **Needs the install line on the phone.** Then compare Device care's Termux % and CPU with the 1 Dec reading (7.1 %, 10 min CPU an hour) and read `/api/exp` for `day` against `night`. Earlier: one loop and a night experiment deployed 2026-11-29 ([12](12-sedentary-reminders.md#main-phone-loop-and-battery)). Findings, bugs and next steps: [19](19-main-phone-battery.md). Needs the phone to run `bash ~/main-loop.sh install` once, and the phone off the charger at night. First read on 2026-12-01: too few clean hours to decide; the use detector counts Gmail background sync as use (fix proposed), and the wake-lock may cost about 50–60 mAh/h at night (a hint). After a few nights read `/api/exp` and pick the day's pace (wake-lock or not, intervals); also read the watch freshness log (`watch_ups.jsonl`, `watch_rows.jsonl`) to decide the sync interval. The experiment runs every night until `exp_on` is turned off.
- **ntfy alerts**: done 2026-11-21 ([11-notifications.md](11-notifications.md)). Covers services, DNS, internet (netq), encrypted DNS, undervoltage and the flight recorder, backup age, Pi-hole messages (DNS limit and others), updates, system health, reboots, and new devices. Tune the thresholds after a week of real use.
- **Daily backup with notification**: done 2026-11-21, to the laptop, 14 kept ([laptop/README.md](laptop/README.md)). A **second copy off the laptop** (USB drive or an encrypted cloud copy) is not done: decide whether you want one.

## 2b. Parked projects

- **Estimate work time from Pi-hole queries of the work laptop**: first pass done 2026-11-21, not being worked on. Method, caveats and next steps in [14-work-time-estimate.md](14-work-time-estimate.md).
- **Steps gamification (buffer earned by walking, spent on reminder-free time, growing bar)**: ideas written 2026-11-29, nothing built. Options, build order and open questions in [17-steps-gamification.md](17-steps-gamification.md).
- **Faster walk detection from the watch**: investigated 2026-11-29, nothing built. Step data can't be faster than about a minute; the watch's music volume + works as a Walk button that Termux can read. Findings and next steps in [gadgetbridge/walk-detection.md](../gadgetbridge/walk-detection.md).

## 3. Waiting on something outside

| Item | Waiting for | Then |
| --- | --- | --- |
| New power supply | Installed 2026-11-26 14:15; passed every test at 600 and 1200 MHz with 0 events ([16](16-power-supply-tests.md)). CPU at full speed and the package upgrades done 18:07 | Lift the rest one at a time ([04](04-resource-limits.md)): apt limit (`sudo bash ~/apply-apt-limit-and-uvweb.sh --undo`), healthchecks back to 30 s, full daily backup, dpkg quota. Watch the daily undervoltage count (was 11-14). Option: move the system to an SSD (the laptop's A400 once replaced) |
| Flight recorder | The next undervoltage event | It notifies you; read `/var/log/uv-flight/events.jsonl` for the minute before ([01](01-undervoltage.md)) |
| Blocklist experiments (HaGeZi Pro is on) | Owner's feedback on broken sites | Allow the names that break; check `*.on.aws` and BetterStack from the work laptop |
| Pi-hole limits (rate limit 1000/min, 150 concurrent) | About a week with the new list, around 2026-11-27 | Pi-hole now notifies you when the limit is hit. Compare with the netq charts; if still hit, raise to 5000 and 512 ([02](02-pihole.md#8-can-the-limits-go-up-follow-up-2026-11-20-evening)) |
| Encrypted DNS | A week of data on net.lan | Compare the weeks before and after 2026-11-20 22:07 ([08](08-internet-quality.md), [09](09-encrypted-dns.md)) |
| **TV clock (check)** | The TV's next start | 2026-12-02: the Pi's own answer did not work (the TV asks over HTTPS, port 443, and the Pi had only port 80). The local record was removed again, so the real Samsung server answers and only the exact allow in group 12 is needed. Check the TV's time queries stop after the first answer ([18](18-tv-apps-network-error.md#result-2026-12-02-the-tv-asks-over-https-the-local-answer-fails)) |
| TV clock mock (idea, parked) | The next time the TV breaks, and owner's go-ahead | Test whether the TV accepts a self-signed certificate: nginx on 443 with a self-signed cert for `time.samsungcloudsolution.com` answering the same 16 bytes, DNS record back for the test window, watch the handshake and request path in the proxy logs. If the TV rejects the certificate, drop it (a TV cannot be given a custom CA) |
| Router DHCP reservations | The ZTE F689 has no reservation page (checked 2026-12-10); the laptop and the Pi have static addresses set on the devices | Only a label: set the static-IP flag in NetAlertX for the tablet and phones if wanted; leave their addresses on DHCP |

## 4. Decisions and how-tos

- **Root access:** decided 2026-11-21: **no sudo for the assistant** for now. Root changes are prepared as a script (like `apply-root-changes.sh`) and run by the owner.
- **SSH password login** (open): [how to turn it off](05-system-health.md#how-to-turn-off-ssh-password-login). Key login already works, so the password is only an extra way in.
- **NetAlertX password** (open): [how to set it](05-system-health.md#how-to-set-a-netalertx-password). It is off, and the default if enabled is the well-known `123456`.
- **NetAlertX network tree:** optional; attach each device to the router in the Network tab.

## 5. Future services (not started)

### Speed-test client: deployed 2026-11-22

Running: [13-laptop-netprobe.md](13-laptop-netprobe.md). Watch for a week: the data it moves (up to about 28 GB a day at the 30-minute default), whether the TV or calls notice the 15 s bursts, and how often tests are marked as disturbed by qBittorrent. Enabling qBittorrent's Web UI on localhost would give exact torrent rates. Proposed next steps are at the end of the doc.
