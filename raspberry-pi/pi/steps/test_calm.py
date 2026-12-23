"""Fewer messages (2026-12-22): snooze messages off, buttons keep their notification, repeats every 5 min, timer only at
level 4. Run: python3 test_calm.py (temporary data folder; no phone, no ntfy)."""
import json, os, sys, tempfile, time
D = tempfile.mkdtemp()
os.environ.update(DATA_DIR=D, STEPS_TOKEN="t", PRESENCE_MAC="", NTFY_URL="http://127.0.0.1:9")
CALM = {"backoff_max_s": 900, "notif_backoff_max_s": 120, "notif": {
    "level3": {"repeat_s": 300, "alarm_mode": "off"}, "level4": {"repeat_s": 300, "alarm_repeat_s": 300, "alarm_mode": "timer"},
    "brisk3": {"repeat_s": 300}, "brisk4": {"repeat_s": 300},
    "snoozed": {"title": "Mine", "msg": "x", "prio": 1}, "snooze_end": {"title": "Mine too", "msg": "x", "prio": 2}}}
json.dump(dict(CALM, quiet_enabled=False, presence_enabled=False, brisk_on=False), open(os.path.join(D, "settings.json"), "w"))   # saved before "on" existed
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import steps as s
S, SET = s.S, s.SET
ok = lambda c, m: print(("PASS " if c else "FAIL ") + m) or (c or sys.exit(1))
next(getattr(s, n) for n in ("load_state", "load", "restore") if hasattr(s, n))()
ok(SET["notif"]["snoozed"]["title"] == "Mine" and SET["notif"]["level3"]["alarm_mode"] == "off", "old saved settings load, texts kept")
ok(not SET["notif"]["snoozed"]["on"] and not SET["notif"]["snooze_end"]["on"], "snooze messages are off by default")
sent = []; s.notify = lambda msg, prio=3, title="", *a, **k: sent.append((clock[0], title))
real = time.time; clock = [real()]; s.time.time = lambda: clock[0]
t0 = clock[0]; S.update(last_move=t0, last_sample=t0, brisk_move=t0, level_sent=0, started=t0)
alarms = []
def run(minutes):
    end = clock[0] + minutes * 60
    while clock[0] < end:
        clock[0] += 5; S["last_sample"] = clock[0]; s.tick()
        if int(clock[0] - t0) % 20 < 5 and s.alarm_due(clock[0]): alarms.append((clock[0] - t0) / 60)
run(62); n = len(sent); s.begin_snooze(30, "snooze", clock[0]); s.send("snoozed", snooze=30); run(29); ok(len(sent) == n, "snooze: silence, no messages")
run(1.5); ok([x[1] for x in sent[n:]] == ["MOVE NOW"], "it ends with the level reached, nothing else")
run(25); ts = [x[0] for x in sent]; gaps = [round(b - a) for a, b in zip(ts[1:], ts[2:])]
ok(min(gaps) >= 295, f"never two within 5 min (gaps {gaps})")
ok(alarms and min(alarms) >= 80 and all(b - a >= 4.9 for a, b in zip(alarms, alarms[1:])), f"timer only from 80 min, 5 min apart or more ({[round(a) for a in alarms]})")
s.send("snoozed", test=True); ok(sent[-1][1] == "Mine", "the page's Test still sends it")
v, e = s.validate({"notif": {"snoozed": {"on": True}}}); ok(not e and v["notif"]["snoozed"]["on"] is True, "it can be switched on")
ok("clear" not in s.action_buttons(60) and "min?" not in s.action_buttons(60) and "/snooze?min=" in s.action_buttons(60), "buttons keep the notification, to show the tick")
print("ALL PASS")
