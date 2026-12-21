#!/usr/bin/env python3
"""netprobe: the laptop half of the speed test that the Pi asks for. Docs: raspberry-pi/13-laptop-netprobe.md

Run once a minute by pi-netprobe.timer (through run.sh). Each run:
  1. sends a heartbeat to netq on the Pi (POST /api/laptop/poll): is the laptop up, how long since boot,
     how long it was suspended, which network it is on, how much it is moving, whether qBittorrent runs;
  2. if the Pi's answer says "run a test", runs a full speed test and posts the result with its context.

Away from home net.lan does not resolve, the heartbeat fails quietly, and the Pi sees a gap.

Output protocol (read by run.sh): lines "LOG<TAB>text" and "NOTIFY<TAB>title<TAB>message<TAB>prio<TAB>tags".
Standard library only. Configuration comes from environment variables set by run.sh.
"""
import http.client
import json
import os
import re
import signal
import socket
import ssl
import statistics
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

NETQ_URL = os.environ.get("NETQ_URL", "http://net.lan").rstrip("/")
TOKEN = os.environ.get("NETQ_TOKEN", "")
QBIT_URL = os.environ.get("QBIT_URL", "").rstrip("/")
STATE_DIR = os.environ.get("PI_OPS_STATE", os.path.expanduser("~/.local/state/pi-ops"))
STATE_FILE = os.path.join(STATE_DIR, "netprobe.hb.json")
OUTAGE_FILE = os.path.join(STATE_DIR, "netprobe.outage.json")   # samples taken while the Pi was cut off
OUTAGE_KEEP = 720            # samples (one a minute: 12 h); older ones are dropped
OUTAGE_MAX_AGE = 3 * 86400   # a log the Pi never accepted is dropped after this
INTERNET_HOST = "1.1.1.1"
SPEED_HOST = "speed.cloudflare.com"
UA = "netprobe/1.0 (home network quality, laptop side)"
MAX_BETWEEN_S = 150          # a heartbeat older than this means the laptop was gone (off, asleep or away)
DOWN_REQUEST = 99_000_000    # Cloudflare's maximum per request is just under 100 MB (100 MB gets a 403)
# Download sources. Cloudflare rate-limits by IP address after a few GB (HTTP 429 with Retry-After of about
# 45 minutes, and the Pi's own tests share that limit), so downloads come from Google's download servers by
# default (a 150 MB file, fetched with Range, no limit seen) and Cloudflare is the fallback.
SOURCES = {
    "google": {"host": "dl.google.com", "path": "/linux/direct/google-chrome-stable_current_amd64.deb", "headers": {"Range": "bytes=0-"}},
    "cloudflare": {"host": SPEED_HOST, "path": f"/__down?bytes={DOWN_REQUEST}", "headers": {}},
    # Added 2026-12-01 (close to Brazil; 4 streams gave ~430 Mbps, same range as the other two). Tried and left
    # out: Hetzner and OVH (Europe, latency-bound at 35-47 Mbps on one stream), Vultr Sao Paulo (HTTP 503 at any
    # parallelism after a first burst).
    "microsoft": {"host": "download.microsoft.com", "path": "/download/2/0/E/20E90413-712F-438C-988E-FDAA79A8AC3D/dotnetfx35.exe", "headers": {"Range": "bytes=0-"}},
}
# "auto" (the default) takes the next source in this order on every test, so results from different providers
# can be compared; the fallbacks after a failure follow the same order.
ROTATION = ["google", "cloudflare", "microsoft"]
DEFAULT_RETRY_AFTER_S = 3000
UP_REQUEST = 10_000_000


def out(kind, *parts):
    print(kind + "\t" + "\t".join(str(p).replace("\t", " ").replace("\n", " ") for p in parts), flush=True)


def log(msg):
    out("LOG", msg)


def read(path, default=None):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(state):
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f)
    os.replace(tmp, STATE_FILE)


# --------------------------------------------------------------------------- what the laptop looks like

