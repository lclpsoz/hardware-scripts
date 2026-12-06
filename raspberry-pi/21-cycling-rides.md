# Cycling rides in the steps service

The steps page (`steps.lan`) has a **Cycling rides** card: upload a ride file and the service turns it into steps for the minutes you rode. They count like any other source (a minute counts the larger of main phone, street phone, watch and ride), appear in the charts and the day totals, and reset the sitting timer to the end of the ride when it ended after your last movement.

## Files

- **FIT** is the best format: every record has time, distance, speed and heart rate. Bike computers and apps (iGPSport included) export it. Check the app's export or share menu for "FIT" or "original file".
- **TCX** works (time, distance, heart rate). **GPX** works too; distance is then computed from the positions, and heart rate is read when the file has it.
- Up to 4 MB, rides up to 60 days old. Upload from the page, or `curl -H "X-Token: ..." --data-binary @ride.fit http://steps.lan/api/ride`.

## How it converts (`pi/steps/ride.py`)

Per minute of riding:

- speed index = average speed in the minute / reference speed (16 km/h)
- heart index = share of heart-rate reserve used, `(hr - rest) / (max - rest)`, / reference effort (60 %)
- steps = steps-a-minute (110) x average of the two indices x moving seconds / 60, at most 150 a minute

So riding at the reference effort is worth 110 steps a minute, harder more, easier less. A minute standing still (under 2.5 km/h) or a pause in the recording (a gap over 30 s with almost no movement) counts nothing. Without heart rate only the speed index is used. All six numbers are settings on the card (`ride_ref_kmh`, `ride_ref_hr_pct`, `ride_spm`, `ride_max_spm`, `hr_rest`, `hr_max`); the defaults for resting and maximum heart rate are generic, so set your own.

Some exporters write no per-record distance or a wrong speed scale. Then the file's own total distance is used and spread over the speeds, or over the time when the speeds are unusable.

Example: a 16.07 km ride in 56 min at 17 km/h and 146 bpm average gives 6,829 steps (about 121 a minute).

## Sending a ride twice

A ride is identified by its start, end and distance. Sending it again replaces its steps (so you can change the settings and re-send); it is never counted twice. **Delete** on the list takes its steps out; the sitting timer is not wound back. Minutes older than 26 h are no longer in the minute series, so deleting an old ride subtracts its steps from the day totals directly.

## Pieces

| Piece | What |
| --- | --- |
| `pi/steps/ride.py` | parser (FIT, TCX, GPX) and converter, stdlib only; `python3 -I ride.py file.fit` prints a summary |
| `pi/steps/steps.py` | fourth source in `mins` (`[main, street, watch, ride]`), `POST /api/ride`, `GET /api/rides`, `POST /api/ride/delete?id=`, `rides.json`, six settings |
| `pi/steps/ui.html` | the card, a "Cycling" bar in today's sources, ride in the chart tooltip |
| `pi/proxy/nginx.conf` | `/api/ride` on steps.lan accepts 4 MB (the rest of steps.lan stays at 8k) |
| `pi/steps/docker-compose.yml` | mounts `ride.py` |

Not done: no automatic import (the file is uploaded by hand), and no sport check, so a run uploaded here is converted with the cycling formula.
