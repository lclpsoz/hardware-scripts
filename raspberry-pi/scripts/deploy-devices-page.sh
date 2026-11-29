#!/bin/bash
# Puts the devices.lan page on the Pi. Run on the laptop, no sudo:  bash raspberry-pi/scripts/deploy-devices-page.sh
# 1. backs up the Pi's nginx.conf and home page, 2. adds the devices.lan block to the Pi's OWN nginx.conf (it holds
# the real laptop address for netalertx.lan that the repo copy hides, so the repo file must not be copied over it),
# 3. copies the page and the home card, 4. tests the config and reloads nginx (no downtime; the old config is put back
# if the test fails), 5. adds the devices.lan DNS record in Pi-hole (no restart).
# Undo: ssh pi 'cd ~/proxy && cat nginx.conf.bak-devices > nginx.conf && cp -p www/index.html.bak-devices www/index.html && docker exec proxy nginx -s reload'
#       and remove the record: see the old list that step 5 prints.
set -e
cd "$(dirname "$0")/../pi/proxy"
ssh pi 'cd ~/proxy && cp -p nginx.conf nginx.conf.bak-devices && cp -p www/index.html www/index.html.bak-devices'
NEW=$(mktemp)
ssh pi 'cat ~/proxy/nginx.conf' | python3 -c '
import sys
n = sys.stdin.read()
if "devices.lan" not in n:
    block = """    server {
        listen 80;
        listen [::]:80;
        server_name devices.lan;
        client_max_body_size 8k;
        root /srv/home;                                  # the page is www/devices.html
        location = / { try_files /devices.html =404; }
        location /api/ { proxy_pass http://127.0.0.1:8097; }   # same data as steps.lan, same token, no CORS
        location / { return 404; }
    }
"""
    i = n.rindex("}")
    n = n[:i].rstrip("\n") + "\n\n" + block + "}\n"
sys.stdout.write(n)' > "$NEW"
grep -q "server_name devices.lan" "$NEW" || { echo "could not build the config"; exit 1; }
scp -q "$NEW" pi:~/proxy/nginx.conf.new
scp -q www/devices.html www/index.html pi:~/proxy/www/
# write in place (cat >), not mv: the container bind-mounts this one file and a new inode would not be seen
ssh pi 'cd ~/proxy && cat nginx.conf.new > nginx.conf && rm nginx.conf.new && (docker exec proxy nginx -t && docker exec proxy nginx -s reload) || { cat nginx.conf.bak-devices > nginx.conf; echo "nginx test failed, old config put back"; exit 1; }'
scp -q ../../scripts/add-devices-lan.sh pi:~/add-devices-lan.sh
ssh pi 'bash ~/add-devices-lan.sh'
echo "Open http://devices.lan/ (token: the same as steps.lan)"
