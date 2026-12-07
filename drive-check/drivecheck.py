#!/usr/bin/env python3
"""drivecheck: is this USB stick or SSD genuine, and is it healthy?

It writes every byte of a drive with data that names its own position, reads
everything back and checks it, more than once, while it watches SMART, the
kernel log, speed and temperatures. A fake drive (one that claims more space
than it has) cannot pass: whatever it cannot hold comes back as zeros,
garbage, or a copy of data that belongs somewhere else.

DESTRUCTIVE: the drives you test are erased. System disks, disks in use and
anything mounted outside /media are refused.

  ./drivecheck.py list                 disks on this computer and which can be tested
  sudo ./drivecheck.py run sdb sdc     erase and test (2 passes; --hours 8 for a whole night)
  sudo ./drivecheck.py verify          after unplugging and replugging: did the data survive?
  ./drivecheck.py status -f            watch a running test from another terminal
  ./drivecheck.py report               print the results of the last run again
  ./drivecheck.py selftest             prove the checker catches fake and failing drives

Only the Python standard library is needed; smartctl (smartmontools) adds SMART.
"""

import argparse
import collections
import errno
import fcntl
import glob
import hashlib
import json
import math
import mmap
import multiprocessing
import os
import pwd
import queue
import re
import shutil
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from array import array
from datetime import datetime

VERSION = "1.0"
BLOCK = 4096                     # every 4 KiB block carries its own header
QPB = BLOCK // 8                 # 64-bit words per block
CHUNK = 8 << 20                  # one I/O request: 8 MiB
ZONE = 1 << 30                   # speed is recorded per 1 GiB of the drive
MAGIC = int.from_bytes(b"DRVCHK1\x00", "little")
BLKGETSIZE64 = 0x80081272

# ---------------------------------------------------------------- terminal look

STYLES = {"b": "1", "dim": "2", "it": "3", "red": "31", "green": "32", "yellow": "33", "blue": "34",
          "magenta": "35", "cyan": "36", "white": "37", "gray": "90", "bred": "91", "bgreen": "92",
          "byellow": "93", "bblue": "94", "bmagenta": "95", "bcyan": "96", "bwhite": "97"}
ACCENTS = ("bcyan", "bmagenta", "bblue", "byellow", "bgreen", "bwhite")
ANSI_SPLIT = re.compile(r"(\x1b\[[0-9;?]*[A-Za-z])")
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


class Term:
    UTF = dict(tl="╭", tr="╮", bl="╰", br="╯", h="─", v="│", full="█", parts=" ▏▎▍▌▋▊▉", shade="░",
               spark="▁▂▃▄▅▆▇█", ok="✔", bad="✘", warn="▲", dot="·", todo="·", arrow="→", pause="‖",
               spin="⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏", ell="…", dash="–", deg="°C")
    ASCII = dict(tl="+", tr="+", bl="+", br="+", h="-", v="|", full="#", parts="        ", shade=".",
                 spark="_.-~=+*#", ok="OK", bad="X", warn="!", dot="-", todo=".", arrow="->", pause="||",
                 spin="|/-\\", ell="~", dash="-", deg="C")

    def __init__(self, color=True, utf8=True):
        self.color = color
        self.g = self.UTF if utf8 else self.ASCII

    def __call__(self, text, style=""):
        if not self.color or not style:
            return text
        return "\x1b[%sm%s\x1b[0m" % (";".join(STYLES[s] for s in style.split()), text)


T = Term()


def setup_term(no_color=False, ascii_only=False):
    global T
    enc = (getattr(sys.stdout, "encoding", "") or "").lower()
    color = sys.stdout.isatty() and not no_color and not os.environ.get("NO_COLOR") \
        and os.environ.get("TERM", "") != "dumb"
    T = Term(color=color, utf8=enc.startswith("utf") and not ascii_only)


def plain(s):
    return ANSI_RE.sub("", s)


def vlen(s):
    return len(plain(s))


def clip(s, width):
    """Cut a styled string to `width` visible characters."""
    if vlen(s) <= width:
        return s
    if width <= 1:
        return T.g["ell"][:width]
    out, n = [], 0
    for part in ANSI_SPLIT.split(s):
        if not part:
            continue
        if part.startswith("\x1b["):
            out.append(part)
            continue
        take = part[:max(0, width - 1 - n)]
        out.append(take)
        n += len(take)
        if n >= width - 1:
            break
    return "".join(out) + ("\x1b[0m" if T.color else "") + T.g["ell"]


def pad(s, width):
    return s + " " * max(0, width - vlen(s))


def bar(frac, width, style="bgreen"):
    frac = min(max(frac or 0.0, 0.0), 1.0)
    width = max(1, width)
    cells = frac * width
    full = int(cells)
    rem = int((cells - full) * 8)
    s = T.g["full"] * full
    if full < width and rem:
        s += T.g["parts"][rem]
        full += 1
    return T(s, style) + T(T.g["shade"] * (width - full), "gray")


def spark(vals, width, vmax, style):
    """Speed along the drive: one cell per slice of the surface, dots where nothing ran yet."""
    if width <= 0:
        return ""
    if not vals:
        return T(T.g["todo"] * width, "gray")
    n = len(vals)
    cells = []
    for c in range(width):
        a = c * n // width
        b = max(a + 1, (c + 1) * n // width)
        seg = [v for v in vals[a:b] if v is not None]
        if not seg:
            cells.append(None)
        else:
            v = sum(seg) / len(seg)
            cells.append(0 if not vmax else min(7, max(0, int(v / vmax * 7.999))))
    out, run, kind = [], [], None
    for c in cells:
        k = "todo" if c is None else "val"
        if k != kind and run:
            out.append(T("".join(run), "gray" if kind == "todo" else style))
            run = []
        kind = k
        run.append(T.g["todo"] if c is None else T.g["spark"][c])
    if run:
        out.append(T("".join(run), "gray" if kind == "todo" else style))
    return "".join(out)


def box(left, right, lines, width, style):
    g = T.g
    left = " %s " % left if left else ""
    right = " %s " % right if right else ""
    fill = width - 4 - vlen(left) - vlen(right)
    if fill < 1:
        right = ""
        fill = width - 4 - vlen(left)
    if fill < 1:
        left = clip(left, max(1, width - 5))
        fill = max(1, width - 4 - vlen(left))
    out = [T(g["tl"] + g["h"], style) + left + T(g["h"] * fill, style) + right + T(g["h"] + g["tr"], style)]
    inner = width - 4
    for line in lines:
        out.append(T(g["v"], style) + " " + pad(clip(line, inner), inner) + " " + T(g["v"], style))
    out.append(T(g["bl"] + g["h"] * (width - 2) + g["br"], style))
    return out


class Screen:
    """A live area at the bottom of the terminal that redraws in place; log lines scroll above it."""

    def __init__(self, logfile=None):
        self.live = sys.stdout.isatty()
        self.lines = []
        self.drawn = 0
        self.logfile = logfile
        self.lock = threading.Lock()
        if self.live:
            self._w("\x1b[?25l")

    def _w(self, s):
        if not self.live:
            return
        try:
            sys.stdout.write(s)
            sys.stdout.flush()
        except (OSError, ValueError):
            self.live = False          # the terminal went away; keep testing, keep logging to files

    def _erase(self):
        return "\x1b[%dF\x1b[J" % self.drawn if self.drawn else ""

    def size(self):
        s = shutil.get_terminal_size((100, 40))
        return max(40, s.columns), max(10, s.lines)

    def draw(self, lines):
        with self.lock:
            if not self.live:
                return
            rows = self.size()[1]
            lines = lines[:max(1, rows - 1)]
            self._w(self._erase() + "\n".join(lines) + "\n")
            self.drawn = len(lines)
            self.lines = lines

    def log(self, text):
        with self.lock:
            if self.logfile:
                try:
                    self.logfile.write(datetime.now().strftime("%Y-%m-%d %H:%M:%S  ") + plain(text) + "\n")
                    self.logfile.flush()
                except (OSError, ValueError):
                    pass
            if self.live:
                body = "\n".join(self.lines) + "\n" if self.lines else ""
                self._w(self._erase() + text + "\x1b[K\n" + body)
                self.drawn = len(self.lines)
            else:
                say(text)

    def close(self):
        with self.lock:
            if self.live:
                self._w("\x1b[?25h")
            self.live = False


def say(text=""):
    try:
        print(text if T.color else plain(text), flush=True)
    except (OSError, ValueError):
        pass


# ---------------------------------------------------------------- numbers

def fsize(n, digits=1):
    if n is None:
        return "?"
    n = float(n)
    for unit, div in (("TB", 1e12), ("GB", 1e9), ("MB", 1e6), ("KB", 1e3)):
        if abs(n) >= div:
            return "%.*f %s" % (2 if unit == "TB" else digits, n / div, unit)
    return "%d B" % n


def fpos(off):
    return "the very start" if not off else fsize(off)


def plural(n, word):
    return "%s %s%s" % (fcount(n), word, "" if n == 1 else "s")


def fbytes(n):
    return "{:,}".format(int(n)) + " bytes"


def frate(bps):
    if not bps:
        return T.g["dash"]
    return "%.0f MB/s" % (bps / 1e6) if bps >= 1e7 else "%.1f MB/s" % (bps / 1e6)


def fdur(s):
    if s is None or s != s or s in (float("inf"), float("-inf")):
        return T.g["dash"]
    s = int(round(max(0, s)))
    if s < 60:
        return "%ds" % s
    m, s = divmod(s, 60)
    if m < 60:
        return "%dm %02ds" % (m, s)
    h, m = divmod(m, 60)
    if h < 48:
        return "%dh %02dm" % (h, m)
    d, h = divmod(h, 24)
    return "%dd %dh" % (d, h)


def fcount(n):
    return "{:,}".format(int(n))


def ftemp(t):
    return T.g["dash"] if t is None else "%d %s" % (round(t), T.g["deg"])


def now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ---------------------------------------------------------------- the system

def rd(path, default=""):
    try:
        with open(path) as fh:
            return fh.read().strip()
    except (OSError, ValueError):
        return default


def udev_props(devstr):
    props = {}
    for line in rd("/run/udev/data/b" + devstr).splitlines():
        if line.startswith("E:") and "=" in line:
            k, v = line[2:].split("=", 1)
            props[k] = v
    return props


USB_VENDORS = {"0951": "Kingston", "13fe": "Phison (Kingston)", "125f": "ADATA", "152d": "JMicron bridge",
               "174c": "ASMedia bridge", "0bda": "Realtek", "090c": "Silicon Motion", "1e3d": "Chipsbank",
               "048d": "ITE", "058f": "Alcor Micro", "0781": "SanDisk", "04e8": "Samsung", "8564": "Transcend",
               "1f75": "Innostor", "05e3": "Genesys Logic", "2109": "VIA Labs", "0480": "Toshiba",
               "1058": "Western Digital", "0bc2": "Seagate", "2537": "Norelsys", "067b": "Prolific",
               "18a5": "Verbatim", "154b": "PNY", "1307": "USBest", "abcd": "unbranded (fake-prone ID)"}

# What the maker promises, to put the measured speeds in context.
KNOWN_MODELS = (
    ("XS1000", "up to 1050 MB/s read, 1000 MB/s write, on a 10 Gbps USB port", 10000),
    ("SU650", "up to 520 MB/s read, 450 MB/s write, on SATA", None),
    ("DataTraveler", "Exodia S 128 GB: about 110 MB/s read, 40 MB/s write in reviews (no official figure)", 5000),
)


def known_model(model):
    for key, text, link in KNOWN_MODELS:
        if key.lower() in (model or "").lower():
            return {"spec": text, "link": link}
    return None


def usb_info(name):
    p = os.path.realpath("/sys/block/%s/device" % name)
    while p not in ("/", "") and not os.path.exists(p + "/idVendor"):
        p = os.path.dirname(p)
    if p in ("/", ""):
        return None
    port = os.path.basename(p)
    drv = os.path.realpath(p + "/%s:1.0/driver" % port)
    vid = rd(p + "/idVendor")
    return {"vid": vid, "pid": rd(p + "/idProduct"), "vendor_name": USB_VENDORS.get(vid, ""),
            "speed": int(rd(p + "/speed", "0") or 0), "version": rd(p + "/version"),
            "manufacturer": rd(p + "/manufacturer"), "product": rd(p + "/product"),
            "busnum": rd(p + "/busnum"), "devnum": rd(p + "/devnum"), "port": port,
            "maxpower": rd(p + "/bMaxPower"), "driver": os.path.basename(drv) if os.path.exists(drv) else ""}


def link_label(info):
    u = info.get("usb")
    if not u:
        return {"sata": "SATA", "nvme": "NVMe", "mmc": "SD card"}.get(info.get("tran"), info.get("tran") or "?")
    sp = u.get("speed") or 0
    s = {480: "USB 2.0 (480 Mbps)", 12: "USB 1.1", 5000: "USB 5 Gbps", 10000: "USB 10 Gbps",
         20000: "USB 20 Gbps"}.get(sp, "USB %s Mbps" % sp)
    return s + (" " + T.g["dot"] + " " + u["driver"].upper().replace("USB-STORAGE", "BOT") if u.get("driver") else "")


def link_cap(info):
    sp = (info.get("usb") or {}).get("speed") or 0
    return {480: 42e6, 5000: 450e6, 10000: 1050e6, 20000: 2000e6}.get(sp)


def list_disk_names():
    skip = re.compile(r"^(loop|ram|zram|sr|fd|dm-|md|nbd|mmcblk\d+boot|mmcblk\d+rpmb)")
    try:
        return sorted(n for n in os.listdir("/sys/block") if not skip.match(n))
    except OSError:
        return []


def disk_info(name):
    base = "/sys/block/" + name
    devstr = rd(base + "/dev")
    if not devstr:
        return None
    maj, mi = (int(x) for x in devstr.split(":"))
    props = udev_props(devstr)
    dev = os.path.realpath(base + "/device") if os.path.exists(base + "/device") else ""
    usb = usb_info(name)
    model = (rd(base + "/device/model") or props.get("ID_MODEL", "").replace("_", " ")).strip()
    vendor = rd(base + "/device/vendor").strip()
    if props.get("ID_ATA") == "1" or props.get("ID_BUS") == "ata":
        ata_model = re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)),
                           props.get("ID_MODEL_ENC", "")).strip() or props.get("ID_MODEL", "").replace("_", " ")
        if ata_model:
            model = ata_model
            if vendor.upper() in ("ATA", "USB", "USB3.0", "GENERIC", "JMICRON", "ASMT", "ASMEDIA", "REALTEK"):
                vendor = ""
    if usb:
        tran = "usb"
    elif name.startswith("nvme"):
        tran = "nvme"
    elif name.startswith("mmcblk"):
        tran = "mmc"
    elif "/ata" in dev or props.get("ID_BUS") == "ata":
        tran = "sata"
    else:
        tran = props.get("ID_BUS", "") or "?"
    parts = []
    for p in sorted(os.listdir(base)):
        if p.startswith(name) and os.path.exists("%s/%s/partition" % (base, p)):
            pp = udev_props(rd("%s/%s/dev" % (base, p)))
            parts.append({"name": p, "size": int(rd("%s/%s/size" % (base, p), "0")) * 512,
                          "fs": pp.get("ID_FS_TYPE", ""), "label": pp.get("ID_FS_LABEL", "")})
    holders = os.listdir(base + "/holders") if os.path.isdir(base + "/holders") else []
    for p in parts:
        hd = "%s/%s/holders" % (base, p["name"])
        holders += os.listdir(hd) if os.path.isdir(hd) else []
    scsi = os.path.basename(dev) if re.match(r"^\d+:\d+:\d+:\d+$", os.path.basename(dev)) else ""
    by_id = sorted(os.path.basename(l) for l in glob.glob("/dev/disk/by-id/*")
                   if os.path.realpath(l) == "/dev/" + name)
    return {"name": name, "path": "/dev/" + name, "devstr": devstr, "rdev": os.makedev(maj, mi),
            "size": int(rd(base + "/size", "0") or 0) * 512,
            "lbs": int(rd(base + "/queue/logical_block_size", "512") or 512),
            "pbs": int(rd(base + "/queue/physical_block_size", "512") or 512),
            "vendor": vendor, "model": model, "rev": (rd(base + "/device/rev") or rd(base + "/device/firmware_rev")).strip(),
            "serial": props.get("ID_SERIAL_SHORT") or rd(base + "/device/serial").strip(),
            "ata": props.get("ID_ATA") == "1" or any(b.startswith("ata-") for b in by_id),
            "ro": rd(base + "/ro") == "1", "removable": rd(base + "/removable") == "1",
            "fs": props.get("ID_FS_TYPE", ""), "pttype": props.get("ID_PART_TABLE_TYPE", ""),
            "tran": tran, "usb": usb, "scsi": scsi, "parts": parts, "holders": holders, "by_id": by_id}


