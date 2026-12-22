# Second ntfy server on the laptop

Built 2026-12-21, after the outage in [22](22-pi-port-watch.md): for 3.5 h the Pi was cut off from the network, and no alert could reach the phone. The laptop still had internet and every sender kept running, but all of them sent only to the Pi's ntfy, and the phone reached that server by the name `ntfy.lan`, which only the Pi can resolve.

```
sender ──► Pi ntfy (ntfy.lan) ──────────────────────► phone: topic on the Pi server   (normal day)
   │ fails
   └─────► laptop ntfy (port 2586) ── Tailscale ────► phone: same topic on the laptop server
```

## How it works

- **One container on the laptop** ([laptop/services/ntfy/](laptop/services/ntfy/)), same version and settings as the Pi's: no login (the secret topics are the lock), 24 h cache, about 15 MB of RAM. It listens on port 2586 on every address: localhost for the laptop's senders, the home network for the Pi's, and the tailnet for the phone.
- **Senders try the Pi first** and only post to the laptop server when that fails. On a normal day the laptop server gets nothing, so the phone never sees a message twice.
- **The phone reaches it by the laptop's Tailscale address**, with no name lookup, so it works without the Pi, at home and away. This needs the phone's Tailscale to be on. Turn on Always-on VPN ([tailscale-remote-access 06](../../tailscale-remote-access/docs/06-phones.md)).
- **Only the main topics are subscribed on the phone:** the base topic ("Pi (laptop)") and `-network` ("Network (laptop)"), plus private projects' own topics (each sends its own link). Backup, prices and steps messages stay on the Pi server only. Their senders run on the Pi, and they can wait.

## What uses it

| Sender | Where | Setting |
| --- | --- | --- |
| `notify` in [laptop/lib/common.sh](laptop/lib/common.sh) (netprobe outage summary, weak Wi-Fi, backup, watchdog) | laptop | `NTFY_URL2=http://127.0.0.1:2586` in `~/.config/pi-ops/config` |
| svcwatch, both copies (private repo) | laptop, Pi | `NTFY_URL2` in each host's svcwatch config, added by its deploy script |
| Private projects (their own repos) | laptop, Pi | `NTFY_URL2`, set by their own deploy commands |

Not changed, on purpose: the Pi's `alerts`, `steps` and `prices` containers send only to the Pi's server, the one next to them. If only the Pi's ntfy container dies, svcwatch reports it through the laptop server.

svcwatch also sends its heartbeat to both servers and reads the other copy's from either, so the two copies keep seeing each other while one server is down. The ntfy.sh "Home notifications are down" message now goes out only when **both** home servers are down.

## Set up

```bash
cd raspberry-pi/laptop/services/ntfy && docker compose up -d      # start the server
curl -s http://127.0.0.1:2586/v1/health                            # {"healthy":true,...}
echo 'NTFY_URL2=http://127.0.0.1:2586' >> ~/.config/pi-ops/config  # laptop senders
bash raspberry-pi/scripts/laptop-ntfy-subscribe.sh                 # phone: tap each message, then Subscribe
```

The subscribe script sends a message to each main topic on the Pi server, with an `ntfy://<laptop Tailscale address>:2586/<topic>?secure=false` link. The ntfy app keeps the port: it builds the server address from the link's host and port.

## Test

Stop nothing. Send to an unreachable first server and check that the message arrives from the laptop:

```bash
SERVICE=fallback-test bash -c '. raspberry-pi/laptop/lib/common.sh; NTFY_URL=http://127.0.0.1:1; notify "Fallback test" "From the laptop ntfy" 2'
```

The log line `notify: http://127.0.0.1:1: URLError; sent through the fallback server ...` shows the path. The phone should show it under "Pi (laptop)".

## Limits

- **Icons** come from `ntfy.lan`, so messages from the laptop server show no icon while the Pi is down. The text still arrives.
- **Tap actions** that open `.lan` pages also need the Pi.
- **The phone keeps one more connection open** for the laptop server: a small battery cost.
- **Pi up, Pi-hole down:** senders reach the Pi's ntfy by address, so messages go there. The phone can't resolve `ntfy.lan` until Pi-hole is back, and then fetches them from the cache.
- **Laptop and Pi both down** (power cut): nothing at home can send. See the redundancy review's dead-man's switch idea.
