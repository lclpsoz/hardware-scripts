# Services and their .lan names

Set up 2026-11-20. Every service on the Pi now has a short name. Open **http://home.lan** for a page with links to all of them and a live status dot for each.

| Name | Opens | Real port on 192.168.0.250 |
| --- | --- | --- |
| [home.lan](http://home.lan) (also `pi.lan`) | Links page | 80 (proxy) |
| [pihole.lan](http://pihole.lan) | Pi-hole admin (redirects to `/admin/`) | 8080 (HTTPS: 8443) |
| [netalertx.lan](http://netalertx.lan) | NetAlertX. **Runs on the laptop since 2026-11-26**: the Pi proxy forwards to it, so the page is down (502) when the laptop is off or away ([laptop/services/netalertx/](laptop/services/netalertx/README.md)) | 20211 (API: 20212) on the laptop |
| [beszel.lan](http://beszel.lan) | Beszel | 8090 |
| [power.lan](http://power.lan) | Undervoltage history (`uv-web`) | 8099 |
| [net.lan](http://net.lan) | Internet quality ([08-internet-quality.md](08-internet-quality.md)) | 8098, localhost only |
| [ntfy.lan](http://ntfy.lan) | Push notifications server ([11-notifications.md](11-notifications.md)) | 2586, localhost only |
| [steps.lan](http://steps.lan) | Sitting reminders: timer, snooze, daily stats and settings ([12-sedentary-reminders.md](12-sedentary-reminders.md)) | 8097, LAN |
| [devices.lan](http://devices.lan) | Phones and the watch: battery periods and drain rates, what the phone was doing, Wi-Fi ([16-devices-page.md](16-devices-page.md)) | static page, reads the steps API |
| [focus.lan](http://focus.lan) | Open a blocked site on the work laptop for a few minutes ([15-focus-blocking.md](15-focus-blocking.md)) | 8095, LAN |
| [prices.lan](http://prices.lan) | Kabum SSD, HDD, pen drive, monitor and speaker prices (only products sold and delivered by Kabum): an overview, one page per family with filters, compare and trends, recent changes, and alert rules made from a filter. The `prices` container fetches one catalog every 60-90 minutes in turn (about 6 h for all 5) and serves the alert-rules API on 127.0.0.1:8094 (`/api/`); the proxy serves its pages ([pi/prices/](pi/prices/README.md)) | 80 (proxy), the container has no port |
| [jellyfin.lan:8096](http://jellyfin.lan:8096) | Jellyfin media server. It runs on the main laptop, not the Pi: Pi-hole only gives the name (a DNS record pointing at the laptop), so video goes straight from the laptop to the player and never through the Pi. Needs the port in the address. Shows the Jellyfin icon on home.lan. Dead when the laptop or the container is off | 8096 on the laptop |
| [qbit.lan:8080](http://qbit.lan:8080) | qBittorrent Web UI. It runs on the main laptop, not the Pi: like `jellyfin.lan`, Pi-hole only gives the name. Asks for a password; reachable at home and over Tailscale | 8080 on the laptop, LAN and tailnet |
| [heat.lan:8790](http://heat.lan:8790) | Temperature, power and what runs on the main laptop. Same idea as `jellyfin.lan`. Anyone may look; a change needs a login (since 2026-12-12): over Tailscale or on the laptop the Linux password, from the home network a separate passcode (plain HTTP there). The live numbers also show on devices.lan's Main laptop card, which replaced the home.lan card | 8790 on the laptop, LAN (view only) and tailnet |
| [watch.lan:8794](http://watch.lan:8794) | Page watcher: fetches public pages on a schedule and keeps their HTML, with a small page to add pages and run one now. No password, so only public pages. It runs on the main laptop, not the Pi: Pi-hole only gives the name (like `jellyfin.lan`) | 8794 on the laptop, LAN and tailnet |
| `router.lan` | The ISP router (192.168.0.1) | 80 on the router |

Old addresses keep working: `http://192.168.0.250/admin` and `http://pi.hole/admin` still reach Pi-hole.

## How it works

```
browser ── http://beszel.lan ──► DNS: Pi-hole local record → 192.168.0.250
        ── HTTP, Host: beszel.lan ──► nginx proxy on :80 ──► 127.0.0.1:8090 (Beszel)
```

- **DNS:** Pi-hole's local DNS records (`dns.hosts`) map each name to the Pi. They appear in the Pi-hole UI under Local DNS, DNS Records, and you can edit them there. `.lan` is also Pi-hole's default local domain (`dns.domain.name = lan`), so unknown `.lan` names are answered locally and never sent to the internet.
- **Proxy:** a small nginx container (`~/proxy`, 2 MiB of RAM) owns port 80 and routes by host name. Files are in [pi/proxy/](pi/proxy/). It writes no access log, to spare the SD card.
- **Pi-hole's own web server moved to 8080 and 8443**, through `FTLCONF_webserver_port` in `~/pihole/docker-compose.yml`. Port 443 on the Pi is now closed. That is deliberate: browsers that try HTTPS first get an immediate refusal and fall back to HTTP, instead of showing a certificate warning.

## Tips

- If the browser searches instead of opening the name, type the full address once (`http://home.lan/`), then bookmark it or add it to the phone's home screen.
- Names only work on devices that use Pi-hole for DNS. A VPN, a work DNS setting or mobile data won't resolve them; use the IP and port from the table instead.
- `router.lan` resolves, but some ISP routers reject unknown host names, so the links page opens the router by IP.

## Laptop address for netalertx.lan

The proxy forwards `netalertx.lan` to NetAlertX on the laptop, but the laptop's address is not kept in this public repo. `nginx.conf` includes `/etc/nginx/local/netalertx.conf`, which exists only on the Pi in `~/proxy/local/` (template: [pi/proxy/local/netalertx.conf.example](pi/proxy/local/netalertx.conf.example)). Create it before deploying a new `nginx.conf` or `docker-compose.yml`, or the proxy fails its config test.

## Add a service

1. Add a `server { server_name new.lan; location / { proxy_pass http://127.0.0.1:PORT; } }` block to [pi/proxy/nginx.conf](pi/proxy/nginx.conf), and a card to [pi/proxy/www/index.html](pi/proxy/www/index.html).
2. Copy both to the Pi (`scp raspberry-pi/pi/proxy/nginx.conf pi:proxy/`), then reload without downtime: `ssh pi 'docker exec proxy nginx -t && docker exec proxy nginx -s reload'`.
3. Add the name in Pi-hole (UI, Local DNS), or:
   `docker exec pihole pihole-FTL --config dns.hosts '[..., "192.168.0.250 new.lan"]'`. Repeat the whole list, because the command replaces it.

## Undo

```bash
cd ~/proxy && docker compose down                      # frees port 80
cd ~/pihole && cp docker-compose.yml.bak-2026-11-20 docker-compose.yml && docker compose up -d   # Pi-hole back on 80/443
docker exec pihole pihole-FTL --config dns.hosts '[]'  # remove the names
```

## Fixed address for the laptop (needed for jellyfin.lan)

`jellyfin.lan` is a Pi-hole record pointing at the laptop, so the laptop must always have the same address. The ZTE router cannot reserve addresses (no reservation page), so the laptop has a static one (`<laptop address>`, set on the laptop itself), outside the router's DHCP pool so it never collides with a lease.

1. Pick an address outside the pool, on the same subnet.
2. On the laptop, per connection profile (find names with `nmcli con show`): `nmcli con mod "<profile>" ipv4.method manual ipv4.addresses <ADDRESS>/24 ipv4.gateway <ROUTER> ipv4.dns <PI> && nmcli con up "<profile>"`. Do it for the Wi-Fi and the Ethernet profile.
3. Put the address in Pi-hole's `dns.hosts` for `jellyfin.lan` (`docker exec pihole pihole-FTL --config dns.hosts ...`). The repo mirror shows `<laptop address>` instead of the real one.
4. Undo: `nmcli con mod "<profile>" ipv4.method auto ipv4.addresses "" ipv4.gateway "" ipv4.dns "" && nmcli con up "<profile>"`.

Notes:
- The setting belongs to the profile, so any Ethernet port on the same router works.
- With the same address on Wi-Fi and Ethernet, use only one at a time: two interfaces claiming one address cause drops. Turn Wi-Fi off when the cable is in, or give each its own address.
- The speed checks and backups are not affected: the laptop only calls out to the Pi.
- NetAlertX shows the laptop as a new device at its new address, and Pi-hole statistics split between the old and new address.

## HTTPS for the `.lan` names

**Now:** the `.lan` names use plain HTTP on port 80. Pi-hole also serves HTTPS itself on 8443 (`https://192.168.0.250:8443/admin`), with a certificate it created for itself. Browsers warn about it because nothing trusts the certificate yet.

**What HTTPS would protect:** the Pi-hole admin password and session, sent over Wi-Fi or Ethernet. On a home network the risk is small (someone on your Wi-Fi sniffing traffic), but the Pi-hole password also unlocks DNS control.

| Option | Warning in browsers? | Effort | Notes |
| --- | --- | --- | --- |
| A. Use Pi-hole's own `:8443` | Yes, until you trust its CA (`tls_ca.crt` in `~/pihole/etc-pihole/`) on each device | None | Works today. The name must match the certificate, so use the address or name it was made for. |
| B. nginx serves HTTPS for all `.lan` names, with a small local CA | No, once the CA is installed on each device | Medium: make a CA and one certificate, add `listen 443 ssl` blocks, install the CA on laptops and phones | One CA covers every service, including NetAlertX and net.lan. |
| C. A real certificate (Let's Encrypt) | No | Needs a public domain name you own (about 10 USD a year) and a DNS-based challenge; `.lan` names cannot get one | Clean, but the most moving parts. |
| D. Tailscale's certificates | No | Comes with the Tailscale idea in [06-ideas.md](06-ideas.md) | Real, trusted certificates for the Pi's `*.ts.net` name, no CA to install. Works for remote access too. |

**Downsides of any of them:**

- **Trust installation** on every device (A and B). Android and Chrome honor a user-installed CA; Firefox on desktop has its own store; on iPhones the CA needs an extra "full trust" switch. Some apps ignore user CAs.
- **Certificates expire.** A local CA can last 10 years, but the server certificate should be renewed every year or two, which is one more chore.
- **Scripts and bookmarks** that use `http://pihole.lan` need updating, unless HTTP stays open next to HTTPS.
- **A bit more CPU** on every new connection. On this Pi it is a few tens of milliseconds, not noticeable.
- **A mistake can lock you out of the UI**, though the Pi-hole admin is always still reachable on `http://192.168.0.250:8080/admin` while that port stays open.

**Suggestion:** B, because one local CA covers everything and keeps the names. If you plan to use Tailscale anyway, D is simpler and cleaner. Waiting on your choice ([PENDING.md](PENDING.md)).
