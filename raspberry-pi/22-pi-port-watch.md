# When the Pi is cut off: port watch, laptop outage log, self-reset

Written 2026-12-21 after a morning outage.

## What happened

From about 05:18 to 08:56 the Pi could not ping the router, or anything past it. Its cable link stayed up the whole time. Wi-Fi devices still had internet, but nothing could reach the Pi, so every `.lan` name and page failed and the Tailscale app showed "DNS unavailable" (its `.lan` lookups go to the Pi). A router restart at 08:55 fixed it.

What made it slow to understand:

- **netq on the Pi** only saw "router down" (the `lan` incident) and could not tell whether the router stopped answering or the Pi's own USB network chip (Pi 3 B) stopped working.
- **The laptop** only logged "netq not reachable; probably away from home" and went quiet.
- **No alert arrived.** ntfy runs on the Pi. The laptop's svcwatch did try the ntfy.sh fallback, but the laptop's only DNS server is Pi-hole and the router blocks plain DNS to the internet, so every send failed with "Temporary failure in name resolution". Fixed in svcwatch (private repo): the fallback now resolves through DNS over HTTPS by IP, with a cached address list.

## 1. The Pi records its own port (netq)

Every minute netq stores one `port` sample for `eth0` (`NETQ_PORT_IFACE`): link (carrier), whether the router answers ARP, and packets in, packets out and errors since the previous minute. Reading `/sys/class/net` and `/proc/net/arp` works from the container because it uses the host network.

A `lan` incident on the page now adds one line, for example: "Pi port: link up; router silent to ARP 200 of 218 min; 40 packets in, 9000 out. almost nothing arrived on the Pi's port. Pi reset its port at 05:22, which did not help". `/api/summary` has `port` (the last sample) and `eth_heal` (below).

## 2. The laptop logs what still works (netprobe)

While the Pi answers, netprobe remembers the home router (address and MAC) and the Pi's address in its state file. When the heartbeat fails **and** the laptop is on that same router, it takes one sample a minute (about 3 s, no data cost):

| Check | How |
| --- | --- |
| router, Pi, internet | 2 s of pings to the gateway, the Pi and 1.1.1.1 |
| web | TCP connect to 1.1.1.1:443 |
| DNS through the router | one A query to the gateway |
| Pi web port, Pi-hole | TCP connect to the Pi's port 80, one query to the Pi for the netq name |

Each sample gets a diagnosis (`pi_cut_off`: Wi-Fi and internet work, the Pi does not answer; `router_down`, `router_hung`, `pi_web_down`, `pihole_down`, `netq_down`), logged when it changes. Samples go to `~/.local/state/pi-ops/netprobe.outage.json` (last 12 h). Away from home nothing changes: no samples, no messages.

When the Pi answers again, the laptop sends the log to netq (`POST /api/laptop/outage`, same token as the heartbeat; stored as `lap_reach` samples) and, for an outage of 3 minutes or more, one ntfy message such as "The Pi was unreachable for 3 h 38 min. 05:18-08:56, seen from the laptop on home Wi-Fi: mostly Wi-Fi and internet work, but the Pi does not answer". The incidents table on net.lan shows these as their own rows. If netq does not have the endpoint yet (HTTP 404), the log stays on the laptop for up to 3 days.

The live alert during an outage is svcwatch's generic ntfy.sh message ("Home notifications are down"); the detail arrives when the Pi is back.

## 3. The Pi resets its port (eth-heal)

A root timer on the Pi host, every minute ([pi/eth-heal](pi/eth-heal)): ping the router through `eth0`. If it has been silent for 3 minutes **with the link up**, reset the port once (`ip link set eth0 down`, 5 s, `up`; NetworkManager brings the address back) and record whether the router answered within a minute. At most once every 30 minutes and 6 times a day. With the link down (cable out, router off) it does nothing, since a reset cannot help.

This answers the open question of the 21 Dec outage: if a reset brings the router back, the Pi's port was the problem; if not, it was the router. Resets show in the incident line on net.lan and in `journalctl -u eth-heal`.

It writes its state to `/var/lib/eth-heal/state.json` and a copy to `~/netq/data/eth-heal.json`, which netq shows as `eth_heal` in `/api/summary`. svcwatch checks `eth_heal.last_check` (10 minutes).

Install or update on the Pi (needs sudo; prints each step and does a dry run first):

    scp -r pi/eth-heal pi:eth-heal && ssh -t pi 'cd ~/eth-heal && sudo bash install.sh'

Undo: `sudo systemctl disable --now eth-heal.timer; sudo rm /etc/systemd/system/eth-heal.* /usr/local/sbin/eth-heal.py`.

## If it happens again

1. From a device on Wi-Fi: does the router (192.168.0.1) answer a ping? Does the Pi?
2. Afterwards: net.lan incidents (Pi side with the port line, laptop side as its own row), `journalctl -u eth-heal` on the Pi, and the laptop's `~/.local/state/pi-ops/netprobe.log`.
3. Repeated router hangs point to the router; repeated "reset fixed it" points to the Pi's network chip (a USB Ethernet adapter or a powered hub would be the next step).
