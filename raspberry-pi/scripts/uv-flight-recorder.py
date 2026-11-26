#!/usr/bin/env python3
"""uv-flight-recorder: record what the Pi was doing in the 60 s BEFORE each
undervoltage event.

Installed with scripts/apply-root-changes.sh. See ../01-undervoltage.md, "Better observability".

Why: the existing uv-snapshot service runs `top` after the kernel logs the
event, so it sees the moment after the drop. Short bursts that caused the drop
(a docker exec, a gzip, a Python plugin start) are often over by then.

How: once a second it reads a handful of small kernel files (no subprocesses):
  - /sys/class/hwmon/hwmon*/in0_lcrit_alarm   undervoltage flag (rpi_volt hwmon)
  - /proc/stat                                 total and per-core CPU use
  - /sys/fs/cgroup/system.slice/*/cpu.stat     CPU time per service/container
  - cpufreq and thermal_zone0                  clock and temperature
  - /proc/diskstats (mmcblk0), /proc/net/dev   SD card writes and eth0 packets per second (v2, 24 Nov)
  - /sys/fs/cgroup/system.slice/*/io.stat      bytes written per service/container (v2, every 5th second since v2.1)
It keeps the last 90 samples in memory. When the flag goes 0 -> 1 it waits 10 s
more, then appends one JSON line per event to /var/log/uv-flight/events.jsonl
and prints a one-line summary to the journal.

Cost (estimate, verify after install): about 1% of one core at 600 MHz and
10-15 MB of RAM. Nothing is written to the SD card between events.
"""
import glob
import json
import os
import time
from collections import deque
from datetime import datetime

INTERVAL = 1.0
WR_EVERY = 5        # per-container write bytes are read every 5th second (v2.1, to save CPU)
KEEP = 90           # samples kept in RAM
BEFORE = 60         # seconds of history saved per event
AFTER = 10          # seconds recorded after the event starts
OUT_DIR = "/var/log/uv-flight"
OUT = os.path.join(OUT_DIR, "events.jsonl")


def find_alarm():
    for d in glob.glob("/sys/class/hwmon/hwmon*"):
        try:
            if open(os.path.join(d, "name")).read().strip() == "rpi_volt":
                return os.path.join(d, "in0_lcrit_alarm")
        except OSError:
            pass
    raise SystemExit("rpi_volt hwmon not found")


def read_int(path, default=0):
    try:
        with open(path) as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return default


def cpu_times():
    """Return {cpu_name: (busy, total)} from /proc/stat."""
    out = {}
    with open("/proc/stat") as f:
        for line in f:
            if not line.startswith("cpu"):
                break
            parts = line.split()
            vals = list(map(int, parts[1:9]))
            idle = vals[3] + vals[4]  # idle + iowait
            out[parts[0]] = (sum(vals) - idle, sum(vals))
    return out


_paths = {}


def cached_glob(pattern, max_age=30.0):
    """glob() is the most expensive part of a sample at 600 MHz: repeat it only every 30 s."""
    now = time.monotonic()
    hit = _paths.get(pattern)
    if hit is None or now - hit[0] > max_age:
        hit = _paths[pattern] = (now, glob.glob(pattern))
    return hit[1]


def cgroup_usage():
    """Return {cgroup_name: usage_usec} for services and containers."""
    out = {}
    for path in cached_glob("/sys/fs/cgroup/system.slice/*/cpu.stat"):
        name = path.split("/")[-2]
        try:
            with open(path) as f:
                for line in f:
                    if line.startswith("usage_usec"):
                        out[name] = int(line.split()[1])
                        break
        except OSError:
            pass
    return out


_names = {}


