# TV apps "network error" after a power cycle (2026-11-29/30)

**Symptom:** the Samsung TV's YouTube app said *erro de rede* and Prime Video opened on a sign-in QR code, right after the TV was power-cycled. Jellyfin on the same TV worked. A few hours earlier all three worked.

**Cause (updated 2026-12-01, see [the clock section](#the-real-cause-the-tv-loses-trust-in-its-clock-2026-12-01)):** the TV sometimes drops into a state where it no longer trusts its clock, and only Samsung's own time server gets it out of that state. That server is blocked for the TV, so the apps fail until it gets through. The first guess below (cold-start names missing from the allow-list) was close but not the cause: moving the TV to `Default` fixed it because that also let the time server through.

**First guess (2026-11-30, superseded):** the TV sits in the Pi-hole group `YouTubeAndPrimeOnly` (deny-all regex plus allow regexes, see [02-pihole.md](02-pihole.md)). Warm apps only needed the allowed names. A cold start also asks for names the allow-list never had, and those were denied. Nothing in the rules changed.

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

0. Check the sign first: the TV asks for `time.samsungcloudsolution.com` twice every 12 s and never stops (see [the clock section](#how-to-tell-the-two-states-apart)). If so, it is the clock. Since 2026-12-01 the Pi answers it, so this should no longer happen; if it does, step 1 fixes it in seconds, and **no power cycle is needed** (on 1 Dec, 22 s of the group sufficed).
1. Pi-hole UI, Groups: **enable `TV-extra-samsung`**, wait until the TV's time query is answered (or 30 s), disable it again. Open YouTube and Prime.
2. If that does not help, read the denied names for the TV while you open the apps (the live list, see below) and add the missing ones to group 3.
3. If the TV is silent in the query log, it is not a Pi problem: unplug it for 30 s and check Network Status on the TV (the DNS must be the Pi).
4. Last resort for a test: move the TV's client from group 3 to `Default` in Clients, then put it back.

Not applied: allow regexes for `googleapis.com`, `google.com`, `cloudfront.net`, `a2z.com`, `prime-video.amazon.dev`, `akamaized.net`. They look like the right fix if group 9 is not enough, but they open more than the "YouTube and Prime only" idea.

## Reading the query log during a test

`pihole-FTL.db` is written every 15 minutes (`database.DBinterval` 900), so it lags the live list. For the last minutes use the live API in the container: `docker exec pihole pihole api "queries?length=3000"` and filter by the TV's client. A denied name has status `REGEX`.

## The history database looked frozen, it was not

During the test the newest row in `pihole-FTL.db` was 23:59:28, 13 minutes old. FTL keeps queries in memory and writes them every 900 s, aligned to the clock (:00, :15, :30, :45). The database file integrity check was `ok`, the WAL file was touched at 00:15:00, and the disk had plenty of space. The docs said 300 s; the value was raised to 900 on 26 Nov for the undervoltage work ([01-undervoltage.md](01-undervoltage.md)). Nothing to fix. A `pihole reloaddns` does not break the writes.

## The real cause: the TV loses trust in its clock (2026-12-01)

**Symptom on 1 Dec:** the TV showed timing problems, YouTube and Prime failed and Jellyfin behaved oddly. The owner enabled `TV-extra-samsung` for a moment and everything came back.

**What that moment was:** FTL's log shows the group switched on at **19:18:10** and off at **19:18:32**: 22 seconds. In that window the TV got answers for the six Samsung domains of regex 19. It also asked for names that stayed blocked (`lcprd1.samsungcloudsolution.net`, `www.gstatic.com`, `www.google.com`, `www.googleapis.com`). The one answer that mattered came at **19:18:21**: `time.samsungcloudsolution.com`. The TV had asked for it every few seconds since it was switched on at 19:15:45 and **never asked again after that answer**. Nine seconds later (19:18:30) YouTube video started loading, and Prime opened at 19:26.

### Samsung's time server

- `time.samsungcloudsolution.com` → CNAME `time.trafficmanager.net` → an Azure host (`stsprdopenapi...cloudapp.azure.com`).
- It is **plain HTTP**: `GET http://time.samsungcloudsolution.com/openapi/timesync?client=TimeAgent/1.0` returns 16 bytes, the current Unix time in milliseconds as a little-endian 64-bit number, twice. HTTPS does not answer. No signature, nothing else.
- It is part of `samsungcloudsolution.com`, which regex 19 allows. That is why enabling the group fixed the clock.

### `pool.ntp.org` is not enough

`pool.ntp.org` has been allowed for the TV since 2026-11-20 ([CHANGES](CHANGES.md)). NTP to it works from this network (tested from the laptop on 1 Dec: `pool.ntp.org` and `0.pool.ntp.org` both answered). The TV resolves it once in almost every session, including every broken one: on 1 Dec it resolved at 19:15:46, a second after start. It still kept asking Samsung for the time. The TV's own clock logic only accepts Samsung's server. The TV has no setting to choose a different time server. **So letting other time servers through is already done, and it does not help.**

### How to tell the two states apart

The TV's time requests have the same shape every time; only the DNS log is needed to read them.

| State | Pattern of `time.samsungcloudsolution.com` (A queries) | Apps |
| --- | --- | --- |
| **Healthy** | At power-on a burst of A and AAAA queries, then **one** retry every 12 s; it gives up after about 1 min 50 s (16 queries in all). Standby wake-ups: 6 queries in 1 min, then silence | Work, although the time query was never answered |
| **Clock not trusted** | **Two** retries every 12 s (pairs 0.0-0.1 s apart), forever: ~10-12 per minute while on, also in standby wake-ups | YouTube network error, Prime sign-in QR, Jellyfin odd. Ends only when the time query gets an answer |

A power cycle does **not** leave the second state: on 29 Nov the TV was power-cycled and still broken ([above](#what-the-pi-hole-log-showed)), and from 30 Nov 22:32 to 1 Dec 19:18 it stayed broken through four sessions and 11 standby wake-ups.

### Every episode in the Pi-hole history (11 Nov to 1 Dec)

| Episode | Broken from | How it started | Fixed | How it was fixed |
| --- | --- | --- | --- | --- |
| 1 | 22 Nov 18:12 | 3.5 min after power-on, a second start-up burst | 22 Nov 19:52:33 | By accident: Pi-hole answered *everything* for the TV for about 2 min (19:52:30-19:54), as if it were a `Default` client. Cause unknown |
| 2 | 29 Nov 21:34 | Mid-session | 30 Nov 00:06 | TV moved to `Default` for the test in this doc |
| 3 | 30 Nov 22:32 | Mid-session | 1 Dec 19:18:21 | `TV-extra-samsung` enabled for 22 s |
| (no episode) | | | 26 Nov 21:04 | Another accidental opening: the TV changed address (.3 to .4) and Pi-hole treated the new address as `Default` until it matched the MAC, for ~10 min. The time query was answered then |

Episode 3 covered every use of the TV after it started: 30 Nov 22:51 and 23:24, 1 Dec 09:24, 10:45 and 19:15.

**What starts it:** in episodes 2 and 3 the TV had been on and fine for hours (healthy pattern, apps working) when it suddenly re-ran its whole Samsung start-up sequence in the middle of the session: push service (`gld.push.samsungosp.com`), the `osb-*.samsungqbe.com` hub services, SmartThings, the EULA and `play.samsungcloud.com`. It looks like Smart Hub restarting. The two-loop time retry starts at the same second. Before that, the TV had been asking `cdn.samsungcloudsolution.com` many times (179 times in 6 min on 29 Nov), which may be what makes the hub give up and restart. That part is a guess: the DNS log cannot show the reason.

**Before 20 Nov** (both time names blocked) the TV asked about 270 times a minute for the whole session, every session, yet video still loaded in most sessions (`googlevideo.com` lookups). So a clock that never syncs is not enough to break the apps by itself; the trigger is the restart above. After it the TV marks its clock as unreliable and wants Samsung's server.

**Limits of this analysis:** it comes from DNS only. The Pi cannot see the TV's HTTP or NTP traffic or the clock it shows. That the apps fail *because* of the clock is inferred from the timing (the fix is always the moment the time query is answered, and the TLS checks in streaming apps fail with a wrong clock). It is not proven that the time answer alone is enough: every recovery so far also let other Samsung names through.

## Deployed 2026-12-01 20:04: the Pi answers the TV's clock request (option 1)

The owner chose option 1. What is running now:

- **Proxy:** a server block for `time.samsungcloudsolution.com` in `~/proxy/nginx.conf` answers with the Pi's time through an njs script (`~/proxy/njs/samsung-time.js`, mirrored in `pi/proxy/`). Its requests are logged (`docker logs proxy`), the rest of the proxy stays unlogged. Backups: `nginx.conf.bak-samsungtime`, `docker-compose.yml.bak-samsungtime`.
- **Pi-hole local record:** `time.samsungcloudsolution.com` is `192.168.0.250` in `dns.hosts`.
- **Groups split:** the old `TV-extra-samsung` (id 9, still **disabled**) lost the time server: its regex 19 now lists only `cdn`, `cdnstg`, `noticecdn` and `oempprd` under `samsungcloudsolution.com` (the only ones the TV has ever asked for; Pi-hole's regex has no "except" option) plus the five other Samsung domains. New group **`TV-time-samsung`** (id 12, **enabled**) holds one exact allow (id 20) for `time.samsungcloudsolution.com`. The TV client is in groups 3, 9 and 12. The allow is needed because the TV's `.*` deny would otherwise block the local record too.
- **Checked from the laptop:** `dig` returns `192.168.0.250` and the HTTP reply has the right bytes (clock matches). **Not yet checked with the TV itself:** at the next TV start look for its request in `docker logs proxy` and for its time queries stopping after the first answer. If it asks for another path, or the pairs every 12 s continue, enable group 9 as before and tell me.
- **Undo:** `docker exec pihole cp /etc/pihole/gravity.db.bak-before-tvtime /etc/pihole/gravity.db` (restores the groups, losing later Pi-hole UI changes), remove the DNS record, restore the two proxy backups, `cd ~/proxy && docker compose up -d`, `pihole reloadlists`.

The steps below are what was done.

## Options considered (original proposal)

1. **Recommended: the Pi answers Samsung's time requests itself.** A Pi-hole local DNS record points `time.samsungcloudsolution.com` to the Pi. The proxy nginx (port 80) answers that name with the same 16-byte reply, built from the Pi's clock (synced by timesyncd). The TV gets its time on every start and never reaches Samsung. The two-loop state should clear itself within seconds, or never start, and the time-query noise in the log disappears. The njs module is already in the proxy image (`nginx:stable-alpine`); a throwaway container on the Pi (port 18080, removed after) returned the exact same byte layout as Samsung's server. Side effect: every device on the LAN that asks for that name gets the Pi; it answers with the correct time anyway. Risk: a firmware update could change the URL or move it to HTTPS; the proxy log and the TV's queries would show it, and things would just fall back to today's behaviour.
2. **Simple: allow only `time.samsungcloudsolution.com`** (exact allow, group 3). One rule, nothing to maintain. The TV then talks to Samsung's Azure server on every start: Samsung sees the home's public address and when the TV is on, but no content. This was the first proposal in [02-pihole.md](02-pihole.md#3-the-tv-retries-blocked-time-servers-about-a-third-of-all-queries), later set aside in favour of `pool.ntp.org` only.
3. **TV side: Clock Mode Manual** (Settings → General → System Manager → Time → Clock). Might stop the TV caring about network time. Untested; the clock drifts and has to be set by hand after a power cut. Not recommended as the main fix.
4. **Not needed:** more NTP servers (already allowed and working), or a watchdog that opens group 9 when the two-loop pattern shows (option 1 or 2 makes it pointless).

### Steps for option 1

On the Pi:

1. `~/proxy/njs/samsung-time.js`:

   ```js
   // Answers Samsung TVs' clock request (GET /openapi/timesync) like
   // time.samsungcloudsolution.com: Unix time in ms, int64 little-endian, twice.
   function timesync(r) {
       var ms = Date.now();
       var b = Buffer.alloc(16);
       b.writeUIntLE(ms, 0, 6);   // ms fits in 6 bytes until the year 10889
       b.writeUIntLE(ms, 8, 6);
       r.headersOut['Content-Type'] = 'application/octet-stream';
       r.headersOut['Cache-Control'] = 'no-cache';
       r.return(200, b);
   }
   export default { timesync };
   ```

2. `~/proxy/docker-compose.yml`: add the volume `- ./njs:/etc/nginx/njs:ro`.
3. `~/proxy/nginx.conf`: `load_module modules/ngx_http_js_module.so;` at the top (outside `http`), `js_import samsungtime from /etc/nginx/njs/samsung-time.js;` inside `http`, and a server block:

   ```nginx
   server {
       listen 80;
       listen [::]:80;
       server_name time.samsungcloudsolution.com;
       access_log /dev/stdout;   # to see the TV's requests in docker logs proxy
       location / { js_content samsungtime.timesync; }
   }
   ```

4. `cd ~/proxy && docker compose up -d` (recreates the proxy: the `.lan` pages are gone for a few seconds).
5. Pi-hole: add `192.168.0.250 time.samsungcloudsolution.com` to the local DNS records (`dns.hosts`), add an exact allow for `time.samsungcloudsolution.com` in group 3 (so the TV's `.*` deny does not hide the local record), `pihole reloadlists`.
6. Check from the laptop: `dig @192.168.0.250 time.samsungcloudsolution.com +short` prints `192.168.0.250`, and `curl -s 'http://time.samsungcloudsolution.com/openapi/timesync?client=TimeAgent/1.0' | od -An -tx1` prints 16 bytes. At the next TV start: `docker logs proxy` shows the TV's request (path and user agent), and the TV's time queries stop after the first answer.

Undo: remove the record and the allow entry (`pihole reloadlists`), remove the server block, `js_import` and `load_module` lines and the volume, `docker compose up -d`.

## Result 2026-12-02: the TV asks over HTTPS, the local answer fails

The deploy of 1 Dec did not fix the TV. On 2 Dec the TV was still in the two-loop pattern, and the proxy had logged no request from it. A capture on the Pi (`tcpdump -ni any host <TV> and not port 53`) showed the TV connecting to the Pi on **port 443** (four attempts at start-up, then two every 12 s, the rhythm of the retries). The proxy listens on 80 only, so each attempt got an instant reset. The TV never tried port 80.

- **Local answer: dropped.** Serving 443 needs a certificate for `time.samsungcloudsolution.com` that the TV trusts, and a TV cannot be given a custom CA. The DNS record was removed from `dns.hosts` (config backup `pihole.toml.bak-tvtime-dns` in the container); the real server answers again. Group 12 (`TV-time-samsung`, one exact allow) stays enabled and is the whole fix. The njs script and the proxy block stay in place, unused.
- **Cannot be watched from the Pi:** the TV's traffic to Samsung goes straight to the router, and it is HTTPS anyway.
- **Parked idea:** a self-signed certificate on 443 in case the TV does not check it (see [PENDING](PENDING.md)).

## YouTube icons shown as Chinese-looking characters (2026-12-02)

After the reboot the YouTube app drew wrong characters where the button icons belong. Clearing the cache, resetting and reinstalling the app, and the language settings did not help. The reinstall itself needed the Samsung store names (`store.` and `sap-img.samsungcloudcdn.com`, `osb-apps-v2.samsungqbe.com`, a cloudfront name); those were allowed in a temporary group and removed after.

The fix was one allow: **`www.gstatic.com`** (exact, group 3). The Pi had denied it for the TV all along; it serves the app's static files, which is where the icons come from. Found by trying a wide set of Google names first (`gstatic.com`, `googleusercontent.com`, `www.googleapis.com`, `fonts.googleapis.com`, `www.google.com`) and then only `www.gstatic.com`, which was enough. Not needed: the other four. Caveat: the app may have cached the fixed look, so this proves the allow is sufficient, not that nothing else would also work.
