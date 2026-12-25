"""Checks that a ride sent again never counts twice, in any format. Run: python3 test_ride_again.py"""
import os, sys, tempfile, time
os.environ.update(DATA_DIR=tempfile.mkdtemp(), STEPS_TOKEN="t", PRESENCE_MAC="aa:bb:cc:dd:ee:ff")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import steps as s

fails = 0
def check(ok, what):
    global fails
    print("PASS" if ok else "FAIL", what)
    fails += not ok

now = time.time()
def tcx(t0, minutes, kmh=20, hr=150):
    pts = "".join("<Trackpoint><Time>" + time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t0 + 10 * i)) + f"</Time><DistanceMeters>{kmh / 3.6 * 10 * i}</DistanceMeters>"
                  + (f"<HeartRateBpm><Value>{hr}</Value></HeartRateBpm>" if hr else "") + "</Trackpoint>" for i in range(minutes * 6 + 1))
    return ('<TrainingCenterDatabase><Activity Sport="Biking">' + pts + "</Activity></TrainingCenterDatabase>").encode()
def send(raw, target=None):
    try:
        return s.add_ride(raw, now, target)
    except s.ridelib.RideError as e:
        return str(e)
total = lambda: sum(d["steps"] for d in s.stats.values())
source = lambda: sum(d["src"][3] for d in s.stats.values())

for name, t0 in (("today", int(now) // 60 * 60 - 7200), ("5 days ago, minutes dropped", int(now) // 60 * 60 - 5 * 86400)):
    s.rides.clear(); s.stats.clear(); s.mins.clear()
    drop = (lambda: s.mins.clear()) if "ago" in name else (lambda: None)
    a = send(tcx(t0, 60)); s.ride_note(a, {"effort": 6, "note": "ok"}); drop()
    b = send(tcx(t0, 60)); drop()
    check(b["replaced"] and len(s.rides) == 1 and total() == source() == a["steps"], name + ": the same file, counted once")
    c = send(tcx(t0 + 60, 58)); drop()
    check(c["id"] != a["id"] and c["replaced"] and len(s.rides) == 1 and total() == source() == c["steps"], name + ": another export replaces it")
    check((c["effort"], c["note"], c["bank"]) == (6, "ok", 0) and c["banked"] == a["banked"], name + ": effort and note stay, no second bank minutes")
    check(sorted(os.listdir(s.RIDE_DIR)) == [c["id"] + ".json", c["id"] + ".tcx"], name + ": the old files are gone")
    n = total()
    check("heart rate" in str(send(tcx(t0, 60, hr=None))) and total() == n, name + ": a file without heart rate does not replace it by itself")
    check("overlaps" in str(send(tcx(t0 + 1800, 60))) and "overlaps" in str(send(tcx(t0, 60, kmh=30))) and total() == n, name + ": a different ride at the same time is refused")
    check("another ride" in str(send(tcx(t0 - 86400, 60), c["id"])) and len(s.rides) == 1 and total() == n, name + ": the ride's button refuses another day")
    check("another ride" in str(send(tcx(t0, 60), "0" * 12)) and total() == n, name + ": and an unknown ride")
    d = send(tcx(t0, 60, hr=None), c["id"])
    check(d["replaced"] and len(s.rides) == 1 and total() == source() == d["steps"], name + ": the ride's button takes a file without heart rate")
    s.del_ride(d["id"])
    check(total() == 0 and os.listdir(s.RIDE_DIR) == [], name + ": deleting leaves nothing")
print("ALL PASS" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
