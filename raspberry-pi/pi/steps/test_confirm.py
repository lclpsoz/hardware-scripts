"""A tapped ntfy button turns its own notification into a silent green-check one. Run: python3 test_confirm.py (fake ntfy)."""
import http.server, json, os, re, sys, tempfile, threading, time, urllib.error, urllib.request
got = []
class Ntfy(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        got.append((time.time(), dict(self.headers), self.rfile.read(int(self.headers["Content-Length"])).decode()))
        self.send_response(200); self.send_header("Content-Length", "0"); self.end_headers()
fake = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Ntfy); threading.Thread(target=fake.serve_forever, daemon=True).start()
os.environ.update(DATA_DIR=tempfile.mkdtemp(), STEPS_TOKEN="t", PRESENCE_MAC="", NTFY_TOPIC="x", NTFY_URL=f"http://127.0.0.1:{fake.server_port}")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import steps as s
ok = lambda c, m: print(("PASS " if c else "FAIL ") + m) or (c or sys.exit(1))
H = next(v for v in vars(s).values() if isinstance(v, type) and issubclass(v, http.server.BaseHTTPRequestHandler) and hasattr(v, "phone_reply"))
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
s.PUBLIC = f"http://127.0.0.1:{srv.server_port}"
def tap(label):
    url = next(a.split(", ")[2] for a in got[-1][1]["Actions"].split("; ") if a.split(", ")[1] == label)
    return urllib.request.urlopen(urllib.request.Request(url, method="POST", headers={"X-Token": "t"}), timeout=5).status, time.time()
s.S["last_move"] = time.time() - 61 * 60
for label, title in (("30 min", "Snoozed 30 min"), ("Walk", "Walk started")):
    s.send("level2"); seq = got[-1][1]["X-Sequence-Id"]; n = len(got)
    code, t = tap(label); ok(code == 200 and len(got) == n, f"{label}: accepted, nothing sent yet")
    time.sleep(2.5); ok(len(got) == n + 1, "one confirmation"); at, h, body = got[-1]
    ok(h["X-Sequence-Id"] == seq and h["Title"] == title and h["Tags"] == "white_check_mark" and h["Priority"] == "2" and "Actions" not in h and at - t > 1.5, f"it replaces the tapped one: {h['Title']} | {body}")
s.send("level2"); a = got[-1][1]["X-Sequence-Id"]; s.send("level2"); ok(a != got[-1][1]["X-Sequence-Id"], "reminders never replace each other (that would mute them)")
n = len(got); s.S["last_move"] = time.time() - 200 * 60
try: tap("30 min"); ok(False, "refused")
except urllib.error.HTTPError as e: ok(e.code == 400, "too late for a 30 min snooze: refused, the app shows its X")
urllib.request.urlopen(urllib.request.Request(s.PUBLIC + "/walk", method="POST", headers={"X-Token": "t"})).read()
time.sleep(2.5); ok(len(got) == n, "no confirmation for a refused tap or the web page")
print("ALL PASS")
