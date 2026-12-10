#!/usr/bin/env bash
# Guarded steps for rescuing a USB stick or SD card. See fat32-rescue.md for the whole method.
#
#   sudo bash stick-rescue.sh image    --usb VID:PID --sectors N --dir DIR
#       Set the device read-only and copy it with ddrescue to DIR/stick.img (+ map, sha256, kernel log).
#   sudo bash stick-rescue.sh readback --usb VID:PID --sectors N --dir DIR [--name NAME]
#       Read-only copy of the device as it is now to DIR/NAME (default stick-after.img).
#   sudo bash stick-rescue.sh write    --usb VID:PID --sectors N --dir DIR --from IMG --range FIRST-LAST
#       Write sectors FIRST..LAST of IMG to the same sectors of the device, only if the device still
#       matches DIR/stick.img over that range (or already matches IMG there). Then read the whole
#       device back and list any sectors that differ from IMG.
#       --allow-changed: also write when the device changed there by itself since the first image
#       (failing flash); only after a readback showed what changed.
#
# --usb and --sectors identify the device: exactly one USB disk must have that USB ID and that size
# in 512-byte sectors (see `lsusb` and /sys/block/sdX/size), otherwise nothing happens.
# Every step prints what it is doing before it starts. Needs: ddrescue (apt install gddrescue).
set -euo pipefail

step(){ echo; echo "[$(date +%H:%M:%S)] $*"; }
die(){ echo "STOP: $*"; exit 1; }

cmd=${1:-}; shift || true
usb= sectors= dir= from= range= name=stick-after.img allow=0
while [ $# -gt 0 ]; do
  case $1 in
    --usb) usb=$2; shift 2 ;;
    --sectors) sectors=$2; shift 2 ;;
    --dir) dir=$2; shift 2 ;;
    --from) from=$2; shift 2 ;;
    --range) range=$2; shift 2 ;;
    --name) name=$2; shift 2 ;;
    --allow-changed) allow=1; shift ;;
    *) die "unknown option $1" ;;
  esac
done
case $cmd in image|readback|write) ;; *) sed -n '2,17p' "$0"; exit 1 ;; esac
[ -n "$usb" ] && [ -n "$sectors" ] && [ -n "$dir" ] || die "--usb, --sectors and --dir are required"
[ "$(id -u)" = 0 ] || die "run with sudo"
owner=${SUDO_USER:-root}

step "Looking for exactly one USB disk with ID $usb and $sectors sectors..."
match=()
for d in $(lsblk -dno NAME,TRAN | awk '$2=="usb"{print $1}'); do
  u=$(readlink -f /sys/block/$d/device | grep -oE '/[0-9]+-[0-9.]+/' | tail -1 | tr -d /)
  id="$(cat /sys/bus/usb/devices/$u/idVendor):$(cat /sys/bus/usb/devices/$u/idProduct)"
  [ "$id" = "$usb" ] && [ "$(cat /sys/block/$d/size)" = "$sectors" ] && match+=("$d")
done
[ "${#match[@]}" -eq 1 ] || die "found ${match[*]:-none}; nothing done"
dev=/dev/${match[0]}
echo "    $dev  $(cat /sys/block/${match[0]}/device/vendor 2>/dev/null | xargs) $(cat /sys/block/${match[0]}/device/model 2>/dev/null | xargs)"
if findmnt -rno SOURCE | grep -q "^$dev"; then die "$dev is mounted; eject it in Files (do not unplug) and run again"; fi
mkdir -p "$dir"

step "Setting $dev read-only..."
blockdev --setro "$dev"; [ "$(blockdev --getro "$dev")" = 1 ] || die "could not set read-only"
echo "    read-only=1"
since=$(date '+%Y-%m-%d %H:%M:%S')

finish(){
  journalctl -k --since "$since" --no-pager > "$dir/$1-kernel.log" || true
  echo "    kernel lines with error/reset/I-O: $(grep -ciE 'error|reset|i/o' "$dir/$1-kernel.log" || true) (log: $dir/$1-kernel.log)"
  chown -R "$owner:" "$dir"
}

