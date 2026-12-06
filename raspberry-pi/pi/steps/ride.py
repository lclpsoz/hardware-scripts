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
    pts, sport, name, total = [], None, "", None
    for gm, r in _fit_messages(b):
        if gm == 20 and 253 in r:                               # record
            sp = r.get(73, r.get(6))
            pts.append((r[253] + FIT_EPOCH, r[5] / 100 if 5 in r else None, r[3] if 3 in r else None,
                        sp / 1000 if sp is not None else None))
        elif gm == 18 and sport is None:                        # session
            sport = r.get(5)
            total = r[9] / 100 if 9 in r else None
        elif gm == 12 and not name and isinstance(r.get(3), bytes):   # sport message: its name
            name = r[3].split(b"\0")[0].decode("utf-8", "replace")[:40]
        if len(pts) > MAX_POINTS:
            raise RideError("too many points")
    return pts, {"sport": {1: "running", 2: "cycling", 11: "walking", 17: "hiking"}.get(sport, name or "other"),
                 "total_m": total}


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


def _xml(b):
    if re.search(rb"<!(DOCTYPE|ENTITY)", b[:4096], re.I):
        raise RideError("XML with a DOCTYPE is refused")
    try:
        return ET.fromstring(b)
    except ET.ParseError:
        raise RideError("damaged XML file")


def _hav(a, b):
    la1, lo1, la2, lo2 = map(radians, (a[0], a[1], b[0], b[1]))
    h = sin((la2 - la1) / 2) ** 2 + cos(la1) * cos(la2) * sin((lo2 - lo1) / 2) ** 2
    return 12742000 * asin(sqrt(h))


def parse_tcx(b):
    pts = []
    root = _xml(b)
    sport = next((e.get("Sport") for e in root.iter() if _local(e.tag) == "Activity"), None)
    for tp in root.iter():
        if _local(tp.tag) != "Trackpoint":
            continue
        t = d = hr = None
        for c in tp.iter():
            n = _local(c.tag)
            if n == "Time" and c.text:
                t = _time(c.text)
            elif n == "DistanceMeters" and c.text:
                d = float(c.text)
            elif n == "Value" and c.text and hr is None:        # HeartRateBpm/Value
                hr = int(float(c.text))
        if t is not None:
            pts.append((t, d, hr, None))
        if len(pts) > MAX_POINTS:
            raise RideError("too many points")
    return pts, {"sport": (sport or "other").lower()}


def parse_gpx(b):
    pts, pos, dist = [], None, 0.0
    root = _xml(b)
    for tp in root.iter():
        if _local(tp.tag) != "trkpt":
            continue
        t = hr = None
        for c in tp.iter():
            n = _local(c.tag)
            if n == "time" and c.text:
                t = _time(c.text)
            elif n == "hr" and c.text:
                hr = int(float(c.text))
        try:
            p = (float(tp.get("lat")), float(tp.get("lon")))
        except (TypeError, ValueError):
            continue
        if pos is not None:
            dist += _hav(pos, p)
        pos = p
        if t is not None:
            pts.append((t, dist, hr, None))
        if len(pts) > MAX_POINTS:
            raise RideError("too many points")
    return pts, {"sport": "other"}


def parse(b):
    """Detect the format from the content. Returns (points, info); a point is (unix time, metres since the start or
    None, heart rate or None, m/s or None)."""
    if b[8:12] == b".FIT":
        return parse_fit(b)
    head = b[:2048].lower()
    if b"<trainingcenterdatabase" in head:
        return parse_tcx(b)
    if b"<gpx" in head:
        return parse_gpx(b)
    raise RideError("not a FIT, TCX or GPX file")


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


def from_bytes(b, cfg=None):
    pts, info = parse(b)
    r = convert(pts, cfg, info.get("total_m"))
    r["sport"] = info["sport"]
    return r


if __name__ == "__main__":
    for path in sys.argv[1:]:
        with open(path, "rb") as f:
            r = from_bytes(f.read())
        km, mv = r["dist_m"] / 1000, r["moving_s"] / 60
        print(f"{path}: {r['sport']}, {km:.2f} km in {mv:.0f} min moving ({km / mv * 60:.1f} km/h), heart rate "
              f"{r['avg_hr']}/{r['max_hr']}, {r['steps']} steps = {r['steps'] / mv:.0f}/min, id {r['id']}")
