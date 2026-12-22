"""Send one ntfy message, to the first server that takes it. Used by notify() in common.sh.

usage: ntfy_send.py TOPIC TITLE MESSAGE PRIORITY TAGS ICON URL [URL2]
URL is the Pi's server; URL2 (optional) the laptop's own, tried only when URL fails, so the phone gets
one copy. Prints a line only when something went wrong or the fallback was used; exit 1 = nothing sent.
"""
import json
import sys
import urllib.request

topic, title, msg, prio, tags, icon = sys.argv[1:7]
body = json.dumps({"topic": topic, "title": title, "message": msg, "priority": int(prio),
                   "tags": [t for t in tags.split(",") if t],
                   "icon": f"http://ntfy.lan/icons/{icon}.png"}).encode()
urls = [u for u in sys.argv[7:9] if u]
for i, url in enumerate(urls):
    try:
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=10).read()
        if i:
            print(f"sent through the fallback server {url}")
        sys.exit(0)
    except Exception as e:
        print(f"{url}: {type(e).__name__}")
sys.exit(1)
