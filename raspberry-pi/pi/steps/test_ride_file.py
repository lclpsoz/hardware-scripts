"""Checks that a ride's uploaded file is kept and downloads unchanged. Run: python3 test_ride_file.py"""
import json, os, sys, tempfile, threading, time, urllib.error, urllib.request
os.environ.update(DATA_DIR=tempfile.mkdtemp(), STEPS_TOKEN="t", PRESENCE_MAC="aa:bb:cc:dd:ee:ff")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import steps as s

fails = 0
def check(ok, what):
    global fails
    print("PASS" if ok else "FAIL", what)
    fails += not ok

t0 = int(time.time()) // 60 * 60 - 7200
iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
P = [(t0 + 10 * i, 45.0 * i) for i in range(61)]            # 10 min at 16.2 km/h
tcx = ('<?xml version="1.0"?><TrainingCenterDatabase><Activity Sport="Biking">' + "".join(
    f"<Trackpoint><Time>{iso(t)}</Time><DistanceMeters>{d}</DistanceMeters></Trackpoint>" for t, d in P)
    + "</Activity></TrainingCenterDatabase>").encode()

srv = s.ThreadingHTTPServer(("127.0.0.1", 0), s.H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
def call(path, body=None):
    try:
        with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{srv.server_address[1]}{path}", data=body)) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()

code, _, b = call("/api/ride", tcx)
rid = json.loads(b).get("id")
check(code == 200 and rid, "a TCX file uploads")
check(json.loads(call("/api/ride?id=" + rid)[2])["file"] == "tcx", "the ride says which file it has")
code, h, b = call("/api/ride/file?id=" + rid)
check(code == 200 and b == tcx, "the download is the uploaded file, byte for byte")
want = time.strftime("ride-%Y-%m-%d-%H%M.tcx", time.localtime(t0))
check(h["Content-Disposition"] == f'attachment; filename="{want}"', "saved under the ride's date and time")
check(json.loads(call("/api/ride", tcx)[2])["replaced"] and call("/api/ride/file?id=" + rid)[2] == tcx, "sent again: still there")
s.ride_save_orig(rid, b"\x0e" + b"\0" * 7 + b".FIT..")
check(s.ride_orig(rid)[1] == "fit" and len(os.listdir(s.RIDE_DIR)) == 2, "another format takes the old file's place")
os.remove(s.ride_orig(rid)[0])
check(call("/api/ride/file?id=" + rid)[0] == 404 and json.loads(call("/api/ride?id=" + rid)[2])["file"] is None, "an older ride without a file -> 404")
check(call("/api/ride/file?id=../../stats")[0] == 404 and call("/api/ride/file")[0] == 404, "a bad or missing id -> 404")
call("/api/ride", tcx)
call("/api/ride/delete?id=" + rid, b"")
check(os.listdir(s.RIDE_DIR) == [], "deleting the ride removes its files")

# a minute counts its largest source, whichever came first
m = t0 + 3600
s.put_minute(m, 1, 80); before = s.day(m)["steps"]
s.put_minute(m, 3, 120)
check(s.day(m)["steps"] - before == 40, "a ride minute over a phone minute adds only the difference")
srv.shutdown(); srv.server_close()
print("ALL PASS" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
