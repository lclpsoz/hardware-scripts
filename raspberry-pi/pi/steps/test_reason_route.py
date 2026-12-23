"""Checks for the pause with a reason and the trip routing to the street phone. Run: python3 test_reason_route.py"""
import os, sys, tempfile, time
os.environ.update(DATA_DIR=tempfile.mkdtemp(), STEPS_TOKEN="t", PRESENCE_MAC="aa:bb:cc:dd:ee:ff", NTFY_TOPIC="topic")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import steps as s

fails = 0
def check(ok, what):
    global fails
    print("PASS" if ok else "FAIL", what)
    fails += not ok

sent = []
s.notify = lambda msg, prio=3, title="", tags="", mins=None, topic_suffix="", icon="", cache=True, seq="": sent.append((title, topic_suffix))

t = time.time()
# --- pause with a reason: 90 min sitting, 45 min pause -> 45 min, frozen
s.S["last_move"], s.S["brisk_move"] = t - 90 * 60, t - 90 * 60
s.begin_reason_pause(45, "packing the bags for the trip", t)
check(abs(s.sitting_min(t) - 45) < 0.1, "90 min sitting, pause 45 -> 45 min")
check(abs(s.sitting_min(t + 30 * 60) - 45) < 0.1, "frozen during the pause")
check(s.reward_state(t)["pause"]["kind"] == "reason", "state says kind=reason")
check(s.reward_state(t)["reasons"][0]["reason"] == "packing the bags for the trip", "reason is logged")
check(os.path.exists(os.path.join(s.DATA, "pauses.jsonl")), "reason saved to pauses.jsonl")
bank0 = s.RW["bank"]
s.end_pause(t + 45 * 60, refund=False)
check(abs(s.sitting_min(t + 45 * 60) - 45) < 0.2, "after the pause the clock carries on from 45")
check(s.RW["bank"] == bank0, "the bank is not touched")
check(s.S["pause_reason"] == "", "reason cleared at the end")

# short sitting: not below 0, and still frozen
t2 = t + 3600
s.S["last_move"] = t2 - 10 * 60
s.begin_reason_pause(30, "carrying boxes up the stairs now", t2)
check(s.sitting_min(t2) < 0.1, "10 min sitting, pause 30 -> 0")
s.end_pause(t2 + 30 * 60, refund=False)
check(s.sitting_min(t2 + 30 * 60) < 0.2, "and still about 0 when the pause ends")

# a second reason pause replaces the first (no refund, no crash)
s.begin_reason_pause(10, "one two three four five", t2 + 40 * 60)
s.begin_reason_pause(20, "six seven eight nine ten", t2 + 45 * 60)
check(s.S["pause_reason"] == "six seven eight nine ten", "a new reason pause replaces the old one")
s.end_pause(t2 + 46 * 60)

# --- routing
s.SET["trip_mode"] = False
s.S["main_up"], s.S["street"]["up_t"] = t - 3600, t - 60
check(not s.route_street(t), "trip off: main phone even if the street phone moved last")
s.SET["trip_mode"] = True
check(s.route_street(t), "trip on, street moved last: street phone")
s.S["main_up"] = t
check(not s.route_street(t), "trip on, main moved last: main phone")

# send() picks the topic
s.S["main_up"] = t - 3600
sent.clear(); s.send("level2")
check(sent[-1][1] == "-street", "level reminder goes to TOPIC-street")
s.send("battery", pct=10)
check(sent[-1][1] == "-phone", "phone alerts still go to TOPIC-phone")
s.S["main_up"] = t
s.send("level2")
check(sent[-1][1] == "", "main moved last: main topic")

# alarm: none while the street phone is carried
s.S["main_up"], s.S["street"]["up_t"] = t - 3600, t - 60
s.alarm_active = lambda now: True
s.alarm_cur = lambda: 3
s.S["alarm_test"] = 0
check(s.alarm_due(t) == 0, "no main phone alarm while the street phone is carried")
s.S["main_up"] = t
check(s.alarm_due(t) == 3, "main phone alarm when it is the carried one")

# add_street marks when the street phone moved
s.S["street"].update(last_t=t - 600.0, last_n=100, up_t=0.0)
s.add_street([[int(t - 300), 150]])
check(abs(s.S["street"]["up_t"] - int(t - 300)) < 1, "add_street records when its counter rose")
s.add_street([[int(t - 100), 150]])
check(abs(s.S["street"]["up_t"] - int(t - 300)) < 1, "a flat sample does not move it")

print("ALL PASS" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
