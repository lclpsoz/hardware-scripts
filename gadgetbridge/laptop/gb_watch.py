#!/usr/bin/env python3
"""Live panel for the Gadgetbridge export loop running on the phone.

Usage:  nc -lk 9000 | python3 gb_watch.py

Each input line looks like:
  22:30:57 1003520 bytes, modified 2026-11-27 22:30:56.39 -0300 md5=ab12cd34 steps=1289 last=22:41
md5, steps and last are optional but are what tells whether the export carries new data:
the file size only changes when SQLite allocates a new 4096-byte page.
"""
import os
import re
import select
import sys
import time

LINE = re.compile(r"^(\S+) (\d+) bytes, modified (\S+ \S+) \S+(.*)$")
G, Y, R, C, D, B, X = "\033[32m", "\033[33m", "\033[31m", "\033[36m", "\033[2m", "\033[1m", "\033[0m"
INV_G, INV_Y, INV_R = "\033[30;42;1m", "\033[30;43;1m", "\033[30;41;1m"
ANSI = re.compile(r"\033\[[0-9;]*m")
W = 49  # inner width of the box
INTERVAL = 30  # seconds between checks on the phone
FRESH = 600  # seconds: new data younger than this counts as fresh


def vlen(s):
    return len(ANSI.sub("", s))


def row(s=""):
    return f"{B}│{X} {s}{' ' * max(0, W - 1 - vlen(s))}{B}│{X}"


def ago(sec):
    sec = int(sec)
    if sec < 60:
        return f"{sec} s"
    if sec < 3600:
        return f"{sec // 60} min"
    return f"{sec // 3600} h {sec % 3600 // 60} min"


class State:
    def __init__(self):
        self.n = 0
        self.first_size = None
        self.cur = {}  # latest parsed values
        self.prev = {}
        self.got_at = None  # monotonic time the last line arrived
        self.changed_at = None  # monotonic time content last changed
        self.change_delta = None  # steps added by the last change
        self.rewritten = None
        self.history = []

    def feed(self, line):
        m = LINE.match(line.strip())
        if not m:
            return
        size, mod = int(m.group(2)), m.group(3)
        extra = dict(re.findall(r"(\w+)=(\S+)", m.group(4)))
        now = time.monotonic()
        self.prev, self.n = self.cur, self.n + 1
        self.cur = {"clock": m.group(1), "size": size, "mod": mod, **extra}
        self.got_at = now
        p = self.prev
        self.rewritten = not p or mod != p["mod"]
        changed = other = False
        if p:
            if "steps" in extra and "steps" in p:
                changed = extra["steps"] != p["steps"]
                other = not changed and (extra.get("md5"), extra.get("last")) != (p.get("md5"), p.get("last"))
            else:  # old phone loop without steps: fall back to the md5
                changed = extra.get("md5") != p.get("md5")
        else:
            self.changed_at = now  # first sight: unknown, treat as fresh
        if changed:
            self.changed_at = now
            try:
                self.change_delta = int(extra.get("steps", 0)) - int(p.get("steps", 0))
            except ValueError:
                self.change_delta = None
        mark = (f"{R}✖{X}" if not self.rewritten else f"{Y}▲{X}" if changed
                else f"{C}◆{X}" if other else f"{D}·{X}")
        self.history = (self.history + [mark])[-30:]

    def render(self):
        now = time.monotonic()
        lines = [f"{B}┌─ Gadgetbridge export {'─' * (W - 22)}┐{X}"]
        if self.got_at is None:
            lines += [row(f"{INV_Y} WAITING FOR PHONE {X}"), row(), row(f"{D}nothing received yet{X}")]
        else:
            since = now - self.got_at
            silent = since > INTERVAL * 3
            if silent:
                b1 = f"{INV_R} NO SIGNAL {X}"
            elif self.rewritten:
                b1 = f"{INV_G} EXPORT OK {X}"
            else:
                b1 = f"{INV_R} NOT REWRITTEN {X}"
            age = now - self.changed_at
            b2 = f"{INV_G} NEW STEPS {ago(age)} ago {X}" if age < FRESH else f"{INV_Y} NO NEW STEPS {ago(age)} {X}"
            c = self.cur
            steps = c.get("steps")
            delta = f" {Y}{self.change_delta:+d}{X} {D}at last change{X}" if self.change_delta else ""
            size = c["size"]
            drift = size - self.first_size if self.first_size is not None else 0
            drift_s = f" {D}({drift:+,} B since start){X}" if drift else ""
            nxt = max(0, INTERVAL - since)
            fill = min(18, int(18 * since / INTERVAL))
            lines += [
                row(f"{b1}  {b2}"),
                row(),
                row(f"steps in db   {B}{steps if steps else '–'}{X}{delta}"),
                row(f"last sample   {B}{c.get('last', '–')}{X}"),
                row(f"file          {D}{size:,} B · md5 {c.get('md5', '–')}{X}{drift_s}"),
                row(f"rewritten     {G if self.rewritten else R}{'yes' if self.rewritten else 'NO'}{X} {D}· {ago(since)} ago{X}"),
                row(f"next check    {C}{'█' * fill}{'░' * (18 - fill)}{X} {D}{int(nxt)} s{X}" if not silent
                    else row(f"next check    {R}overdue by {ago(since - INTERVAL)}{X}")),
            ]
        lines += [row(), row(f"{D}history{X}  {''.join(self.history) or D + 'no checks yet' + X}"),
                  f"{B}└{'─' * W}┘{X}",
                  f"{D}▲ new steps  ◆ other data  · same  ✖ not rewritten{X}"]
        return "\n".join(lines)


def draw(text, first):
    out = "" if first else f"\033[{text.count(chr(10)) + 1}A"
    sys.stdout.write(out + "".join(l + "\033[K\n" for l in text.split("\n")))
    sys.stdout.flush()


def main():
    st = State()
    fd = sys.stdin.fileno()
    buf, first = b"", True
    sys.stdout.write("\033[?25l")  # hide cursor
    try:
        while True:
            draw(st.render(), first)
            first = False
            ready, _, _ = select.select([fd], [], [], 1.0)
            if not ready:
                continue
            chunk = os.read(fd, 4096)
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                st.feed(line.decode("utf-8", "replace"))
                if st.first_size is None and st.cur:
                    st.first_size = st.cur["size"]
        draw(st.render(), False)
        print(f"\n{B}Stream closed.{X} {st.n} checks.")
    except KeyboardInterrupt:
        print()
    finally:
        sys.stdout.write("\033[?25h")


if __name__ == "__main__":
    main()