readback(){   # $1 = output image
  echo 3 > /proc/sys/vm/drop_caches
  dd if="$dev" of="$1" bs=4M iflag=direct status=progress
}

diffsectors(){   # $1 $2 images; prints runs of differing 512-byte sectors
  python3 -I - "$1" "$2" <<'PY'
import sys
a, b = open(sys.argv[1], 'rb'), open(sys.argv[2], 'rb')
off, runs, cur, CH = 0, [], None, 1 << 20
while True:
    x, y = a.read(CH), b.read(CH)
    if not x and not y: break
    if x != y:
        for i in range(0, max(len(x), len(y)), 512):
            s = (off + i) // 512
            if x[i:i+512] != y[i:i+512]:
                if cur and cur[1] == s - 1: cur[1] = s
                else:
                    cur = [s, s]; runs.append(cur)
    off += CH
n = sum(e - s + 1 for s, e in runs)
print(f"    {n} sectors differ, in {len(runs)} runs" + (": " + ", ".join(f"{s}-{e}" for s, e in runs[:20]) if runs else ""))
PY
}

case $cmd in
image)
  command -v ddrescue >/dev/null || die "ddrescue missing: sudo apt install gddrescue"
  step "Copying $dev to $dir/stick.img: fast pass, then 3 retries of any bad areas..."
  ddrescue -n  "$dev" "$dir/stick.img" "$dir/stick.map"
  ddrescue -r3 "$dev" "$dir/stick.img" "$dir/stick.map"
  step "Map summary (all '+' means every sector was read):"
  ddrescuelog -t "$dir/stick.map" || true
  step "Checksum, kernel log, locking the image..."
  sha256sum "$dir/stick.img" > "$dir/stick.img.sha256"
  finish image
  chmod a-w "$dir/stick.img"
  step "Done. Work only on copies of $dir/stick.img." ;;

readback)
  step "Reading the whole of $dev to $dir/$name..."
  readback "$dir/$name"
  finish readback
  if [ -f "$dir/stick.img" ]; then step "Comparing with the first image ($dir/stick.img)..."; diffsectors "$dir/stick.img" "$dir/$name"; fi
  step "Done. Nothing was written." ;;

write)
  [ -n "$from" ] && [ -f "$from" ] || die "--from IMG is required"
  [[ $range =~ ^([0-9]+)-([0-9]+)$ ]] || die "--range FIRST-LAST is required"
  first=${BASH_REMATCH[1]}; last=${BASH_REMATCH[2]}; count=$((last - first + 1))
  [ "$last" -lt "$sectors" ] || die "range ends past the device"
  step "Checking $dev sectors $first-$last against the saved image before writing..."
  now=$(dd if="$dev" bs=512 skip=$first count=$count iflag=direct status=none | sha256sum | cut -d' ' -f1)
  orig=$(dd if="$dir/stick.img" bs=512 skip=$first count=$count status=none | sha256sum | cut -d' ' -f1)
  want=$(dd if="$from" bs=512 skip=$first count=$count status=none | sha256sum | cut -d' ' -f1)
  if   [ "$now" = "$want" ]; then echo "    already identical to $from there; nothing to write"
  elif [ "$now" = "$orig" ]; then echo "    matches the first image: same device, unchanged there"
  elif [ "$allow" = 1 ]; then echo "    differs from both the first image and $from there (changed by itself); --allow-changed given, continuing"
  else die "device differs from both the first image and $from in that range; run readback and investigate (or --allow-changed)"; fi
  if [ "$now" != "$want" ]; then
    step "Writing $count sectors ($((count / 2)) KiB) from $from..."
    blockdev --setrw "$dev"
    dd if="$from" of="$dev" bs=512 skip=$first seek=$first count=$count oflag=direct conv=notrunc,fsync status=progress
    sync; blockdev --setro "$dev"; blockdev --flushbufs "$dev"
    echo "    written; device read-only again"
  fi
  step "Reading the whole of $dev back (no cache) to $dir/$name..."
  readback "$dir/$name"
  finish write
  step "Comparing the device with $from..."
  diffsectors "$from" "$dir/$name"
  step "Done. 0 sectors differing means the device now holds exactly $from." ;;
esac
