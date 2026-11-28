#!/data/data/com.termux/files/usr/bin/bash
# Runs in Termux on the phone. Every ~30 s: ask Gadgetbridge to fetch the watch's
# activity data, export its database, and report the result to the laptop.
#
# Usage: gb-sync-report.sh LAPTOP_IP [PORT]      (needs: pkg install sqlite netcat-openbsd)
# Laptop side:  nc -lk PORT | python3 gadgetbridge/laptop/gb_watch.py
set -u
HOST=${1:?usage: $0 LAPTOP_IP [PORT]}
PORT=${2:-9000}
PKG=nodomain.freeyourgadget.gadgetbridge
DB=~/storage/shared/Download/Gadgetbridge.db   # export target set in Gadgetbridge

while true; do
  # 1. pull the new samples from the watch into Gadgetbridge's database
  am broadcast -a "$PKG.command.ACTIVITY_SYNC" -e dataTypesHex 0x00000001 "$PKG" >/dev/null
  sleep 15
  # 2. copy the database to the export file
  am broadcast -a "$PKG.command.TRIGGER_EXPORT" "$PKG" >/dev/null
  sleep 2
  # 3. one line: size, mtime, content hash, step total, newest sample time
  echo "$(date +%T) $(stat -c '%s bytes, modified %y %z' "$DB")" \
       "md5=$(md5sum <"$DB" | cut -c1-8)" \
       "steps=$(sqlite3 "$DB" 'select sum(max(STEPS,0)) from HUAWEI_ACTIVITY_SAMPLE where SOURCE=11')" \
       "last=$(sqlite3 "$DB" "select strftime('%H:%M',max(TIMESTAMP),'unixepoch','localtime') from HUAWEI_ACTIVITY_SAMPLE")"
  sleep 13
done | nc "$HOST" "$PORT"
