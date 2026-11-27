# prices (price tracker)

Runs the private `price-tracker` project (Kabum SSD and HDD prices) on the Pi. The code and the
data are NOT in this repo: they live in the owner's private `price-tracker` repo and in
`~/prices` on the Pi (`app/` holds the code, `app/data/prices.db`, `app/out/changes.html` and the
secret `app/config.local.toml`). Only the compose file is mirrored here.

- Page: http://prices.lan (the proxy serves `~/prices/app/out/` read-only).
- Alerts: ntfy topic `<base>-prices`, see [11-notifications.md](../../11-notifications.md).
