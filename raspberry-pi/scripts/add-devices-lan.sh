#!/bin/bash
# Adds devices.lan to Pi-hole's local DNS records and keeps the ones already there. Run on the Pi, no sudo:
#   bash ~/add-devices-lan.sh          (it only adds the name, and prints the old list for undo)
set -e
cur=$(docker exec pihole pihole-FTL --config dns.hosts)
case "$cur" in *devices.lan*) echo "devices.lan is already there"; exit 0;; esac
echo "old list (to undo: docker exec pihole pihole-FTL --config dns.hosts '<this list>'):"; echo "$cur"
new=$(echo "$cur" | python3 -c '
import json, sys
# Pi-hole prints the list unquoted: [ 192.168.0.250 home.lan, 192.168.0.250 pi.lan, ... ]
hosts = [h.strip() for h in sys.stdin.read().strip().strip("[]").split(",") if h.strip()]
ip = next(h.split()[0] for h in hosts if h.endswith(" home.lan") or h.endswith(" steps.lan"))
hosts.append(ip + " devices.lan")
print(json.dumps(hosts))')
docker exec pihole pihole-FTL --config dns.hosts "$new"
echo "done: $(docker exec pihole pihole-FTL --config dns.hosts | grep -c devices.lan) record for devices.lan"
