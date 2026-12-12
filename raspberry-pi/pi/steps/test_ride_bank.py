"""Checks for the pause-bank minutes a ride earns, and that no token is needed. Run: python3 test_ride_bank.py"""
import os, sys, tempfile, time, json, threading, urllib.request
os.environ.update(DATA_DIR=tempfile.mkdtemp(), STEPS_TOKEN="t", PRESENCE_MAC="aa:bb:cc:dd:ee:ff")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import steps as s

fails = 0
def check(ok, what):
    global fails
    print("PASS" if ok else "FAIL", what)
    fails += not ok

t = time.time()
s.RW["bank"] = 0.0
ride = {"id": "a", "start": t - 3600, "end": t - 600, "moving_s": 50 * 60, "dist_m": 15000}
check(s.ride_bank(dict(ride), None, t) == 25, "50 moving min at 50% -> 25 min")
check(s.RW["bank"] == 25, "the bank holds them")
check(s.ride_bank(dict(ride), {"banked": 25}, t) == 0 and s.RW["bank"] == 25, "the same ride again adds nothing")
long = dict(ride, id="b", moving_s=200 * 60)
check(s.ride_bank(long, None, t) == 60, "capped at ride_bank_max_min (60)")
old = dict(ride, id="c", end=t - 30 * 3600)
check(s.ride_bank(old, None, t) == 0, "uploaded more than 24 h after its end -> nothing")
s.RW["bank"] = s.SET["bank_cap_min"] - 5
check(s.ride_bank(dict(ride, id="d"), None, t) == 5, "never above the bank cap")

# watch battery from Gadgetbridge's export: ms or s, only newer rows kept
s.battery_watch.clear()
n = s.add_watch_battery([[int((t - 600) * 1000), 80], [int(t - 1200), 82], ["x", 1], [t, 150]], t)
check(n == 2 and [r[1] for r in s.battery_watch] == [82, 80], "two good readings kept, oldest first")
check(s.add_watch_battery([[int(t - 600), 80]], t) == 0, "the same reading again is not kept twice")

# no token: a GET of the state answers 200 without X-Token
srv = s.ThreadingHTTPServer(("127.0.0.1", 0), s.H)
if srv:
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/api/state") as r:
            check(r.status == 200, "GET /api/state without a token -> 200")
    except Exception as e:
        check(False, f"GET /api/state without a token: {e}")
    srv.shutdown(); srv.server_close()
else:
    check(not s.REQUIRE_TOKEN, "token not required by default")

print("ALL PASS" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
