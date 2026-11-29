# Detecting a walk quickly from the watch (open, parked)

Status: **investigated 2026-11-29, nothing built.** This is a possibility for later, not a running feature.

Goal: notice within seconds that I got up and started walking, so the sedentary reminders ([12-sedentary-reminders.md](../raspberry-pi/12-sedentary-reminders.md)) can react at once instead of waiting for the watch's step data. Today that takes over a minute even while the Walk button's fast mode syncs every 8 s ([watch-loop.sh](../raspberry-pi/pi/steps/watch-loop.sh)).

## Why step data is slow

- The Huawei Watch Fit 3 stores steps as **one record per minute**. Gadgetbridge copies those records during an activity sync. Steps that start at 10:00:05 can show up after 10:01:00 at the earliest, plus the sync and export time. Syncing more often cannot beat that.
- Gadgetbridge's Huawei page lists **"Real time data"** under *Not supported (yet)*.
- In the Huawei code, the watch's "today's totals" message (probably what Huawei Health uses for live steps) is only logged. `addTotalFitnessData()` in `HuaweiSupportProvider.java` has the comment `// TODO: potentially do more with this, maybe through realtime data?`.
- The Intent API has **no broadcast with live samples**. `ACTIVITY_SYNC_FINISH` has no extras. The other broadcasts it sends are `BLUETOOTH_CONNECTED`, `DATABASE_EXPORT_SUCCESS`/`FAIL`, `ZIP_EXPORT_SUCCESS`/`FAIL` and the BLE API's `CHARACTERISTIC_CHANGED`.

### Improvement that stays on step data (not tested)

Sync right after each minute ends (2–3 s after `:00`) instead of every 8 s. The expected delay drops to about 30 s on average, with one sync a minute instead of about seven, which is easier on the watch battery.

First test: **does the current, unfinished minute show up with partial steps?** Sync several times inside one minute while walking and see whether the newest row's `STEPS` grows. If it does, the limit is lower than a minute. This is also the open question from the Walk button work (when fast mode should end).

## Other sources I looked at

| Source | Result |
| --- | --- |
| Phone's own step sensor (`termux-sensor -s "Step Detector"`) | Reports each step in about 2–3 s, but only when the phone is on me. The main phone stays on the desk. The street phone would need a running loop, which goes against keeping that phone light on battery. |
| Live heart rate ("3rd party realtime HR access" + "Visible while connected" in Gadgetbridge) | Makes heart rate readable over Bluetooth LE by other apps. Heart rate rises slowly and unevenly at the start of a walk, the Huawei page does not confirm it for the Fit 3, and Termux cannot easily read Bluetooth devices. Weak. |
| Watch's own sit reminder (Gadgetbridge *inactivity* settings) | Gadgetbridge sets on/off, threshold minutes, start/end time and weekdays (`SetActivityReminderRequest`). One way only: nothing comes back when it fires or when I move. It could replace the Pi reminder but cannot feed it. |
| Apps on the watch | Gadgetbridge cannot install third-party apps on the Fit 3 (`SEND_WATCH_APP_MESSAGE` is for Xiaomi and Garmin only). The watch's own "looks like you're walking" workout detection is not exposed. |

## A button on the watch instead: music volume +

Since detecting the walk is slow, an alternative is a **watch button I press when I start walking**, as a Walk button on the wrist.

ntfy's notification buttons do not show on the watch: Gadgetbridge does not send notification actions to Huawei watches. Quick replies only appear for notifications with a reply field, which ntfy's don't have. Dismissing a notification on the watch does not clear it on the phone.

What the watch can send to the phone (from `AsynchronousResponse.java`):

| Watch action | What Gadgetbridge does on the phone | Can a script see it? |
| --- | --- | --- |
| **Music volume + / −** | Sets the phone's media volume directly (`audioManager.setStreamVolume(AudioManager.STREAM_MUSIC, ...)`) | **Yes, from Termux**: read `termux-volume` and watch `music` change |
| Music play / pause / next | Turns it into a media key event (how it is delivered was not traced) | Probably only with an app that takes media buttons (MacroDroid, Tasker); not Termux |
| Find phone | Rings the phone, shows the find-phone screen | An automation app could catch it, but the phone rings every time |
| Remote shutter | Opens Gadgetbridge's camera screen | Clumsy |
| Call accept / reject | Answers or rejects a call | Not usable |

