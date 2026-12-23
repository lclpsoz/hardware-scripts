"""POST /api/alarm: another home service rings a timer on the main phone. Run: python3 test_ext_alarm.py (temporary data
folder, own port; no phone, no ntfy)."""
import http.server, json, os, sys, tempfile, threading, time, urllib.request
os.environ.update(DATA_DIR=tempfile.mkdtemp(), STEPS_TOKEN="t", PRESENCE_MAC="", NTFY_URL="http://127.0.0.1:9")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import steps as s
S, SET, EXT = s.S, s.SET, s.EXT
ok = lambda c, m: print(("PASS " if c else "FAIL ") + m) or (c or sys.exit(1))
logged = []; s.log = lambda *a: logged.append(" ".join(map(str, a)))
H = next(v for v in vars(s).values() if isinstance(v, type) and issubclass(v, http.server.BaseHTTPRequestHandler) and hasattr(v, "phone_reply"))
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
def call(path, body=None):
    r = urllib.request.Request(f"http://127.0.0.1:{srv.server_port}{path}", data=None if body is None else json.dumps(body).encode(),
                               headers={"Content-Type": "application/json", "X-Token": "t"})
    return json.loads(urllib.request.urlopen(r, timeout=60).read())
up = lambda: call("/steps/batch?device=main", {"loop": "main", "samples": []})
SET.update(quiet_enabled=True, quiet_start="00:00", quiet_end="23:59", night_off=True, phone_alarm=False, alarm_package="clock.app")
p = call("/steps/plan?wait=0&sig=x"); ok(p["next_s"] == 0 and p["exp"] == "night", "quiet hours: the phone is told to do nothing")
got = {}
def held():
    t = time.time(); got.update(call(f"/steps/plan?wait=30&sig={p['sig']}"), took=time.time() - t)
th = threading.Thread(target=held); th.start(); time.sleep(1)
call("/api/alarm", {"say": 'Secret "label"\n', "vol": 55}); th.join()
ok(got["took"] < 5 and 0 < got["next_s"] <= 10, f"the held request answers at once, also in quiet hours ({got['took']:.1f} s, upload in {got['next_s']} s)")
r = up(); ok(r["alarm"] == 1 and r["mode"] == "timer" and r["say"] == "Secret label" and r["vol"] == 55 and r["pkg"] == "clock.app", "the upload gets the timer")
ok(r["exp"] == "night" and r["next_s"] == 0, "and the night plan is back in the same reply")
ok(up()["alarm"] == 0, "it rings once")
S["dismiss"] = True; r = up(); ok("dismiss" not in r and S["dismiss"], "a step dismissal waits while it rings")
SET.update(phone_alarm=True, quiet_enabled=False); S.update(level_sent=4, alarm_test=4)
ok(up()["alarm"] == 0, "a step alarm waits while it rings")
EXT["rang"] -= 61; r = up(); ok(r["alarm"] == 1 and r["level"] == 4 and r.get("dismiss") == 1, "a minute later both go on")
S.update(level_sent=0, alarm_test=0); call("/api/alarm", {"cancel": True})
ok(up().get("dismiss") == 1 and "dismiss" not in up(), "cancel dismisses the ringing timer, once")
call("/api/alarm", {"cancel": True}); ok("dismiss" not in up(), "cancel with nothing of ours ringing leaves the phone alone")
call("/api/alarm", {"say": "x"}); call("/api/alarm", {"cancel": True}); ok(up()["alarm"] == 0, "cancel drops a waiting alarm")
call("/api/alarm", {"say": "x"}); EXT["until"] = time.time() - 1; ok(up()["alarm"] == 0, "too old: dropped")
call("/api/alarm", {"say": "x"}); ok(call("/steps/batch?device=main", {"samples": []})["alarm"] == 0 and up()["alarm"] == 1, "only main-loop.sh takes it")
ok(not any("Secret" in x or "/api/alarm" in x for x in logged), "nothing about it is logged")
print("ALL PASS")
