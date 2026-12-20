# Agent rules for this repo

**This repository is PUBLIC on GitHub.** Treat every file and every commit as published.

- Never commit personal or device details: MAC addresses, public or private network layout beyond what the docs need, IP addresses of personal machines, usernames, hostnames, serial numbers, tokens, passwords, password hashes, DNS logs, browsing history, work-specific domains.
- Details of the owner's own devices (inventories, drive health readings, partition layouts and contents, what runs on the laptop and how much it writes) go to the private `~/Code/devices` repo, not here. Here only what is generic and useful to anyone, such as a fix for a model of adapter.
- Device-specific or personal projects (for example the Jellyfin media server) do not belong here. They live in their own private repos under `~/Code`.
- The `.lan` web front (home.lan cards, devices.lan page, served icons, the nginx proxy config) and the scripts that add `.lan` names moved to the private `~/Code/home-lan` repo on 2026-12-19. New cards, `.lan` names and proxy blocks go there, never back here.
- Do not copy code or notes from private repos into this one without the owner's explicit approval for that specific content.
- Before every commit, scan the staged diff for the items above. If unsure, ask.
- Make small conventional commits, one topic per commit. Do not push without explicit permission each time.
- Do not commit the owner's untracked or modified files outside the area you were asked to work on.

## Every new service goes in the service watcher

Since 2026-12-20 a service watcher (svcwatch, in the owner's private `~/Code/home-lan` repo, `docs/svcwatch.md`) checks every service on the Pi and the laptop and alerts when one stops working. **Every new service, from any project, must be added to its list** (`svcwatch/services.toml` there), with a check that shows it doing its job (a freshness time, a timer's result), not only that it runs. That repo is private: put nothing from it here beyond this rule.

## New services on the owner's laptop and the heat gate

The owner's laptop overheats, so a "heat gate" (in the owner's private `~/Code/laptop-guard` repo, see its `docs/heat-gate.md`) starts services one at a time when the CPU is calm and shows everything the laptop runs. **Every new service that runs on the laptop (container, user service or timer) must be added to the gate's `heat-gate/config.toml`.**

- **Ask the owner as an important decision** whether the gate should start it (`control = true`, and the service's own restart policy must be `no` so nothing else starts it at boot) or only show it (`control = false`). Do not choose silently, and do not skip it.
- Already there: the `pi-netprobe` and `pi-backup` timers (shown only) and the NetAlertX container (started by the gate).
- That repo is private: put nothing from it into this one beyond this rule, and do not edit it without the owner asking for that change.