**Verified 2026-11-29:** pressing volume + on the watch's music screen, **with nothing playing on the phone**, raised the `music` value of `termux-volume`.

### How to listen for it

Termux and its add-ons (Termux:API, Boot, Widget, Float, GUI, Styling) cannot receive Android's system broadcasts, which is how apps learn that the volume changed. Termux:Tasker works the other way: Tasker runs Termux scripts. Options:

1. **Poll in the watch loop (no new app).** The main phone already runs [watch-loop.sh](../raspberry-pi/pi/steps/watch-loop.sh) nonstop and wakes every 30 s to ask the Pi for its plan. It could read `termux-volume` every few seconds as well. When `music` goes up it calls `POST /walk` (the same as the Walk button, token in `X-Token`) and sets the volume back.
   - Measured once: `time termux-volume` = 0.83 s real, 0.010 s user, 0.013 s sys. Termux itself uses about 23 ms of CPU. The rest is waiting on the Termux:API app, whose CPU is not in that number.
   - Still to measure: whether repeated calls are faster (`for i in 1 2 3 4 5; do time termux-volume >/dev/null; done`), and the battery drop over an hour of `while :; do termux-volume >/dev/null; sleep 3; done` (from `termux-battery-status`) compared with a normal hour.
   - Plan: the Pi sets the check interval like the other intervals (5 s by default, maybe faster during work hours and off at night), so it can change on steps.lan without editing the phone script.
2. **MacroDroid or Tasker (no polling).** They get Android's volume-changed event. Macro: *media volume increased* → HTTP POST `/walk` with `X-Token` → set the media volume back. Instant and no polling, but it is another app and must be exempt from battery optimization.
3. **System log (no polling, fragile).** After `adb shell pm grant com.termux android.permission.READ_LOGS`, `logcat` in Termux waits for new lines, and a script could react to the audio service's log line for the volume change. Android 13+ shows an "allow access to all device logs" prompt that can come back, and what Samsung logs on a volume change is unknown (look with `logcat | grep -i vol` while pressing).

Rules for whichever option is used:

- Reset the volume to a **middle level** after each press, so the next + always registers (at maximum, + does nothing).
- React to **increases only**, so turning the phone down never starts a Walk.
- Music played on the main phone would also start a Walk when its volume changes. Fine while that phone stays home and plays nothing.

## Next steps

1. Run the repeated `termux-volume` timing and the one-hour battery test.
2. Test whether Gadgetbridge has the unfinished minute (see above).
3. Choose polling or MacroDroid, then add the volume + → `/walk` path. Changing the watch loop also means updating the copy the Pi serves at `/watch.sh`.

## Sources

- [Gadgetbridge: Huawei/Honor gadgets](https://gadgetbridge.org/basics/topics/huawei-honor/)
- [Gadgetbridge: Intents](https://gadgetbridge.org/internals/automations/intents)
- [Gadgetbridge: Device actions](https://gadgetbridge.org/internals/automations/device-actions/)
- [Gadgetbridge: Sports integrations (realtime HR)](https://gadgetbridge.org/basics/integrations/sports/)
- Source, Huawei: [HuaweiSupportProvider.java](https://codeberg.org/Freeyourgadget/Gadgetbridge/src/branch/master/app/src/main/java/nodomain/freeyourgadget/gadgetbridge/service/devices/huawei/HuaweiSupportProvider.java), [AsynchronousResponse.java](https://codeberg.org/Freeyourgadget/Gadgetbridge/src/branch/master/app/src/main/java/nodomain/freeyourgadget/gadgetbridge/service/devices/huawei/AsynchronousResponse.java), [SetActivityReminderRequest.java](https://codeberg.org/Freeyourgadget/Gadgetbridge/src/branch/master/app/src/main/java/nodomain/freeyourgadget/gadgetbridge/service/devices/huawei/requests/SetActivityReminderRequest.java)