def pretty(cg):
    """docker-<id>.scope -> container name (needs read access to /var/lib/docker)."""
    if not cg.startswith("docker-"):
        return cg
    if cg not in _names:
        cid = cg[len("docker-"):].split(".")[0]
        try:
            with open(f"/var/lib/docker/containers/{cid}/config.v2.json") as f:
                _names[cg] = "container:" + json.load(f)["Name"].lstrip("/")
        except (OSError, ValueError, KeyError):
            _names[cg] = "container:" + cid[:12]
    return _names[cg]


def io_counters():
    """SD card and eth0 counters: sectors/requests written, packets and bytes rx/tx."""
    out = {"wsect": 0, "wreq": 0, "rxp": 0, "txp": 0, "rxb": 0, "txb": 0}
    try:
        with open("/proc/diskstats") as f:
            for line in f:
                p = line.split()
                if len(p) > 9 and p[2] == "mmcblk0":
                    out["wreq"], out["wsect"] = int(p[7]), int(p[9])
                    break
        with open("/proc/net/dev") as f:
            for line in f:
                if line.strip().startswith("eth0:"):
                    p = line.split(":")[1].split()
                    out.update(rxb=int(p[0]), rxp=int(p[1]), txb=int(p[8]), txp=int(p[9]))
                    break
    except (OSError, ValueError, IndexError):
        pass
    return out


def cgroup_writes():
    """Return {cgroup_name: bytes written} (io.stat wbytes, summed over devices)."""
    out = {}
    for path in cached_glob("/sys/fs/cgroup/system.slice/*/io.stat"):
        name = path.split("/")[-2]
        try:
            with open(path) as f:
                out[name] = sum(int(tok[7:]) for line in f for tok in line.split()
                                if tok.startswith("wbytes="))
        except (OSError, ValueError):
            pass
    return out


_tick = 0


def sample(prev):
    global _tick
    _tick += 1
    now_cpu, now_cg = cpu_times(), cgroup_usage()
    now_io = io_counters()
    read_wr = prev is None or _tick % WR_EVERY == 0
    now_wr = cgroup_writes() if read_wr else prev[3]
    s = {"t": time.time(),
         "uv": read_int(ALARM),
         "mhz": read_int("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq") // 1000,
         "temp": read_int("/sys/class/thermal/thermal_zone0/temp") / 1000}
    if prev:
        p_cpu, p_cg, p_io, p_wr = prev
        busy = {}
        for k, (b, t) in now_cpu.items():
            pb, pt = p_cpu.get(k, (b, t))
            busy[k] = round(100 * (b - pb) / (t - pt), 1) if t > pt else 0.0
        s["cpu"] = busy.get("cpu", 0.0)
        s["cores"] = [busy[k] for k in sorted(busy) if k != "cpu"]
        s["cg_ms"] = {k: (v - p_cg[k]) // 1000 for k, v in now_cg.items()
                      if k in p_cg and v - p_cg[k] >= 20000}  # >= 20 ms in this second
        s["sd_wkb"] = round((now_io["wsect"] - p_io["wsect"]) / 2, 1)   # 512-byte sectors -> KiB
        s["sd_wreq"] = now_io["wreq"] - p_io["wreq"]
        s["rx_pk"] = now_io["rxp"] - p_io["rxp"]
        s["tx_pk"] = now_io["txp"] - p_io["txp"]
        s["net_kb"] = round(((now_io["rxb"] - p_io["rxb"]) + (now_io["txb"] - p_io["txb"])) / 1024, 1)
        # Only on the seconds when io.stat was read: the delta then covers WR_EVERY seconds.
        s["wr_b"] = ({k: v - p_wr[k] for k, v in now_wr.items()
                      if k in p_wr and v - p_wr[k] >= 4096} if read_wr else {})
    return s, (now_cpu, now_cg, now_io, now_wr)


