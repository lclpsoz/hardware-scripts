# Focus blocking for the work laptop

Added 2026-11-22. Blocks Reddit, Globo (G1 and related), UOL and BBC for the work laptop (192.168.0.9) only, and lets you open any of them for 5, 10 or 30 minutes from **http://focus.lan**.

## Why these sites

From 12 days of Pi-hole queries (11-22 Nov, about 440,000 from the laptop), the biggest non-work traffic was Reddit (about 9,200 lookups, 10 of 11 days, mostly 11:00-18:00), Globo (about 2,100), TikTok (about 7,500, almost all on 12-13 Nov) and BBC (about 700). Numbers are DNS lookups, not page views: header-bidding ads inflate them. UOL was in the request but barely shows in the data (a handful of lookups).

Not blocked, on purpose: TikTok (one-off), Twitter/X and YouTube (links and embeds you may need), WhatsApp and Facebook (WhatsApp Web may be work), Netflix, shopping. Candidates to add are listed at the end.

## How it works

- Pi-hole has one group per site: `focus-reddit`, `focus-globo`, `focus-uol`, `focus-bbc`. Each owns one regex deny rule and is **enabled = blocked**.
- 192.168.0.9 is a client in `Default` (keeps the ad lists) plus the four focus groups. No other device is affected.
- The `focus` container (`~/focus`, port 8095, proxied as `focus.lan`) calls the Pi-hole API to **disable** a site's group for N minutes and enables it again when time is up. The Pi's own "disable blocking" is global, so it can't do this.
- State is kept in `~/focus/data/state.json`, so a restart does not forget an open window. Every open and close is appended to `~/focus/data/log.csv`, so you can later see how often you opened what.
- Fail-safe: the container re-checks Pi-hole every 5 minutes and re-blocks anything whose time ran out, even if a call failed.
- Maximum open time is 120 minutes (`FOCUS_MAX_MINUTES`).

The deny rules (exact text in [pi/focus/setup-groups.sh](pi/focus/setup-groups.sh)) match the domain and all subdomains:

| Group | Domains |
| --- | --- |
| focus-reddit | reddit.com, redd.it, redditmedia.com, redditstatic.com, redditinc.com |
| focus-globo | globo.com, globo.tv, glbimg.com, globoi.com, globovideos.com, the `.globo` TLD |
| focus-uol | uol.com.br, uol.com, bol.com.br, imguol.com, imguol.com.br |
| focus-bbc | bbc.com, bbc.co.uk, bbci.co.uk, bbcimg.co.uk |

## Watching it (alerts)

Added 2026-11-27, after the laptop came back from a reconnect with another address (.2 instead of .9) and Reddit opened. The `alerts` container ([11](11-notifications.md)) runs `check_focus` every 2 minutes and sends to the **Network** topic. Devices are told apart by **MAC, never by IP**.

**Where "known" comes from: NetAlertX.** NetAlertX (on the laptop since 26 Nov) holds every device with its name and group. [laptop/services/netalertx/export-known-devices.sh](laptop/services/netalertx/export-known-devices.sh) copies MAC, name and group (no IPs) to `~/ops-state/known-devices.json` on the Pi; `netprobe` runs it every 30 min while the laptop is on. The alerts container reads that file. Name a new device in NetAlertX and it is known from the next export. The work laptop is the device in NetAlertX group **Work** (`FOCUS_LAPTOP_GROUP`).

- **A new device reached a blocked site.** A device whose MAC is not in NetAlertX got an *answer* (not a block) for a focus domain. One alert per MAC per day. Without the file (laptop never exported) this alert stays off. The work laptop is never reported, because its own block is by MAC (below).
- **The work laptop is not using the Pi's DNS.** Pi-hole has seen no lookup from the laptop's MAC, nor from its Tailscale address (`FOCUS_LAPTOP_IPS`), for 30 min during work hours (weekdays 9-18); after 10 min of that you get one alert, and a "Resolved" message later. It also catches the laptop being on another network.

- **A new Tailscale device uses the Pi's DNS** (added 2026-12-07). Over Tailscale Pi-hole sees an address (100.64.0.0/10) and no MAC, so if the laptop is removed from the tailnet and added again under a new address, its block stops without a sound. Any tailnet address that queried the Pi in the last hour and is neither in `FOCUS_LAPTOP_IPS` nor in `FOCUS_KNOWN` gets one alert, ever, with the commands to fix it. Your other tailnet devices (phone, personal laptop, the Pi) are listed in `FOCUS_KNOWN`; add any new one there.

