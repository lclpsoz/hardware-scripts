# Power supply tests: generic supply against the official one

Written 2026-11-26, when the official Raspberry Pi supply arrived. Run the same sequence on the generic supply first, as the baseline, and again after the swap. Background: [01-undervoltage.md](01-undervoltage.md). Limits to lift after it passes: [04-resource-limits.md](04-resource-limits.md).

## What the tests are based on

The Pi is the house DNS server, so a voltage drop that corrupts the SD card or crashes it takes the whole network's name lookups with it. Its jobs are:

- **Pi-hole and dnsproxy** answer every DNS query in the house, with encrypted upstream DNS.
- **Small containers** run all the time: the proxy, ntfy, alerts, steps, netq, focus and Beszel.
- **Bursts** come from `docker exec` healthchecks, the nightly jobs (Pi-hole at midnight, `dpkg-db-backup` at 03:30), the laptop backup pulling data over the network, and SD writes.

On the generic supply, one busy core at 600 MHz is enough for undervoltage. The Pi also has 11-14 events a day with nothing busy. So each test loads one part of the power path:

- the CPU;
- the SD card;
- the USB-attached Ethernet chip (the LAN9514 draws more when it moves data);
- DNS, the real job.

The last test loads all of them at once. Each load test stops at the first undervoltage. That way the generic supply only takes a few short events, and "seconds until the first event" can be compared between supplies.

## The sequence

| # | Test | What it simulates | Pass on the new supply |
| --- | --- | --- | --- |
| 0 | Snapshot (start and end) | Records the governor, clock, temperature and `get_throttled`, plus event counts this boot, in the last 24 h and in the first 10 min after boot | `0x0` right after a fresh boot; 0 events in the first 10 min of the boot |
| 1 | `idle`, 10 min, counts events | A normal quiet period | 0 events |
| 2 | `cpu1` to `cpu4`, 60 s each, 30 s rest | Bursts: healthchecks, Pi-hole at midnight, `apt`. Stops at the first step that fails | All 4 steps pass at 600 MHz |
| 3 | `sd`, 60 s | SD card current: direct-I/O write and read-back of 64 MB chunks (deleted afterwards) | Pass; write speed the same as or higher than on the generic supply |
| 4 | `net-rx`, 60 s | The Ethernet chip receiving at full speed (laptop sends zeros with `nc`) | Pass; about 11 MB/s (100 Mbit) |
| 5 | `net-tx`, 60 s | The Ethernet chip sending, like the laptop backup | Pass; about 11 MB/s |
| 6 | `dns`, 60 s | Pi-hole's real job: 12 queries a second from the laptop (70% cached, 30% forwarded upstream). Measures answers, timeouts and latency | Pass; 0 timeouts; p95 latency no worse than before |
| 7 | `busy`, 60 s | A bad minute: 2 cores, SD writes, network receive and DNS all at once | Pass; 0 DNS timeouts |
| 8 | Full speed (official only, after 1-7 pass) | Tests 2 and 7 again at 1200 MHz (`ondemand` governor) | All pass; temperature below 80 °C; `get_throttled` gains no new bits |
| 9 | 48 h soak (official only) | Normal life, counted by the flight recorder | 0 events (generic: 11-14 a day) |

Tests 1-7 take about 25 minutes. Load runs at `nice 19`, so Pi-hole keeps priority over it. A lower priority does not lower the current.

## How to run

### Before each run

- **The laptop backup must not be running** (`journalctl --user -u pi-backup.service`). The script's precheck refuses to start during `apt`, `dpkg`, compression or a high load.
- **Expect ntfy undervoltage alerts** while it runs on the generic supply.
- **Optional, at the Pi:** watch the red LED. It goes off or flickers when the input is too low. If you have a multimeter, measure GPIO pin 2 or 4 (5 V) against pin 6 (GND) during `cpu4` and `busy`. A good supply stays at 4.9-5.1 V.

### A. Baseline on the generic supply (now)

```bash
bash raspberry-pi/scripts/psu-test.sh generic
```

### B. Swap the supply

1. Pick a quiet moment: **DNS is down for the house** from the shutdown until Pi-hole is back, about 2-3 minutes.
2. Shut down cleanly. Never pull the plug on a running Pi, because that is exactly the SD corruption risk: `ssh -t pi sudo poweroff`.
3. Wait until the green LED has stopped blinking. Then unplug the generic supply.
4. Plug the official supply into a **wall outlet** or a strip without heavy appliances. Note its model and rating (5.1 V, 2.5 A); do not write down its serial.
5. Leave the Pi alone for 10 minutes after boot, so the snapshot's "first 10 min of boot" count is clean. The generic supply had 2 events in that window at the last boot.

### C. Same sequence on the official supply

```bash
bash raspberry-pi/scripts/psu-test.sh official
```

### D. Full speed (only if C passed)

This needs root, so the owner runs the first command:

