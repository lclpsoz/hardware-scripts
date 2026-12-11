"""Trip mode logic of steps.py. Run: python3 test_trip_mode.py (uses a temporary data folder, starts no server)."""
import os, sys, tempfile, time
os.environ.update(DATA_DIR=tempfile.mkdtemp(), STEPS_TOKEN="t", PRESENCE_MAC="aa:bb:cc:dd:ee:ff")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import steps as s
S, SET = s.S, s.SET
ok = lambda c, m: print(("PASS " if c else "FAIL ") + m) or (c or sys.exit(1))
ok(SET["trip_mode"] is False and s.presence_on() and s.presence_probe_on(), "default: presence on, trip off")
v, err = s.validate({"trip_mode": True, "trip_auto_off_min": 5}); ok(not err and v == {"trip_mode": True, "trip_auto_off_min": 5}, f"validate accepts trip settings {v}")
v, err = s.validate({"trip_auto_off_min": -1}); ok(bool(err), "validate rejects negative auto-off")
SET.update({"trip_mode": True, "trip_auto_off_min": 5})
ok(not s.presence_on() and s.presence_probe_on(), "trip on: presence_on False, probing continues")
t = 1_000_000.0
s.trip_home_check(t, False); ok(S["trip_home_since"] == 0, "miss keeps streak at 0")
s.trip_home_check(t, True); ok(S["trip_home_since"] == t and SET["trip_mode"], "first answer starts the streak")
s.trip_home_check(t + 200, True); ok(SET["trip_mode"], "4 min of answers: still on")
s.trip_home_check(t + 250, False); ok(S["trip_home_since"] == 0 and SET["trip_mode"], "a miss resets the streak")
s.trip_home_check(t + 300, True); s.trip_home_check(t + 300 + 301, True)
ok(SET["trip_mode"] is False, "5 min of answers ends trip mode by itself")
SET.update({"trip_mode": True, "trip_auto_off_min": 0}); S["trip_home_since"] = 0
s.trip_home_check(t, True); s.trip_home_check(t + 99999, True); ok(SET["trip_mode"], "auto-off 0 never ends it")
# away state is not entered in trip mode: tick logic uses presence_on()
S["away"] = False; S["last_home"] = time.time() - 3600
ok(not s.presence_on(), "an hour without pings does not matter in trip mode (presence_on False)")
st = s.presence_state(time.time()); ok(st["trip"] is True and st["state"] == "off", f"presence_state reports trip, state={st['state']}")
print("ALL PASS")