Optional settings in `~/alerts/config.env` (not in the repo): `FOCUS_LAPTOP_IPS` (the laptop's Tailscale address; it must also be a Pi-hole focus client), `FOCUS_KNOWN` (extra IPs or MACs to ignore, tailnet devices included), `FOCUS_WORK_HOURS`, `FOCUS_SILENT_MIN`. Limits: lookups the router relays arrive as the router (.1) and cannot be told apart; the NetAlertX list is only as fresh as the last export, so a device added while the laptop is off can alert once.

**The block is by MAC too (2026-11-27).** Pi-hole accepts a MAC as a client. The laptop's MAC is a client in `Default` plus the four focus groups, next to the old IP entry, so the rules follow the laptop to any address. This also stops a "fixed" Private Wi-Fi address from mattering to the router: no reservation is needed. If the MAC ever changes (forgetting the network, rotating address, new OS install) the block stops until the new MAC is added: run `FOCUS_CLIENT_MAC=<mac> bash ~/focus/setup-groups.sh`. The IP entry for .9 is stale now (the router gave .9 to a smart bulb); it is harmless.

**Over Tailscale the laptop has no MAC (2026-12-07).** Since Tailscale went on the Pi (6 Dec, [CHANGES](CHANGES.md)) the Pi advertises a route to its own LAN address, and the work laptop (macOS app, which accepts routes by default) sends its DNS to the Pi through the tunnel even at home. Pi-hole then sees the laptop's tailnet address (100.x) with no MAC, so neither the MAC entry nor the .9 entry matched and the focus sites were open from 6 Dec 22:31 until the next morning. The 09:13 alert "The work laptop is not using the Pi's DNS" is what showed it. Fix: the tailnet address is a client too, in `Default` plus the four focus groups (`FOCUS_CLIENT_IP=<tailnet ip> bash ~/focus/setup-groups.sh`). The same address is in `FOCUS_LAPTOP_IPS` for the alerts. A Tailscale address stays the same for as long as the device stays in the tailnet; removing and re-adding the laptop gives it a new one, and the block stops until that one is added (the "new Tailscale device" alert says so).

## Using it

- Open http://focus.lan (also a card on home.lan), press 5, 10 or 30 min next to a site. It shows the time left and a "Block now" button.
- From a script or the phone: `curl -X POST http://focus.lan/api/open -d '{"site":"reddit","minutes":10}'` and `curl -X POST http://focus.lan/api/close -d '{"site":"all"}'`.
- Blocked lookups answer `0.0.0.0`. The reply is cached only for a couple of seconds, so a site works right after you open it. If a page still fails, close and reopen the tab (the browser may hold its own cache).

## Tested (2026-11-22)

With a temporary test client (since removed): the Reddit rule answered `0.0.0.0`, BBC (not in that group) resolved, "open reddit 1 min" made Reddit resolve, "close all" blocked it again, and a 1-minute window of UOL expired by itself and the group was enabled again. The laptop itself was idle at the time, so its first real blocked lookups still have to be seen in the query log.

## Known gaps

1. **The IPv6 path.** The router relays some of the laptop's DNS over IPv6, and Pi-hole then logs it as 192.168.0.1 (shared with phones), so a per-IP rule does not see it. Over the last 3 days about 45% of Reddit and Globo lookups came from .1 (not all of it the laptop). Until that is closed, Reddit may still load when the laptop uses the IPv6 resolver. Fix options, from least to most invasive: (a) on the laptop, ignore the IPv6 DNS from the router (`nmcli connection modify <wifi> ipv6.ignore-auto-dns yes`, then reconnect); (b) turn off the router's IPv6 DNS advertisement (not possible on this router, checked 2026-12-10: do (a) on each device) (see [02](02-pihole.md)); (c) block these names for .1 as well, which would also block them on phones.
2. **The laptop's address (solved by MAC on 2026-11-27).** The rule was tied to 192.168.0.9 only. **This happened on 2026-11-27:** after a reconnect the router gave the laptop .2 and Reddit opened (same MAC, so "Private Wi-Fi address: Fixed" is on and the MAC is stable on this network). If the router hands the laptop another address, the rules stop applying. Reserve .9 for the laptop's MAC in the router (the laptop uses a private, random MAC per network, so reserve the one it uses at home).
3. **Away from home** the laptop asks the Pi only for `.lan` names (Tailscale split DNS), so nothing is blocked.
4. **DNS-over-HTTPS in the browser** would bypass all of it. Keep it off on the work laptop.

## Undo

- Remove the whole thing: `cd ~/focus && docker compose down`, then in Pi-hole delete the four `focus-*` groups, the four regex rules with comment `focus-*`, and the client 192.168.0.9 (`docker exec pihole pihole reloadlists` afterwards). Remove the `focus.lan` block from `~/proxy/nginx.conf` (backup `nginx.conf.bak-focus`) and the name from `dns.hosts`.
- Open everything for good: disable the four groups in Pi-hole → Groups.
- Add a site: add an entry to `RX` in [pi/focus/setup-groups.sh](pi/focus/setup-groups.sh), run it on the Pi, and add the site name to `FOCUS_SITES` in the compose file.

## Candidate sites to add (ask first)

TikTok, Twitter/X (`twitter.com`, `x.com`, `twimg.com`, `t.co`), YouTube, Netflix, Mercado Livre, Temu, OLX, Wikipedia/Medium/NPR-style reading. These were seen in small amounts and some may be work.