def nice_model(info):
    v, m = info.get("vendor", ""), info.get("model", "")
    if v and v.upper() not in ("ATA", "USB", "GENERIC", "USB3.0") and not m.lower().startswith(v.lower()):
        return "%s %s" % (v, m)
    return m or "unknown model"


def devstr_disks(devstr):
    """The whole disks under a block device (through partitions, dm and md)."""
    p = "/sys/dev/block/" + devstr
    if not os.path.exists(p):
        return set()
    real = os.path.realpath(p)
    if os.path.exists(real + "/partition"):
        return {os.path.basename(os.path.dirname(real))}
    slaves = glob.glob(real + "/slaves/*")
    if slaves:
        out = set()
        for s in slaves:
            out |= devstr_disks(rd(s + "/dev"))
        return out
    return {os.path.basename(real)}


def path_disks(path):
    try:
        st = os.stat(path)
    except OSError:
        return set()
    if not stat.S_ISBLK(st.st_mode):
        return set()
    return devstr_disks("%d:%d" % (os.major(st.st_rdev), os.minor(st.st_rdev)))


def usage_map():
    """disk name -> list of (kind, mountpoint or path, source, fstype) for everything that uses it."""
    use = collections.defaultdict(list)
    unesc = lambda s: re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), s)
    for line in rd("/proc/self/mountinfo").splitlines():
        f = line.split()
        if "-" not in f:
            continue
        sep = f.index("-")
        devstr, mnt = f[2], unesc(f[4])
        fstype = f[sep + 1] if len(f) > sep + 1 else ""
        src = unesc(f[sep + 2]) if len(f) > sep + 2 else ""
        disks = set() if devstr.startswith("0:") else devstr_disks(devstr)
        if src.startswith("/dev/"):
            disks |= path_disks(src)
        for d in disks:
            use[d].append(("mount", mnt, src, fstype))
    for line in rd("/proc/swaps").splitlines()[1:]:
        dev = line.split()[0] if line.split() else ""
        for d in path_disks(dev):
            use[d].append(("swap", dev, dev, "swap"))
    return use


SYSTEM_MOUNTS = ("/", "/boot", "/boot/efi", "/efi", "/home", "/usr", "/var", "/opt", "/srv", "/tmp")


def fstab_mounts():
    unesc = lambda s: re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), s)
    out = set()
    for line in rd("/etc/fstab").splitlines():
        f = line.split()
        if len(f) >= 2 and not f[0].startswith("#"):
            out.add(unesc(f[1]).rstrip("/") or "/")
    return out


def check_disk(info, use, allow_internal=False, even_with_files=False):
    """(problems that forbid the test, automounted volumes we may unmount first)."""
    problems, unmount = [], []
    fstab = fstab_mounts()
    for kind, mnt, src, fstype in use.get(info["name"], []):
        if kind == "swap":
            problems.append("used as swap (%s)" % src)
        elif mnt in SYSTEM_MOUNTS:
            problems.append("system disk (holds %s)" % mnt)
        elif (mnt.startswith(("/media/", "/run/media/")) and mnt.rstrip("/") not in fstab
              and info["tran"] in ("usb", "mmc")):
            c = volume_contents(mnt)
            if c and c["entries"] and not even_with_files:
                problems.append("%s holds %d item%s (%s): copy them away first, or add --even-with-files"
                                % (mnt, c["entries"], "s" if c["entries"] != 1 else "", fsize(c["used"])))
            else:
                unmount.append((src, mnt, fstype))
        else:
            problems.append("mounted at %s%s" % (mnt, " (in /etc/fstab)" if mnt.rstrip("/") in fstab else ""))
    if info["holders"]:
        problems.append("in use by %s (LVM, RAID or encryption)" % ", ".join(sorted(set(info["holders"]))))
    if info["size"] <= 0:
        problems.append("no medium (size 0)")
    if info["ro"]:
        problems.append("write-protected")
    if info["tran"] not in ("usb", "mmc") and not allow_internal:
        problems.append("internal %s disk (add --allow-internal if you really mean it)" % info["tran"].upper())
    return problems, unmount


def volume_contents(mnt):
    try:
        names = [e.name for e in os.scandir(mnt)]
        st = os.statvfs(mnt)
        used = (st.f_blocks - st.f_bfree) * st.f_frsize
    except OSError:
        return None
    junk = {"lost+found", "System Volume Information", "$RECYCLE.BIN", ".Trashes", ".fseventsd", ".Spotlight-V100"}
    real = [n for n in names if n not in junk and not n.startswith(".Trash")]
    return {"entries": len(real), "used": used, "sample": sorted(real)[:4]}


def cpu_temp():
    best = None
    for h in glob.glob("/sys/class/hwmon/hwmon*"):
        if rd(h + "/name") not in ("coretemp", "k10temp", "zenpower", "cpu_thermal"):
            continue
        for lab in glob.glob(h + "/temp*_label"):
            if rd(lab).startswith("Package") or rd(lab) in ("Tctl", "Tdie"):
                v = rd(lab.replace("_label", "_input"))
                if v.lstrip("-").isdigit():
                    return int(v) / 1000
        vals = [int(rd(f)) for f in glob.glob(h + "/temp*_input") if rd(f).lstrip("-").isdigit()]
        if vals:
            best = max(vals) / 1000
    if best is not None:
        return best
    for z in glob.glob("/sys/class/thermal/thermal_zone*"):
        if rd(z + "/type") in ("x86_pkg_temp", "cpu-thermal", "cpu_thermal"):
            v = rd(z + "/temp")
            if v.lstrip("-").isdigit():
                return int(v) / 1000
    return None


def boot_id():
    return rd("/proc/sys/kernel/random/boot_id")


# ---------------------------------------------------------------- SMART

def smartctl_exe():
    return shutil.which("smartctl") or next((p for p in ("/usr/sbin/smartctl", "/sbin/smartctl")
                                             if os.path.exists(p)), None)


