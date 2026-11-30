# Gadgetbridge export watch

Gadgetbridge (Android) keeps a Huawei Watch Fit 3's data in a SQLite database. This folder holds a phone-side loop that keeps that database fresh and exports it, and a laptop-side panel that shows at a glance whether the export is working and whether new steps arrived.

Custom watchfaces for the same watch, built without Huawei software, live in their own repo: [huawei-hwt-from-scratch](https://github.com/lclpsoz/huawei-hwt-from-scratch).

Detecting a walk faster than the per-minute step data allows, including a volume + "Walk button" on the watch, is investigated (not built) in [walk-detection.md](walk-detection.md).

```
watch --Bluetooth--> Gadgetbridge (phone) --export--> Gadgetbridge.db --one line / 30 s--> laptop panel
                      ^ ACTIVITY_SYNC                  ^ TRIGGER_EXPORT
```

## Use

1. **Phone (Termux).** One time: `pkg install sqlite netcat-openbsd`, and in Gadgetbridge turn on *Intent API* (allow other apps to send commands) and set the automatic export to `Download/Gadgetbridge.db`. Then run [phone/gb-sync-report.sh](phone/gb-sync-report.sh) `LAPTOP_IP`.
2. **Laptop.** Start this first: `nc -lk 9000 | python3 gadgetbridge/laptop/gb_watch.py` ([laptop/gb_watch.py](laptop/gb_watch.py)). Stop with Ctrl+C. To stop the screen turning off while it runs: `systemd-inhibit --what=idle:sleep --why="gb watch" sh -c '<the command above>'`. The phone and the laptop must be on the same network and the laptop should have a fixed address. If the phone cannot connect, allow the port in the laptop's firewall for the LAN only.

The phone sends one line per cycle:

```
HH:MM:SS 1003520 bytes, modified 2026-11-27 22:30:56.39 -0300 md5=ab12cd34 steps=1289 last=22:41
```

## Sending the steps to the Pi (watch loop)

For the sedentary reminders ([12-sedentary-reminders.md](../raspberry-pi/12-sedentary-reminders.md#watch-gadgetbridge)) the phone runs [raspberry-pi/pi/steps/main-loop.sh](../raspberry-pi/pi/steps/main-loop.sh) (served at `http://<pi>:8097/main.sh`; until 2026-11-30 the separate [watch-loop.sh](../raspberry-pi/pi/steps/watch-loop.sh)) instead of the laptop loop: same two broadcasts, but every 5 min and then the per-minute rows go to the Pi, which merges them with the phone's counter. While the Walk button is active it syncs every 8 s and uploads every 30 s. It needs `pkg install sqlite curl` and `~/.steps-env`. Do not run it together with the laptop loop (below): both ask the watch for data. The laptop panel stays useful for debugging the export.

## What the panel shows

| Element | Meaning |
| --- | --- |
| `EXPORT OK` / `NOT REWRITTEN` (red) | The file's modification time moved since the previous line, or it did not. Not rewritten means the export broadcast has no effect. |
| `NO SIGNAL` (red) | No line for 90 s: the phone loop, Termux or the network stopped. |
| `NEW STEPS 3 min ago` (green) / `NO NEW STEPS 12 min` (yellow) | Time since the database's **step total** last changed. Green under 10 min. |
| `steps in db`, `last sample` | Step total (rows with `SOURCE=11`) and the time of the newest sample. |
| `history` | One mark per check: `▲` step total changed, `◆` other data changed (new sample time or other rows, steps same), `·` identical, `✖` file not rewritten. |
| `next check` | Countdown to the phone's next line. |

## Findings (2026-11-27)

1. **File size is a poor signal.** SQLite grows in whole 4096-byte pages, so new rows fill free space and the size stays the same for a long time. The export's modification time proves the file was rewritten; a content hash (md5) proves the content differs.
2. **The export only copies the database; it does not fetch from the watch.** Steps the phone app shows can be ahead of the database. The database only changed after the app was opened and synced.
3. **Sync without opening the app works** with the Intent API: `ACTIVITY_SYNC` with `-e dataTypesHex 0x00000001`. Without the `dataTypesHex` extra the broadcast is accepted and nothing happens (the command line prints no error either way, so check the database, not the broadcast result). Verified by walking with the phone locked: the step total rose on the laptop without touching the app.
4. **The md5 changes with every sync**, even with no new steps, because other rows are written (for example battery level). It cannot be used as a "new steps" signal.
5. **The newest sample time moves every minute** (the watch writes a record per minute, with zero steps when idle). It cannot be a "new steps" signal either. Only the step total can.
6. A sync every 30 s is more than needed. Slow it down (for example every 5 min) if the watch battery drains faster.

## Database notes

Tables with data after a first sync: `HUAWEI_ACTIVITY_SAMPLE` (per-minute rows: `STEPS`, `CALORIES`, `DISTANCE`, `HEART_RATE`, `SPO`; `SOURCE=11` rows carry the steps), `HUAWEI_WORKOUT_*` (workouts: summary, per-5-second heart rate and speed, pace), `BATTERY_LEVEL`, `BASE_ACTIVITY_SUMMARY`, plus device, user and alarm settings. Timestamps are Unix seconds, except `BASE_ACTIVITY_SUMMARY` which uses milliseconds. In the first export, heart rate, SpO₂ and resting heart rate were empty outside workouts and the `DISTANCE` column was not in metres (the sum was far above the real distance); do not rely on it before checking Gadgetbridge's scaling. Read the file with `python3 -I` and `?mode=ro` so it is never modified.

## Notes

- Nothing here runs as a service; start both sides by hand, so it is not part of the laptop's heat gate.
- Do not commit exported databases: they hold health data.
