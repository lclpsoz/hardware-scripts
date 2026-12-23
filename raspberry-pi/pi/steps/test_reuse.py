"""A repeated reminder takes the place of the last one of its level. Run: python3 test_reuse.py (fake ntfy that keeps the
phone's visible notifications; no phone)."""
import http.server, os, sys, tempfile, threading, time
ev, shown, fail_delete = [], {}, [False]
class Ntfy(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def done(self, c=200): self.send_response(c); self.send_header("Content-Length", "0"); self.end_headers()
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"])); k = self.headers["X-Sequence-ID"] or f"plain{len(ev)}"
        ev.append(("new" if k not in shown else "update", self.path, k)); shown[k] = self.headers["Title"]; self.done()
    def do_DELETE(self):
        if fail_delete[0]: return self.done(500)
        _, topic, k = self.path.split("/"); ev.append(("del", "/" + topic, k)); shown.pop(k, None); self.done()
fake = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Ntfy); threading.Thread(target=fake.serve_forever, daemon=True).start()
os.environ.update(DATA_DIR=tempfile.mkdtemp(), STEPS_TOKEN="t", PRESENCE_MAC="", NTFY_TOPIC="x", NTFY_URL=f"http://127.0.0.1:{fake.server_port}")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import steps as s
S, SET = s.S, s.SET
ok = lambda c, m: print(("PASS " if c else "FAIL ") + m) or (c or sys.exit(1))
SET.update(quiet_enabled=False, presence_enabled=False, brisk_on=False)
for l in ("level3", "level4"): SET["notif"][l]["repeat_s"] = 300
real, off = time.time, [0.0]; s.time.time = lambda: real() + off[0]
def start(): t = s.time.time(); S.update(last_move=t, last_sample=t, brisk_move=t, level_sent=0, started=t, quiet_phase=False)
def run(minutes):
    for _ in range(int(minutes * 12)): off[0] += 5; S["last_sample"] = s.time.time(); s.tick()
start(); run(108); n = [e[0] for e in ev]
ok(list(shown.values()).count("MOVE NOW") == 2 and len(shown) == 4, f"108 min: {n.count('new')} reminders sent, {len(shown)} left, one per level: {list(shown.values())}")
ok("update" not in n, "every one arrives as new, so it sounds and reaches the watch")
i = max(k for k, e in enumerate(ev) if e[0] == "del"); ok(ev[i + 1][0] == "new", "the old copy goes just before the new one arrives")
last = ev[-1][2]; s.begin_snooze(5, "snooze", s.time.time()); s.confirm(last, "Snoozed 5 min", "x"); time.sleep(2.3); run(11)
ok(shown.get(last) == "Snoozed 5 min", "the green check is kept when reminders come back")
run(30); ok(list(shown.values()).count("Still sitting") == 1, "Still sitting: one, however often it repeats")
before = set(shown); start(); run(66); ok(before <= set(shown), "a new sitting stretch leaves the earlier ones alone")
fail_delete[0] = True; k = len(ev); run(6); ok(any(e[0] == "new" for e in ev[k:]), "removing fails: the reminder is still sent")
fail_delete[0] = False; s.send("level2", test=True); k = len(ev); s.send("level2", again=True); ok(sum(e[0] == "del" for e in ev[k:]) == 1, "a Test from the page is not taken for a real one")
s.send("brisk4"); k = len(ev); s.send("brisk4", again=True); ok([e[0] for e in ev[k:]] == ["del", "new"], "brisk reminders do the same")
print("ALL PASS")
