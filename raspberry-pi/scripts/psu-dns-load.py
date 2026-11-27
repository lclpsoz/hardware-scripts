#!/usr/bin/env python3
"""psu-dns-load.py - steady DNS load against Pi-hole for the power supply tests.

Sends QPS queries a second for SECONDS seconds over UDP and reports answers,
failures and latency. 70% are a small set of common names (answered from
Pi-hole's cache), 30% are random names under example.com (not cached, so
Pi-hole forwards them upstream). Keep QPS x 60 under Pi-hole's per-client
rate limit (1000 a minute); the default 12 qps is 720 a minute.

Usage: psu-dns-load.py HOST [QPS] [SECONDS]
Output: one line starting with DNS, comma separated.
"""
import os
import random
import select
import socket
import struct
import sys
import time

COMMON = ["google.com", "youtube.com", "wikipedia.org", "github.com", "debian.org",
          "cloudflare.com", "raspberrypi.com", "mozilla.org", "python.org", "kernel.org"]


def query(name, qid):
    header = struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0)
    q = b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\0"
    return header + q + struct.pack(">HH", 1, 1)


def main():
    host = sys.argv[1]
    qps = float(sys.argv[2]) if len(sys.argv) > 2 else 12
    secs = float(sys.argv[3]) if len(sys.argv) > 3 else 60
    addr = (socket.gethostbyname(host), 53)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setblocking(False)
    pending, lat = {}, []
    sent = failed = servfail = 0
    start = time.monotonic()
    nxt = start
    qid = random.randrange(65536)
    while True:
        now = time.monotonic()
        if now - start < secs and now >= nxt:
            qid = (qid + 1) % 65536
            if random.random() < 0.7:
                name = random.choice(COMMON)
            else:
                name = "psu%s.example.com" % os.urandom(5).hex()
            s.sendto(query(name, qid), addr)
            pending[qid] = now
            sent += 1
            nxt += 1 / qps
        for k in [k for k, t in pending.items() if now - t > 2]:
            del pending[k]
            failed += 1
        if now - start >= secs and not pending:
            break
        r, _, _ = select.select([s], [], [], 0.005)
        if r:
            try:
                data = s.recv(4096)
            except BlockingIOError:
                continue
            rid, flags = struct.unpack(">HH", data[:4])
            if rid in pending:
                lat.append((time.monotonic() - pending.pop(rid)) * 1000)
                if flags & 0xF == 2:
                    servfail += 1
    lat.sort()

    def pct(p):
        return "%.1f" % lat[min(len(lat) - 1, int(p * len(lat)))] if lat else "-"

    print("DNS,sent=%d,answered=%d,timeouts=%d,servfail=%d,p50_ms=%s,p95_ms=%s,max_ms=%s"
          % (sent, len(lat), failed, servfail, pct(0.5), pct(0.95), pct(1.0)))


if __name__ == "__main__":
    main()
