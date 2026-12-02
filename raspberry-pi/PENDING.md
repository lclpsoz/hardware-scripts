# Pending things

What is still open on the Pi and the laptop-side services, in priority order. Updated 2026-12-01. Finished work is in [CHANGES.md](CHANGES.md); background and evidence are in the numbered docs.

## 1. Needs the owner now

| Item | What to do |
| --- | --- |
| **Run the root script (apt limit + faster power.lan)** | `sudo bash ~/apply-apt-limit-and-uvweb.sh` on the Pi. Then tell me and I verify it. |
| **Phone: ntfy app** | Install ntfy, add the server `http://ntfy.lan`, subscribe to the topic, allow background use ([11-notifications.md](11-notifications.md#set-up-the-phone-once)). Until then the alerts and backup messages go nowhere. The topic is in `~/.config/pi-ops/config` on the laptop. |
| **Check the Gadgetbridge watchdog (from 2026-12-02)** | The watch stalled overnight on 2026-11-30 and 2026-12-01 (the link dropped and Gadgetbridge stopped answering). On 12-01 it broke between 03:40 and 03:45, right when the phone reconnects to the network every night at about 03:42 ([19](19-main-phone-battery.md#a-nightly-event-at-about-0342)); worth looking at Device care → Auto optimization on the phone. A watchdog in the phone loop now opens Gadgetbridge when its export stops ([12](12-sedentary-reminders.md#watch-gadgetbridge)). Check `ssh pi 'docker logs steps \| grep watchdog'` and the red gaps in the watch strip of the Connections block on steps.lan. If it opened the app, the export came back but the watch data stayed old, the missing step is a **connect command**: `am broadcast -a $PKG.BLUETOOTH_CONNECT --es EXTRA_DEVICE_ADDRESS "$MAC"`, with the MAC read from Gadgetbridge's own `DEVICE` table on the phone (never in this repo), after turning on its "Bluetooth Intent API" switch; the extra name is unverified. Tapping "Conectar…" in Gadgetbridge's notification does the same by hand. The phone needs the install line run once for the watchdog to exist. |
| **Check that notifications arrive** | After subscribing, the "Test from laptop", "Pi alerts started" and "Pi backup OK" messages should show. |
| NetAlertX "new device" alert | Enabled but not yet seen working: it fires when the next unknown device joins. Tell me if it doesn't. |
| NetAlertX on the laptop (2026-11-26) | Watch for a week: scans after the laptop wakes, the "new device" alert still works (now sent from the laptop), `netalertx.lan` while it is off. The Pi copy stays stopped; remove it (container, volume, `~/netalertx`) after a week of good use. The daily backup now takes the NetAlertX volume from the laptop. |

## 2. Wanted by the owner (done, watch it)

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
| Router DHCP reservations | Owner configuring them | Set the static-IP flag in NetAlertX for the tablet and phones |

## 4. Decisions and how-tos

- **Root access:** decided 2026-11-21: **no sudo for the assistant** for now. Root changes are prepared as a script (like `apply-root-changes.sh`) and run by the owner.
- **SSH password login** (open): [how to turn it off](05-system-health.md#how-to-turn-off-ssh-password-login). Key login already works, so the password is only an extra way in.
- **NetAlertX password** (open): [how to set it](05-system-health.md#how-to-set-a-netalertx-password). It is off, and the default if enabled is the well-known `123456`.
- **NetAlertX network tree:** optional; attach each device to the router in the Network tab.

## 5. Future services (not started)

### Speed-test client: deployed 2026-11-22

Running: [13-laptop-netprobe.md](13-laptop-netprobe.md). Watch for a week: the data it moves (up to about 28 GB a day at the 30-minute default), whether the TV or calls notice the 15 s bursts, and how often tests are marked as disturbed by qBittorrent. Enabling qBittorrent's Web UI on localhost would give exact torrent rates. Proposed next steps are at the end of the doc.
