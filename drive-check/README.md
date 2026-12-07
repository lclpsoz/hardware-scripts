# drivecheck: is a USB stick or SSD genuine and healthy?

[drivecheck.py](drivecheck.py) erases a drive, fills every byte with data that names its own position, reads everything back and compares it, twice, while it watches SMART, the kernel log, speed and temperatures. A fake drive, one that claims more space than it has, cannot pass. Whatever it cannot hold comes back as zeros, as garbage, or as a copy of data that belongs somewhere else, and the report says how much is real.

It is one file for Linux. It needs only the Python 3 standard library; `smartctl` (smartmontools) adds the SMART checks. It tests several drives at once and is made to run unattended overnight.

**It erases the drives you test.** It refuses system disks and anything else in use; see [Safety](#safety).

## Use

```bash
cd drive-check
./drivecheck.py selftest                  # prove the checker on simulated fake and failing drives
./drivecheck.py list                      # the disks, and which ones can be tested
./drivecheck.py run sdb sdc --dry-run     # show the drives and the plan, change nothing

tmux new -s drives                        # so closing the terminal does not matter
sudo ./drivecheck.py run sdb sdc          # erase and test: 2 passes, all drives at once
sudo ./drivecheck.py run sdb sdc --hours 8   # or: as many passes as fit in 8 h (at most 4)
```

Before it writes anything it shows a card per drive and asks you to type `ERASE`. A live dashboard shows each drive's phase, progress, speed, ETA, errors and temperature. Watch it from another terminal with `./drivecheck.py status -f`, without root. Ctrl-C stops cleanly, and the report keeps everything done so far. A second Ctrl-C quits at once.

**Afterwards, the power-off check.** Unplug every drive that passed, plug it back in (any port), and run:

```bash
sudo ./drivecheck.py verify
```

It reads the whole drive again and checks that the last pass's data survived the power-off. This catches a drive that only pretends to store, for example one that keeps writes in a cache. When it passes, the drive still holds test data, so format it before use (GNOME Disks: select the drive, menu, *Format Disk*, then add a partition).

`./drivecheck.py report` prints the last results again.

## What each check proves

| Check | What it catches |
| --- | --- |
| Every 4 KiB block carries a header (pass, a random number for this pass, its own byte offset) and random filler from a per-pass seed | Fake capacity. A drive that wraps addresses around returns blocks from another offset, and the report gives the real size. A drive that drops data past its real size returns zeros, FF or garbage, and the report gives where the good part ends. |
| Two passes with different data | Firmware that ignores rewrites and returns the previous pass's data ("old data, write lost"). |
| Writes skip the page cache (`O_DIRECT`), with a cache flush every 1 GiB | The drive itself must hold the data, not the computer's memory. |
| `verify` after a power-off | Data that lived only in the drive's cache, or that leaks away. |
| Bit-level comparison of every block | Worn or bad flash: single bit flips, corrupted blocks, unreadable blocks. |
| SMART before and after (SATA/NVMe, and USB adapters that pass it through) | The drive's total-written counter must grow by about what was written. Power-on hours or terabytes written already on a "new" drive point to a used or refurbished one. Error counters that grow are reported. |
| Kernel log for the drive during the test | I/O errors, link resets, disconnects. |
| Speed per GiB | The write speed often drops when the fast SLC cache fills: normal for SSDs and shown as such. A very slow or uneven drive stands out. |
| Serial number and model | Shown for you to compare with the label and the box. Through a USB-SATA adapter, the real ATA model is shown instead of the adapter's name. |

## Verdicts

| Verdict | Meaning |
| --- | --- |
| **PASS** | Every byte was written and read back correctly, in every pass. |
| **FAKE** | The drive holds less than it claims. The card gives the real size. |
| **FAIL** | Bad blocks, bit flips, lost writes or I/O errors. |
| **LINK** | The connection failed (disconnects, link resets, I/O errors) but no wrong data ever came back. That points to the adapter, cable, port or power rather than the drive. Test it again another way. |
| **INCOMPLETE** | Stopped before one full write and check. |
| **ERROR** | The checker itself failed. Details are in `drivecheck.log`. |

When a USB drive disconnects, drivecheck waits up to 2 minutes for a drive with the same serial number and size. If it comes back, it checks it like at the start (nothing mounted, nothing using it), raises its timeout and does that part of the pass again from the start, up to 3 times. The card then says that the connection dropped. Some USB-SATA adapters are unreliable in UAS mode: see [../storage/usb-sata-adapter-uas.md](../storage/usb-sata-adapter-uas.md).

## Safety

- It refuses a disk that holds a system mount (`/`, `/boot`, `/home`, …), swap, a volume mounted from `/etc/fstab` or anywhere outside `/media`, and disks used by LVM, RAID or encryption. It also refuses write-protected disks and partitions (give the whole drive). Internal SATA and NVMe disks are refused unless you add `--allow-internal`, and even then never one in use.
- Volumes the desktop mounted by itself under `/media` are unmounted first, but only if they are empty. If they hold files, it stops and shows them. Copy the files away, or add `--even-with-files`.
- After you type `ERASE` it checks again that each drive is the same one (device number, size, serial, model).
- It holds each drive exclusively (`O_EXCL`), so nothing can mount it during the test.
- The laptop does not sleep while it runs (`systemd-inhibit`, which also covers closing the lid).
- Heat: all drives pause when the CPU reaches 85 °C and go on below 75 °C. A drive whose SMART temperature reaches 70 °C pauses until 60 °C. Change these with `--cpu-pause`, `--cpu-resume`, `--drive-pause` and `--drive-resume`.
- Wear: one pass is one full write of the drive, a small fraction of what drives are rated for.

## Time

Each pass writes the whole drive once and reads it once, and all drives run at the same time. The slowest drive sets the total. At USB 5 Gbps reading tops out near 400–450 MB/s, so reading 1 TB takes about 40 minutes. Writing usually takes longer, because SSDs slow down once their cache is full and cheap sticks write at 10–40 MB/s. The dashboard shows each drive's ETA once it has measured its speed.

## Reports

Each run gets a folder in `~/drivecheck-reports/` (in the home of the user who ran `sudo`, owned by that user):

| File | Content |
| --- | --- |
| `summary.txt`, `summary-verify.txt` | The result cards as text. |
| `run.json` | Settings, each drive's identity, the seeds of every pass (saved before the first write, which is what makes `verify` possible), and every phase's results. |
| `drivecheck.log`, `kernel.log` | The event log, and the kernel messages about the tested drives. |
| `<drive>/speed.csv` | Speed per GiB for every phase. |
| `<drive>/events.log`, `<drive>/bad-blocks-*.txt` | That drive's events, and the byte ranges of bad blocks with their kind. |
| `<drive>/smart-before.*`, `<drive>/smart-after.*` | Full SMART data. |

## Limits

- It proves capacity and data integrity, not how long the data stays over months, and not endurance.
- A genuine-capacity drive built from cheaper parts than advertised can pass. Compare its speeds with the maker's figures and its serial with the label.
- USB sticks rarely report SMART or temperature, so only the CPU temperature guards them.
- A drive rated for USB 10 Gbps or faster cannot reach its rated speed on a 5 Gbps port. The card notes it.