```bash
ssh -t pi 'sudo systemctl stop cpupower-powersave.service && echo ondemand | sudo tee /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor'
bash raspberry-pi/scripts/psu-test.sh official-1200 cpu,busy
```

`stop` rather than `disable`, so a reboot returns to 600 MHz. If it passes, continue with step 3 of [04-resource-limits.md](04-resource-limits.md#order-to-lift-them-once-the-supply-is-fixed). If it fails, go back with `ssh -t pi sudo systemctl start cpupower-powersave.service`.

### E. 48 h soak

Add the daily counts to [data/undervoltage-daily-counts.csv](data/undervoltage-daily-counts.csv), as for the earlier days. After that, lift the other limits one at a time, in the order of [04-resource-limits.md](04-resource-limits.md).

### Knobs

`IDLE_S`, `STEP_S`, `TEST_S`, `REST_S` and `DNS_QPS` in the environment change the durations and the DNS rate. A subset of the tests can be given as a second argument, for example `psu-test.sh official sd,busy`. Keep `DNS_QPS` at 15 or below: Pi-hole's limit is 1000 queries a minute per client. Every run is saved to `data/power-supply-tests/DATE-LABEL.csv`.

## Reading a result line

`result` is either `pass` or `UNDERVOLTAGE`. The other fields:

| Field | Meaning |
| --- | --- |
| `first_uv_s` | Seconds of load before the first event |
| `uv_s` | How long the flag stayed on, including after the load stopped |
| `journal_events` | Cross-check against the kernel log |
| `peak_mhz`, `max_temp_c` | Clock and temperature reached |
| `cpu_busy_pct` | Confirms the load really ran |
| `sd_write_mb`, `eth_rx_mb`, `eth_tx_mb` | Data moved in the test, so speeds can be compared |
| `DNS` lines | Answers, timeouts, `SERVFAIL` and p50/p95/max latency from the laptop |

## Results

| Test | Generic (26 Nov) | Official (26 Nov, 14:35) | Official at 1200 MHz |
| --- | --- | --- | --- |
| Events first 10 min of boot | 2 (boot 20 Nov) | 0 (boot 14:15) | |
| Events last 24 h before the test | 14 (17 after the run) | 0 (since boot) | |
| idle 10 min | pass, 0 events | pass, 0 events | |
| cpu1 / cpu2 / cpu3 / cpu4 | **cpu1 failed after 33 s** (event lasted 6 s); 2-4 not run | **all pass**, 62 °C max at 4 cores | **all pass**, 0 events; 59 / 68 / 77 / **83 °C**; the firmware capped the clock for heat during cpu4 (`0x20000`) |
| sd (MB written) | **failed after 5 s**, 65 MB written | pass, 578 MB written and 576 MB read in 60 s | |
| net-rx / net-tx (MB) | pass both: 665 MB in, 632 MB out in 60 s (about 11 MB/s, the full 100 Mbit), max 52 °C (rerun at 14:05) | pass both: 653 MB in, 650 MB out | |
| dns (timeouts, p95) | pass, 0 of 684 timed out, p50 3.0 ms, p95 48 ms | pass, 0 of 684 timed out, p50 3.0 ms, p95 49 ms | |
| busy (timeouts, p95) | **failed after 2 s**; DNS 0 timeouts, p95 47 ms | pass, 0 events; DNS 1 of 684 timed out, p50 78 ms, p95 207 ms (CPU contention at 600 MHz, see below) | pass, 0 events, 79 °C; DNS 1 timeout, p50 96 ms, p95 250 ms |
| 48 h soak, events a day | 11-14 | | |

**Verdict on 26 Nov:** the official supply fixes the undervoltage. `get_throttled` stayed `0x0` through every test, including 4 cores and the combined `busy` minute, where the generic supply failed after 2-33 s.

**DNS during `busy`:** latency rose to a p50 of 78 ms with one timeout. No undervoltage came with it, so this is not a power problem. At 600 MHz the CPU is shared with 2 busy cores, SD I/O and 100 Mbit of network interrupts. Run `busy` again at 1200 MHz (step D) to see whether that clears it. The generic supply's `busy` DNS numbers (p95 47 ms) don't compare, because its load stopped after 2 s while the DNS queries kept going.

**Full speed (step D), 26 Nov 15:07:** no undervoltage at 1200 MHz either, with 4 cores or with everything at once. Heat is now the limit. With 4 cores at 1200 MHz the SoC reached 83 °C, and the firmware capped the ARM clock: `get_throttled` went to `0x20000` ("frequency capping has occurred", bit 17). That cap is a heat flag, not an undervoltage flag. The Pi's real load is a few percent, so this only matters for long full-load runs. A small heatsink would give headroom.

**DNS during `busy` is not the CPU:** latency did not improve at 1200 MHz (p50 96 ms against 78 ms). The likely cause is that `busy` fills the 100 Mbit link from the laptop with `net-rx`, and the DNS queries come from the same laptop. They then queue behind the bulk transfer. Not tested separately yet: `dns` together with `net-rx` would confirm it.
