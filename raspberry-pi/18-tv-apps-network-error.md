# TV apps "network error" after a power cycle (2026-11-29/30)

**Symptom:** the Samsung TV's YouTube app said *erro de rede* and Prime Video opened on a sign-in QR code, right after the TV was power-cycled. Jellyfin on the same TV worked. A few hours earlier all three worked.

**Cause (most likely, not proven):** the TV sits in the Pi-hole group `YouTubeAndPrimeOnly` (deny-all regex plus allow regexes, see [02-pihole.md](02-pihole.md)). Warm apps only needed the allowed names. A cold start also asks for names the allow-list never had, and those were denied. Nothing in the rules changed.

## What the Pi-hole log showed

- The Pi, its internet, Pi-hole and the upstream DNS were all fine. Jellyfin on the laptop was healthy and reachable from the LAN. Do not spend time there.
- The TV stopped sending DNS at 21:36 (cause unknown: probably the TV itself). The power cycle fixed that, but not the apps.
- **Moving the TV to the `Default` group fixed both apps at once**, so the allow-list was the cause.
- Denied for the TV in group mode, and not needed for playback once the apps were warm: `www.googleapis.com` (the only Google name denied before the error appeared), `www.gstatic.com`, `connectivitycheck.gstatic.com`, `tools.google.com`, `*.cloudfront.net`, `prod.*.sonar.prime-video.amazon.dev`, Amazon's `*.a2z.com` device telemetry, and a lot of Samsung (`samsungcloudsolution.com`, `samsungqbe.com`, `samsungosp.com`, and more).
- Allowed and enough for playback: `youtube.com`, `googlevideo.com`, `ytimg.com`, `ggpht.com`, `api.amazon.com`, `amazonvideo.com`, `media-amazon.com`, `aiv-cdn.net`, `pv-cdn.net`, `unagi-na.amazon.com`.

## What was changed

1. TV moved to `Default` for the test, both apps worked.
2. New group **`TV-extra-samsung`** (id 9, **disabled**) with one allow regex (id 19) for `samsungcloudsolution.com`, `samsungqbe.com`, `samsungosp.com`, `samsungcloud.com`, `samsungiotcloud.com`, `samsungconsent.com`. The TV is a member of groups 3 and 9. While group 9 is disabled nothing changes.
3. TV put back in group 3. YouTube video and a Prime episode then played with the old restrictions. Playback only needed the allowed names.

Left out on purpose, because blocklists flag them as tracking: `atlas.samsung.com`, `samsungacr.com` (what you watch), `samsungads.com`, `samsungcloudsolution.net`. The other six are not on StevenBlack or HaGeZi, but not being listed is no proof that they carry no telemetry.

## If it happens again

1. Pi-hole UI, Groups: **enable `TV-extra-samsung`**, power-cycle the TV, open YouTube and Prime. Disable it again afterwards.
2. If that does not help, read the denied names for the TV while you open the apps (the live list, see below) and add the missing ones to group 3.
3. If the TV is silent in the query log, it is not a Pi problem: unplug it for 30 s and check Network Status on the TV (the DNS must be the Pi).
4. Last resort for a test: move the TV's client from group 3 to `Default` in Clients, then put it back.

Not applied: allow regexes for `googleapis.com`, `google.com`, `cloudfront.net`, `a2z.com`, `prime-video.amazon.dev`, `akamaized.net`. They look like the right fix if group 9 is not enough, but they open more than the "YouTube and Prime only" idea.

## Reading the query log during a test

`pihole-FTL.db` is written every 15 minutes (`database.DBinterval` 900), so it lags the live list. For the last minutes use the live API in the container: `docker exec pihole pihole api "queries?length=3000"` and filter by the TV's client. A denied name has status `REGEX`.

## The history database looked frozen, it was not

During the test the newest row in `pihole-FTL.db` was 23:59:28, 13 minutes old. FTL keeps queries in memory and writes them every 900 s, aligned to the clock (:00, :15, :30, :45). The database file integrity check was `ok`, the WAL file was touched at 00:15:00, and the disk had plenty of space. The docs said 300 s; the value was raised to 900 on 26 Nov for the undervoltage work ([01-undervoltage.md](01-undervoltage.md)). Nothing to fix. A `pihole reloaddns` does not break the writes.