def default_route():
    """(gateway, interface) of the default route, or (None, None)."""
    try:
        txt = subprocess.run(["ip", "-4", "route", "show", "default"], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return None, None
    m = re.search(r"default via (\S+) dev (\S+)", txt)
    return (m.group(1), m.group(2)) if m else (None, None)


def iface_bytes(iface):
    try:
        return (int(read(f"/sys/class/net/{iface}/statistics/rx_bytes")), int(read(f"/sys/class/net/{iface}/statistics/tx_bytes")))
    except (TypeError, ValueError):
        return None


def wireless_counters(iface):
    """retry and missed-beacon counters from /proc/net/wireless (cumulative)."""
    for line in (read("/proc/net/wireless", "") or "").splitlines():
        if line.strip().startswith(iface + ":"):
            f = line.split(":", 1)[1].split()
            try:
                return {"retry": int(f[7]), "beacon": int(f[9])}
            except (IndexError, ValueError):
                return {}
    return {}


def ethernet_counters(iface):
    c = {}
    for name in ("rx_errors", "rx_dropped", "rx_crc_errors", "tx_errors", "tx_dropped", "collisions"):
        v = read(f"/sys/class/net/{iface}/statistics/{name}")
        if v is not None and v.isdigit():
            c[name] = int(v)
    return c


def link_info(iface):
    """Kind of link and its health. No SSID, MAC or address: only what explains a speed result."""
    if not iface:
        return {"type": "none"}
    if os.path.isdir(f"/sys/class/net/{iface}/wireless") or os.path.isdir(f"/sys/class/net/{iface}/phy80211"):
        info = {"type": "wifi"}
        try:
            txt = subprocess.run(["iwconfig", iface], capture_output=True, text=True, timeout=3).stdout
        except (OSError, subprocess.SubprocessError):
            txt = ""
        m = re.search(r"Frequency[:=]([\d.]+) GHz", txt)
        if m:
            ghz = float(m.group(1))
            info["band"] = "2.4" if ghz < 3 else "5" if ghz < 5.9 else "6"
        m = re.search(r"Signal level=(-?\d+) dBm", txt)
        if m:
            info["signal_dbm"] = int(m.group(1))
        m = re.search(r"Bit Rate[:=]\s*([\d.]+) Mb/s", txt)
        if m:
            info["rate_mbps"] = int(float(m.group(1)))
        return info
    info = {"type": "ethernet"}
    speed = read(f"/sys/class/net/{iface}/speed")
    if speed and speed.lstrip("-").isdigit() and int(speed) > 0:
        info["speed_mbps"] = int(speed)
    duplex = read(f"/sys/class/net/{iface}/duplex")
    if duplex:
        info["duplex"] = duplex
    return info


def qbit_running():
    for pid in os.listdir("/proc"):
        if pid.isdigit() and (read(f"/proc/{pid}/comm", "") or "").startswith("qbittorrent"):
            return True
    return False


def qbit_rates(running):
    """qBittorrent's own transfer rates in Mbps through its Web API, if that is enabled. None if not."""
    if not running:
        return None
    for base in ([QBIT_URL] if QBIT_URL else []) + ["http://127.0.0.1:8080"]:
        try:
            with urllib.request.urlopen(base + "/api/v2/transfer/info", timeout=1) as r:
                j = json.loads(r.read())
            return {"dl_mbps": round(j.get("dl_info_speed", 0) * 8 / 1e6, 1), "ul_mbps": round(j.get("up_info_speed", 0) * 8 / 1e6, 1)}
        except (OSError, ValueError):
            continue
    return None


def on_battery():
    try:
        for name in os.listdir("/sys/class/power_supply"):
            if (read(f"/sys/class/power_supply/{name}/type") == "Mains"):
                return read(f"/sys/class/power_supply/{name}/online") == "0"
    except OSError:
        pass
    return False


# --------------------------------------------------------------------------- talking to the Pi

def post(path, body, timeout=8):
    req = urllib.request.Request(NETQ_URL + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "X-Netq-Token": TOKEN, "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def heartbeat(state):
    now = time.time()
    gateway, iface = default_route()
    boot = time.clock_gettime(time.CLOCK_BOOTTIME)
    suspended = max(0.0, boot - time.clock_gettime(time.CLOCK_MONOTONIC))
    prev = state.get("hb") or {}
    gap = now - prev.get("ts", 0)
    continuous = gap <= MAX_BETWEEN_S and prev.get("boot", 1e18) <= boot and prev.get("iface") == iface
    counters = iface_bytes(iface) if iface else None
    rx = tx = None
    if continuous and counters and prev.get("bytes"):
        dt = max(1.0, now - prev["ts"])
        rx = round(max(0, counters[0] - prev["bytes"][0]) * 8 / dt / 1e6, 2)
        tx = round(max(0, counters[1] - prev["bytes"][1]) * 8 / dt / 1e6, 2)
    running = qbit_running()
    reason = None
    if not gateway:
        reason = "no network"
    elif on_battery():
        reason = "on battery"
    elif not continuous:
        reason = "just reconnected"
    body = {"v": 1, "uptime_s": round(boot), "suspended_s": round(suspended), "iface": iface, "gateway": gateway,
            "link": link_info(iface), "rx_mbps": rx, "tx_mbps": tx, "qbit_running": running,
            "ready": reason is None, "not_ready": reason}
    return body, {"ts": now, "boot": boot, "iface": iface, "bytes": counters}


# --------------------------------------------------------------------------- the speed test

def ping_start(host, count):
    return subprocess.Popen(["ping", "-n", "-c", str(count), "-i", "0.2", "-W", "1", host],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)


def ping_parse(text):
    times = [float(x) for x in re.findall(r"time=([\d.]+) ms", text)]
    m = re.search(r"(\d+) packets transmitted, (\d+) (?:packets )?received", text)
    sent, got = (int(m.group(1)), int(m.group(2))) if m else (len(times), len(times))
    res = {"sent": sent, "loss_pct": round(100 * (sent - got) / sent, 1) if sent else None}
    if times:
        res["ms"] = round(statistics.median(times), 1)
        res["max_ms"] = round(max(times), 1)
        res["jitter_ms"] = round(statistics.mean(abs(a - b) for a, b in zip(times, times[1:])), 1) if len(times) > 1 else 0.0
    return res


def ping_many(targets, secs):
    count = max(3, int(secs / 0.2))
    procs = {name: ping_start(host, count) for name, host in targets.items() if host}
    res = {}
    for name, p in procs.items():
        try:
            res[name] = ping_parse(p.communicate(timeout=secs + 6)[0])
        except subprocess.TimeoutExpired:
            p.kill()
            res[name] = {}
    return res


def transfer_phase(kind, secs, streams, budget_bytes, iface, targets, errors, source="cloudflare", info=None):
    """Run `streams` parallel transfers for up to `secs`, sampling the byte counters every 0.1 s.
    Returns the rate over the steady part (after warm-up), the traffic of everything else on this
    interface during that part, and the latency to `targets` measured while the line was loaded."""
    stop = threading.Event()
    counts = [0] * streams
    ctx = ssl.create_default_context()
    buf = os.urandom(1 << 20)

    src = SOURCES[source]

    def down(i):
        while not stop.is_set():
            try:
                conn = http.client.HTTPSConnection(src["host"], 443, timeout=10, context=ctx)
                conn.request("GET", src["path"], headers=dict(src["headers"], **{"User-Agent": UA}))
                resp = conn.getresponse()
                if resp.status not in (200, 206):
                    errors.append(f"download HTTP {resp.status}")
                    if info is not None and resp.status == 429:
                        try:
                            info["retry_after"] = int(resp.getheader("Retry-After") or DEFAULT_RETRY_AFTER_S)
                        except ValueError:
                            info["retry_after"] = DEFAULT_RETRY_AFTER_S
                    conn.close()
                    return
                while not stop.is_set():
                    chunk = resp.read(262144)
                    if not chunk:
                        break
                    counts[i] += len(chunk)
                conn.close()
            except (OSError, ssl.SSLError, http.client.HTTPException) as exc:
                errors.append("download " + type(exc).__name__)
                return

    def up(i):
        while not stop.is_set():
            try:
                conn = http.client.HTTPSConnection(SPEED_HOST, 443, timeout=10, context=ctx)
                conn.putrequest("POST", "/__up")
                conn.putheader("Content-Length", str(UP_REQUEST))
                conn.putheader("Content-Type", "application/octet-stream")
                conn.putheader("User-Agent", UA)
                conn.endheaders()
                sent = 0
                while sent < UP_REQUEST and not stop.is_set():
                    n = min(len(buf), UP_REQUEST - sent)
                    conn.sock.sendall(memoryview(buf)[:n])
                    counts[i] += n
                    sent += n
                if stop.is_set():
                    conn.close()
                    return
                resp = conn.getresponse()
                resp.read()
                if resp.status != 200:
                    errors.append(f"upload HTTP {resp.status}")
                    if info is not None and resp.status == 429:
                        try:
                            info["retry_after"] = int(resp.getheader("Retry-After") or DEFAULT_RETRY_AFTER_S)
                        except ValueError:
                            info["retry_after"] = DEFAULT_RETRY_AFTER_S
                    return
                conn.close()
            except (OSError, ssl.SSLError, http.client.HTTPException) as exc:
                errors.append("upload " + type(exc).__name__)
                return

    count = int(secs / 0.2)
    pings = {name: ping_start(host, count) for name, host in targets.items() if host}
    threads = [threading.Thread(target=down if kind == "down" else up, args=(i,), daemon=True) for i in range(streams)]
    t0 = time.monotonic()
    for t in threads:
        t.start()
    samples = []                                      # (seconds, payload bytes, iface rx, iface tx)
    while time.monotonic() - t0 < secs:
        total = sum(counts)
        c = iface_bytes(iface) or (0, 0)
        samples.append((time.monotonic() - t0, total, c[0], c[1]))
        if total >= budget_bytes or not any(t.is_alive() for t in threads):
            break
        time.sleep(0.1)
    stop.set()
    for t in threads:
        t.join(timeout=3)
    loaded = {}
    for name, p in pings.items():
        try:
            loaded[name] = ping_parse(p.communicate(timeout=secs + 6)[0])
        except subprocess.TimeoutExpired:
            p.kill()
            loaded[name] = {}
    warm = min(2.0, secs * 0.3)
    steady = [s for s in samples if s[0] >= warm]
    if len(steady) < 5:
        steady = samples
    res = {"loaded": loaded, "mb": round(sum(counts) / 1e6, 1), "streams": streams}
    if len(steady) >= 2 and steady[-1][0] - steady[0][0] >= 1.0:
        dt = steady[-1][0] - steady[0][0]
        payload = (steady[-1][1] - steady[0][1]) * 8 / dt / 1e6
        rx = (steady[-1][2] - steady[0][2]) * 8 / dt / 1e6
        tx = (steady[-1][3] - steady[0][3]) * 8 / dt / 1e6
        res["mbps"] = round(payload, 1)
        # Everything else on the interface: its total minus the test's own bytes (payload plus about 6%
        # for TLS, TCP and IP headers and retransmits; about 3% of the rate comes back the other way as ACKs).
        if kind == "down":
            res["bg_down_mbps"], res["bg_up_mbps"] = round(max(0, rx - payload * 1.06), 1), round(max(0, tx - payload * 0.03), 1)
        else:
            res["bg_up_mbps"], res["bg_down_mbps"] = round(max(0, tx - payload * 1.06), 1), round(max(0, rx - payload * 0.03), 1)
    return res


def speed_test(run, link_before, cooldowns):
    started = time.time()
    gateway, iface = default_route()
    targets = {k: v for k, v in (run.get("ping") or {}).items() if k in ("router", "isp", "cloudflare")}
    targets["router"] = gateway or targets.get("router")
    errors, notes = [], []
    qbit = {"running": qbit_running()}
    api0 = qbit_rates(qbit["running"])

    # 1) idle: latency to the router, the ISP gateway and Cloudflare, and the traffic already there
    b0 = iface_bytes(iface) or (0, 0)
    wl0, eth0 = wireless_counters(iface), ethernet_counters(iface)
    t0 = time.monotonic()
    idle = ping_many(targets, 3)
    dt = max(0.5, time.monotonic() - t0)
    b1 = iface_bytes(iface) or (0, 0)
    pre_down, pre_up = round((b1[0] - b0[0]) * 8 / dt / 1e6, 1), round((b1[1] - b0[1]) * 8 / dt / 1e6, 1)

    budget = int(run.get("max_mb", 200)) * 1_000_000
    streams = int(run.get("streams", 4))
    preferred = run.get("down_source") if run.get("down_source") in SOURCES else "google"
    down, down_source, rate_limited = {}, None, False
    for source in [preferred] + [k for k in ROTATION if k != preferred]:
        if cooldowns.get(source, 0) > time.time():
            notes.append(f"{source} skipped: rate limited until {time.strftime('%H:%M', time.localtime(cooldowns[source]))}")
            continue
        attempt_errors, info = [], {}
        down = transfer_phase("down", float(run.get("down_secs", 8)), streams, budget, iface, targets, attempt_errors, source, info)
        if down.get("mbps") is not None:
            down_source = source
            errors.extend(attempt_errors)
            if source != preferred:
                notes.append(f"download from {source}: {preferred} failed")
            break
        errors.extend(f"{source}: {e}" for e in attempt_errors)
        if "retry_after" in info:
            cooldowns[source] = time.time() + info["retry_after"]
            rate_limited = True
            notes.append(f"{source} rate limited the download for {info['retry_after'] // 60} min")
    down = down or {"loaded": {}}
    api1 = qbit_rates(qbit["running"])
    if cooldowns.get("cloudflare-up", 0) > time.time():
        up = {"loaded": {}}
        notes.append("upload skipped: Cloudflare rate limit")
    else:
        up_info = {}
        up = transfer_phase("up", float(run.get("up_secs", 6)), streams, budget, iface, targets, errors, "cloudflare", up_info)
        if "retry_after" in up_info:
            cooldowns["cloudflare-up"] = time.time() + up_info["retry_after"]
            notes.append(f"Cloudflare rate limited the upload for {up_info['retry_after'] // 60} min")
    api2 = qbit_rates(qbit["running"])

    link = link_info(iface)
    wl1, eth1 = wireless_counters(iface), ethernet_counters(iface)
    if wl0 and wl1:
        link["wifi_retries"] = max(0, wl1.get("retry", 0) - wl0.get("retry", 0))
        link["missed_beacons"] = max(0, wl1.get("beacon", 0) - wl0.get("beacon", 0))
    if eth0 and eth1:
        bad = sum(max(0, eth1[k] - eth0.get(k, 0)) for k in eth1)
        link["errors"] = bad

    # qBittorrent: exact rates when the Web API is on, otherwise only "running"
    apis = [a for a in (api0, api1, api2) if a]
    if apis:
        qbit["api"] = True
        qbit["dl_mbps"] = max(a["dl_mbps"] for a in apis)
        qbit["ul_mbps"] = max(a["ul_mbps"] for a in apis)
    else:
        qbit["api"] = False

    # Was something else using the line? Compare the other traffic with what the test measured.
    bg = {"pre_down_mbps": pre_down, "pre_up_mbps": pre_up,
          "down_phase_up_mbps": down.get("bg_up_mbps"), "down_phase_down_mbps": down.get("bg_down_mbps"),
          "up_phase_down_mbps": up.get("bg_down_mbps"), "up_phase_up_mbps": up.get("bg_up_mbps")}
    contended = False
    for phase, rate, other_dir in (("down", down.get("mbps"), down.get("bg_down_mbps")), ("up", up.get("mbps"), up.get("bg_up_mbps"))):
        # the same-direction traffic is what steals capacity from the test; the margin covers the
        # overhead estimate above, which is rough
        if rate and other_dir is not None and other_dir > max(8.0, 0.12 * rate):
            contended = True
            notes.append(f"other traffic during {phase}load: {other_dir:g} Mbps")
    # background traffic before the test counts only if it is big next to what the line then delivered
    if pre_down > max(5.0, 0.10 * (down.get("mbps") or 0)) or pre_up > max(5.0, 0.10 * (up.get("mbps") or 0)):
        contended = True
        notes.append(f"other traffic before the test: ↓{pre_down:g} ↑{pre_up:g} Mbps")
    if qbit.get("api") and (qbit["dl_mbps"] > 5 or qbit["ul_mbps"] > 5):
        contended = True
        notes.append(f"qBittorrent ↓{qbit['dl_mbps']:g} ↑{qbit['ul_mbps']:g} Mbps")
    elif qbit["running"] and contended:
        notes.append("qBittorrent is running (enable its Web UI for exact rates)")
    if link.get("type") == "wifi" and link.get("signal_dbm") is not None and link["signal_dbm"] < -70:
        notes.append(f"weak Wi-Fi signal ({link['signal_dbm']} dBm)")

    def ms(d, key="ms"):
        return (d or {}).get(key)

    loaded_loss = [x for x in (ms(down["loaded"].get("cloudflare"), "loss_pct"),
                               ms(up["loaded"].get("cloudflare"), "loss_pct")) if x is not None]

    result = {
        "trigger": run.get("trigger"), "started": int(started), "secs": round(time.time() - started, 1),
        "down_mbps": down.get("mbps"), "up_mbps": up.get("mbps"),
        "down_mb": down.get("mb"), "up_mb": up.get("mb"), "streams": streams, "down_source": down_source,
        "idle_ms": ms(idle.get("cloudflare")), "loaded_ms": ms(down["loaded"].get("cloudflare")),
        "loaded_up_ms": ms(up["loaded"].get("cloudflare")),
        "router_idle_ms": ms(idle.get("router")), "router_loaded_ms": ms(down["loaded"].get("router")),
        "router_loaded_up_ms": ms(up["loaded"].get("router")),
        "isp_idle_ms": ms(idle.get("isp")), "isp_loaded_ms": ms(down["loaded"].get("isp")),
        "jitter_ms": ms(idle.get("cloudflare"), "jitter_ms"), "jitter_loaded_ms": ms(down["loaded"].get("cloudflare"), "jitter_ms"),
        "loss_idle_pct": ms(idle.get("cloudflare"), "loss_pct"),
        "loss_loaded_pct": max(loaded_loss) if loaded_loss else None,
        "idle": idle, "link": link, "iface": iface, "bg": bg, "qbit": qbit, "contended": contended, "notes": notes,
        "colo": trace_colo(),
    }
    if errors:
        result["errors"] = sorted(set(errors))[:4]
        if result["down_mbps"] is None:
            result["down_error"] = "rate limited (HTTP 429)" if rate_limited else result["errors"][0]
    if result["up_mbps"] is None:
        result["up_error"] = next((e for e in errors if e.startswith("upload")), "no data")
    return result


def trace_colo():
    try:
        with urllib.request.urlopen(urllib.request.Request(f"https://{SPEED_HOST}/cdn-cgi/trace", headers={"User-Agent": UA}), timeout=4) as r:
            m = re.search(r"^colo=(\w+)", r.read().decode(), re.M)
            return m.group(1) if m else None
    except (OSError, ValueError):
        return None


# --------------------------------------------------------------------------- main

def describe(result):
    link = result.get("link") or {}
    if link.get("type") == "wifi":
        where = f"Wi-Fi {link.get('band', '?')} GHz {link.get('signal_dbm', '?')} dBm"
    elif link.get("type") == "ethernet":
        where = f"Ethernet {link.get('speed_mbps', '?')} Mbps"
    else:
        where = "no link info"
    return where


def light_probe(spec):
    """3 s of pings to the router, the ISP gateway and Cloudflare: no downloads, so no data cost."""
    gateway, iface = default_route()
    targets = {k: v for k, v in (spec.get("ping") or {}).items() if k in ("router", "isp", "cloudflare")}
    targets["router"] = gateway or targets.get("router")
    return {"ping": ping_many(targets, float(spec.get("secs", 3))), "link": link_info(iface)}


# --------------------------------------------------------------------------- the Pi is cut off
# 2026-12-21: for 3.5 h the Pi could not reach the router while Wi-Fi devices still had internet. The Pi
# recorded nothing useful (it saw "router down") and the laptop only logged "netq not reachable". Now,
# while the laptop is on the home network and the Pi does not answer, it checks every minute what still
# works, keeps the samples, and sends them to netq (and one summary message) once the Pi is back.

def gateway_mac(gateway):
    for line in (read("/proc/net/arp", "") or "").splitlines()[1:]:
        f = line.split()
        if len(f) >= 4 and f[0] == gateway and f[3] != "00:00:00:00:00:00":
            return f[3].lower()
    return None


def learn_home(state):
    """While the Pi answers: remember the home router (address and MAC) and the Pi's address."""
    gateway, _ = default_route()
    if gateway:
        home = {"ip": gateway}
        mac = gateway_mac(gateway)
        if mac:
            home["mac"] = mac
        state["home_gw"] = home
    try:
        state["pi_ip"] = socket.gethostbyname(urlsplit(NETQ_URL).hostname or "")
    except (OSError, UnicodeError):
        pass


def at_home(state):
    """True if the default gateway is the router seen while the Pi answered (same MAC when known)."""
    home = state.get("home_gw") or {}
    gateway, _ = default_route()
    if not gateway or gateway != home.get("ip"):
        return False
    mac = gateway_mac(gateway)
    return not (mac and home.get("mac")) or mac == home["mac"]


def dns_ask(server, name, timeout=2.0):
    """(answered, ms) for one A query; NXDOMAIN counts as an answer."""
    tid = os.urandom(2)
    q = tid + struct.pack("!HHHHH", 0x0100, 1, 0, 0, 0)
    q += b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\0" + struct.pack("!HH", 1, 1)
    sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sk.settimeout(timeout)
    t0 = time.monotonic()
    try:
        sk.sendto(q, (server, 53))
        while True:
            data, _ = sk.recvfrom(2048)
            if data[:2] == tid:
                return (data[3] & 0x0F) in (0, 3), round((time.monotonic() - t0) * 1000, 1)
    except OSError:
        return False, None
    finally:
        sk.close()


def tcp_ok(host, port, timeout=2.0):
    t0 = time.monotonic()
    try:
        socket.create_connection((host, port), timeout=timeout).close()
        return True, round((time.monotonic() - t0) * 1000, 1)
    except OSError:
        return False, None


def outage_probe(state):
    """One look at what still works while the Pi does not answer. About 3 s, no data cost."""
    gateway, iface = default_route()
    pi = state.get("pi_ip")
    pings = ping_many({"router": gateway, "pi": pi, "internet": INTERNET_HOST}, 2)
    sample = {"ts": int(time.time()), "link": link_info(iface)}
    for name in ("router", "pi", "internet"):
        r = pings.get(name) or {}
        sample[name] = {"ok": bool(r.get("sent")) and (r.get("loss_pct") or 0) < 100, "ms": r.get("ms"), "loss": r.get("loss_pct")}
    checks = {"web": (tcp_ok, INTERNET_HOST, 443), "dns_router": (dns_ask, gateway, "www.google.com")}
    if pi:
        checks.update({"pi_web": (tcp_ok, pi, 80), "dns_pi": (dns_ask, pi, urlsplit(NETQ_URL).hostname or "home.lan")})
    for name, (fn, host, arg) in checks.items():
        ok, ms = fn(host, arg) if host else (False, None)
        sample[name] = {"ok": ok, "ms": ms}
    sample["diag"] = diagnose(sample)
    return sample


def diagnose(s):
    ok = lambda k: bool((s.get(k) or {}).get("ok"))
    if not ok("router"):
        return "router_down" if not ok("web") else "router_no_ping"
    if not ok("pi") and not ok("pi_web"):
        return "pi_cut_off" if ok("web") or ok("internet") else "router_hung"
    if not ok("pi_web"):
        return "pi_web_down"
    if not ok("dns_pi"):
        return "pihole_down"
    return "netq_down"


DIAG_TEXT = {
    "router_down": "the laptop cannot reach the router or the internet (Wi-Fi or router down)",
    "router_no_ping": "the router does not answer ping but the internet works",
    "pi_cut_off": "Wi-Fi and internet work, but the Pi does not answer (its cable, the router's wired port, or the Pi)",
    "router_hung": "the router answers, but neither the Pi nor the internet does (router hung?)",
    "pi_web_down": "the Pi answers ping but not its web port (proxy down?)",
    "pihole_down": "the Pi and its web port answer, but Pi-hole gives no DNS answer",
    "netq_down": "the Pi, its web port and Pi-hole answer, but netq did not take the heartbeat",
}


def load_outage():
    try:
        with open(OUTAGE_FILE) as f:
            o = json.load(f)
        return o if isinstance(o, dict) else None
    except (OSError, ValueError):
        return None


def save_outage(o):
    if o is None:
        try:
            os.remove(OUTAGE_FILE)
        except OSError:
            pass
        return
    tmp = OUTAGE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(o, f, separators=(",", ":"))
    os.replace(tmp, OUTAGE_FILE)


def record_outage(state):
    """Pi unreachable: if at home, take a sample and log when the diagnosis changes."""
    if not at_home(state):
        return
    sample = outage_probe(state)
    o = load_outage()
    if not o:
        o = {"since": sample["ts"], "samples": []}
    o.pop("closed", None)                # a new outage before the last log was sent: one log for both
    o["samples"] = (o.get("samples") or [])[-(OUTAGE_KEEP - 1):] + [sample]
    o["last"] = sample["ts"]
    if o.get("diag") != sample["diag"]:
        log(f"at home and the Pi does not answer: {DIAG_TEXT[sample['diag']]}")
        o["diag"] = sample["diag"]
    save_outage(o)


def outage_summary(o):
    samples = o.get("samples") or []
    counts = {}
    for s in samples:
        counts[s.get("diag")] = counts.get(s.get("diag"), 0) + 1
    main = max(counts, key=counts.get) if counts else None
    secs = max(60, (o.get("last") or o["since"]) - o["since"] + 60)
    span = f"{time.strftime('%H:%M', time.localtime(o['since']))}-{time.strftime('%H:%M', time.localtime(o.get('last') or o['since']))}"
    h, m = divmod(round(secs / 60), 60)
    dur = f"{h} h {m} min" if h else f"{m} min"
    return main, dur, span, len(samples)


def send_outage(state):
    """The Pi answers again: hand the log to netq, then one message with what the laptop saw."""
    o = load_outage()
    if not o or not o.get("samples"):
        save_outage(None)
        return
    if time.time() - o.get("since", 0) > OUTAGE_MAX_AGE:
        log("dropping an old outage log the Pi never accepted")
        save_outage(None)
        return
    main, dur, span, n = outage_summary(o)
    try:
        post("/api/laptop/outage", {"since": o["since"], "until": o.get("last"), "samples": o["samples"]}, timeout=15)
    except urllib.error.HTTPError as exc:
        if exc.code != 404:              # 404: netq without this endpoint yet; keep the log, say so once
            raise
        if not o.get("told_404"):
            log("netq has no /api/laptop/outage yet; the outage log stays on the laptop until it does")
            o["told_404"] = True
            o["closed"] = True
            save_outage(o)
        return
    except (OSError, ValueError):
        return
    log(f"the Pi answers again after {dur} ({span}); sent {n} samples to netq")
    if main and n >= 3:
        out("NOTIFY", f"The Pi was unreachable for {dur}",
            f"{span}, seen from the laptop on home Wi-Fi: mostly {DIAG_TEXT.get(main, main)}. "
            f"Details: http://net.lan", 3, "electric_plug")
    save_outage(None)


def one_round(state):
    """One heartbeat and whatever the Pi asks for. Returns True if a full test ran."""
    body, hb_state = heartbeat(state)
    try:
        answer = post("/api/laptop/poll", body)
    except urllib.error.HTTPError as exc:
        if state.get("status") != f"http{exc.code}":
            log(f"netq refused the heartbeat: HTTP {exc.code} (wrong NETQ_TOKEN, or the token is not set on the Pi?)")
        state["status"] = f"http{exc.code}"
        save_state(state)
        return False
    except (OSError, ValueError) as exc:
        # Normal away from home: net.lan does not resolve. Log only the change, not every minute.
        if state.get("status") != "unreachable":
            log(f"netq not reachable ({type(exc).__name__}); probably away from home. Heartbeats resume on their own.")
        state["status"] = "unreachable"
        save_state(state)
        try:
            record_outage(state)
        except Exception as e:           # the outage log must never break the heartbeat
            log(f"outage probe failed: {e!r}")
        return False
    if state.get("status") not in (None, "ok"):
        log("heartbeat to netq works again")
    state["status"] = "ok"
    state["hb"] = hb_state
    learn_home(state)
    save_state(state)
    try:
        send_outage(state)
    except Exception as e:
        log(f"sending the outage log failed: {e!r}")

    light = answer.get("light")
    if light:
        try:
            post("/api/laptop/light", light_probe(light), timeout=10)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    run = answer.get("run")
    if not run:
        return False
    log(f"speed test requested ({run.get('trigger')}, id {run.get('id')}); {describe(body)}")
    signal.signal(signal.SIGALRM, lambda *_: (_ for _ in ()).throw(TimeoutError("test took too long")))
    signal.alarm(150)
    cooldowns = {k: v for k, v in (state.get("cooldowns") or {}).items() if v > time.time()}
    # NETPROBE_DOWN_SOURCE (laptop config) beats the Pi's setting; "auto" or "google" (the Pi's old default) rotate
    forced = os.environ.get("NETPROBE_DOWN_SOURCE")
    want = forced or run.get("down_source") or "auto"
    if want == "auto" or (want == "google" and not forced):
        want = ROTATION[state.get("rot", 0) % len(ROTATION)]
        state["rot"] = state.get("rot", 0) + 1
    run = dict(run, down_source=want)
    try:
        result = speed_test(run, body.get("link"), cooldowns)
    except Exception as exc:            # report the failure to the Pi instead of leaving the request hanging
        result = {"trigger": run.get("trigger"), "started": int(time.time()), "down_error": type(exc).__name__}
    finally:
        signal.alarm(0)
    state["cooldowns"] = cooldowns
    save_state(state)
    try:
        reply = post("/api/laptop/result", {"id": run.get("id"), "result": result}, timeout=10)
    except (OSError, ValueError) as exc:
        log(f"could not send the result to netq ({type(exc).__name__}): {result.get('down_mbps')} / {result.get('up_mbps')} Mbps")
        return True
    log(f"result {result.get('down_mbps')} / {result.get('up_mbps')} Mbps, idle {result.get('idle_ms')} ms, "
        f"loaded {result.get('loaded_ms')} ms, {describe(result)}{', contended: ' + '; '.join(result['notes']) if result.get('contended') else ''}")

    base, down = reply.get("baseline_down_mbps"), result.get("down_mbps")
    if base and down is not None and not result.get("contended") and down < 0.5 * base:
        if time.time() - state.get("last_low_notice", 0) > 3 * 3600:
            state["last_low_notice"] = time.time()
            save_state(state)
            out("NOTIFY", "Laptop speed test is low",
                f"{down:g} Mbps down against {base:g} usual ({describe(result)}), nothing else was using the line. "
                f"Up {result.get('up_mbps')} Mbps, loaded latency {result.get('loaded_ms')} ms. Details: http://net.lan", 3, "chart_with_downwards_trend")
    return True


def main():
    if not TOKEN:
        log("NETQ_TOKEN is not set")
        return 1
    state = load_state()
    started = time.time()
    # A series with no gap ("N tests in a row") is handed out one test per heartbeat; keep going, with a
    # heartbeat between tests so the Pi does not see the laptop as gone. Never more than 15 minutes.
    for _ in range(40):
        if not one_round(state) or time.time() - started > 900:
            break
        state = load_state()
    return 0


if __name__ == "__main__":
    sys.exit(main())