def summarize(samples, event_t):
    before = [s for s in samples if event_t - BEFORE <= s["t"] < event_t and "cpu" in s]
    last10 = [s for s in before if s["t"] >= event_t - 10]
    totals = {}
    for s in last10:
        for k, v in s.get("cg_ms", {}).items():
            totals[k] = totals.get(k, 0) + v
    top = sorted(totals.items(), key=lambda kv: -kv[1])[:4]
    peak = max((s["cpu"] for s in last10), default=0.0)
    peak_core = max((max(s["cores"]) for s in last10 if s.get("cores")), default=0.0)
    # Classify by the busiest single core: on this supply one busy core at
    # 600 MHz was enough to trigger events (see 01-undervoltage.md).
    kind = "idle" if peak_core < 30 else ("light" if peak_core < 70 else "load")
    # v2: for events with no CPU cause, say what else moved in the last 10 s.
    wr_tot = {}
    for s in last10:
        for k, v in s.get("wr_b", {}).items():
            wr_tot[k] = wr_tot.get(k, 0) + v
    sd_peak = max((s.get("sd_wkb", 0) for s in last10), default=0)
    sd_sum = round(sum(s.get("sd_wkb", 0) for s in last10), 1)
    pk_peak = max((s.get("rx_pk", 0) + s.get("tx_pk", 0) for s in last10), default=0)
    # Thresholds from a 2-minute sample on 26 Nov: median second has 0 KiB written,
    # peaks to 372 KiB; eth0 about 13 packets/s with peaks near 110-200.
    cause = []
    if sd_peak >= 100:
        cause.append("sd_write")
    if pk_peak >= 150:
        cause.append("net_burst")
    return {
        "event": datetime.fromtimestamp(event_t).astimezone().isoformat(timespec="seconds"),
        "class": kind,
        "prev10s_cpu_avg": round(sum(s["cpu"] for s in last10) / max(len(last10), 1), 1),
        "prev10s_cpu_peak": peak,
        "prev10s_busiest_core_peak": peak_core,
        "prev10s_top_cpu_ms": [[pretty(k), v] for k, v in top],
        "prev10s_sd_write_kb": sd_sum,
        "prev10s_sd_write_peak_kb_s": sd_peak,
        "prev10s_net_pk_peak_s": pk_peak,
        "prev10s_top_writers_b": [[pretty(k), v] for k, v in sorted(wr_tot.items(), key=lambda kv: -kv[1])[:3]],
        "nearby": cause or ["none"],
        "mhz": before[-1]["mhz"] if before else None,
        "temp_c": before[-1]["temp"] if before else None,
        "samples": [{k: v for k, v in s.items() if k not in ("cg_ms", "wr_b")} |
                    {"top": [[pretty(k), v] for k, v in
                             sorted(s.get("cg_ms", {}).items(), key=lambda kv: -kv[1])[:3]]}
                    for s in samples if s["t"] >= event_t - BEFORE],
    }


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    ring, state, last_uv, pending = deque(maxlen=KEEP), None, 0, None
    while True:
        start = time.monotonic()
        s, state = sample(state)
        ring.append(s)
        if s["uv"] and not last_uv and pending is None:
            pending = s["t"]                      # rising edge: wait AFTER seconds
        last_uv = s["uv"]
        if pending is not None and s["t"] - pending >= AFTER:
            rec = summarize(list(ring), pending)
            with open(OUT, "a") as f:
                f.write(json.dumps(rec) + "\n")
            print(f"UV event {rec['event']} class={rec['class']} "
                  f"cpu_avg={rec['prev10s_cpu_avg']}% peak_core={rec['prev10s_busiest_core_peak']}% "
                  f"top={rec['prev10s_top_cpu_ms']} sd_kb={rec['prev10s_sd_write_kb']} "
                  f"sd_peak={rec['prev10s_sd_write_peak_kb_s']} net_pk_peak={rec['prev10s_net_pk_peak_s']} "
                  f"nearby={rec['nearby']}", flush=True)
            pending = None
        time.sleep(max(0.0, INTERVAL - (time.monotonic() - start)))


ALARM = find_alarm()

if __name__ == "__main__":
    main()
