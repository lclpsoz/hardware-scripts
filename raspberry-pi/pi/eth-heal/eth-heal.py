#!/usr/bin/env python3
"""eth-heal: if the Pi cannot reach the router for a few minutes while its cable link is up, reset its port.

Run as root every minute by eth-heal.timer. Docs: ../../22-pi-port-watch.md

Why: on 2026-12-21 the Pi could not ping the router for 3.5 h while its link stayed up; a router restart
fixed it. Whether the router or the Pi's own USB network chip had stopped was not clear. Resetting the
port first answers that: if the reset brings the router back, the problem was on the Pi's side.

Rules: reset only with the link up (link down = cable or router off, a reset does not help), after
ETH_HEAL_AFTER_MIN silent minutes, at most once every ETH_HEAL_GAP_MIN, at most ETH_HEAL_MAX_DAY a day.
Writes its state as JSON to ETH_HEAL_OUT (netq shows it and svcwatch checks last_check). Standard library.
"""
import json
import os
import subprocess
import sys
import time

IFACE = os.environ.get("ETH_HEAL_IFACE", "eth0")
ROUTER = os.environ.get("ETH_HEAL_ROUTER", "")
AFTER_MIN = int(os.environ.get("ETH_HEAL_AFTER_MIN", "3"))
GAP_MIN = int(os.environ.get("ETH_HEAL_GAP_MIN", "30"))
MAX_DAY = int(os.environ.get("ETH_HEAL_MAX_DAY", "6"))
STATE = os.environ.get("ETH_HEAL_STATE", "/var/lib/eth-heal/state.json")
OUT = os.environ.get("ETH_HEAL_OUT", "")
DRY = "--dry-run" in sys.argv


def log(msg):
    print(msg, flush=True)


def sh(*cmd, timeout=20):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        return subprocess.CompletedProcess(cmd, 127, "", repr(e))


def router_ip():
    if ROUTER:
        return ROUTER
    out = sh("ip", "-4", "route", "show", "default", "dev", IFACE).stdout.split()
    return out[out.index("via") + 1] if "via" in out else None


def router_answers(ip, count=3):
    return sh("ping", "-n", "-q", "-c", str(count), "-W", "1", "-I", IFACE, ip).returncode == 0


def read(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return None


def load():
    try:
        with open(STATE) as f:
            s = json.load(f)
        return s if isinstance(s, dict) else {}
    except (OSError, ValueError):
        return {}


def save(s):
    if DRY:
        log("dry run: state not saved: " + json.dumps(s))
        return
    for path in filter(None, (STATE, OUT)):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(s, f)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)


def main():
    now = int(time.time())
    s = load()
    ip = router_ip() or s.get("router")
    carrier = read(f"/sys/class/net/{IFACE}/carrier") == "1"
    s.update(last_check=now, iface=IFACE, router=ip, carrier=carrier)
    ok = bool(ip) and carrier and router_answers(ip)
    s["router_ok"] = ok
    if ok:
        if s.get("silent_min"):
            log(f"router {ip} answers again after {s['silent_min']} silent min")
        s["silent_min"] = 0
        save(s)
        return 0
    s["silent_min"] = s.get("silent_min", 0) + 1
    resets = [r for r in s.get("resets", []) if isinstance(r, dict)][-20:]
    last = max((r.get("ts", 0) for r in resets), default=0)
    today = sum(1 for r in resets if now - r.get("ts", 0) < 86400)
    why = None
    if not carrier:
        why = "link is down (cable or router off): a reset would not help"
    elif not ip:
        why = "no router address known"
    elif s["silent_min"] < AFTER_MIN:
        why = f"silent {s['silent_min']} min, reset after {AFTER_MIN}"
    elif now - last < GAP_MIN * 60:
        why = f"last reset {int((now - last) / 60)} min ago (gap {GAP_MIN} min)"
    elif today >= MAX_DAY:
        why = f"already {today} resets in 24 h"
    if why:
        log(f"router {ip} silent: {why}")
        s["resets"] = resets
        save(s)
        return 0
    log(f"router {ip} silent for {s['silent_min']} min with the link up: resetting {IFACE}")
    rec = {"ts": now, "silent_min": s["silent_min"], "fixed": None}
    if not DRY:
        sh("ip", "link", "set", IFACE, "down")
        time.sleep(5)
        sh("ip", "link", "set", IFACE, "up")
        for _ in range(12):                   # NetworkManager brings the address back in a few seconds
            time.sleep(5)
            if read(f"/sys/class/net/{IFACE}/carrier") == "1" and router_answers(ip, 2):
                rec["fixed"] = True
                break
        else:
            rec["fixed"] = False
    rec["after_s"] = int(time.time()) - now
    log("dry run: would have reset the port" if DRY else
        f"reset {'fixed it: router answers again' if rec['fixed'] else 'did not help: router still silent'} ({rec['after_s']} s)")
    if rec["fixed"]:
        s["silent_min"], s["router_ok"] = 0, True
    s["resets"] = resets + [rec]
    save(s)
    return 0


if __name__ == "__main__":
    sys.exit(main())
