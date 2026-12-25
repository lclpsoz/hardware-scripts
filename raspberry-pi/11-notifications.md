# Notifications (ntfy)

Running since 2026-11-21. Alerts from the Pi and the laptop arrive as push notifications on the phone, through a small [ntfy](https://ntfy.sh) server that lives on the Pi. Nothing is sent to an outside service.

```
Pi: alerts container ──┐
Pi: NetAlertX plugin ──┼──► ntfy server (Pi, ntfy.lan) ──► ntfy app on the phone
Laptop: backup, probe ─┤                                    (one subscription per topic)
Pi: steps container ───┘
```

## Topics

Messages are split by kind, one ntfy topic each, so the phone can give each its own name, mute it, or group it. Every topic is the secret `<base>` plus a suffix, so they stay unguessable and the repo holds no topic.

| Subscribe to | Name it in the app | What arrives |
| --- | --- | --- |
| `<base>` (the alerts topic) | Pi | undervoltage, flight recorder, memory, CPU temperature, SD card, reboot, a service stopped answering, Pi-hole messages, updates, blocklists and blocking, the alerts watchdog |
| `<base>-network` | Network | Pi-hole DNS down, internet quality, encrypted DNS, netq stopped, weak laptop Wi-Fi, laptop speed test, weekly summary, new and missing devices (NetAlertX) |
| `<base>-backup` | Backup | daily backup OK or failed, backup older than 36 h |
| `<base>-prices` | Prices | an SSD that goes below R$ 1 per GB at Kabum, from the `prices` container (all other price changes are only on http://prices.lan) ([pi/prices/](pi/prices/README.md)) |
| `<steps topic>` (in `~/steps/config.env`) | Steps | sitting reminders, moved, snoozed, snooze ended |
| `<steps topic>-phone` | Street phone | street phone battery low, street phone silent |
| `<base>-test` | Test | only the timed messages of [scripts/ntfy-stream-test.sh](scripts/ntfy-stream-test.sh); safe to mute, nothing else is ever sent here |

A "Resolved: ..." message goes to the same topic as its alert. The suffix lives in `TOPIC_SUFFIX` in [pi/alerts/alerts.py](pi/alerts/alerts.py) (`category()` decides which topic a condition uses), in `notify` in [laptop/lib/common.sh](laptop/lib/common.sh) (fifth argument) and in `PHONE_TYPES` in [pi/steps/steps.py](pi/steps/steps.py).

**New topic or suffix:** besides the sender, this table and the phone, add it to the notification history (`ntfy.lan/history`, in the private home-lan repo: a `[[topic]]` in `ntfy-history/topics.toml`, then `scripts/deploy-ntfy-history.sh`). The history keeps the listed topics for 30 days and does not find new ones by itself.

## Icons

Every message carries an `Icon` header, so the phone shows a coloured icon at the right of the notification, collapsed and expanded. The small icon and the app name on the left are drawn by Android and stay "ntfy"; the title of each message is what names it.

| Icon | Used for |
| --- | --- |
| `steps-remind` (pink stairs) | sitting reminders |
| `steps-good` (green stairs) | moved, snoozed, snooze ended |
| `steps-main` (purple phone with star) | main phone silent, main phone counts no steps, main phone step keeper deaf |
| `steps-street` (orange phone with map pin) | street phone sent no data |
| `steps-street-battery` (orange battery) | charge the street phone |
| `steps-watch` (indigo watch) | watch not syncing, Gadgetbridge stuck |
| `power` (orange bolt) | undervoltage, flight recorder |
| `health` (purple chip) | memory, CPU temperature, SD card, reboot |
| `services` (purple server) | a service stopped answering, alerts watchdog |
| `pihole` (red shield) | Pi-hole DNS, messages, updates, blocklists, blocking |
| `internet` (blue bars) | internet quality, encrypted DNS, netq, weekly summary |
| `wifi` (blue Wi-Fi) | weak laptop Wi-Fi, laptop speed test |
| `devices` (teal radar with plus) | NetAlertX new and missing devices |
| `backup` (blue disk stack) | backup results and age |
| `resolved` (green check) | every "Resolved: ..." message |

- **Sources:** SVG files in [pi/ntfy/icons/](pi/ntfy/icons/), plus [preview.html](pi/ntfy/icons/preview.html), the page used to choose them (tap options, copy the choices), and [preview-phones.html](pi/ntfy/icons/preview-phones.html) for the per-device phone icons (2026-12-06). New icon: add an SVG there (100x100, the glyph in a rounded square), run `bash pi/ntfy/icons/render.sh <outdir>` (ImageMagick) into the private home-lan repo's `proxy/www/ntfy-icons/` and deploy from there (the proxy moved there on 2026-12-19).
- **Served at** `http://ntfy.lan/icons/<name>.png` by the proxy; ntfy only accepts PNG or JPEG, and the phone downloads the file itself, so icons show only on the home network (the text still arrives elsewhere).
- **Where it is set:** `ICON_BY_KEY` and `icon_for()` in [pi/alerts/alerts.py](pi/alerts/alerts.py), `notify` in [pi/steps/steps.py](pi/steps/steps.py), the sixth argument of `notify` in [laptop/lib/common.sh](laptop/lib/common.sh), and NetAlertX's `NTFY_CUSTOM_HEADERS` setting.

## What it costs

| Part | RAM | CPU |
| --- | --- | --- |
| `ntfy` container | about 12-16 MB | 0.4% |
| `alerts` container | about 19 MB | 0% idle, a short burst each minute |

## Set up the phone (once)

1. Install the **ntfy** app (Google Play or F-Droid).
2. In the app: Settings → **Default server** or Add subscription → "Use another server", and enter `http://ntfy.lan`.
3. Subscribe to each topic in the [Topics](#topics) table. The base topic is the channel's secret and is **not in this repo**: it is in `~/alerts/config.env` on the Pi (`NTFY_TOPIC=`) and in `~/.config/pi-ops/config` on the laptop; the steps topic is in `~/steps/config.env`. Add the suffix by hand (for example `-network`). After subscribing, open each subscription's settings and set a **display name** (Pi, Network, Backup, Steps, Street phone). Android then groups the messages of each under that name.
4. Android: allow the app to run in the background and turn off battery optimization for it. The app keeps one connection open to the server; without that permission Android delays messages.

### Add a topic to the phone with one tap

A topic cannot be pushed to the phone by itself: the app has to subscribe. To avoid typing the
secret topic, send a notification to a topic that is already subscribed (for example the `<base>`
one) whose tap action is an `ntfy://` link. The link opens the app and asks to subscribe:

```
base=$(grep -E '^NTFY_TOPIC=' ~/alerts/config.env | cut -d= -f2- | tr -d '"')    # on the Pi
link="ntfy://ntfy.lan/${base}-prices?secure=false&display=Prices"   # secure=false: plain http server
curl http://127.0.0.1:2586/$base -H "Title: Prices: tap to subscribe" -H "Click: $link" \
  -H "Actions: view, Subscribe to Prices, $link, clear=true" -d "Tap to add the topic in the ntfy app."
```

`secure=false` is required because `ntfy.lan` has no HTTPS; the parameter is NOT called `insecure` (the first `-prices` link on 2026-11-26 used that name, the app subscribed over HTTPS and showed a warning with "reconnecting"; if that happens, unsubscribe the broken entry and tap a corrected link). `display=` sets the name shown in the app. Used for `-prices`.

### Test that messages arrive on time

Use the `<base>-test` topic (subscribe with the one-tap link below, name it "Test"). From the laptop:

```
ssh pi 'bash -s' < raspberry-pi/scripts/ntfy-stream-test.sh          # probe + 5 messages, 20 s apart
ssh pi 'bash -s -- 8 15' < raspberry-pi/scripts/ntfy-stream-test.sh  # 8 messages, 15 s apart
```

The script first opens a live stream on a throwaway topic and reports whether a message arrives straight from ntfy and through the proxy (the Pi's own resolver is not Pi-hole, so the script reaches the proxy with `--resolve`). On 2026-11-29 both paths delivered in about a second: the proxy does not buffer the stream. Then it sends the timed messages to `<base>-test`, each stamped with its send time: compare that stamp with the time the phone shows. A healthy path delivers within about a second; a gap of many seconds, or several messages landing together, means the stream is being held back.

To test what the phone or the watch (Gadgetbridge) drops when notifications come close together, run from the laptop `bash raspberry-pi/scripts/ntfy-burst.sh COUNT GAP [PRIORITY]` (for example `6 1` is six messages one second apart; the gap accepts decimals). `ssh pi 'bash -s -- matrix' < raspberry-pi/scripts/ntfy-stream-test.sh` sends one message per priority and then a burst. Finding of 2026-11-29: priorities 1 to 5 all reach the watch, but in a burst of four messages one second apart the watch showed only the first and the last, while the ntfy app got all four; with a 3 s gap all arrived.

One-tap subscribe link for the test topic (same method as above, `ntfy://ntfy.lan/${base}-test?secure=false&display=Test`).

**Second server:** since 2026-12-21 the laptop runs a second ntfy, used when this one cannot be reached; the phone subscribes the main topics there too ([23](23-laptop-ntfy.md)).

**Limits:** the server is only reachable on the home network (the name `ntfy.lan` comes from Pi-hole). Away from home you get nothing until Tailscale or similar is set up ([PENDING.md](PENDING.md)). Anyone on the LAN who knows the topic can read and publish, so it is a long random string.

Test from any terminal at home: `curl -d "hello" http://ntfy.lan/<topic>`. `docker exec alerts python /app/alerts.py --send-test` sends one test to each of the three alerts topics.

## What you get

Each condition notifies **once** after it has been bad for the delay below, and once more ("Resolved: ...") when it clears. No repeats while it stays bad.

| Alert | Priority | After | Source |
| --- | --- | --- | --- |
| A service stops answering: Pi-hole web, NetAlertX, Beszel, proxy, power page, ntfy, netq. **Since 2026-12-20 a separate service watcher (svcwatch, private repo) reports every service on the Pi and the laptop; these probes only speak while it is not running** (`~/svcwatch/data/state.json` older than 5 min) | default (Pi-hole web high) | 2 min | HTTP probes |
| **Pi-hole DNS stops answering** | urgent | 1 min | DNS query to 127.0.0.1 |
| **Internet problem** (netq status "serious" or "critical") | default, high if critical | 3 min | netq summary |
| netq stopped sampling | default | 1 min | netq |
| Encrypted DNS forwarder failing (50% or more of lookups) | high | 3 min | netq |
| **Undervoltage event**, with the busiest container before it; bursts are grouped into one message per 30 min | default | immediate | flight recorder file |
| Flight recorder not running | default | 3 min | process check |
| **Backup older than 36 h**, or none ever | default | immediate | `~/ops-state/last-backup.json`, written by the laptop |
| **Pi-hole messages** such as the "max concurrent DNS queries" limit or the rate limit | default | next check (5 min) | Pi-hole API, `/api/info/messages` |
| Pi-hole update available (core, web or FTL) | low | 5 min | Pi-hole API |
| Pi-hole blocklists not updated for 10 days | default | 5 min | Pi-hole API |
| Pi-hole blocking switched off for 10 min | default | 10 min | Pi-hole API |
| Low memory (under 80 MiB), CPU 75 °C or more, SD card 85% full | default | 5 / 2 / 10 min | `/proc`, `/sys` |
| Pi rebooted | low | next check | boot id |
| **New device on the network** (and devices flagged "alert down") | default | next scan (10 min) | NetAlertX's own ntfy plugin |
| **Daily backup result**: OK (low priority) or failed (high, once a day) | low / high | at the run | laptop service |
| The alerts service itself stopped | high | at the next backup run | laptop watchdog, reads the Pi's heartbeat file |

Other relevant things I considered and left out on purpose: per-minute packet loss (too noisy, it is on net.lan), phones going offline (they sleep), CPU load (it is high during normal jobs), TV traffic.

## How it is built

- **Pi:** [pi/ntfy/](pi/ntfy/) (server) and [pi/alerts/](pi/alerts/) (the checks, one Python file with no dependencies). The alerts container has no Docker socket: it probes services over HTTP/DNS, reads `/proc` and `/sys`, a read-only mount of the flight-recorder log, and Pi-hole's API using the password file Pi-hole creates for its own CLI (mounted read-only). It runs as an unprivileged user with all capabilities dropped. `pid: host` lets it see whether the flight recorder process exists.
- **Laptop:** [laptop/](laptop/) holds the backup service and the shared helpers; see [laptop/README.md](laptop/README.md).
- **NetAlertX:** its `NTFY` plugin (topic `<base>-network`) was enabled in `app.conf` (`NTFY_RUN='on_notification'`, host `http://127.0.0.1:2586`, the topic, priority default) and the notification sections were cut to `new_devices` and `down_devices`, so connect and disconnect events of phones don't flood the channel. The backup of the previous file is `app.conf.bak-before-ntfy-2026-11-21` in the same folder. Not yet seen working end to end: it fires when the next unknown device joins.
- **State:** `~/alerts/data/state.json` holds what was already announced. It is written only when something changes.

## Operating it

| Task | Command (on the Pi, in `~/alerts`) |
| --- | --- |
| See what the checks think right now, sending nothing | `docker run --rm --user 1000:1000 --network host --pid host --env-file config.env -e NTFY_URL=http://127.0.0.1:2586 -v $PWD/alerts.py:/app/alerts.py:ro -v /tmp:/data -v $HOME/pihole/etc-pihole/cli_pw:/run/secrets/pihole_cli_pw:ro -v /var/log/uv-flight:/uv-flight:ro -v $HOME/ops-state:/ops-state:ro python:3.13-alpine python /app/alerts.py --selftest` |
| Send a test message | `docker exec alerts python /app/alerts.py --send-test` |
| Logs | `docker logs alerts` |
| Silence everything | `docker compose stop alerts` (and in NetAlertX set `NTFY_RUN` to `disabled`) |
| Change a threshold | edit `alerts.py` in this repo, `scp` it to `~/alerts/`, `docker compose up -d` |

**Add a check:** write a function that calls `observe(key, is_bad, title, message, priority, after=seconds)` for a condition, or `event(title, message)` for a one-off, then add it to the `CHECKS` list. The `observe` engine handles the one-message-per-problem logic; its tests are in [pi/alerts/test_engine.py](pi/alerts/test_engine.py) (`python3 -I test_engine.py`).

## Troubleshooting

- **No messages at all:** open `http://ntfy.lan/v1/health` in the phone's browser. If that fails, the phone is not using Pi-hole for DNS or is off the home network.
- **Messages delayed:** battery optimization on the phone (step 4 above).
- **`Pi alerts are not reporting` from the laptop:** `docker ps` and `docker logs alerts` on the Pi.
- **`alerts` or `focus` and Pi-hole's password:** both read `cli_pw` from Pi-hole's folder, mounted read-only at `/run/pihole`. Pi-hole deletes the file when it stops and writes a new one when it starts, so a Pi-hole restart only makes the API check fail until it is back. If `~/pihole/etc-pihole/cli_pw` is ever a directory, `rmdir` it and restart Pi-hole.

## Added 2026-11-22

- **Laptop Wi-Fi is the weak link** (after 15 minutes): the laptop's pings to the router are slow or lossy while the Pi sees the line healthy ([13](13-laptop-netprobe.md)).
- **Weekly internet summary**, Sunday after 20:00, low priority.
- **Laptop speed test is low**, from the laptop itself, only for tests not disturbed by other traffic, at most every 3 hours.
