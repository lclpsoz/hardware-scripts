"""Checks for effort and note, the coach text, and rides kept for good. Run: python3 test_ride_coach.py"""
import json, os, sys, tempfile, threading, time, urllib.error, urllib.request
os.environ.update(DATA_DIR=tempfile.mkdtemp(), STEPS_TOKEN="t", PRESENCE_MAC="aa:bb:cc:dd:ee:ff")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import steps as s

fails = 0
def check(ok, what):
    global fails
    print("PASS" if ok else "FAIL", what)
    fails += not ok

now = int(time.time()) // 60 * 60
iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
def tcx(t0, minutes, kmh, hr):
    return ('<?xml version="1.0"?><TrainingCenterDatabase><Activity Sport="Biking">' + "".join(
        f"<Trackpoint><Time>{iso(t0 + 10 * i)}</Time><DistanceMeters>{kmh / 3.6 * 10 * i}</DistanceMeters>"
        f"<HeartRateBpm><Value>{hr}</Value></HeartRateBpm></Trackpoint>" for i in range(minutes * 6 + 1))
        + "</Activity></TrainingCenterDatabase>").encode()

srv = s.ThreadingHTTPServer(("127.0.0.1", 0), s.H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
def call(path, body=None):
    try:
        with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{srv.server_address[1]}{path}", data=body)) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())
note = lambda rid, d: call("/api/ride/note?id=" + rid, json.dumps(d).encode())

D = 86400
old = call("/api/ride", tcx(now - 200 * D, 30, 20, 130))[1]["id"]
near = call("/api/ride", tcx(now - 9 * D, 30, 18, 140))[1]["id"]
far = call("/api/ride", tcx(now - 2 * D, 60, 24, 170))[1]["id"]
raw = tcx(now - 7200, 30, 20, 150)
cur = call("/api/ride", raw)[1]["id"]
later = call("/api/ride", tcx(now - 3600, 30, 31, 150))[1]["id"]
check([x["id"] for x in s.rides] == [old, near, far, cur, later], "a ride 200 days old stays after newer uploads")

check(note(cur, {"effort": 7, "note": " windy,\nlegs fine "})[1] == {"ok": True, "effort": 7, "note": "windy,\nlegs fine"}, "effort and note saved")
check([note(cur, d)[0] for d in ({"effort": 11}, {"effort": True}, {"effort": 5.5}, {"note": 3}, {"note": "x" * 1001}, [1])] == [400] * 6, "bad values refused")
check(note(cur, {"effort": 7, "note": "é" * 1000})[0] == 200, "a full-length note with accents fits")
note(cur, {"effort": 7, "note": "windy,\nlegs fine"}); note(near, {"effort": 3, "note": "a|b"})
check(note("0" * 12, {"effort": 7})[0] == 404 and call("/api/ride/coach?id=x")[0] == 404, "an unknown ride -> 404")
call("/api/ride", raw)
with open(os.path.join(s.DATA, "rides.json")) as f:
    kept = next(x for x in json.load(f) if x["id"] == cur)
check((kept["effort"], kept["note"]) == (7, "windy,\nlegs fine"), "both stay when the file is sent again, on disk too")

T = call("/api/ride/coach?id=" + cur)[1]["text"]
sec = {p.split("\n")[0]: p for p in T.split("\n## ")}
day = lambda t: time.strftime("%d/%m/%Y", time.localtime(t))
ride = sec["This ride"]
check(day(now - 7200) in ride and "10.0 km" in ride and "20.0 km/h" in ride and "30:00" in ride, "date, distance, speed and time")
check("(1 to 10): 7" in ride and "My note: windy, legs fine" in ride, "effort and note are in the text")
z = s.ridelib._zone(150, s.hr_zones())
check(f"- Z{z} (" in sec["Time in heart-rate zones"] and "30:00 (100%)" in sec["Time in heart-rate zones"], "all the time in one zone")
rows = [l for l in sec["Splits, every 1 km"].split("\n") if l[:3] in [f"| {i}" for i in range(10)]]
check(len(rows) == 10 and all("| 20.0 |" in l or "| 19." in l or "| 20." in l or "| 18." in l or "| 21." in l for l in rows), "ten 1 km splits at about 20 km/h")
sim, oth = sec["Similar past rides (distance within 30 %)"], sec["Other recent rides"]
check(day(now - 9 * D) in sim and day(now - 200 * D) in sim and "| 3 | a/b |" in sim, "similar rides, with effort and note")
check(day(now - 2 * D) in oth and "31.0" not in T, "the longer ride is under others; a later ride is left out")
wk = [l for l in T.split("\n## Weekly")[1].split("\n") if l[:3] in ("| 0", "| 1", "| 2", "| 3")]
check(len(wk) == 8 and sum(int(l.split("|")[2]) for l in wk) == 3, "8 weeks, the 3 rides inside them counted")
os.remove(s.ride_file(cur))
T = call("/api/ride/coach?id=" + cur)[1]["text"]
check("## Splits" not in T and "## This ride" in T, "without kept points the text goes without splits")
srv.shutdown(); srv.server_close()
print("ALL PASS" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
