"""Checks for the route read from a ride's file. Run: python3 test_ride_track.py"""
import os, struct, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ride

fails = 0
def check(ok, what):
    global fails
    print("PASS" if ok else "FAIL", what)
    fails += not ok

T0 = 1700000000
iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
P = [(T0 + 10 * i, 10 + i * 0.0004, 20.0) for i in range(5)]           # about 44 m every 10 s
want = [[t, round(a, 6), o] for t, a, o in P]

def fit(pts):
    body = struct.pack("<BBBHB", 0x40, 0, 0, 20, 3) + bytes([253, 4, 0x86, 0, 4, 0x85, 1, 4, 0x85])
    for t, a, o in pts:
        body += b"\0" + struct.pack("<Iii", t - ride.FIT_EPOCH, *(0x7FFFFFFF if x is None else round(x * 2 ** 31 / 180) for x in (a, o)))
    return struct.pack("<BBHI4sH", 14, 16, 0, len(body), b".FIT", 0) + body + b"\0\0"
gpx = lambda pts: ("<gpx><trk><trkseg>" + "".join(f'<trkpt lat="{a}" lon="{o}"><time>{iso(t)}</time></trkpt>' for t, a, o in pts) + "</trkseg></trk></gpx>").encode()
tcx = lambda pts: ("<TrainingCenterDatabase>" + "".join(f"<Trackpoint><Time>{iso(t)}</Time><Position><LatitudeDegrees>{a}</LatitudeDegrees>"
      f"<LongitudeDegrees>{o}</LongitudeDegrees></Position></Trackpoint>" for t, a, o in pts) + "</TrainingCenterDatabase>").encode()

for name, f in (("FIT", fit), ("TCX", tcx), ("GPX", gpx)):
    check(ride.track(f(P)) == want, name + " positions")
    check(ride.track(f([(T0 - 10, 0.0, 0.0)] + P)) == want, name + ": 0,0 before the first fix is dropped")
    check(ride.track(f(P[:2] + [(P[2][0], 11.0, 20.0)] + P[3:])) == want[:2] + want[3:], name + ": a jump is dropped")
check(ride.track(fit([(t, None, None) for t, _, _ in P])) == [], "a FIT without positions gives an empty route")
print("ALL PASS" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
