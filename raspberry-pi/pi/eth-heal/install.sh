#!/usr/bin/env bash
# Install or update eth-heal on the Pi. Run on the Pi from this folder:  sudo bash install.sh
# Undo:  sudo systemctl disable --now eth-heal.timer; sudo rm /etc/systemd/system/eth-heal.* /usr/local/sbin/eth-heal.py
set -euo pipefail
echo "eth-heal install: starting"
[ "$(id -u)" -eq 0 ] || { echo "run with sudo"; exit 1; }
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
OWNER_HOME=$(getent passwd "${SUDO_USER:-root}" | cut -d: -f6)
NETQ_DATA=${NETQ_DATA:-$OWNER_HOME/netq/data}
echo "  netq data folder: $NETQ_DATA"
[ -d "$NETQ_DATA" ] || { echo "  $NETQ_DATA does not exist; set NETQ_DATA=... and run again"; exit 1; }
echo "  dry run first (no reset, nothing saved):"
python3 -I "$HERE/eth-heal.py" --dry-run | sed 's/^/    /'
echo "  copying the script and units"
install -m 755 "$HERE/eth-heal.py" /usr/local/sbin/eth-heal.py
install -m 644 "$HERE/eth-heal.timer" /etc/systemd/system/eth-heal.timer
sed "s|@NETQ_DATA@|$NETQ_DATA|" "$HERE/eth-heal.service" > /etc/systemd/system/eth-heal.service
chmod 644 /etc/systemd/system/eth-heal.service
echo "  enabling the timer"
systemctl daemon-reload
systemctl enable --now eth-heal.timer
systemctl start eth-heal.service
echo "  first run:"
journalctl -u eth-heal.service -n 3 --no-pager -o cat | sed 's/^/    /'
echo "  status file: $(cat "$NETQ_DATA/eth-heal.json" 2>/dev/null || echo missing)"
echo "eth-heal install: done"
