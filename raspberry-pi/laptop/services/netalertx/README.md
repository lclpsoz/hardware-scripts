# NetAlertX on the laptop

Moved from the Pi on **2026-11-26** to take its RAM (134 MB of 900) and its scan bursts off a Pi that has undervoltage trouble ([../../../01-undervoltage.md](../../../01-undervoltage.md)). Same image as before (v26.10.28), same data.

## What changed

| | Pi before | Laptop now |
| --- | --- | --- |
| Where | `~/netalertx` on the Pi | this folder, `docker compose up -d` |
| Data | volume `netalertx_netalertx_data` | a volume with the same name, copied from the Pi |
| Scans | `--interface=eth0` | `--interface=<laptop Wi-Fi or Ethernet name>` in `SCAN_SUBNETS` (Settings page) |
| Notifications | `NTFY_HOST=http://127.0.0.1:2586` | `http://ntfy.lan` |
| Address | `netalertx.lan` proxy to `127.0.0.1:20211` | the Pi proxy forwards `netalertx.lan` to the laptop's address (`proxy_pass` in `~/proxy/nginx.conf` on the Pi; the repo copy shows `<laptop address>`) |
| Limits | 0.25 CPU, 300 MB, 5 min healthcheck (undervoltage workarounds) | 512 MB, default healthcheck |
| Pi alerts | `alerts` checked it | check removed (the laptop sleeps) |
| Start | Docker (`restart: unless-stopped`) | the laptop's **heat gate** starts it when the CPU is calm after boot, so the compose says `restart: "no"`. Add `docker compose up -d` by hand if the gate is off. |

## What to expect

- **Scans only happen while the laptop is awake and on the home network.** When it sleeps, devices keep their last state; on wake the next scan (minutes 3, 13, ... ) catches up. Short absences show as gaps, not as "down" alerts for every device, but the first scan after a long sleep can report devices as down or new.
- `http://netalertx.lan` gives 502 while the laptop is off. The home.lan status dot goes red.
- The laptop needs a fixed address ([../../../07-services.md](../../../07-services.md#fixed-address-for-the-laptop-needed-for-jellyfinlan)). If it changes, edit `proxy_pass` on the Pi and restart the proxy (`cd ~/proxy && docker compose restart proxy`; a plain `nginx -s reload` does not see a file replaced by `sed -i`).
- Moving between Wi-Fi and Ethernet changes the interface name: update `SCAN_SUBNETS`.

## Back to the Pi

The Pi's container and volume are kept, stopped (`restart: no`), with the data as of 2026-11-26 ~00:58.

```bash
# 1. stop it here and export the newer data
docker compose -f raspberry-pi/laptop/services/netalertx/docker-compose.yml stop
docker run --rm -v netalertx_netalertx_data:/data:ro --entrypoint tar jokobsk/netalertx:26.10.28 czf - -C /data . > netalertx-volume.tar.gz
# 2. on the Pi, put the data back (optional, to keep the history made on the laptop), then start
ssh pi 'cd ~/netalertx && docker compose down'   # keeps the volume
ssh pi 'docker run --rm -i -u root -v netalertx_netalertx_data:/data --entrypoint tar jokobsk/netalertx:26.10.28 xzf - -C /data' < netalertx-volume.tar.gz
# 3. fix SCAN_SUBNETS back to --interface=eth0 and NTFY_HOST back to http://127.0.0.1:2586, then
ssh pi 'cd ~/netalertx && docker update --restart=unless-stopped netalertx; docker compose up -d'
# 4. point the proxy back: set proxy_pass to http://127.0.0.1:20211 in ~/proxy/nginx.conf, restart the proxy, re-add the NetAlertX check in alerts.py
```

(A pre-migration copy of the volume is also in `~/netalertx-laptop/export/` on the laptop, outside the repo.)
