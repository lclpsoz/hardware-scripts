"""Checks for a step counter that goes down: a restart counts its new value, an old reading counts nothing.
Run: python3 test_counter_drop.py"""
import os, sys, tempfile, time
os.environ.update(DATA_DIR=tempfile.mkdtemp(), STEPS_TOKEN="t", PRESENCE_MAC="aa:bb:cc:dd:ee:ff")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import steps as s

fails = 0
def check(ok, what):
    global fails
    print("PASS" if ok else "FAIL", what)
    fails += not ok

def main(*rows):
    """Total credited to the main phone for samples [(minutes ago, counter), ...]."""
    s.mins.clear(); s.samples.clear(); s.reports.clear()
    s.S["last_sample"], s.S["steps"] = 0.0, None
    t = time.time()
    for ago, n in rows:
        s.add_samples([[t - ago * 60, n]])
    return sum(r[0] for r in s.mins.values())

def street(*rows):
    s.mins.clear()
    s.S["street"].update(last_t=0.0, last_n=None)
    t = time.time()
    s.add_street([[t - ago * 60, n] for ago, n in rows])
    return sum(r[1] for r in s.mins.values())

got = main((532, 83627), (20, 83619), (1, 83627))
check(got <= 8, f"main phone: an old reading after a night adds nothing (got {got})")
check(main((40, 83627), (20, 230)) == 230, "main phone: a restart counts the new value")
check(main((21, 83627), (20, 30000)) == 0, "main phone: a restart with too many steps for the time counts nothing")
check(main((40, 1000), (20, 1300)) == 300, "main phone: a normal rise counts the difference")
got = street((40, 9943), (20, 9940))
check(got == 0, f"street phone: an old reading adds nothing (got {got})")
check(street((40, 9943), (20, 120)) == 120, "street phone: a restart counts the new value")

print("ALL PASS" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
