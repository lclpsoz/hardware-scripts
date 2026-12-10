#!/bin/bash
# Adds qbit.lan and heat.lan to Pi-hole's local DNS records, pointing at the same machine as
# jellyfin.lan (the main laptop), and keeps the ones already there. Run on the Pi, no sudo:
#   ssh pi 'bash -s' < scripts/add-laptop-names.sh      (prints the old list for undo)
set -e
cur=$(docker exec pihole pihole-FTL --config dns.hosts)
echo "old list (to undo: docker exec pihole pihole-FTL --config dns.hosts '<this list>'):"; echo "$cur"
new=$(echo "$cur" | python3 -c '
import json, sys
# Pi-hole prints the list unquoted: [ 192.168.0.250 home.lan, 192.168.0.250 pi.lan, ... ]
hosts = [h.strip() for h in sys.stdin.read().strip().strip("[]").split(",") if h.strip()]
ip = next(h.split()[0] for h in hosts if h.endswith(" jellyfin.lan"))
for name in ("qbit.lan", "heat.lan"):
    if not any(h.endswith(" " + name) for h in hosts):
        hosts.append(ip + " " + name)
print(json.dumps(hosts))')
docker exec pihole pihole-FTL --config dns.hosts "$new"
echo "done: $(docker exec pihole pihole-FTL --config dns.hosts | grep -c -E 'qbit.lan|heat.lan') records for qbit.lan and heat.lan"
