"""Turn a cycling activity file (FIT, TCX or GPX) into steps per minute. Standard library only (the container has no
pip packages). Used by steps.py; no state here, so it can be tested on its own:

    python3 -I ride.py ride.fit

The model, per minute of the ride:
    speed index = average speed in the minute / ride_ref_kmh        (distance and time)
    heart index = heart-rate reserve used / ride_ref_hr_pct         (heart rate; left out when the file has none)
    steps       = ride_spm * mean(indices) * moving seconds / 60, at most ride_max_spm a minute
so the reference intensity (ride_ref_kmh and ride_ref_hr_pct) is worth ride_spm steps a minute, a harder minute more,
an easier one less, and a minute standing still (or a pause in the recording) nothing.
"""
import hashlib
import re
import struct
import sys
import xml.etree.ElementTree as ET
from datetime import datetime
from math import asin, cos, radians, sin, sqrt

FIT_EPOCH = 631065600          # 1989-12-31 00:00 UTC in Unix time
MAX_POINTS = 100000

DEFAULTS = {"ride_ref_kmh": 16, "ride_ref_hr_pct": 60, "ride_spm": 110, "ride_max_spm": 150,
            "hr_rest": 60, "hr_max": 185, "ride_stop_kmh": 2.5}


class RideError(ValueError):
    pass


# ---------- FIT ----------
_BASE = {0: "B", 1: "b", 2: "B", 3: "h", 4: "H", 5: "i", 6: "I", 8: "f", 9: "d", 10: "B", 11: "H", 12: "I",
         14: "q", 15: "Q", 16: "Q"}
_INVALID = {0: 0xFF, 1: 0x7F, 2: 0xFF, 3: 0x7FFF, 4: 0xFFFF, 5: 0x7FFFFFFF, 6: 0xFFFFFFFF, 10: 0, 11: 0, 12: 0}