def smartctl(args, timeout=90):
    exe = smartctl_exe()
    if not exe:
        return None
    try:
        return subprocess.run([exe] + args, capture_output=True, text=True, timeout=timeout,
                              stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None


def smart_json(path, dtype, what="-x"):
    p = smartctl([what, "-j"] + (["-d", dtype] if dtype else []) + [path])
    if not p:
        return None
    try:
        return json.loads(p.stdout)
    except ValueError:
        return None


def smart_text(path, dtype):
    p = smartctl(["-x"] + (["-d", dtype] if dtype else []) + [path])
    return (p.stdout + p.stderr) if p else ""


def smart_usable(j):
    if not j:
        return False
    es = j.get("smartctl", {}).get("exit_status", 2)
    return not (es & 3) and any(k in j for k in ("ata_smart_attributes", "nvme_smart_health_information_log",
                                                  "power_on_time", "temperature"))


def smart_probe(info):
    """Find how to talk SMART to this drive: (device type or None if none works, json)."""
    if os.geteuid() != 0 or not smartctl_exe():
        return None, None
    # Behind USB only ask drives that answered ATA IDENTIFY already (udev saw them as ATA):
    # odd vendor commands can upset cheap USB sticks.
    types = ["sat"] if info["tran"] == "usb" and info["ata"] else [""]
    last = None
    for t in types:
        j = smart_json(info["path"], t)
        if smart_usable(j):
            return t, j
        last = j
    return None, last


WATCH_ATTR = re.compile(r"realloc|pending|uncorrect|crc|fail|bad_bl|offline_unc|retired|error_count|runtime_bad", re.I)
SKIP_ATTR = re.compile(r"ecc_rec|recover|corrected|raw_read_error|seek_error|hardware_ecc|soft_read", re.I)


def smart_summary(j):
    if not smart_usable(j):
        return None
    s = {"model": j.get("model_name"), "serial": j.get("serial_number"), "firmware": j.get("firmware_version"),
         "passed": j.get("smart_status", {}).get("passed"), "hours": j.get("power_on_time", {}).get("hours"),
         "cycles": j.get("power_cycle_count"), "temp": j.get("temperature", {}).get("current"),
         "capacity": j.get("user_capacity", {}).get("bytes"), "written": None, "lbas241": None, "watch": {},
         "attrs": {}}
    lbs = j.get("logical_block_size", 512) or 512
    for page in j.get("ata_device_statistics", {}).get("pages", []):
        for e in page.get("table", []):
            if e.get("name") == "Logical Sectors Written" and e.get("value") is not None and e.get("valid", True):
                s["written"] = e["value"] * lbs
    for a in j.get("ata_smart_attributes", {}).get("table", []):
        name, raw = a.get("name", "?"), a.get("raw", {}).get("value")
        s["attrs"][str(a.get("id"))] = {"name": name, "raw": raw, "value": a.get("value"),
                                        "thresh": a.get("thresh"), "failed": a.get("when_failed") or ""}
        if a.get("id") == 241:
            s["lbas241"] = raw
        if raw is not None and WATCH_ATTR.search(name) and not SKIP_ATTR.search(name):
            s["watch"][name] = raw
    nv = j.get("nvme_smart_health_information_log")
    if nv:
        s["written"] = nv.get("data_units_written", 0) * 512000
        s["watch"].update({"media_errors": nv.get("media_errors", 0), "critical_warning": nv.get("critical_warning", 0)})
        s["hours"] = nv.get("power_on_hours", s["hours"])
        s["cycles"] = nv.get("power_cycles", s["cycles"])
        s["used_pct"] = nv.get("percentage_used")
    return s


# ---------------------------------------------------------------- kernel log

KL_ERR = re.compile(r"I/O error|critical medium|medium error|critical target|unrecovered read|Buffer I/O|"
                    r"blk_update_request|uncorrectable|Sense Key : (Medium|Hardware)", re.I)
KL_RESET = re.compile(r"reset (SuperSpeed|high-speed|full-speed|Super ?Speed ?Plus)|uas_eh_|device reset|"
                      r"host reset|link reset|abort", re.I)
KL_GONE = re.compile(r"USB disconnect|offline device|Device offlined|rejecting I/O to offline|"
                     r"capacity change from \d+ to 0", re.I)


def drive_tokens(info):
    n = info["name"]
    t = ["[%s]" % n, "dev %s," % n, "dev %s " % n, " %s: " % n]
    if info.get("scsi"):
        t += ["sd %s:" % info["scsi"], "scsi %s:" % info["scsi"], "scsi host%s:" % info["scsi"].split(":")[0]]
    if info.get("usb"):
        t.append("usb %s:" % info["usb"]["port"])
    return t


def klog_scan(since_epoch, tokens):
    """{key: {"errors", "resets", "gone", "lines"}} for kernel messages since the start that name a drive."""
    out = {k: {"errors": 0, "resets": 0, "gone": 0, "lines": []} for k in tokens}
    exe = shutil.which("journalctl")
    if not exe:
        return out
    try:
        p = subprocess.run([exe, "-k", "--no-pager", "-q", "-o", "short-iso", "--since", "@%d" % int(since_epoch)],
                           capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return out
    for line in p.stdout.splitlines():
        for k, toks in tokens.items():
            if any(t in line for t in toks):
                r = out[k]
                hit = False
                if KL_GONE.search(line):
                    r["gone"] += 1
                    hit = True
                elif KL_ERR.search(line):
                    r["errors"] += 1
                    hit = True
                elif KL_RESET.search(line):
                    r["resets"] += 1
                    hit = True
                if hit:
                    r["lines"].append(line)
                    del r["lines"][:-40]
    return out


# ---------------------------------------------------------------- the test pattern
#
# Every 4 KiB block starts with four 64-bit words: MAGIC, the pass nonce, the pass
# number and the block's own byte offset; the rest is pseudo-random bytes from a
# per-pass seed. A block that comes back different tells what went wrong: a block
# with our nonce but another offset was written somewhere else (the drive wraps
# around: fake capacity); another pass's nonce means our write was lost; zeros,
# 0xFF or noise mean the data never stuck; a correct header with a few flipped bits
# is worn or failing flash.

KIND_TEXT = {"aliased": "wrapped (data from another place)", "stale": "old data (write lost)",
             "zeros": "reads back as zeros", "ones": "reads back as FF", "bitflips": "with a few flipped bits",
             "corrupt": "corrupted", "unreadable": "unreadable (I/O error)"}


class Pattern:
    def __init__(self, seed_hex, pass_no, nonce):
        self.pass_no, self.nonce = pass_no, nonce
        base = bytearray(hashlib.shake_256(bytes.fromhex(seed_hex) + pass_no.to_bytes(4, "little")).digest(CHUNK))
        nb = CHUNK // BLOCK
        with memoryview(base) as mv, mv.cast("Q") as q:
            q[0::QPB] = array("Q", [MAGIC]) * nb
            q[1::QPB] = array("Q", [nonce]) * nb
            q[2::QPB] = array("Q", [pass_no]) * nb
        if base[510:512] == b"\x55\xaa":      # never look like a partition table to the kernel
            base[510] ^= 0xFF
        self.base = base

    def fill(self, buf, off, n):
        """Write the expected bytes for [off, off+n) into buf (off is a multiple of CHUNK)."""
        assert off % CHUNK == 0 and n % 512 == 0 and 0 < n <= CHUNK
        with memoryview(buf) as whole, whole[:n] as mv:
            mv[:] = memoryview(self.base)[:n]
            with mv.cast("Q") as q:
                q[3::QPB] = array("Q", range(off, off + -(-n // BLOCK) * BLOCK, BLOCK))

    def classify(self, got, exp, off, known):
        """Why a block at `off` came back as `got` instead of `exp`: (kind, detail)."""
        if len(got) >= 32:
            m, nonce, _pno, o = struct.unpack_from("<4Q", got)
            if m == MAGIC:
                if nonce == self.nonce:
                    if o != off:
                        return "aliased", o
                    bits = (int.from_bytes(got, "little") ^ int.from_bytes(exp, "little")).bit_count()
                    return ("bitflips" if bits <= 64 else "corrupt"), bits
                return "stale", known.get(nonce)
        if got.count(0) == len(got):
            return "zeros", None
        if got.count(0xFF) == len(got):
            return "ones", None
        return "corrupt", None


# ---------------------------------------------------------------- drive access

class _FullIO:
    def write(self, mv, off):
        done, n = 0, len(mv)
        while done < n:
            k = os.pwrite(self.fd, mv[done:], off + done)
            if k <= 0:
                raise OSError(errno.EIO, "short write")
            done += k

    def read(self, mv, off):
        done, n = 0, len(mv)
        while done < n:
            k = os.preadv(self.fd, [mv[done:]], off + done)
            if k <= 0:
                raise OSError(errno.EIO, "unexpected end of device")
            done += k

    def flush(self):
        os.fsync(self.fd)

    def close(self):
        try:
            os.close(self.fd)
        except OSError:
            pass


class BlockDev(_FullIO):
    """A whole disk opened O_DIRECT (no page cache), O_EXCL (nobody can mount it meanwhile)
    and flock'ed (udev leaves it alone until we close it)."""

    def __init__(self, info, write):
        flags = (os.O_RDWR if write else os.O_RDONLY) | os.O_DIRECT | os.O_EXCL | os.O_CLOEXEC
        self.devstr, self.sys = info["devstr"], "/sys/class/block/" + info["name"]
        fd = os.open(info["path"], flags)
        try:
            st = os.fstat(fd)
            if not stat.S_ISBLK(st.st_mode) or st.st_rdev != info["rdev"]:
                raise RuntimeError("%s is not the disk that was checked (it changed)" % info["path"])
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            size = struct.unpack("Q", fcntl.ioctl(fd, BLKGETSIZE64, bytes(8)))[0]
            if size != info["size"]:
                raise RuntimeError("%s now reports %d bytes, not %d" % (info["path"], size, info["size"]))
            ino = os.stat(self.sys).st_ino
        except BaseException:
            os.close(fd)
            raise
        self.fd, self.size, self.ino = fd, size, ino

    def gone(self):
        try:
            return rd(self.sys + "/dev") != self.devstr or os.stat(self.sys).st_ino != self.ino
        except OSError:
            return True


SCSI_TIMEOUT = 90


def raise_timeout(name):
    """Slow flash can pause for a while under sustained writes: give commands 90 s, not 30,
    so a pause is not mistaken for a dead drive. Returns the old value to restore."""
    path = "/sys/block/%s/device/timeout" % name
    old = rd(path)
    if old.isdigit() and int(old) < SCSI_TIMEOUT:
        try:
            with open(path, "w") as fh:
                fh.write(str(SCSI_TIMEOUT))
            return old
        except OSError:
            pass
    return None


def restore_timeout(name, old):
    if old:
        try:
            with open("/sys/block/%s/device/timeout" % name, "w") as fh:
                fh.write(old)
        except OSError:
            pass


class FileDev(_FullIO):
    """A plain file standing in for a drive (selftest)."""

    def __init__(self, path, size, create=True):
        if create:
            with open(path, "wb") as fh:
                fh.truncate(size)
        self.fd, self.size = os.open(path, os.O_RDWR), size

    def gone(self):
        return False


class Sim:
    """Wraps a FileDev to behave like a broken or fake drive."""

    def __init__(self, inner, rate=None):
        self.inner, self.size, self.rate = inner, inner.size, rate

    def _slow(self, n):
        if self.rate:
            time.sleep(n / self.rate)

    def write(self, mv, off):
        self._slow(len(mv))
        self.inner.write(mv, off)

    def read(self, mv, off):
        self._slow(len(mv))
        self.inner.read(mv, off)

    def flush(self):
        self.inner.flush()

    def gone(self):
        return False

    def close(self):
        self.inner.close()


class SimWrap(Sim):
    """Fake capacity, the classic kind: addresses wrap around after `real` bytes."""

    def __init__(self, inner, real, rate=None):
        super().__init__(inner, rate)
        self.real = real

    def write(self, mv, off):
        self._slow(len(mv))
        self.inner.write(mv, off % self.real)

    def read(self, mv, off):
        self._slow(len(mv))
        self.inner.read(mv, off % self.real)


class SimDrop(Sim):
    """Fake capacity: writes past `real` vanish, reads there return zeros."""

    def __init__(self, inner, real, rate=None):
        super().__init__(inner, rate)
        self.real = real

    def write(self, mv, off):
        self._slow(len(mv))
        if off < self.real:
            self.inner.write(mv[:min(len(mv), self.real - off)], off)

    def read(self, mv, off):
        self._slow(len(mv))
        keep = max(0, min(len(mv), self.real - off))
        if keep:
            self.inner.read(mv[:keep], off)
        if keep < len(mv):
            mv[keep:] = bytes(len(mv) - keep)


class SimFlip(Sim):
    """Worn flash: one bit at `at` reads back flipped."""

    def __init__(self, inner, at, bit=3, rate=None):
        super().__init__(inner, rate)
        self.at, self.bit = at, bit

    def read(self, mv, off):
        super().read(mv, off)
        if off <= self.at < off + len(mv):
            mv[self.at - off] ^= 1 << self.bit


class SimReadErr(Sim):
    """A bad spot: reading the chunk that holds `at` fails."""

    def __init__(self, inner, at, rate=None):
        super().__init__(inner, rate)
        self.at = at

    def read(self, mv, off):
        if off <= self.at < off + len(mv):
            self._slow(len(mv))
            raise OSError(errno.EIO, "simulated read error")
        super().read(mv, off)


class SimUnplug(Sim):
    """A loose cable: the drive vanishes after `after` bytes have gone through it."""

    def __init__(self, inner, after, rate=None):
        super().__init__(inner, rate)
        self.left, self.dead = after, False

    def _io(self, fn, mv, off):
        if self.dead or self.left <= 0:
            self.dead = True
            raise OSError(errno.ENODEV, "simulated unplug")
        self.left -= len(mv)
        fn(mv, off)

    def write(self, mv, off):
        self._io(super().write, mv, off)

    def read(self, mv, off):
        self._io(super().read, mv, off)

    def gone(self):
        return self.dead


class SimStale(Sim):
    """Lazy firmware: after the first write, writes to [a, b) are silently ignored."""

    def __init__(self, inner, a, b, rate=None):
        super().__init__(inner, rate)
        self.a, self.b, self.seen = a, b, set()

    def write(self, mv, off):
        if self.a <= off < self.b and off in self.seen:
            self._slow(len(mv))
            return
        self.seen.add(off)
        super().write(mv, off)


# ---------------------------------------------------------------- one process per drive

def give(path, owner):
    """Files are written as root under the user's home: hand them back to the user."""
    if owner and os.geteuid() == 0:
        try:
            os.chown(path, owner[0], owner[1])
        except OSError:
            pass


def counted(r):
    """What one finished phase says about the drive itself: (write errors, read errors, bad blocks, kinds).
    A phase cut short by a disconnect is done again after the reconnect, so its I/O errors and unreadable
    blocks are put down to the connection. Wrong data that came back before the drop still counts."""
    kinds = dict(r.get("kinds") or {})
    if r.get("reason") != "disconnected":
        return r.get("werr", 0), r.get("rerr", 0), r.get("bad_blocks", 0), kinds
    kinds.pop("unreadable", None)
    return 0, 0, sum(kinds.values()), kinds


class PhaseStats:
    def __init__(self):
        self.bad = 0
        self.kinds = collections.Counter()
        self.first_bad = None
        self.good_after = 0              # good bytes seen after the first bad block
        self.ranges = []
        self.examples = []
        self.shifts = collections.Counter()
        self.explained = 0              # bad blocks inside chunks whose write had already failed

    def good(self, n):
        if self.first_bad is not None:
            self.good_after += n

    def add(self, off, n, kind, detail):
        blocks = -(-n // BLOCK)
        self.bad += blocks
        self.kinds[kind] += blocks
        if self.first_bad is None or off < self.first_bad:
            self.first_bad = off
        last = self.ranges[-1] if self.ranges else None
        if last and last[1] == off and last[2] == kind:
            last[1] = off + n
        elif len(self.ranges) < 5000:
            self.ranges.append([off, off + n, kind])
        if len(self.examples) < 20:
            self.examples.append([off, kind, detail])
        if kind == "aliased" and detail is not None and len(self.shifts) < 4000:
            self.shifts[abs(off - detail)] += 1

    def wrap(self):
        """How often the addresses repeat (the real size of a wrap-around fake), if they do."""
        g = 0
        for s, _ in self.shifts.most_common(64):
            g = math.gcd(g, s)
        return g or None


class Worker:
    def __init__(self, idx, io, job, q, stop, gate):
        self.idx, self.io, self.job, self.q, self.stop, self.gate = idx, io, job, q, stop, gate
        self.size = job["size"]
        self.zone = job.get("zone", ZONE)
        self.dir = job.get("dir")
        self.owner = job.get("owner")
        self.gone = False
        self.failed = False
        self.reconnects = 0
        self.failed_writes = set()

    # -- talking to the main process and to files
    def send(self, kind, data):
        self.q.put((kind, self.idx, data))

    def note(self, text):
        if not self.dir:
            return
        path = os.path.join(self.dir, "events.log")
        new = not os.path.exists(path)
        with open(path, "a") as fh:
            fh.write(datetime.now().strftime("%Y-%m-%d %H:%M:%S  ") + text + "\n")
        if new:
            give(path, self.owner)

    def event(self, level, text):
        self.send("ev", {"level": level, "text": text})
        self.note(text)

    def zone_done(self, k, phase, zi, nbytes, secs):
        mbps = nbytes / secs / 1e6 if secs > 0 else 0.0
        self.send("zone", {"pass": k, "phase": phase, "z": zi, "mbps": round(mbps, 1)})
        if self.dir:
            path = os.path.join(self.dir, "speed.csv")
            new = not os.path.exists(path)
            with open(path, "a") as fh:
                if new:
                    fh.write("time,pass,phase,zone,start_gb,end_gb,mb_per_s\n")
                fh.write("%s,%d,%s,%d,%.3f,%.3f,%.1f\n" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), k, phase,
                                                           zi, zi * self.zone / 1e9, (zi * self.zone + nbytes) / 1e9, mbps))
            if new:
                give(path, self.owner)

    def wait_gate(self):
        while not self.gate.is_set():
            if self.stop.is_set():
                return False
            self.gate.wait(1.0)
        return not self.stop.is_set()

    # -- the work
    def run(self):
        signal.signal(signal.SIGINT, signal.SIG_IGN)       # Ctrl-C is handled by the main process
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, lambda *_: self.stop.set())
        try:
            os.nice(5)
        except OSError:
            pass
        reason = "crashed"
        try:
            self.wbuf = mmap.mmap(-1, CHUNK)                 # page-aligned, as O_DIRECT needs
            self.rbuf = mmap.mmap(-1, CHUNK)
            self.ebuf = bytearray(CHUNK)
            reason = self.retention() if self.job["mode"] == "verify" else self.passes()
        except Exception:
            self.send("crash", {"trace": traceback.format_exc()})
            self.note("CRASH\n" + traceback.format_exc())
        self.send("done", {"reason": reason, "gone": self.gone})

    def passes(self):
        job = self.job
        known = {p["nonce"]: p["pass"] for p in job["plan"]}
        took = []
        for p in job["plan"]:
            k = p["pass"]
            if self.stop.is_set():
                return "stopped"
            if k > 1 and self.failed and not job.get("keep_going"):
                self.event("info", "no more passes: this drive already failed")
                return "failed"
            if k > 1 and job.get("hours"):
                left = job["hours"] * 3600 - (time.time() - job["t0"])
                if took and took[-1] * 1.05 > left:
                    self.event("info", "time budget reached: %d pass%s done" % (k - 1, "es" if k > 2 else ""))
                    return "time"
            t = time.time()
            pat = Pattern(p["seed"], k, p["nonce"])
            w = None
            while True:
                if w is None:
                    w = self.write_phase(pat, k)
                    if self.gone:
                        if self.reconnect():
                            w = None                 # data near the drop may be lost: write the pass again
                            continue
                        return "disconnected"
                    if w["upto"] == 0:
                        return "stopped"
                v = self.verify_phase(pat, k, w["upto"], known)
                if self.gone:
                    if self.reconnect():
                        continue                     # everything was flushed: just read it all again
                    return "disconnected"
                break
            took.append(time.time() - t)
            if w["werr"] or v["bad_blocks"] or v["rerr"]:
                self.failed = True
            if self.stop.is_set():
                return "stopped"
        return "done"

    def retention(self):
        job = self.job
        p = job["plan"][0]
        known = {x["nonce"]: x["pass"] for x in job.get("known", [])}
        pat = Pattern(p["seed"], p["pass"], p["nonce"])
        while True:
            v = self.verify_phase(pat, p["pass"], job["upto"], known, "recheck")
            if self.gone and self.reconnect():
                continue
            break
        if self.gone:
            return "disconnected"
        return "stopped" if v["reason"] == "stopped" else "done"

    def reconnect(self):
        """The drive vanished. Wait up to 2 minutes for one with the same serial number and size,
        check it like at the start (nothing mounted, nothing using it) and take it again."""
        if self.job.get("reopen"):                       # selftest: a simulated replug
            io = self.job["reopen"](self.reconnects) if self.reconnects < 3 else None
            if io is None:
                self.event("error", "it did not come back")
                return False
            self.io.close()
            self.io, self.gone = io, False
            self.reconnects += 1
            self.event("warn", "it came back (reconnect %d of 3): doing this part again" % self.reconnects)
            return True
        ident = self.job.get("ident")
        if not ident or not ident.get("serial") or self.reconnects >= 3 or self.stop.is_set():
            return False
        self.event("warn", "waiting up to 2 minutes for it to come back")
        deadline = time.time() + 120
        while time.time() < deadline and not self.stop.is_set():
            time.sleep(3)
            for n in list_disk_names():
                info = disk_info(n)
                if not info or info["serial"] != ident["serial"] or info["size"] != ident["size"]:
                    continue
                problems, unmount = check_disk(info, usage_map(), ident.get("allow_internal", False))
                if problems or unmount:
                    continue
                try:
                    io = BlockDev(info, write=self.job["mode"] == "run")
                except (OSError, RuntimeError):
                    continue
                old, self.io = self.io, io
                old.close()
                self.reconnects += 1
                self.gone = False
                self.send("renamed", {"name": n, "old_timeout": raise_timeout(n),
                                      "info": {k: info[k] for k in ("name", "path", "devstr", "scsi", "usb")}})
                self.event("warn", "it came back as %s (reconnect %d of 3): doing this part again" % (n, self.reconnects))
                return True
        self.event("error", "it did not come back")
        return False

    def io_error(self, what, off, e, count, consec):
        self.event("error", "%s error at %s: %s" % (what, fsize(off), e.strerror or e))
        if e.errno in (errno.ENODEV, errno.ENXIO, errno.ESHUTDOWN) or self.io.gone():
            self.gone = True
            self.event("error", "the drive disconnected")
            return "disconnected"
        if consec >= 8 or count >= 64:
            self.event("error", "giving up: too many %s errors" % what)
            return "too many %s errors" % what
        return ""

    def write_phase(self, pat, k):
        size, zone = self.size, self.zone
        self.send("phase", {"pass": k, "phase": "write", "total": size})
        self.failed_writes = set()
        off = werr = consec = 0
        active = zone_t = 0.0
        zstart, reason, last = 0, "", 0.0
        with memoryview(self.wbuf) as wv:
            while off < size:
                if not self.wait_gate():
                    reason = "stopped"
                    break
                n = min(CHUNK, size - off)
                pat.fill(self.wbuf, off, n)
                t0 = time.monotonic()
                try:
                    self.io.write(wv[:n], off)
                    consec = 0
                except OSError as e:
                    werr += 1
                    consec += 1
                    self.failed_writes.add(off)
                    reason = self.io_error("write", off, e, werr, consec)
                    if reason:
                        break
                dt = time.monotonic() - t0
                active += dt
                zone_t += dt
                off += n
                if off % zone == 0 or off == size:
                    t0 = time.monotonic()
                    try:
                        self.io.flush()                    # the drive must really have it, not just its cache
                    except OSError as e:
                        werr += 1
                        self.failed_writes.update(range(zstart, off, CHUNK))   # this whole zone is in doubt
                        self.event("error", "cache flush failed at %s: %s" % (fsize(off), e.strerror or e))
                    dt = time.monotonic() - t0
                    active += dt
                    zone_t += dt
                    self.zone_done(k, "write", zstart // zone, off - zstart, zone_t)
                    zstart, zone_t = off, 0.0
                now = time.monotonic()
                if now - last >= 0.5:
                    last = now
                    self.send("prog", {"done": off, "active": active, "werr": werr})
        if reason and off > zstart and not self.gone:
            try:
                self.io.flush()
            except OSError:
                pass
        res = {"pass": k, "phase": "write", "complete": off >= size and not reason, "upto": off,
               "werr": werr, "seconds": round(active, 3), "reason": reason}
        self.send("prog", {"done": off, "active": active, "werr": werr})
        self.send("phase_end", res)
        return res

    def verify_phase(self, pat, k, upto, known, phase="verify"):
        zone = self.zone
        self.send("phase", {"pass": k, "phase": phase, "total": upto})
        st = PhaseStats()
        off = rerr = consec = 0
        active = zone_t = 0.0
        zstart, reason, last = 0, "", 0.0
        with memoryview(self.rbuf) as rv:
            while off < upto:
                if not self.wait_gate():
                    reason = "stopped"
                    break
                n = min(CHUNK, upto - off)
                t0 = time.monotonic()
                ok = True
                try:
                    self.io.read(rv[:n], off)
                    consec = 0
                except OSError as e:
                    ok = False
                    rerr += 1
                    consec += 1
                    st.add(off, n, "unreadable", e.errno)
                    reason = self.io_error("read", off, e, rerr, consec)
                    if reason:
                        break
                dt = time.monotonic() - t0
                active += dt
                zone_t += dt
                if ok:
                    pat.fill(self.ebuf, off, n)
                    same = (self.ebuf == self.rbuf) if n == CHUNK else (self.ebuf[:n] == rv[:n])
                    if same:
                        st.good(n)
                    else:
                        before = st.bad
                        self.analyze(st, pat, off, n, known, rv)
                        self.report_bad(st, before)
                off += n
                if off % zone == 0 or off == upto:
                    self.zone_done(k, phase, zstart // zone, off - zstart, zone_t)
                    zstart, zone_t = off, 0.0
                now = time.monotonic()
                if now - last >= 0.5:
                    last = now
                    self.send("prog", self.vprog(off, active, rerr, st))
        res = {"pass": k, "phase": phase, "complete": off >= upto and not reason, "upto": off, "rerr": rerr,
               "bad_blocks": st.bad, "kinds": dict(st.kinds), "first_bad": st.first_bad,
               "good_after_first_bad": st.good_after, "wrap": st.wrap(), "seconds": round(active, 3),
               "reason": reason, "explained": st.explained, "ranges": st.ranges[:100], "examples": st.examples}
        if st.ranges and self.dir:
            path = os.path.join(self.dir, "bad-blocks-pass%d-%s.txt" % (k, phase))
            with open(path, "w") as fh:
                fh.write("# start_byte end_byte kind  (pass %d, %s)\n" % (k, phase))
                for a, b, kind in st.ranges:
                    fh.write("%d %d %s\n" % (a, b, kind))
            give(path, self.owner)
        self.send("prog", self.vprog(off, active, rerr, st))
        self.send("phase_end", res)
        return res

    @staticmethod
    def vprog(off, active, rerr, st):
        return {"done": off, "active": active, "rerr": rerr, "bad": st.bad, "kinds": dict(st.kinds),
                "first_bad": st.first_bad}

    def analyze(self, st, pat, off, n, known, rv):
        got, exp = bytes(rv[:n]), bytes(self.ebuf[:n])
        explained = off in self.failed_writes and self.job["mode"] == "run"
        for a in range(0, n, BLOCK):
            b = min(a + BLOCK, n)
            if got[a:b] == exp[a:b]:
                st.good(b - a)
            else:
                kind, detail = pat.classify(got[a:b], exp[a:b], off + a, known)
                st.add(off + a, b - a, kind, detail)
                if explained:
                    st.explained += 1

    def report_bad(self, st, before):
        if not before and st.bad:
            off, kind, detail = st.examples[0]
            if kind == "aliased":
                what = "it holds the data written at %s: the drive wraps around" % fpos(detail)
            elif kind == "bitflips":
                what = "%s flipped" % plural(detail, "bit")
            elif kind == "stale":
                what = "it still holds %s: the write was lost" % ("pass %d data" % detail if detail else "older data")
            else:
                what = KIND_TEXT.get(kind, kind)
            self.event("error", "first bad block at %s: %s" % (fpos(off), what))
        else:
            for mark in (100, 10000, 1000000, 100000000):
                if before < mark <= st.bad:
                    self.event("error", "%s bad blocks so far" % fcount(st.bad))


def worker_main(idx, io, job, q, stop, gate):
    Worker(idx, io, job, q, stop, gate).run()


# ---------------------------------------------------------------- main side: state and drawing

KIND_SHORT = {"aliased": "wrapped", "stale": "old data", "zeros": "zeros", "ones": "FF", "bitflips": "bit flips",
              "corrupt": "corrupted", "unreadable": "unreadable"}
PHASE_LOOK = {"write": ("WRITE", "byellow"), "verify": ("CHECK", "bcyan"), "recheck": ("RE-CHECK", "bmagenta")}
VERDICT_LOOK = {"PASS": ("ok", "bgreen"), "FAKE": ("bad", "bred"), "FAIL": ("bad", "bred"),
                "LINK": ("warn", "byellow"), "INCOMPLETE": ("warn", "byellow"), "ERROR": ("bad", "bred")}


class DriveState:
    KEYS = ("idx", "name", "model", "size", "link", "accent", "serial", "passes", "pass_no", "phase", "done",
            "total", "active", "rate_now", "werr", "rerr", "bad", "kinds", "first_bad", "zones", "nzones",
            "results", "temp", "temp_max", "paused", "finished", "end_reason", "gone", "crashed", "verdict",
            "notes", "eta_all", "stalled_for", "mode", "recheck_of", "hours", "cap")

    def __init__(self, **kw):
        self.idx, self.name, self.model, self.size, self.link, self.accent = 0, "?", "", 0, "", "bcyan"
        self.serial, self.passes, self.pass_no, self.phase, self.done, self.total = "", 1, 0, "waiting", 0, 0
        self.active, self.rate_now, self.werr, self.rerr, self.bad, self.kinds = 0.0, None, 0, 0, 0, {}
        self.first_bad, self.zones, self.nzones, self.results, self.temp, self.temp_max = None, {}, 1, [], None, None
        self.paused, self.finished, self.end_reason, self.gone, self.crashed = "", False, "", False, ""
        self.verdict, self.notes, self.eta_all, self.stalled_for, self.mode = None, [], None, 0, "run"
        self.recheck_of, self.hours, self.cap = None, None, None
        self.__dict__.update(kw)
        self.hist = collections.deque(maxlen=120)
        self.cur = {}
        self.last_prog = time.monotonic()

    def to_json(self):
        return {k: getattr(self, k) for k in self.KEYS}

    @classmethod
    def from_json(cls, d):
        return cls(**{k: v for k, v in d.items() if k in cls.KEYS})

    def refresh(self):
        """Totals over the finished phases plus the one running now."""
        c = self.cur
        self.werr, self.rerr, self.bad = c.get("werr", 0), c.get("rerr", 0), c.get("bad", 0)
        kinds = collections.Counter(c.get("kinds", {}))
        fbs = [c["first_bad"]] if c.get("first_bad") is not None else []
        for r in self.results:
            we, re_, b, ks = counted(r)
            if r["phase"] == "write":
                self.werr += we
                continue
            self.rerr += re_
            self.bad += b
            kinds.update(ks)
            if b and r.get("first_bad") is not None:
                fbs.append(r["first_bad"])
        self.kinds = dict(kinds)
        self.first_bad = min(fbs) if fbs else None

    def tick(self, now):
        if len(self.hist) >= 2:
            t1, d1 = self.hist[-1]
            t0, d0 = next(((t, d) for t, d in self.hist if t1 - t <= 15), self.hist[0])
            self.rate_now = (d1 - d0) / (t1 - t0) if t1 > t0 else None
        busy = not self.finished and not self.paused and self.phase in PHASE_LOOK
        self.stalled_for = now - self.last_prog if busy and now - self.last_prog > 60 else 0
        self.eta_all = self.estimate()

    def estimate(self):
        if self.finished:
            return 0
        rate = lambda phases: [r["upto"] / r["seconds"] for r in self.results
                               if r["phase"] in phases and r.get("seconds") and r.get("upto")]
        avg = self.done / self.active if self.active > 0 and self.done > 0 else None
        w = avg if self.phase == "write" and avg else (rate(("write",)) or [None])[-1]
        r = avg if self.phase in ("verify", "recheck") and avg else (rate(("verify", "recheck")) or [None])[-1]
        if r is None and w:
            r = min(w * 2.5, self.cap or float("inf"))    # reading is usually faster, up to what the link carries
        if self.mode != "run":
            return (self.total - self.done) / r if r and self.phase == "recheck" else None
        if not w or not r:
            return None
        left = 0.0
        if self.phase == "write":
            left += (self.total - self.done) / w + self.size / r
        elif self.phase == "verify":
            left += (self.total - self.done) / r
        left += max(0, self.passes - max(1, self.pass_no)) * (self.size / w + self.size / r)
        return left


def sep():
    return " " + T(T.g["dot"], "gray") + " "


def drive_title(ds):
    return T(ds.name, "b " + ds.accent) + sep() + T(ds.model, "b") + sep() + fsize(ds.size)


def speed_rows(ds, inner):
    allv = [v for zl in ds.zones.values() for v in (zl or []) if v]
    vmax = max(allv) if allv else 0
    k = max(1, ds.pass_no or 1)
    look = [("write", "write", "byellow"), ("verify", "check", "bcyan")] if ds.mode == "run" \
        else [("recheck", "check", "bmagenta")]
    rows = []
    for ph, label, sty in look:
        zl = ds.zones.get("%d/%s" % (k, ph))
        vals = [v for v in (zl or []) if v]
        stats = "%.0f%s%.0f MB/s" % (min(vals), T.g["dash"], max(vals)) if vals else ""
        w = inner - 6 - (len(stats) + 1 if stats else 0)
        rows.append(T(label.ljust(6), "dim") + spark(zl, w, vmax, sty) + (" " + T(stats, "dim") if stats else ""))
    return rows


def status_line(ds):
    g = T.g
    if ds.bad or ds.rerr or ds.werr:
        parts = []
        if ds.bad:
            parts.append("%s bad block%s" % (fcount(ds.bad), "s" if ds.bad != 1 else ""))
        if ds.werr:
            parts.append("%d write error%s" % (ds.werr, "s" if ds.werr != 1 else ""))
        if ds.rerr:
            parts.append("%d read error%s" % (ds.rerr, "s" if ds.rerr != 1 else ""))
        s = T(g["bad"] + " " + ", ".join(parts), "b bred")
        top = sorted(ds.kinds.items(), key=lambda kv: -kv[1])[:3]
        if top:
            s += T(" (" + ", ".join("%s %s" % (fcount(v), KIND_SHORT.get(k, k)) for k, v in top) + ")", "red")
        if ds.first_bad is not None:
            s += T(", first at " + fpos(ds.first_bad), "red")
    else:
        done = [r for r in ds.results if r["phase"] in ("verify", "recheck") and r["complete"]
                and not r["bad_blocks"] and not r["rerr"]]
        s = T(g["ok"] + " no errors so far", "bgreen")
        if done:
            s += sep() + T("%d full pass%s verified" % (len(done), "es" if len(done) > 1 else ""), "green")
    if ds.temp is not None:
        s += sep() + T("drive " + ftemp(ds.temp), "dim")
    return s


def drive_card(ds, width, compact=False, spin=""):
    g = T.g
    inner = width - 4
    right = T(ds.link, "dim")
    if ds.finished and ds.verdict:
        sym, sty = VERDICT_LOOK[ds.verdict["code"]]
        line = T(g[sym] + " " + ds.verdict["code"], "b " + sty) + "  " + ds.verdict["text"]
        return box(drive_title(ds), right, [line], width, ds.accent)
    if ds.mode == "run":
        head = T("pass ", "dim") + T("%d/%d" % (max(1, ds.pass_no), ds.passes), "b") + "  "
    else:
        head = T("pass %s data  " % ds.recheck_of, "dim")
    name, sty = PHASE_LOOK.get(ds.phase, ("", "gray"))
    if ds.finished or ds.phase not in PHASE_LOOK:
        lines = [head + T(("finished: %s" % ds.end_reason) if ds.finished else ("starting" + g["ell"]), "dim")]
    else:
        frac = ds.done / ds.total if ds.total else 0.0
        head += T(name.ljust(9), "b " + sty)
        tail = "  " + T("%5.1f%%" % (100 * frac), "b") + "  " + T("%s / %s" % (fsize(ds.done), fsize(ds.total)), "dim")
        lines = [head + bar(frac, max(8, inner - vlen(head) - vlen(tail)), sty) + tail]
        avg = ds.done / ds.active if ds.active > 0 and ds.done else None
        if ds.paused:
            lines.append(T(g["pause"] + " paused: " + ds.paused, "byellow"))
        elif ds.stalled_for:
            lines.append(T(g["warn"] + " no progress for %s: the drive is not answering and the kernel is retrying"
                           % fdur(ds.stalled_for), "byellow"))
        else:
            rem = (ds.total - ds.done) / avg if avg else None
            approx = "≈ " if g is Term.UTF else "~ "
            lines.append((T(spin, sty) + " " if spin else "") + T(frate(ds.rate_now or avg), "b") + T(" now", "dim")
                         + sep() + frate(avg) + T(" avg", "dim") + sep() + T("phase ends in ", "dim") + fdur(rem)
                         + sep() + T("drive done in ", "dim") + approx + fdur(ds.eta_all))
    if not compact:
        lines += speed_rows(ds, inner)
    lines.append(status_line(ds))
    if compact:
        lines = lines[:1] + lines[-1:]
    return box(drive_title(ds), right, lines, width, ds.accent)


def header_line(info, width):
    g = T.g
    left = T(" drivecheck ", "b bwhite") + T(g["dot"], "gray") + " " + T(info.get("title", ""), "b")
    items = ["elapsed " + T(fdur(info.get("elapsed")), "b")]
    cpu = info.get("cpu")
    if cpu is not None:
        items.append("CPU " + T(ftemp(cpu), "bred" if cpu >= 85 else "byellow" if cpu >= 75 else "bgreen"))
    if info.get("inhibited") is True:
        items.append(T("sleep blocked " + g["ok"], "green"))
    elif info.get("inhibited") is False:
        items.append(T("sleep NOT blocked", "byellow"))
    if info.get("stopping"):
        items.append(T("stopping" + g["ell"], "b byellow"))
    if info.get("stale"):
        items.append(T(info["stale"], "byellow"))
    s = left + "   " + sep().join(items)
    clock = datetime.now().strftime("%H:%M")
    return pad(clip(s, width - len(clock) - 1), width - len(clock)) + T(clock, "dim")


def footer_lines(info, width):
    lines = []
    if info.get("report"):
        lines.append(T(" Ctrl-C", "b") + T(" stops safely", "dim") + sep() + T("report ", "dim") + info["report"])
    if info.get("status_cmd"):
        lines.append(T(" watch from another terminal: ", "dim") + info["status_cmd"])
    return [clip(l, width) for l in lines]


def dashboard(states, info, width, height, spin=""):
    width = max(50, min(width - 1, 110))
    lines = [header_line(info, width), ""]
    for ds in states:
        lines += drive_card(ds, width, spin=spin)
    lines += [""] + footer_lines(info, width)
    if len(lines) > height - 1:
        lines = [header_line(info, width)]
        for ds in states:
            lines += drive_card(ds, width, compact=True, spin=spin)
        lines += footer_lines(info, width)[:1]
    return lines


# ---------------------------------------------------------------- verdicts

def cache_profile(zl, zone):
    """SSDs and many sticks write fast into a cache, then slower: find where it ran out."""
    v = [x for x in (zl or []) if x]
    if len(v) < 12:
        return None
    first = sorted(v[:max(3, len(v) // 20)])
    head = first[len(first) // 2]
    rest = sorted(v[len(v) // 2:])
    tail = rest[len(rest) // 2]
    if tail >= 0.7 * head:
        return None
    thr = (head + tail) / 2
    for i, x in enumerate(zl):
        if x and x < thr:
            return {"at": i * zone, "head": head, "tail": tail}
    return None


def smart_fact(b, a):
    s = a or b
    parts = []
    if s.get("passed") is True:
        parts.append("health PASSED")
    elif s.get("passed") is False:
        parts.append("health FAILED")
    if b and b.get("hours") is not None:
        parts.append("%s h powered before the test" % fcount(b["hours"]))
    if b and b.get("cycles") is not None:
        parts.append("%s power cycles" % fcount(b["cycles"]))
    if b and b.get("written") is not None:
        parts.append("%s written before the test" % fsize(b["written"]))
    if s.get("firmware"):
        parts.append("firmware " + s["firmware"])
    return " · ".join(parts) or "answered, but without the usual fields"


def smart_notes(b, a, wrote):
    notes = []
    if b:
        h, w = b.get("hours"), b.get("written")
        if b.get("passed") is False:
            notes.append(("bad", "SMART says the drive's health check FAILED"))
        if h is not None and h > 50:
            notes.append(("warn", "SMART says it was powered for %s h before this test; new drives show a few at most. "
                                  "It may have been used or returned." % fcount(h)))
        if w is not None and w > 100e9:
            notes.append(("warn", "SMART says %s had been written before this test; new drives show almost nothing."
                          % fsize(w)))
        if (h is None or h <= 50) and (w is None or w <= 100e9) and (h is not None or w is not None):
            notes.append(("ok", "SMART looks like a new drive: %s before this test" % " and ".join(
                x for x in (("%s h powered" % fcount(h)) if h is not None else "",
                            ("%s written" % fsize(w)) if w is not None else "") if x)))
    if b and a:
        for name, raw in sorted(a.get("watch", {}).items()):
            old = b.get("watch", {}).get(name)
            if old is not None and raw is not None and raw > old:
                notes.append(("bad", "SMART %s went from %s to %s during the test" % (name, old, raw)))
        if wrote > 10e9:
            if b.get("written") is not None and a.get("written") is not None:
                d = a["written"] - b["written"]
                if 0.9 <= d / wrote <= 1.25:
                    notes.append(("ok", "SMART counted %s of writes, we wrote %s: its counters are real"
                                  % (fsize(d), fsize(wrote))))
                else:
                    notes.append(("warn", "SMART counted %s of writes but we wrote %s" % (fsize(d), fsize(wrote))))
            elif b.get("lbas241") is not None and a.get("lbas241") is not None:
                d = a["lbas241"] - b["lbas241"]
                if d <= 0:
                    notes.append(("warn", "SMART's total-written counter did not move although we wrote %s: "
                                          "fake or frozen SMART data" % fsize(wrote)))
                else:
                    unit = wrote / d
                    near = min((512, 4096, 1 << 20, 32 << 20, 1 << 30, 1e9), key=lambda u: abs(math.log(unit / u)))
                    if abs(unit / near - 1) < 0.15:
                        notes.append(("ok", "SMART's total-written counter moved in step with our writes "
                                            "(one unit = %s): its counters are real" % fsize(near)))
                    else:
                        notes.append(("info", "SMART's total-written counter moved by %s for %s written"
                                      % (fcount(d), fsize(wrote))))
    return notes


def judge(ds, x):
    """Set ds.verdict {code, text, facts} and ds.notes [(level, text)] from the results."""
    info = x.get("info") or {}
    # a phase cut short by a disconnect is done again after the reconnect (see counted())
    dropped = [r for r in ds.results if r.get("reason") == "disconnected"]
    writes = [r for r in ds.results if r["phase"] == "write" and r not in dropped]
    allchecks = [r for r in ds.results if r["phase"] in ("verify", "recheck")]
    checks = [r for r in allchecks if r not in dropped]
    werr = sum(counted(r)[0] for r in writes)
    rerr = sum(counted(r)[1] for r in checks)
    kinds = collections.Counter()
    for r in allchecks:
        kinds.update(counted(r)[3])
    bad = sum(kinds.values())
    silent = bad - kinds.get("unreadable", 0) - sum(r.get("explained", 0) for r in allchecks)
    k = x.get("klog") or {}
    link_trouble = bool(ds.gone or dropped or k.get("resets") or k.get("gone"))
    need = x.get("expect_upto") or ds.size
    clean = [r for r in checks if r["complete"] and r["upto"] >= need and not r["bad_blocks"] and not r["rerr"]]
    r1 = next((r for r in checks if r.get("bad_blocks") or r.get("rerr")), None)
    real = None
    if ds.crashed:
        code, text = "ERROR", "the checker itself crashed; see drivecheck.log in the report folder"
    elif not silent and (rerr or werr or bad or ds.gone) and link_trouble:
        code, text = "LINK", ("the USB connection failed during the test (%s), but no wrong data came back%s. That "
                              "points at the adapter, cable, port or power rather than the drive: test it again "
                              "another way." % (", ".join(x for x in (
                                  plural(k.get("resets", 0), "link reset") if k.get("resets") else "",
                                  "disconnected" if ds.gone or dropped or k.get("gone") else "",
                                  plural(werr + rerr, "I/O error") if werr + rerr else "") if x),
                                  (" and %s fully verified before" % plural(len(clean), "pass")) if clean else ""))
    elif bad or rerr or werr:
        wrap = r1.get("wrap") if r1 else None
        nb = r1.get("bad_blocks", 0) if r1 else 0
        if wrap and wrap < ds.size and r1["kinds"].get("aliased", 0) * 4 >= nb:
            real = wrap
            code, text = "FAKE", "addresses wrap around every %s: only about %s is real storage, but it claims %s" % (
                fsize(wrap), fsize(wrap), fsize(ds.size))
        elif (ds.mode == "run" and r1 and r1["complete"] and r1.get("first_bad") is not None
              and not r1.get("good_after_first_bad") and ds.size - r1["first_bad"] >= 64 * BLOCK):
            real = r1["first_bad"]
            code, text = "FAKE", "only the first %s keep data, everything after that is lost; it claims %s" % (
                fsize(real), fsize(ds.size))
        else:
            parts = []
            if bad:
                parts.append("%s bad block%s" % (fcount(bad), "s" if bad != 1 else ""))
            if werr:
                parts.append("%d write error%s" % (werr, "s" if werr != 1 else ""))
            if rerr:
                parts.append("%d read error%s" % (rerr, "s" if rerr != 1 else ""))
            code, text = "FAIL", ", ".join(parts) + (" (first at %s)" % fsize(ds.first_bad)
                                                     if ds.first_bad is not None else "")
    elif ds.gone:
        code, text = "FAIL", "the drive disconnected during the test"
    elif clean:
        if ds.mode == "run":
            code, text = "PASS", "all %s are real, every byte written and read back correctly (%d pass%s)" % (
                fsize(ds.size), len(clean), "es" if len(clean) > 1 else "")
        else:
            code, text = "PASS", "everything written in pass %s is still there, byte for byte" % ds.recheck_of
    else:
        code, text = "INCOMPLETE", "stopped before %s finished (%s)" % (
            "one full write and check" if ds.mode == "run" else "the whole drive was re-read", ds.end_reason or "?")

    facts = []
    if ds.mode == "run":
        verified = max((r["upto"] for r in clean), default=0)
        seen = max((r["upto"] for r in allchecks), default=0)
        if real is not None:
            facts.append(("capacity", "claims %s (%s) · real about %s" % (fsize(ds.size), fbytes(ds.size), fsize(real))))
        elif verified:
            facts.append(("capacity", "%s claimed (%s) · %s verified%s" % (
                fsize(ds.size), fbytes(ds.size), fsize(verified), " (all of it)" if verified >= ds.size else "")))
        else:
            facts.append(("capacity", "%s claimed (%s) · %s" % (fsize(ds.size), fbytes(ds.size), (
                "all of it read back, not all correctly" if any(r["complete"] and r["upto"] >= need for r in checks)
                else "read back up to %s, then it stopped" % fsize(seen) if seen else "nothing read back yet"))))
    wrote = sum(r["upto"] for r in ds.results if r["phase"] == "write")
    readn = sum(r["upto"] for r in ds.results if r["phase"] != "write")
    facts.append(("data", " · ".join(([("%s written" % fsize(wrote))] if wrote else []) + [
        "%s read back and compared" % fsize(readn), plural(bad, "bad block"), plural(werr + rerr, "I/O error")])))
    if bad:
        facts.append(("bad blocks", ", ".join("%s %s" % (fcount(v), KIND_TEXT.get(kk, kk))
                                              for kk, v in sorted(kinds.items(), key=lambda kv: -kv[1]) if v)))
    zone = x.get("zone", ZONE)
    ws = [r for r in writes if r.get("seconds") and r["upto"]]
    if ws:
        t = "%s average" % frate(sum(r["upto"] for r in ws) / sum(r["seconds"] for r in ws))
        cp = cache_profile(ds.zones.get("1/write"), zone)
        if cp:
            t += " · %.0f MB/s for the first %s, then %.0f MB/s (its fast cache filled up, which is normal)" % (
                cp["head"], fsize(cp["at"]), cp["tail"])
        facts.append(("write speed", t))
    cs = [r for r in checks if r.get("seconds") and r["upto"]]
    if cs:
        t = "%s average" % frate(sum(r["upto"] for r in cs) / sum(r["seconds"] for r in cs))
        zl = [v for key, z in ds.zones.items() if not key.endswith("/write") for v in (z or []) if v]
        if len(zl) > 3:
            t += " · slowest stretch %.0f MB/s" % min(zl)
        facts.append(("read speed", t))
    km = known_model(info.get("model"))
    if km:
        facts.append(("maker spec", km["spec"]))
    u = info.get("usb")
    link = link_label(info)
    if u:
        link += " · USB ID %s:%s%s" % (u["vid"], u["pid"], " (%s)" % u["vendor_name"] if u.get("vendor_name") else "")
    k = x.get("klog")
    if k:
        link += " · kernel log: %d error%s, %d reset%s" % (k["errors"], "s" if k["errors"] != 1 else "",
                                                           k["resets"], "s" if k["resets"] != 1 else "")
    facts.append(("link", link))
    sb, sa = x.get("smart_before"), x.get("smart_after")
    if sb or sa:
        facts.append(("SMART", smart_fact(sb, sa)))
    elif "smart_before" in x:
        facts.append(("SMART", "not available (normal for USB sticks)" if info.get("tran") == "usb" and not info.get("ata")
                      else "not available"))
    if ds.temp_max is not None or x.get("cpu_max") is not None:
        facts.append(("temperature", " · ".join(s for s in (
            ("drive max " + ftemp(ds.temp_max)) if ds.temp_max is not None else "",
            ("CPU max " + ftemp(x["cpu_max"])) if x.get("cpu_max") is not None else "") if s)))
    ident = []
    if info.get("serial"):
        ident.append("serial " + info["serial"])
    s = sa or sb
    if s and s.get("model") and s["model"].lower() not in (ds.model or "").lower():
        ident.append("SMART model " + s["model"])
    if ident:
        facts.append(("identity", " · ".join(ident) + " (compare with the label on the drive or box)"))

    notes = smart_notes(sb, sa, wrote)
    times = lambda n: {1: "once", 2: "twice"}.get(n, "%d times" % n)
    if dropped or ds.gone:
        back = max(0, len(dropped) - (1 if ds.gone else 0))
        if not ds.gone:
            notes.append(("warn", "the connection dropped %s; %sthe drive came back and that part was done again "
                                  "from the start" % (times(len(dropped)), "each time " if len(dropped) > 1 else "")))
        elif back:
            notes.append(("bad", "the connection dropped %s; the drive came back %s and that part was done again, "
                                 "then it stayed away" % (times(len(dropped)), times(back))))
        else:
            notes.append(("bad", "the connection dropped and the drive did not come back"))
    if k:
        lvl = "warn" if code == "PASS" else "bad"
        if k.get("gone"):
            notes.append((lvl, "the kernel saw it disconnect during the test (kernel.log in the report folder)"))
        if k.get("errors"):
            notes.append((lvl, "the kernel logged %d I/O error message%s for it (kernel.log in the report folder)"
                          % (k["errors"], "s" if k["errors"] != 1 else "")))
        if k.get("resets"):
            notes.append(("warn", "the kernel reset its link %d time%s: usually the cable, port, hub or adapter. If "
                                  "errors came with them, test again on another port." % (k["resets"], "s" if k["resets"] != 1 else "")))
    if u and u.get("speed") and u["speed"] < 5000:
        notes.append(("warn", "it ran at USB 2.0 speed (480 Mbps): use a USB 3 port and cable to see its real speed"))
    if km and km["link"] and u and u.get("speed") and u["speed"] < km["link"]:
        notes.append(("info", "its speed rating needs a %d Gbps port; this port runs at %d Gbps, so about %s is "
                              "the most it can do here" % (km["link"] // 1000, u["speed"] // 1000,
                                                           "450 MB/s" if u["speed"] >= 5000 else "40 MB/s")))
    if ds.mode == "verify" and x.get("replugged") is False:
        notes.append(("warn", "it was not unplugged since the test: this shows the data is still there, "
                              "not that it survives a power-off"))
    ds.verdict = {"code": code, "text": text, "facts": facts}
    ds.notes = notes
    return ds.verdict


def judge_safely(ds, x, session):
    """judge(), but a bug in it must not cost the report of a whole night: the raw results stay in run.json."""
    try:
        return judge(ds, x)
    except Exception:
        session.log(ds, "error", "could not judge the results (a bug in drivecheck): details in drivecheck.log")
        if session.logfile:
            try:
                session.logfile.write(traceback.format_exc() + "\n")
                session.logfile.flush()
            except (OSError, ValueError):
                pass
        ds.verdict = {"code": "ERROR", "text": "drivecheck could not judge the results (a bug); the raw results "
                                              "are in run.json and drivecheck.log", "facts": []}
        ds.notes = []
        return ds.verdict


# ---------------------------------------------------------------- the final report

def wrap_styled(text, width, style, first, indent):
    import textwrap
    rows = textwrap.wrap(text, max(10, width)) or [""]
    return [(first if i == 0 else indent) + T(r, style) for i, r in enumerate(rows)]


def summary_card(ds, width):
    g = T.g
    v = ds.verdict or {"code": "INCOMPLETE", "text": ds.end_reason or "", "facts": []}
    sym, sty = VERDICT_LOOK[v["code"]]
    inner = width - 4
    head = T("%s %s" % (g[sym], v["code"]), "b " + sty) + "  "
    lines = wrap_styled(v["text"], inner - vlen(head), "b", head, " " * vlen(head))
    lines.append("")
    for label, text in v.get("facts", []):
        lines += wrap_styled(text, inner - 13, "", T(label.ljust(13), "dim"), " " * 13)
    if ds.notes:
        lines.append("")
        for level, text in ds.notes:
            s2, st2 = {"ok": ("ok", "green"), "warn": ("warn", "byellow"), "bad": ("bad", "bred"),
                       "info": ("dot", "")}[level]
            lines += wrap_styled(text, inner - 2, st2 if level != "ok" else "", T(g[s2], st2 or "dim") + " ", "  ")
    return box(drive_title(ds), T(ds.link, "dim"), lines, width, sty)


def summary_lines(states, title):
    g = T.g
    width = max(60, min(shutil.get_terminal_size((100, 40)).columns - 1, 100))
    codes = [(ds.verdict or {}).get("code", "INCOMPLETE") for ds in states]
    n, ok = len(codes), codes.count("PASS")
    if ok == n:
        msg, sty = "%s %s" % (g["ok"], "all %d drives passed" % n if n > 1 else "the drive passed"), "b bgreen"
    elif any(c in ("FAKE", "FAIL", "ERROR") for c in codes):
        bads = ["%s %s" % (ds.name, c) for ds, c in zip(states, codes) if c != "PASS"]
        msg, sty = "%s %s: %s" % (g["bad"], "problems found", ", ".join(bads)), "b bred"
    elif "LINK" in codes:
        bads = [ds.name for ds, c in zip(states, codes) if c == "LINK"]
        msg, sty = "%s %d of %d passed; connection trouble on %s" % (g["warn"], ok, n, ", ".join(bads)), "b byellow"
    else:
        msg, sty = "%s %d of %d drives finished the test" % (g["warn"], ok, n), "b byellow"
    out = ["", T(" drivecheck ", "b bwhite") + T(g["dot"], "gray") + " " + T(title, "b") + "   " + T(msg, sty), ""]
    for ds in states:
        out += summary_card(ds, width) + [""]
    return out


# ---------------------------------------------------------------- files

def owner_ids():
    if os.geteuid() == 0 and os.environ.get("SUDO_UID", "").isdigit():
        return int(os.environ["SUDO_UID"]), int(os.environ.get("SUDO_GID") or os.environ["SUDO_UID"])
    return None


def owner_home():
    o = owner_ids()
    try:
        return pwd.getpwuid(o[0] if o else os.getuid()).pw_dir
    except KeyError:
        return os.path.expanduser("~")


def reports_root(opt):
    return os.path.abspath(opt) if opt else os.path.join(owner_home(), "drivecheck-reports")


def short_path(p):
    h = owner_home()
    return "~" + p[len(h):] if p.startswith(h + "/") else p


def save_json(path, obj, owner=None):
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(obj, fh, indent=1, default=str)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    give(path, owner)


def load_json(path):
    with open(path) as fh:
        return json.load(fh)


def write_text(path, text, owner=None):
    with open(path, "w") as fh:
        fh.write(text)
    give(path, owner)


def give_tree(path, owner):
    if not owner:
        return
    for d, _dirs, files in os.walk(path):
        give(d, owner)
        for f in files:
            give(os.path.join(d, f), owner)


def latest_run(root):
    runs = sorted(d for d in glob.glob(os.path.join(root, "*")) if os.path.exists(os.path.join(d, "run.json")))
    return runs[-1] if runs else None


class Inhibitor:
    """No suspend on idle or lid close while this process lives (the lock dies with it)."""

    def __init__(self, why):
        self.p, self.ok = None, False
        exe = shutil.which("systemd-inhibit")
        if not exe or os.geteuid() != 0:
            return
        try:
            self.p = subprocess.Popen([exe, "--what=sleep:idle:handle-lid-switch", "--who=drivecheck", "--why=" + why,
                                       "--mode=block", "tail", "--pid=%d" % os.getpid(), "-f", "/dev/null"],
                                      stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                      start_new_session=True)
            time.sleep(0.5)
            self.ok = self.p.poll() is None
        except OSError:
            self.ok = False

    def close(self):
        if self.p and self.p.poll() is None:
            self.p.terminate()
            try:
                self.p.wait(5)
            except subprocess.TimeoutExpired:
                self.p.kill()


# ---------------------------------------------------------------- a session: workers + live screen

class Session:
    def __init__(self, mode, title, entries, run, run_dir, opts):
        self.mode, self.title, self.entries, self.run, self.run_dir, self.opts = mode, title, entries, run, run_dir, opts
        self.states = [e["state"] for e in entries]
        self.owner = owner_ids()
        self.t0 = time.time()
        self.stopping = self.force = self.announced = False
        self.heat_paused = False
        self.cpu = self.cpu_max = None
        self.inhibited = None
        self.klog, self.klog_seen, self.threads = {}, {}, {}
        self.spin_i = 0
        self.logfile = None
        if run_dir:
            path = os.path.join(run_dir, "drivecheck.log")
            self.logfile = open(path, "a")
            give(path, self.owner)
        self.screen = Screen(self.logfile)
        self.live_name = {"run": "live.json", "verify": "live-verify.json"}.get(mode)

    # -- output
    def log(self, ds, level, text):
        sty = {"error": "bred", "warn": "byellow", "ok": "bgreen"}.get(level, "")
        who = T(ds.name.ljust(8), "b " + ds.accent) if ds else " " * 8
        self.screen.log(T(datetime.now().strftime("%H:%M"), "dim") + "  " + who + T(text, sty))

    def header_info(self):
        return {"title": self.title, "elapsed": time.time() - self.t0, "cpu": self.cpu, "inhibited": self.inhibited,
                "stopping": self.stopping,
                "report": short_path(self.run_dir) if self.run_dir else "",
                "status_cmd": ("%s status -f" % prog_name()) if self.run_dir else ""}

    def draw(self):
        if not self.screen.live:
            return
        w, h = self.screen.size()
        self.spin_i += 1
        spin = T.g["spin"][self.spin_i % len(T.g["spin"])]
        self.screen.draw(dashboard(self.states, self.header_info(), w, h, spin))

    def save_live(self, final=False):
        if not self.run_dir or not self.live_name:
            return
        d = {"run_id": self.run.get("run_id"), "mode": self.mode, "title": self.title, "updated": time.time(),
             "started": self.t0, "final": final, "cpu": self.cpu, "cpu_max": self.cpu_max,
             "inhibited": self.inhibited, "stopping": self.stopping, "report_dir": self.run_dir,
             "drives": [ds.to_json() for ds in self.states]}
        try:
            save_json(os.path.join(self.run_dir, self.live_name), d, self.owner)
        except OSError as e:
            self.log(None, "warn", "could not save live.json: %s" % e)

    def save_run(self):
        if self.run_dir and self.run:
            try:
                save_json(os.path.join(self.run_dir, "run.json"), self.run, self.owner)
            except OSError as e:
                self.log(None, "warn", "could not save run.json: %s" % e)

    # -- workers
    def start(self):
        ctx = multiprocessing.get_context("fork")
        self.q, self.stop = ctx.Queue(), ctx.Event()
        self.procs = []
        for i, e in enumerate(self.entries):
            e["gate"] = ctx.Event()
            e["gate"].set()
            p = ctx.Process(target=worker_main, args=(i, e["io"], e["job"], self.q, self.stop, e["gate"]),
                            name="drivecheck-" + e["state"].name)
            p.start()
            self.procs.append(p)

        def on_stop(_sig, _frm):
            if self.stopping:
                self.force = True
            self.stopping = True
            self.stop.set()
            for e in self.entries:
                e["gate"].set()

        def on_hup(_sig, _frm):
            self.screen.live = False      # the terminal closed: keep going, files keep the record

        signal.signal(signal.SIGINT, on_stop)
        signal.signal(signal.SIGTERM, on_stop)
        signal.signal(signal.SIGHUP, on_hup)

    def on_msg(self, kind, idx, data):
        ds, e = self.states[idx], self.entries[idx]
        rec = e.get("rec") if self.mode == "run" else None
        now = time.monotonic()
        if kind == "phase":
            ds.phase, ds.pass_no, ds.total = data["phase"], data["pass"], data["total"]
            ds.done, ds.active, ds.cur = 0, 0.0, {}
            ds.hist.clear()
            ds.last_prog = now
            ds.zones.setdefault("%d/%s" % (data["pass"], data["phase"]), [None] * ds.nzones)
            ds.refresh()
            if data["phase"] == "write" and rec is not None:
                rec["last_written"] = {"pass": data["pass"], "upto": 0, "complete": False, "when": now_iso()}
                self.save_run()
            what = {"write": "writing", "verify": "reading back and checking",
                    "recheck": "re-reading and checking"}.get(data["phase"], data["phase"])
            self.log(ds, "info", "pass %d: %s %s" % (data["pass"], what, fsize(data["total"])))
        elif kind == "prog":
            ds.cur, ds.done, ds.active = data, data["done"], data["active"]
            ds.hist.append((now, ds.done))
            ds.last_prog = now
            ds.refresh()
            if ds.phase == "write" and rec is not None and rec.get("last_written"):
                rec["last_written"]["upto"] = ds.done
        elif kind == "zone":
            zl = ds.zones.setdefault("%d/%s" % (data["pass"], data["phase"]), [None] * ds.nzones)
            if 0 <= data["z"] < len(zl):
                zl[data["z"]] = data["mbps"]
        elif kind == "phase_end":
            ds.results.append(data)
            ds.cur = {}
            ds.refresh()
            if rec is not None:
                rec["passes"] = ds.results
                if data["phase"] == "write":
                    rec["last_written"] = {"pass": data["pass"], "upto": data["upto"], "complete": data["complete"],
                                           "when": now_iso()}
            self.save_run()
            self.log_phase_end(ds, data)
        elif kind == "ev":
            self.log(ds, data["level"], data["text"])
        elif kind == "crash":
            ds.crashed = data["trace"]
            self.log(ds, "error", "internal error: " + (data["trace"].strip().splitlines() or ["?"])[-1])
            if self.logfile:
                self.logfile.write(data["trace"] + "\n")
                self.logfile.flush()
        elif kind == "renamed":
            old = ds.name
            e["info"].update(data["info"])
            e.setdefault("timeouts", {})[data["name"]] = data.get("old_timeout")
            e["tokens"] = e.get("tokens", []) + drive_tokens(e["info"])
            e["smart_fail"] = 0
            ds.name = data["name"]
            ds.reconnects = getattr(ds, "reconnects", 0) + 1
            self.log(ds, "warn", "reconnected (was %s)" % old)
        elif kind == "done":
            ds.finished, ds.end_reason, ds.paused = True, data["reason"], ""
            ds.gone = ds.gone or bool(data.get("gone"))

    def log_phase_end(self, ds, r):
        secs = r.get("seconds") or 0
        rate = frate(r["upto"] / secs) if secs and r["upto"] else ""
        k = r["pass"]
        if r["phase"] == "write":
            if r["complete"]:
                self.log(ds, "info", "pass %d: wrote %s in %s (%s)" % (k, fsize(r["upto"]), fdur(secs), rate))
            else:
                self.log(ds, "warn", "pass %d: writing stopped at %s (%s)" % (k, fsize(r["upto"]), r["reason"] or "?"))
        elif r["bad_blocks"] or r["rerr"]:
            self.log(ds, "error", "pass %d: %s" % (k, ", ".join(plural(n, w) for n, w in (
                (r["bad_blocks"], "bad block"), (r["rerr"], "read error")) if n)))
        elif r["complete"]:
            self.log(ds, "ok", "pass %d: all %s read back correctly in %s (%s)" % (k, fsize(r["upto"]), fdur(secs), rate))
        else:
            self.log(ds, "warn", "pass %d: checking stopped at %s (%s)" % (k, fsize(r["upto"]), r["reason"] or "?"))

    def drain(self, wait):
        end = time.monotonic() + wait
        while True:
            try:
                msg = self.q.get(timeout=max(0.01, end - time.monotonic()))
            except (queue.Empty, EOFError, OSError):
                return
            self.on_msg(*msg)

    # -- watching heat, SMART and the kernel log
    def heat(self):
        o = self.opts
        t = cpu_temp()
        self.cpu = t
        if t is not None:
            self.cpu_max = t if self.cpu_max is None else max(self.cpu_max, t)
            if not self.heat_paused and t >= o.cpu_pause:
                self.heat_paused = True
                self.log(None, "warn", "CPU at %s: pausing all drives until it is back to %s" % (ftemp(t), ftemp(o.cpu_resume)))
            elif self.heat_paused and t <= o.cpu_resume:
                self.heat_paused = False
                self.log(None, "ok", "CPU cooled to %s: going on" % ftemp(t))
        for e, ds in zip(self.entries, self.states):
            why = ""
            if self.heat_paused:
                why = "CPU %s, waiting for %s" % (ftemp(t), ftemp(o.cpu_resume))
            elif e.get("hot"):
                why = "drive %s, waiting for %s" % (ftemp(ds.temp), ftemp(o.drive_resume))
            ds.paused = why if not ds.finished and not self.stopping else ""
            if ds.paused:
                e["gate"].clear()
            else:
                e["gate"].set()

    def poll_smart(self):
        o = self.opts
        for e, ds in zip(self.entries, self.states):
            if ds.finished or e.get("smart_type") is None or e.get("smart_fail", 0) >= 2:
                continue
            t = smart_temp(smart_json(e["info"]["path"], e["smart_type"], "-A"))
            if t is None:
                e["smart_fail"] = e.get("smart_fail", 0) + 1
                if e["smart_fail"] >= 2:
                    self.log(ds, "info", "it did not report its temperature twice: no more SMART polling")
                continue
            e["smart_fail"] = 0
            ds.temp = t
            ds.temp_max = t if ds.temp_max is None else max(ds.temp_max, t)
            if not e.get("hot") and t >= o.drive_pause:
                e["hot"] = True
                self.log(ds, "warn", "drive at %s: pausing it until %s" % (ftemp(t), ftemp(o.drive_resume)))
            elif e.get("hot") and t <= o.drive_resume:
                e["hot"] = False
                self.log(ds, "ok", "drive cooled to %s: going on" % ftemp(t))

    def poll_klog(self):
        res = klog_scan(self.t0 - 2, {i: e["tokens"] for i, e in enumerate(self.entries) if e.get("tokens")})
        for i, r in res.items():
            total = r["errors"] + r["resets"] + r["gone"]
            new = total - self.klog_seen.get(i, 0)
            if new > 0:
                for line in r["lines"][-min(new, 3):]:
                    self.log(self.states[i], "warn", "kernel: " + line.split(" ", 2)[-1][:160])
                self.klog_seen[i] = total
            self.klog[i] = r

    def bg(self, name, fn):
        t = self.threads.get(name)
        if t and t.is_alive():
            return
        t = threading.Thread(target=fn, name=name, daemon=True)
        self.threads[name] = t
        t.start()

    # -- the loop
    def loop(self):
        last_draw = last_live = 0.0
        last_heat = -10.0
        last_smart = last_klog = time.monotonic()
        while True:
            end = time.monotonic() + 0.25
            while time.monotonic() < end:
                try:
                    msg = self.q.get(timeout=max(0.01, end - time.monotonic()))
                except (queue.Empty, EOFError, OSError):
                    break
                self.on_msg(*msg)
            now = time.monotonic()
            if self.stopping and not self.announced:
                self.announced = True
                self.log(None, "warn", "stopping safely: each drive finishes its current 8 MiB (Ctrl-C again to quit at once)")
            if now - last_heat >= 5:
                last_heat = now
                self.heat()
            if self.opts.smart_every and now - last_smart >= self.opts.smart_every * 60:
                last_smart = now
                self.bg("smart", self.poll_smart)
            if self.opts.klog and now - last_klog >= 60:
                last_klog = now
                self.bg("klog", self.poll_klog)
            for ds in self.states:
                ds.tick(now)
            if now - last_draw >= 0.5:
                last_draw = now
                self.draw()
            if now - last_live >= 5:
                last_live = now
                self.save_live()
            if all(ds.finished for ds in self.states) or self.force:
                break
            if not any(p.is_alive() for p in self.procs):
                self.drain(1.0)
                break
        self.drain(0.5)
        for p in self.procs:
            p.join(timeout=0.5 if self.force else 15)
        self.drain(0.2)
        for ds in self.states:
            if not ds.finished:
                ds.finished = True
                ds.end_reason = ds.end_reason or ("stopped" if self.stopping else "worker exited")
                if not self.stopping and not ds.crashed:
                    ds.crashed = "the worker process ended without reporting"
        if self.opts.klog:
            self.poll_klog()
            if self.run_dir:
                text = []
                for i, r in sorted(self.klog.items()):
                    text.append("== %s (%s)" % (self.states[i].name, self.states[i].model))
                    text += r["lines"] or ["(nothing)"]
                write_text(os.path.join(self.run_dir, "kernel.log" if self.mode == "run" else "kernel-verify.log"),
                           "\n".join(text) + "\n", self.owner)

    def close(self):
        self.save_live(final=True)
        self.screen.close()
        if self.logfile:
            self.logfile.close()
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        signal.signal(signal.SIGHUP, signal.SIG_DFL)


def smart_temp(j):
    if not j:
        return None
    t = j.get("temperature", {}).get("current")
    if t is not None:
        return t
    for a in j.get("ata_smart_attributes", {}).get("table", []):
        if a.get("id") in (194, 190):
            raw = a.get("raw", {}).get("value")
            if raw is not None and 0 < raw & 0xFF < 120:
                return raw & 0xFF
    nv = j.get("nvme_smart_health_information_log", {})
    return nv.get("temperature")


def prog_name():
    a = sys.argv[0] if sys.argv and sys.argv[0] else "drivecheck.py"
    return a if "/" in a else "./" + os.path.basename(a)


# ---------------------------------------------------------------- commands

def die(msg, code=2):
    say(T(T.g["bad"] + " " + msg, "b bred"))
    sys.exit(code)


def screen_width():
    return max(60, min(shutil.get_terminal_size((100, 40)).columns - 1, 100))


def resolve_devices(specs):
    names = []
    for s in specs:
        real = os.path.realpath(s if s.startswith("/") else "/dev/" + s)
        name = os.path.basename(real)
        if not os.path.exists("/sys/block/" + name):
            if os.path.exists("/sys/class/block/%s/partition" % name):
                parent = os.path.basename(os.path.dirname(os.path.realpath("/sys/class/block/" + name)))
                die("%s is a partition: give the whole drive (%s)" % (s, parent))
            die("no such disk: %s (see: %s list)" % (s, prog_name()))
        if name not in names:
            names.append(name)
    return names


def banner(text):
    say()
    say(T(" drivecheck ", "b bwhite") + T(T.g["dot"], "gray") + " " + T(text, "b"))
    say()


def cmd_list(args):
    g = T.g
    use = usage_map()
    banner("disks on this computer")
    ok = []
    for n in list_disk_names():
        info = disk_info(n)
        if not info:
            continue
        problems, unmount = check_disk(info, use)
        if problems:
            st = T(g["bad"] + " " + problems[0], "red")
        else:
            ok.append(n)
            st = T(g["ok"] + " can be tested", "bgreen")
            if unmount:
                st += T(" (will unmount %s)" % ", ".join(m for _, m, _ in unmount), "dim")
        say("  " + T(n.ljust(9), "b") + nice_model(info)[:26].ljust(27) + fsize(info["size"]).rjust(9) + "  "
            + link_label(info)[:24].ljust(25) + st)
    say()
    if ok:
        say("  To test the drives marked %s:   %s" % (g["ok"], T("sudo %s run %s" % (prog_name(), " ".join(ok)), "b")))
        say(T("  That ERASES them. Add --dry-run to only look; it shows each drive and asks before anything.", "dim"))
    else:
        say("  Nothing here can be tested. Plug in the drive you want to check.")
    say()
    return 0


def preflight_card(e, width, mode="run"):
    info, g = e["info"], T.g
    title = T(info["name"], "b " + e["accent"]) + sep() + T(nice_model(info), "b") + sep() + fsize(info["size"])
    lab = lambda s: T(s.ljust(10), "dim")
    u = info.get("usb")
    L = []
    ident = ("serial " + info["serial"]) if info["serial"] else "no serial number"
    if u:
        ident += sep() + "USB ID %s:%s" % (u["vid"], u["pid"]) + (T(" (%s)" % u["vendor_name"], "dim") if u.get("vendor_name") else "")
    L.append(lab("identity") + ident)
    L.append(lab("size") + "%s%s%d-byte sectors" % (fbytes(info["size"]), sep(), info["lbs"]))
    km = known_model(info["model"])
    if km:
        L.append(lab("spec") + km["spec"])
    if mode == "run":
        sb = e.get("smart_before")
        if sb:
            L.append(lab("SMART") + smart_fact(sb, None))
        elif os.geteuid() != 0:
            L.append(lab("SMART") + T("(read when run with sudo)", "dim"))
        else:
            L.append(lab("SMART") + T("not available" + (" (normal for USB sticks)" if info["tran"] == "usb"
                                                         and not info["ata"] else ""), "dim"))
        mounted = {src: mnt for src, mnt, _ in e.get("unmount", [])}
        items = info["parts"] or ([{"name": info["name"], "fs": info["fs"], "label": ""}] if info["fs"] else [])
        if not items:
            L.append(lab("contents") + "no partitions or filesystems")
        for i, p in enumerate(items):
            s = "%s: %s%s" % (p["name"], p["fs"] or "no filesystem", (' "%s"' % p["label"]) if p["label"] else "")
            mnt = mounted.get("/dev/" + p["name"])
            if mnt:
                c = volume_contents(mnt)
                s += ", mounted at %s" % mnt
                if c:
                    s += " (" + ("empty" if not c["entries"] else T("%d items, %s used: ALL WILL BE LOST" % (
                        c["entries"], fsize(c["used"])), "b byellow")) + ")"
            elif p["fs"]:
                s += T(" (not mounted, so its files were not checked)", "dim")
            L.append(lab("contents" if i == 0 else "") + s)
    else:
        L += e.get("extra_lines", [])
    probs = e.get("problems", [])
    if probs:
        for p in probs:
            L.append(lab("REFUSED") + T(g["bad"] + " " + p, "b bred"))
    else:
        checks = ["not a system disk", "nothing else uses it"]
        if e.get("unmount"):
            n = len(e["unmount"])
            checks.append("unmounts %d volume%s first" % (n, "s" if n > 1 else ""))
        if mode != "run":
            checks.append("read only")
        L.append(lab("safety") + "  ".join(T(g["ok"] + " " + c, "green") for c in checks))
    return box(title, T(link_label(info), "dim"), L, width, "bred" if probs else e["accent"])


def unmount_volumes(entries):
    for e in entries:
        for src, mnt, _fs in e["unmount"]:
            ok, err = False, ""
            for cmd in (["udisksctl", "unmount", "--no-user-interaction", "-b", src], ["umount", src]):
                if not shutil.which(cmd[0]):
                    continue
                try:
                    p = subprocess.run(cmd, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
                except (OSError, subprocess.TimeoutExpired) as ex:
                    err = str(ex)
                    continue
                if p.returncode == 0:
                    ok = True
                    break
                err = (p.stderr or p.stdout).strip()
            if not ok:
                return "could not unmount %s: %s" % (mnt, err)
            say("  " + T(T.g["ok"] + " unmounted " + mnt, "green"))
    return ""


def cmd_run(args):
    g = T.g
    if os.geteuid() != 0 and not args.dry_run:
        die("this erases drives, so it needs root:   sudo %s run %s" % (prog_name(), " ".join(args.devices)))
    names = resolve_devices(args.devices)
    use = usage_map()
    entries = []
    for i, n in enumerate(names):
        info = disk_info(n)
        problems, unmount = check_disk(info, use, args.allow_internal, args.even_with_files)
        e = {"info": info, "problems": problems, "unmount": unmount, "accent": ACCENTS[i % len(ACCENTS)],
             "smart_type": None, "smart_before": None, "smart_json_before": None}
        if not problems:
            e["smart_type"], j = smart_probe(info)
            if e["smart_type"] is not None:
                e["smart_json_before"], e["smart_before"] = j, smart_summary(j)
        entries.append(e)
    maxp = args.passes or (4 if args.hours else 2)
    if maxp < 1:
        die("--passes must be at least 1")
    width = screen_width()
    banner("erase and test %d drive%s" % (len(entries), "s" if len(entries) > 1 else ""))
    for e in entries:
        for line in preflight_card(e, width):
            say(line)
    say()
    total = sum(e["info"]["size"] for e in entries)
    per = ("as many passes as fit in %g h (at most %d)" % (args.hours, maxp)) if args.hours else "%d passes" % maxp
    for line in (
            wrap_styled("%s per drive, all drives at once. A pass writes every byte, then reads every byte back "
                        "and compares it. Each pass is one full write of the drive, a small fraction of what it is "
                        "rated for (up to %s in total)." % (per, fsize(total * maxp)), width - 10, "", T("  plan    ", "b"), " " * 10)
            + wrap_styled("the laptop will not sleep; the drives pause if the CPU reaches %s or a drive %s; "
                          "Ctrl-C stops cleanly and the report keeps everything done so far."
                          % (ftemp(args.cpu_pause), ftemp(args.drive_pause)), width - 10, "", T("  safety  ", "b"), " " * 10)):
        say(line)
    say()
    if any(e["problems"] for e in entries):
        die("refused: fix the problems above, or leave those drives out")
    if args.dry_run:
        say(T("  dry run: nothing was changed.", "dim"))
        return 0
    if not sys.stdin.isatty():
        die("refusing to erase without a terminal to confirm in")
    n = len(entries)
    say(T("  Everything on %s will be destroyed." % ("these %d drives" % n if n > 1 else "this drive"), "b byellow"))
    try:
        ans = input("  Type ERASE to start (anything else cancels): ").strip()
    except EOFError:
        ans = ""
    if ans != "ERASE":
        say("  Cancelled: nothing was written.")
        return 2
    for e in entries:                          # nothing may have changed while we waited for the answer
        now = disk_info(e["info"]["name"])
        if not now or any(now[k] != e["info"][k] for k in ("devstr", "size", "serial", "model")):
            die("%s changed since it was checked (unplugged or replugged?): start again" % e["info"]["path"])
    err = unmount_volumes(entries)
    if err:
        die(err)
    use = usage_map()
    for e in entries:
        problems, left = check_disk(e["info"], use, args.allow_internal, args.even_with_files)
        if problems or left:
            die("%s: %s" % (e["info"]["path"], (problems or ["still mounted at " + left[0][1]])[0]))
    for e in entries:
        try:
            e["io"] = BlockDev(e["info"], write=True)
        except (OSError, RuntimeError) as ex:
            for o in entries:
                if o.get("io"):
                    o["io"].close()
            why = ex.strerror if isinstance(ex, OSError) and ex.strerror else str(ex)
            die("could not take %s for exclusive use: %s" % (e["info"]["path"], why))
    for e in entries:
        e["timeouts"] = {e["info"]["name"]: raise_timeout(e["info"]["name"])}

    owner = owner_ids()
    root = reports_root(args.reports)
    os.makedirs(root, exist_ok=True)
    give(root, owner)
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir = os.path.join(root, run_id)
    os.makedirs(run_dir)
    give(run_dir, owner)
    t0 = time.time()
    run = {"tool": "drivecheck", "version": VERSION, "run_id": run_id, "started": now_iso(), "ended": None,
           "status": "running", "boot_id": boot_id(),
           "settings": {"passes": maxp, "hours": args.hours, "keep_going": args.keep_going, "chunk": CHUNK,
                        "zone": ZONE, "block": BLOCK}, "drives": []}
    for i, e in enumerate(entries):
        info = e["info"]
        label = "%s-%s" % (info["name"], re.sub(r"[^A-Za-z0-9]+", "_", nice_model(info)).strip("_") or "drive")
        ddir = os.path.join(run_dir, label)
        os.makedirs(ddir)
        give(ddir, owner)
        plan = [{"pass": k, "seed": os.urandom(16).hex(), "nonce": int.from_bytes(os.urandom(8), "little") | 1}
                for k in range(1, maxp + 1)]
        rec = {"name": info["name"], "label": label, "model": nice_model(info), "serial": info["serial"],
               "size": info["size"], "devstr": info["devstr"], "tran": info["tran"], "usb": info["usb"],
               "by_id": info["by_id"], "smart_type": e["smart_type"], "smart_before": e["smart_before"],
               "plan": plan, "passes": [], "last_written": None, "boot_id": boot_id(), "retention": []}
        run["drives"].append(rec)
        e["rec"], e["dir"] = rec, ddir
        if e["smart_json_before"]:
            save_json(os.path.join(ddir, "smart-before.json"), e["smart_json_before"], owner)
            write_text(os.path.join(ddir, "smart-before.txt"), smart_text(info["path"], e["smart_type"]), owner)
        e["job"] = {"mode": "run", "size": info["size"], "zone": ZONE, "plan": plan, "t0": t0, "hours": args.hours,
                    "keep_going": args.keep_going, "dir": ddir, "owner": owner,
                    "ident": {"serial": info["serial"], "size": info["size"], "allow_internal": args.allow_internal}}
        e["tokens"] = drive_tokens(info)
        e["state"] = DriveState(idx=i, name=info["name"], model=nice_model(info), size=info["size"],
                                link=link_label(info), accent=e["accent"], serial=info["serial"], passes=maxp,
                                nzones=-(-info["size"] // ZONE), mode="run", hours=args.hours, cap=link_cap(info))
    save_json(os.path.join(run_dir, "run.json"), run, owner)       # the seeds are saved before the first write

    title = "erase + full test"
    inhib = Inhibitor("drivecheck is testing drives")
    s = Session("run", title, entries, run, run_dir, args)
    s.inhibited = inhib.ok
    say()
    s.log(None, "info", "started: report folder %s" % short_path(run_dir))
    if not inhib.ok:
        s.log(None, "warn", "could not block sleep: keep the laptop awake yourself")
    try:
        s.start()
        s.loop()
        for i, (e, ds) in enumerate(zip(entries, s.states)):
            if e["smart_type"] is not None and not ds.gone:
                try:
                    j = smart_json(e["info"]["path"], e["smart_type"])
                    e["smart_after"] = smart_summary(j)
                    if j:
                        save_json(os.path.join(e["dir"], "smart-after.json"), j, owner)
                        write_text(os.path.join(e["dir"], "smart-after.txt"),
                                   smart_text(e["info"]["path"], e["smart_type"]), owner)
                except Exception as ex:
                    s.log(ds, "warn", "could not read SMART after the test: %s" % ex)
            judge_safely(ds, {"info": e["info"], "smart_before": e["smart_before"], "smart_after": e.get("smart_after"),
                              "klog": s.klog.get(i), "cpu_max": s.cpu_max, "zone": ZONE}, s)
            e["rec"].update({"smart_after": e.get("smart_after"), "verdict": ds.verdict, "notes": ds.notes,
                             "temp_max": ds.temp_max, "end_reason": ds.end_reason,
                             "klog": {k: v for k, v in (s.klog.get(i) or {}).items() if k != "lines"}})
        run.update({"ended": now_iso(), "status": "stopped" if s.stopping else "finished", "cpu_max": s.cpu_max})
        s.save_run()
    finally:
        if getattr(s, "stop", None) is not None:
            s.stop.set()
        s.close()
        for e in entries:
            e["io"].close()
            for name, old in e.get("timeouts", {}).items():
                restore_timeout(name, old)
        inhib.close()
    lines = summary_lines(s.states, title)
    write_text(os.path.join(run_dir, "summary.txt"), "\n".join(plain(l) for l in lines) + "\n", owner)
    for line in lines:
        say(line)
    codes = [ds.verdict["code"] for ds in s.states]
    if "PASS" in codes:
        for line in wrap_styled("unplug every tested drive, plug it back in (any port), then run   sudo %s verify   "
                                "It reads everything again and checks that the data survived the power-off: the "
                                "last proof against a drive that only pretends to store." % prog_name(),
                                width - 9, "", T("  next   ", "b"), " " * 9):
            say(line)
        say()
    say(T("  report: %s" % short_path(run_dir), "dim"))
    say()
    give_tree(run_dir, owner)
    return 0 if all(c == "PASS" for c in codes) else 1


def cmd_verify(args):
    g = T.g
    if os.geteuid() != 0:
        die("reading whole drives needs root:   sudo %s verify" % prog_name())
    root = reports_root(args.reports)
    run_dir = os.path.abspath(args.run) if args.run else latest_run(root)
    if not run_dir:
        die("no test run found in %s" % short_path(root))
    run = load_json(os.path.join(run_dir, "run.json"))
    st = run.get("settings", {})
    if st.get("chunk", CHUNK) != CHUNK or st.get("block", BLOCK) != BLOCK:
        die("that run was made by a different version of drivecheck")
    want = set(resolve_devices(args.devices)) if args.devices else None
    attached = [i for i in (disk_info(n) for n in list_disk_names()) if i]
    use = usage_map()
    owner = owner_ids()
    entries, missing = [], []
    for rec in run["drives"]:
        lw = rec.get("last_written") or {}
        match = [a for a in attached if a["size"] == rec["size"] and (want is None or a["name"] in want)
                 and (a["serial"] == rec["serial"] if rec["serial"] else nice_model(a) == rec["model"])]
        if not match:
            missing.append(rec)
            continue
        info = match[0]
        problems, unmount = check_disk(info, use, allow_internal=True)
        if unmount:
            problems.append("mounted at %s: if it was formatted, the test data is gone" % unmount[0][1])
        if not lw.get("upto"):
            problems.append("the test never wrote data to it")
        u0, u1 = rec.get("usb") or {}, info.get("usb") or {}
        replugged = not (rec.get("boot_id") == boot_id() and u0.get("busnum") == u1.get("busnum")
                         and u0.get("devnum") == u1.get("devnum"))
        i = len(entries)
        extra = [T("data".ljust(10), "dim") + "pass %s wrote %s%s%s" % (
                     lw.get("pass"), fsize(lw.get("upto")), "" if lw.get("complete") else " (stopped early)",
                     (" on " + lw["when"][:16].replace("T", " ")) if lw.get("when") else ""),
                 T("unplugged".ljust(10), "dim") + (T(g["ok"] + " yes, since the test", "green") if replugged else
                                                     T(g["warn"] + " no: unplug it and plug it back for the real check",
                                                       "byellow"))]
        entries.append({"info": info, "rec": rec, "lw": lw, "problems": problems, "unmount": [], "extra_lines": extra,
                        "accent": ACCENTS[i % len(ACCENTS)], "replugged": replugged})
    width = screen_width()
    banner("re-check the data after a power-off")
    for rec in missing:
        say(T("  %s %s (%s) from that run is not plugged in" % (g["warn"], rec["model"], fsize(rec["size"])), "byellow"))
    if missing:
        say()
    if not entries:
        die("none of the drives from %s is plugged in" % short_path(run_dir))
    for e in entries:
        for line in preflight_card(e, width, mode="verify"):
            say(line)
    say()
    if any(e["problems"] for e in entries):
        die("refused: fix the problems above, or name only the other drives")
    for e in entries:
        try:
            e["io"] = BlockDev(e["info"], write=False)
        except (OSError, RuntimeError) as ex:
            for o in entries:
                if o.get("io"):
                    o["io"].close()
            die("could not open %s: %s" % (e["info"]["path"], getattr(ex, "strerror", None) or ex))
    for e in entries:
        e["timeouts"] = {e["info"]["name"]: raise_timeout(e["info"]["name"])}
    for i, e in enumerate(entries):
        info, rec, lw = e["info"], e["rec"], e["lw"]
        e["job"] = {"mode": "verify", "size": rec["size"], "zone": st.get("zone", ZONE),
                    "plan": [p for p in rec["plan"] if p["pass"] == lw["pass"]], "known": rec["plan"],
                    "upto": lw["upto"], "dir": os.path.join(run_dir, rec["label"]), "owner": owner,
                    "ident": {"serial": info["serial"], "size": info["size"], "allow_internal": True}}
        e["tokens"] = drive_tokens(info)
        e["state"] = DriveState(idx=i, name=info["name"], model=rec["model"], size=rec["size"], link=link_label(info),
                                accent=e["accent"], serial=info["serial"], passes=1, pass_no=lw["pass"],
                                recheck_of=lw["pass"], total=lw["upto"], nzones=-(-rec["size"] // ZONE), mode="verify",
                                cap=link_cap(info))
        e["smart_type"] = rec.get("smart_type")
    title = "power-off re-check"
    inhib = Inhibitor("drivecheck is checking drives")
    s = Session("verify", title, entries, run, run_dir, args)
    s.inhibited = inhib.ok
    try:
        s.start()
        s.loop()
        for i, (e, ds) in enumerate(zip(entries, s.states)):
            judge_safely(ds, {"info": e["info"], "klog": s.klog.get(i), "cpu_max": s.cpu_max, "zone": ZONE,
                              "replugged": e["replugged"], "expect_upto": e["lw"]["upto"]}, s)
            last = dict(ds.results[-1]) if ds.results else None
            e["rec"].setdefault("retention", []).append({"when": now_iso(), "boot_id": boot_id(),
                                                         "replugged": e["replugged"], "result": last,
                                                         "verdict": ds.verdict, "notes": ds.notes})
        s.save_run()
    finally:
        if getattr(s, "stop", None) is not None:
            s.stop.set()
        s.close()
        for e in entries:
            e["io"].close()
            for name, old in e.get("timeouts", {}).items():
                restore_timeout(name, old)
        inhib.close()
    lines = summary_lines(s.states, title)
    write_text(os.path.join(run_dir, "summary-verify.txt"), "\n".join(plain(l) for l in lines) + "\n", owner)
    for line in lines:
        say(line)
    codes = [ds.verdict["code"] for ds in s.states]
    if all(c == "PASS" for c in codes):
        say("  " + T("All done.", "b bgreen") + " The drives still hold test data: format them before use "
            "(GNOME Disks: select the drive, menu, Format Disk, then add a partition).")
        say()
    say(T("  report: %s" % short_path(run_dir), "dim"))
    say()
    give_tree(run_dir, owner)
    return 0 if all(c == "PASS" for c in codes) else 1


def find_run(args):
    root = reports_root(args.reports)
    run_dir = os.path.abspath(args.run) if getattr(args, "run", None) else latest_run(root)
    if not run_dir:
        die("no test run found in %s" % short_path(root))
    return run_dir


def live_info(d, run_dir):
    final = d.get("final")
    age = time.time() - d.get("updated", 0)
    return {"title": d.get("title", ""), "elapsed": (d["updated"] if final else time.time()) - d.get("started", 0),
            "cpu": d.get("cpu"), "inhibited": d.get("inhibited"), "stopping": d.get("stopping"),
            "report": short_path(run_dir),
            "stale": ("no news for %s: is it still running?" % fdur(age)) if age > 30 and not final else ""}


def cmd_status(args):
    run_dir = find_run(args)
    screen = Screen() if args.follow else None
    try:
        while True:
            paths = [p for p in (os.path.join(run_dir, n) for n in ("live.json", "live-verify.json")) if os.path.exists(p)]
            if not paths:
                die("no live data in %s yet" % short_path(run_dir))
            try:
                d = load_json(max(paths, key=os.path.getmtime))
            except (OSError, ValueError):
                time.sleep(1)
                continue
            states = [DriveState.from_json(x) for x in d.get("drives", [])]
            if d.get("final"):
                if screen:
                    screen.close()
                for line in summary_lines(states, d.get("title", "")):
                    say(line)
                say(T("  report: %s" % short_path(run_dir), "dim"))
                return 0
            w, h = shutil.get_terminal_size((100, 40))
            lines = dashboard(states, live_info(d, run_dir), w, h)
            if not screen:
                for line in lines:
                    say(line)
                return 0
            screen.draw(lines)
            time.sleep(2)
    except KeyboardInterrupt:
        return 0
    finally:
        if screen:
            screen.close()


def cmd_report(args):
    run_dir = find_run(args)
    shown = False
    for name in ("live.json", "live-verify.json"):
        p = os.path.join(run_dir, name)
        if not os.path.exists(p):
            continue
        d = load_json(p)
        states = [DriveState.from_json(x) for x in d.get("drives", [])]
        if not d.get("final"):
            say(T("  %s is still running (or was killed): %s status -f" % (d.get("title", "the test"), prog_name()), "byellow"))
            for line in dashboard(states, live_info(d, run_dir), *shutil.get_terminal_size((100, 40))):
                say(line)
        else:
            for line in summary_lines(states, d.get("title", "")):
                say(line)
        shown = True
    if not shown:
        die("no results in %s" % short_path(run_dir))
    say(T("  report: %s" % short_path(run_dir), "dim"))
    say()
    return 0


def cmd_selftest(args):
    g = T.g
    MiB = 1 << 20
    size = 200 * MiB + 12 * 1024 + 512            # an odd size, like real drives
    zone = 16 * MiB
    rate = 30e6 if args.demo else None
    tmp = tempfile.mkdtemp(prefix="drivecheck-selftest-", dir=args.dir)
    cases = [
        ("a genuine drive", lambda f: Sim(FileDev(f, size), rate), "PASS"),
        ("fake: wraps around after 64 MiB", lambda f: SimWrap(FileDev(f, size), 64 * MiB, rate), "FAKE"),
        ("fake: loses data after 96 MiB", lambda f: SimDrop(FileDev(f, size), 96 * MiB, rate), "FAKE"),
        ("worn flash: one bit flips", lambda f: SimFlip(FileDev(f, size), 150 * MiB + 3 * BLOCK + 777, 3, rate), "FAIL"),
        ("bad spot: one read error", lambda f: SimReadErr(FileDev(f, size), 120 * MiB + 5, rate), "FAIL"),
        ("lazy firmware: ignores rewrites", lambda f: SimStale(FileDev(f, size), 32 * MiB, 40 * MiB, rate), "FAIL"),
        ("loose cable: drops once, comes back", lambda f: SimUnplug(FileDev(f, size), 150 * MiB, rate), "PASS",
         lambda f: (lambda n: Sim(FileDev(f, size, create=False), rate))),
        ("dead cable: drops for good", lambda f: SimUnplug(FileDev(f, size), 300 * MiB, rate), "LINK",
         lambda f: (lambda n: None)),
    ]
    entries = []
    for i, case in enumerate(cases):
        label, make, expect = case[:3]
        name = "sim%d" % (i + 1)
        path = os.path.join(tmp, name + ".img")
        plan = [{"pass": k, "seed": os.urandom(16).hex(), "nonce": int.from_bytes(os.urandom(8), "little") | 1}
                for k in (1, 2)]
        entries.append({"info": {"name": name, "model": label, "size": size, "tran": "simulated", "serial": "",
                                 "usb": None},
                        "io": make(path), "expect": expect,
                        "job": {"mode": "run", "size": size, "zone": zone, "plan": plan, "t0": time.time(),
                                "hours": None, "keep_going": False, "dir": None, "owner": None,
                                "reopen": case[3](path) if len(case) > 3 else None},
                        "state": DriveState(idx=i, name=name, model=label, size=size, link="simulated",
                                            accent=ACCENTS[i % len(ACCENTS)], passes=2, nzones=-(-size // zone))})
    opts = argparse.Namespace(cpu_pause=1000, cpu_resume=999, drive_pause=1000, drive_resume=999, smart_every=0,
                              klog=False)
    banner("self-test: %d simulated drives, 2 passes each" % len(cases))
    s = Session("selftest", "self-test", entries, {}, None, opts)
    try:
        s.start()
        s.loop()
    finally:
        if getattr(s, "stop", None) is not None:
            s.stop.set()
        s.close()
        for e in entries:
            e["io"].close()
        shutil.rmtree(tmp, ignore_errors=True)
    width = screen_width()
    good = 0
    say()
    for e, ds in zip(entries, s.states):
        judge(ds, {"info": e["info"], "zone": zone})
        ok = ds.verdict["code"] == e["expect"]
        good += ok
        sym, sty = VERDICT_LOOK[ds.verdict["code"]]
        say("  %s  %s %s  %s" % (T(g["ok"], "bgreen") if ok else T(g["bad"], "b bred"),
                                 T(ds.model.ljust(37), "b"), T(ds.verdict["code"].ljust(5), "b " + sty),
                                 clip(ds.verdict["text"], max(10, width - 52))))
    say()
    if args.cards:
        for line in summary_lines(s.states, "self-test")[3:]:
            say(line)
    if good == len(entries):
        say("  " + T(g["ok"] + " the checker caught every fake and failing drive, and passed the good one", "b bgreen"))
    else:
        say("  " + T(g["bad"] + " %d of %d cases gave the wrong answer" % (len(entries) - good, len(entries)), "b bred"))
    say()
    return 0 if good == len(entries) else 1


# ---------------------------------------------------------------- command line

def main():
    look = argparse.ArgumentParser(add_help=False)
    look.add_argument("--no-color", action="store_true", help="no colors")
    look.add_argument("--ascii", action="store_true", help="plain ASCII drawing")
    where = argparse.ArgumentParser(add_help=False)
    where.add_argument("--reports", metavar="DIR", help="reports folder (default: ~/drivecheck-reports)")
    heat = argparse.ArgumentParser(add_help=False)
    heat.add_argument("--cpu-pause", type=float, default=85, metavar="C",
                      help="pause all drives when the CPU reaches C degrees (default 85)")
    heat.add_argument("--cpu-resume", type=float, default=75, metavar="C", help="and go on below C (default 75)")
    heat.add_argument("--drive-pause", type=float, default=70, metavar="C",
                      help="pause a drive whose SMART temperature reaches C (default 70)")
    heat.add_argument("--drive-resume", type=float, default=60, metavar="C", help="and go on below C (default 60)")
    heat.add_argument("--smart-every", type=float, default=10, metavar="MIN",
                      help="ask the drives for their temperature every MIN minutes (default 10, 0 = never)")

    ap = argparse.ArgumentParser(prog=prog_name(), formatter_class=argparse.RawDescriptionHelpFormatter,
                                 description=__doc__.split("\n\n")[0] + "\n\n" + __doc__.split("\n\n")[1],
                                 epilog="\n\n".join(__doc__.split("\n\n")[2:4]))
    sub = ap.add_subparsers(dest="cmd", metavar="COMMAND")
    sub.required = True
    sub.add_parser("list", parents=[look], help="show the disks and which ones can be tested")
    p = sub.add_parser("run", parents=[look, where, heat], help="ERASE drives and test them",
                       description="Erase the drives and test every byte, all drives at the same time.")
    p.add_argument("devices", nargs="+", metavar="DRIVE", help="whole drives: sdb, /dev/sdc, /dev/disk/by-id/...")
    p.add_argument("--passes", type=int, metavar="N", help="write+check passes per drive (default 2; with --hours: at most 4)")
    p.add_argument("--hours", type=float, metavar="H", help="keep starting passes while they fit in H hours (at least one runs)")
    p.add_argument("--keep-going", action="store_true", help="run every pass even after a drive failed")
    p.add_argument("--allow-internal", action="store_true", help="allow internal SATA/NVMe disks (never one in use)")
    p.add_argument("--even-with-files", action="store_true",
                   help="erase drives even if their mounted volumes hold files (they are shown first)")
    p.add_argument("--dry-run", action="store_true", help="show the drives and the plan, change nothing (no root needed)")
    p = sub.add_parser("verify", parents=[look, where, heat], help="after a replug: check the last test data survived",
                       description="Read the drives of the last run again and check the data written by its last pass.")
    p.add_argument("devices", nargs="*", metavar="DRIVE", help="only these drives (default: all from the run)")
    p.add_argument("--run", metavar="DIR", help="report folder of the run (default: the latest)")
    p = sub.add_parser("status", parents=[look, where], help="show a running test (no root needed)")
    p.add_argument("-f", "--follow", action="store_true", help="keep updating")
    p.add_argument("--run", metavar="DIR", help="report folder of the run (default: the latest)")
    p = sub.add_parser("report", parents=[look, where], help="print the results of the last run again")
    p.add_argument("--run", metavar="DIR", help="report folder of the run (default: the latest)")
    p = sub.add_parser("selftest", parents=[look], help="check the checker on simulated fake and failing drives")
    p.add_argument("--demo", action="store_true", help="go slowly so you can watch the screen")
    p.add_argument("--cards", action="store_true", help="also print the full result card of each case")
    p.add_argument("--dir", metavar="DIR", help="where the temporary files go (default: the system temp folder)")
    args = ap.parse_args()
    setup_term(args.no_color, args.ascii)
    args.klog = True
    cmds = {"list": cmd_list, "run": cmd_run, "verify": cmd_verify, "status": cmd_status, "report": cmd_report,
            "selftest": cmd_selftest}
    try:
        return cmds[args.cmd](args)
    except KeyboardInterrupt:
        say()
        say(T("  Cancelled.", "byellow"))
        return 2


if __name__ == "__main__":
    sys.exit(main())
