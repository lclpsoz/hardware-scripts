#!/data/data/com.termux/files/usr/bin/bash
# Street phone, run once in Termux: install the script and schedule it with Android's job scheduler.
#  job 1: every 15 min (Android's minimum), any network: logs the step counter, also tries to send.
#  job 2: every 15 min but only while on an unmetered network (Wi-Fi): Android runs it soon after the
#         phone joins Wi-Fi, so the steps from the outing reach the Pi right after you get home,
#         without anything polling for the Wi-Fi.
# Needs ~/.steps-env first (PI=... TOKEN=...) and: pkg install termux-api curl
# On a trip the Pi is reached through Tailscale (same PI address): install the Tailscale app on this phone.
set -e
PI=$(grep '^PI=' ~/.steps-env | cut -d= -f2-)
curl -fsS "$PI/street.sh" -o ~/street-steps.sh && chmod +x ~/street-steps.sh
termux-job-scheduler --cancel-all
termux-job-scheduler --job-id 1 --script ~/street-steps.sh --period-ms 900000 --network none --persisted true
termux-job-scheduler --job-id 2 --script ~/street-steps.sh --period-ms 900000 --network unmetered --persisted true
termux-job-scheduler -p
# A home-screen button (Termux:Widget lists the scripts in ~/.shortcuts): one tap uploads now, for example right after a walk
# on a trip, so the Pi stops the sitting reminders without waiting for the 15-minute job. Add Termux:Widget's 1x1 shortcut.
mkdir -p ~/.shortcuts && chmod 700 ~/.shortcuts
printf '#!/data/data/com.termux/files/usr/bin/bash\nbash ~/street-steps.sh sync\nsleep 3\n' > ~/.shortcuts/"Sync steps"
chmod +x ~/.shortcuts/"Sync steps"
echo "Done. Run ~/street-steps.sh once by hand and check: tail ~/street-steps.log"
