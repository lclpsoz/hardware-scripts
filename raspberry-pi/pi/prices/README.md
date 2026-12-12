# prices (price tracker)

Runs the private `price-tracker` project (Kabum SSD, HDD, pen drive, monitor and speaker prices; only products sold and delivered by Kabum) on the Pi. The code and the
data are NOT in this repo: they live in the owner's private `price-tracker` repo and in
`~/prices` on the Pi (`app/` holds the code, `app/data/prices.db`, the pages in `app/out/` (index.html, one per family, changes.html, alerts.html), `app/data/rules.json` (alert rules) and the
secret `app/config.local.toml`). Only the compose file is mirrored here.

- Page: http://prices.lan (the proxy serves `~/prices/app/out/` read-only, and forwards `/api/` to the alert-rules API the container runs on 127.0.0.1:8094).
- Alerts: ntfy topic `<base>-prices`, see [11-notifications.md](../../11-notifications.md).