def _fit_messages(b):
    """Yield (global message number, {field number: value}) for every data message. Developer fields are skipped."""
    if len(b) < 14 or b[8:12] != b".FIT":
        raise RideError("not a FIT file")
    hs = b[0]
    end = min(len(b), hs + struct.unpack_from("<I", b, 4)[0])
    pos, defs, last_ts = hs, {}, 0
    try:
        while pos < end:
            h = b[pos]
            pos += 1
            if h & 0x80:                                        # compressed timestamp header
                d = defs[(h >> 5) & 3]
                off = h & 31
                last_ts += (off - (last_ts & 31)) % 32
                rec = {253: last_ts}
            elif h & 0x40:                                      # definition
                lt = h & 15
                e = ">" if b[pos + 1] else "<"
                gm, n = struct.unpack_from(e + "HB", b, pos + 2)
                pos += 5
                fields = [tuple(b[pos + 3 * i:pos + 3 * i + 3]) for i in range(n)]
                pos += 3 * n
                dev = 0
                if h & 0x20:
                    nd = b[pos]
                    dev = sum(b[pos + 1 + 3 * i + 1] for i in range(nd))
                    pos += 1 + 3 * nd
                defs[lt] = (e, gm, fields, dev)
                continue
            else:
                d = defs[h & 15]
                rec = {}
            e, gm, fields, dev = d
            for num, size, bt in fields:
                raw = b[pos:pos + size]
                pos += size
                c = _BASE.get(bt & 0x1F)
                if c and size >= struct.calcsize(c) and size % struct.calcsize(c) == 0:
                    v = struct.unpack(e + c * (size // struct.calcsize(c)), raw)
                    v = v[0] if len(v) == 1 else v
                    if isinstance(v, int) and _INVALID.get(bt & 0x1F) == v:
                        continue                                # "no value"
                    rec[num] = v
            pos += dev
            if isinstance(rec.get(253), int):
                last_ts = rec[253]
            yield gm, rec
    except (KeyError, IndexError, struct.error):
        raise RideError("damaged FIT file")


def parse_fit(b):
    pts, sport, name, total, summ, ev = [], None, "", None, {}, []
    for gm, r in _fit_messages(b):
        if gm == 20 and 253 in r:                               # record
            sp = r.get(73, r.get(6))
            alt = r.get(78, r.get(2))
            pts.append((r[253] + FIT_EPOCH, r[5] / 100 if 5 in r else None, r[3] if 3 in r else None,
                        sp / 1000 if sp is not None else None, alt / 5 - 500 if alt is not None else None, r.get(13)))
        elif gm == 18 and sport is None:                        # session
            sport = r.get(5)
            total = r[9] / 100 if 9 in r else None
            ms = r.get(125, r.get(15))                         # enhanced_max_speed, max_speed (mm/s)
            summ = {k: v for k, v in (("elapsed_s", r[7] / 1000 if 7 in r else None), ("timer_s", r[8] / 1000 if 8 in r else None),
                                      ("calories", r.get(11)), ("ascent_m", r.get(22)), ("descent_m", r.get(23)),
                                      ("max_kmh", round(ms * 3.6 / 1000, 1) if ms is not None else None)) if v is not None}
        elif gm == 21 and r.get(0) == 0 and 253 in r:           # timer events: 0 start, 1 stop, 4 stop all
            ev.append((r[253] + FIT_EPOCH, r.get(1)))
        elif gm == 12 and not name and isinstance(r.get(3), bytes):   # sport message: its name
            name = r[3].split(b"\0")[0].decode("utf-8", "replace")[:40]
        if len(pts) > MAX_POINTS:
            raise RideError("too many points")
    pauses, stop = [], None
    for t, typ in ev:
        if typ in (1, 4):
            stop = t
        elif typ == 0 and stop is not None:
            pauses.append([int(stop), int(t)])
            stop = None
    return pts, {"sport": {1: "running", 2: "cycling", 11: "walking", 17: "hiking"}.get(sport, name or "other"),
                 "total_m": total, "summary": summ, "pauses": pauses}


# ---------- TCX and GPX ----------
def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _time(s):
    s = s.strip().replace("Z", "+00:00")
    s = re.sub(r"(\.\d{6})\d+", r"\1", s)
    try:
        return datetime.fromisoformat(s).timestamp()
    except ValueError:
        raise RideError("unreadable time " + s[:30])


def _xml(b, item):
    """Yield every `item` element (by local name) of an XML file, then drop it, so a big file never sits in memory as
    a whole tree (the container has 48 MB). A DOCTYPE is refused (entity expansion). Also yields ("start", element)
    for the Activity element, whose Sport attribute TCX needs."""
    if re.search(rb"<!(DOCTYPE|ENTITY)", b[:4096], re.I):
        raise RideError("XML with a DOCTYPE is refused")
    pp = ET.XMLPullParser(events=("start", "end"))
    try:
        for k in range(0, len(b), 65536):
            pp.feed(b[k:k + 65536])
            for ev, e in pp.read_events():
                n = _local(e.tag)
                if ev == "start" and n == "Activity":
                    yield "start", e
                elif ev == "end" and n == item:
                    yield "end", e
                    e.clear()
        pp.close()
    except ET.ParseError:
        raise RideError("damaged XML file")


def _hav(a, b):
    la1, lo1, la2, lo2 = map(radians, (a[0], a[1], b[0], b[1]))
    h = sin((la2 - la1) / 2) ** 2 + cos(la1) * cos(la2) * sin((lo2 - lo1) / 2) ** 2
    return 12742000 * asin(sqrt(h))


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def parse_tcx(b):
    pts, sport, cal = [], None, 0
    for ev, tp in _xml(b, "Trackpoint"):
        if ev == "start":
            sport = sport or tp.get("Sport")
            continue
        t = d = hr = sp = alt = None
        for c in tp.iter():
            n = _local(c.tag)
            if n == "Time" and c.text:
                t = _time(c.text)
            elif n == "DistanceMeters":
                d = _num(c.text)
            elif n == "AltitudeMeters":
                alt = _num(c.text)
            elif n == "Speed":                                  # ns3:TPX/Speed, m/s
                sp = _num(c.text)
            elif n == "Value" and c.text and hr is None:        # HeartRateBpm/Value
                hr = int(float(c.text))
        if t is not None:
            pts.append((t, d, hr, sp, alt, None))
        if len(pts) > MAX_POINTS:
            raise RideError("too many points")
    m = re.findall(rb"<Calories>(\d+)</Calories>", b)            # one per lap
    summ = {"calories": sum(int(x) for x in m)} if m and sum(int(x) for x in m) > 0 else {}
    return pts, {"sport": (sport or "other").lower(), "summary": summ}


def parse_gpx(b):
    pts, pos, dist = [], None, 0.0
    for ev, tp in _xml(b, "trkpt"):
        if ev == "start":
            continue
        t = hr = alt = tmp = None
        for c in tp.iter():
            n = _local(c.tag)
            if n == "time" and c.text:
                t = _time(c.text)
            elif n == "hr" and c.text:
                hr = int(float(c.text))
            elif n == "ele":
                alt = _num(c.text)
            elif n == "atemp":
                tmp = _num(c.text)
        try:
            p = (float(tp.get("lat")), float(tp.get("lon")))
        except (TypeError, ValueError):
            continue
        if pos is not None:
            dist += _hav(pos, p)
        pos = p
        if t is not None:
            pts.append((t, dist, hr, None, alt, tmp))
        if len(pts) > MAX_POINTS:
            raise RideError("too many points")
    return pts, {"sport": "other"}


def kind(b):
    """The format of a file from its content: "fit", "tcx", "gpx", or None."""
    if b[8:12] == b".FIT":
        return "fit"
    head = b[:2048].lower()
    return "tcx" if b"<trainingcenterdatabase" in head else "gpx" if b"<gpx" in head else None


def parse(b):
    """Detect the format from the content. Returns (points, info); a point is (unix time, metres since the start or
    None, heart rate or None, m/s or None, altitude m or None, temperature °C or None). info: sport, and from some
    files total_m, summary (elapsed_s, timer_s, calories, ascent_m, descent_m, max_kmh) and pauses [[stop, start]]."""
    parser = {"fit": parse_fit, "tcx": parse_tcx, "gpx": parse_gpx}.get(kind(b))
    if not parser:
        raise RideError("not a FIT, TCX or GPX file")
    return parser(b)


# ---------- conversion ----------
def convert(pts, cfg=None, total_m=None):
    """pts as returned by parse; total_m is the distance the file's summary states, used to rescale when the points
    carry no distance of their own (only speeds, which some exporters scale wrongly). Returns the ride: start, end, moving_s, dist_m, avg_hr, max_hr, steps and
    mins = [[minute start, steps], ...] (minutes with steps) and detail = [[minute start, km/h, heart rate or None], ...]
    (every minute with recording, stops included), or raises RideError."""
    c = dict(DEFAULTS, **(cfg or {}))
    pts = sorted({p[0]: p for p in pts if p[0] > 0}.values())
    if len(pts) < 2:
        raise RideError("fewer than 2 points with a time")
    pts = [p if p[3] is None or 0 <= p[3] <= 25 else (p[0], p[1], p[2], None) for p in pts]   # 25 m/s = 90 km/h
    scale = 1.0
    if total_m and not any(p[1] is not None for p in pts):
        est = sum(max(0.0, (a[3] + b[3]) / 2 * (b[0] - a[0])) for a, b in zip(pts, pts[1:])
                  if a[3] is not None and b[3] is not None and b[0] - a[0] <= 300)
        if est >= 0.5 * total_m:
            scale = total_m / est
        else:                                                   # speeds unusable too: spread the summary's distance over the time
            span = pts[-1][0] - pts[0][0]
            pts = [(p[0], total_m * (p[0] - pts[0][0]) / span, p[2], None) for p in pts]
    sec, dist, hrs, hrw = {}, {}, {}, {}
    last_hr = next((p[2] for p in pts if p[2]), None)
    total_d, moving, hr_all = 0.0, 0.0, []
    for a, b in zip(pts, pts[1:]):
        dt = b[0] - a[0]
        if a[1] is not None and b[1] is not None:
            dd = b[1] - a[1]
        else:                                                   # no distance in the file: speed times time
            sp = [x for x in (a[3], b[3]) if x is not None]
            dd = (sum(sp) / len(sp) * dt) if sp else 0.0
        dd = max(0.0, dd) * scale
        if dt > 300 or (dt > 30 and dd / dt < 1.0):             # a pause in the recording: nothing happened
            continue
        hr = [x for x in (a[2], b[2]) if x]
        h = sum(hr) / len(hr) if hr else last_hr
        if h:
            last_hr = h
            hr_all.append(h)
        total_d += dd
        moving += dt
        m = int(a[0]) // 60 * 60
        while m < b[0]:
            ov = min(b[0], m + 60) - max(a[0], m)
            if ov > 0:
                f = ov / dt
                sec[m] = sec.get(m, 0.0) + ov
                dist[m] = dist.get(m, 0.0) + dd * f
                if h:
                    hrs[m] = hrs.get(m, 0.0) + h * ov
                    hrw[m] = hrw.get(m, 0.0) + ov
            m += 60
    out, detail, total = [], [], 0
    for m in sorted(sec):
        kmh = dist[m] / sec[m] * 3.6
        detail.append([m, round(kmh, 1), round(hrs[m] / hrw[m]) if hrw.get(m) else None])
        if kmh < c["ride_stop_kmh"]:
            continue
        idx = [min(kmh / c["ride_ref_kmh"], 1.5)]
        if hrw.get(m, 0) >= sec[m] / 2:
            res = (hrs[m] / hrw[m] - c["hr_rest"]) / max(1, c["hr_max"] - c["hr_rest"])
            idx.append(min(max(res, 0) / (c["ride_ref_hr_pct"] / 100), 1.5))
        n = round(min(c["ride_max_spm"], c["ride_spm"] * sum(idx) / len(idx)) * sec[m] / 60)
        if n > 0:
            out.append([m, n])
            total += n
    if not out:
        raise RideError("no movement found in the file")
    start, end = pts[0][0], pts[-1][0]
    return {"id": hashlib.sha1(f"{int(start)}|{int(end)}|{round(total_d)}".encode()).hexdigest()[:12],
            "start": int(start), "end": int(end), "moving_s": int(moving), "dist_m": round(total_d),
            "avg_hr": round(sum(hr_all) / len(hr_all)) if hr_all else None,
            "max_hr": round(max(hr_all)) if hr_all else None, "steps": total, "mins": out,
            "detail": detail}


def _climb(alts, step=2.0):
    """Total ascent and descent of an altitude series, ignoring wiggles under `step` metres (GPS noise)."""
    up = down = 0.0
    ref = None
    for a in alts:
        if a is None:
            continue
        if ref is None:
            ref = a
        elif a - ref >= step:
            up += a - ref
            ref = a
        elif ref - a >= step:
            down += ref - a
            ref = a
    return round(up), round(down)


def details(pts, info, r):
    """Everything in the file for the ride's detail view: one column per channel at full resolution (t = seconds since
    the first point, d metres, v km/h, hr bpm, alt m, tmp °C; None where a point has no value), the pauses as
    [[from, to], ...] in the same seconds, and a summary. r is the converted ride (for distance and moving time)."""
    pts = sorted({p[0]: p for p in pts if p[0] > 0}.values())
    t0 = pts[0][0]
    cols = {k: [] for k in ("t", "d", "v", "hr", "alt", "tmp")}
    prev = None
    for p in pts:
        t, d, hr, sp, alt, tmp = (tuple(p) + (None, None))[:6]
        if sp is None or not 0 <= sp <= 25:                     # missing or impossible (over 90 km/h): from the distance
            sp = None
            if prev and d is not None and prev[1] is not None and 0 < t - prev[0] <= 30:
                sp = max(0.0, (d - prev[1]) / (t - prev[0]))
        cols["t"].append(round(t - t0, 1))
        cols["d"].append(round(d) if d is not None else None)
        cols["v"].append(round(sp * 3.6, 1) if sp is not None else None)
        cols["hr"].append(hr)
        cols["alt"].append(round(alt, 1) if alt is not None else None)
        cols["tmp"].append(tmp)
        prev = (t, d)
    for k in ("d", "v", "hr", "alt", "tmp"):                    # a channel the file does not have at all: left out
        if all(x is None for x in cols[k]):
            del cols[k]
    pauses = [[a - t0, b - t0] for a, b in info.get("pauses") or []]
    if not pauses:                                              # no timer events: the converter's rule
        for a, b in zip(pts, pts[1:]):
            dt = b[0] - a[0]
            dd = (b[1] - a[1]) if a[1] is not None and b[1] is not None else 0
            if dt > 300 or (dt > 30 and dd / dt < 1.0):
                pauses.append([round(a[0] - t0), round(b[0] - t0)])
    sm = dict(info.get("summary") or {})
    if "ascent_m" not in sm and "alt" in cols:
        sm["ascent_m"], sm["descent_m"] = _climb(cols["alt"])
    if "max_kmh" not in sm and "v" in cols:
        sm["max_kmh"] = max(x for x in cols["v"] if x is not None)
    sm.setdefault("elapsed_s", round(pts[-1][0] - t0))
    sm.update(dist_m=r["dist_m"], moving_s=r["moving_s"], avg_hr=r["avg_hr"], max_hr=r["max_hr"])
    if "tmp" in cols:
        tv = [x for x in cols["tmp"] if x is not None]
        sm["tmp_min"], sm["tmp_max"] = min(tv), max(tv)
    return {"t0": int(t0), "cols": cols, "pauses": pauses, "summary": sm}


def from_bytes(b, cfg=None):
    pts, info = parse(b)
    r = convert(pts, cfg, info.get("total_m"))
    r["sport"] = info["sport"]
    r["_details"] = details(pts, info, r)                      # not kept in rides.json: steps.py stores it in its own file
    return r


if __name__ == "__main__":
    for path in sys.argv[1:]:
        with open(path, "rb") as f:
            r = from_bytes(f.read())
        km, mv = r["dist_m"] / 1000, r["moving_s"] / 60
        print(f"{path}: {r['sport']}, {km:.2f} km in {mv:.0f} min moving ({km / mv * 60:.1f} km/h), heart rate "
              f"{r['avg_hr']}/{r['max_hr']}, {r['steps']} steps = {r['steps'] / mv:.0f}/min, id {r['id']}")
