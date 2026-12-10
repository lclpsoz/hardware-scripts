# Rescuing a FAT32 USB stick that will not open

A method for a stick (or SD card) that the system detects but refuses to mount, when the data matters. It was used on a cheap 8 GB stick in December 2026: every file was recovered, then the stick was repaired in place without formatting.

Rule throughout: **image first, then work only on copies of the image.** The stick is read once, written at most once at the very end, and only in the metadata area.

Tools:
- [fat32-rescue.py](fat32-rescue.py): Python 3, standard library only. It reads images and never touches devices.
- [stick-rescue.sh](stick-rescue.sh): guarded device steps (`image`, `readback`, `write`). Each step prints what it is doing before it starts, and a write only goes ahead when the device still matches the first image over that range.

## 1. Symptoms and first look (read-only)

```bash
lsblk -o NAME,SIZE,TRAN,MODEL,VENDOR,FSTYPE,LABEL,RO,MOUNTPOINTS,PTTYPE
lsusb; lsusb -t                       # USB ID, speed (480M = USB 2)
journalctl -k --since -1h | grep -iE 'usb|sd[a-z]|FAT-fs|i/o error|medium'
udevadm info -q property -n /dev/sdX | grep ID_FS
```

What the case looked like:

- `FAT-fs (sdX): error, fat_get_cluster: invalid cluster chain (i_pos 1)` then `Filesystem has been set read-only`, and the desktop showing "can't read superblock". `i_pos 1` is the root directory: the root's cluster chain points somewhere invalid.
- No "I/O error", no "Medium Error", no USB resets: the flash itself reads fine, so the problem is the filesystem, not the hardware.
- FAT32 directly on the whole device (no partition table), which is common on sticks.

A failed mount writes nothing, so replugging is harmless. Do **not** accept "Format" or "Repair" prompts, and do not run `fsck.fat` without `-n`, Windows "Scan and fix", chkdsk or `f3probe` on the stick: they all write to it.

A no-name controller (here USB ID `ffff:5678`, "VendorCo ProductCode") is also typical of fake-capacity sticks, where writes past the real size wrap around and overwrite the start. Keep that hypothesis open until step 4 rules it out.

## 2. Image it

```bash
sudo apt install gddrescue testdisk
sudo blockdev --setro /dev/sdX                          # kernel refuses writes until replug
sudo ddrescue -n  /dev/sdX stick.img stick.map          # fast pass, skips bad areas
sudo ddrescue -r3 /dev/sdX stick.img stick.map          # retry bad areas 3 times
sha256sum stick.img > stick.img.sha256; chmod a-w stick.img
```

Check that the map file has one line with `+` over the whole size (no `-` or `*` areas) and that the kernel logged no errors during the copy. Wrap it in a script that first checks it has exactly the expected device (USB ID and sector count) and stops otherwise. Re-check the image's sha256 after all the work to prove nothing touched it.

## 3. Find what is broken

FAT32 keeps two copies of the File Allocation Table (the cluster chains). An unsafe unplug can leave them inconsistent in different ways.

```bash
fat32-rescue.py info    stick.img       # geometry, dirty flags, FSInfo
fat32-rescue.py compare stick.img       # runs of clusters where FAT 1 and FAT 2 differ
fat32-rescue.py check   stick.img --fat 1
fat32-rescue.py check   stick.img --fat 2
fat32-rescue.py check   stick.img --fat merged
```

What was found:

- The boot sector was intact (`55aa`), and so was the root directory itself (its first cluster held readable long file names).
- **FAT 1** (the copy the OS reads) had the newest root directory, which had grown into a second cluster, but about 30,000 entries near the end of the disk were zero (free). Several sectors of FAT 1 had been lost mid-write. So the root chain led into a "free" cluster, which the kernel rejects.
- **FAT 2** still had those 30,000 entries (the files' chains), but the older root (one cluster), so walking it shows fewer files.
- FAT entry 1 had the "clean shutdown" bit cleared, and the boot sector's dirty flag (byte 65) was set: both confirm an unsafe removal.
- Neither copy alone is right. **Merged** (FAT 1, with entries that are 0 in FAT 1 taken from FAT 2) gave every file a chain exactly as long as its size, with no cluster claimed twice. That is the strong signal that the merge is the true state.

`check` reads every cluster of a directory's chain even when its last link is broken, so with `--fat 1` it still lists the files in the newer part of the root; it just reports their chains as bad.

## 4. Extract and check the contents

```bash
fat32-rescue.py extract stick.img recovered/       # uses the merged FAT; names, empty folders, dates
```

Chains that add up are not proof that the data is right. Check the contents by type:

- `.docx/.xlsx/.pptx/.odt` are zip files: `zipfile.ZipFile(p).testzip()` checks every member's CRC.
- PDF: starts with `%PDF-`, `%%EOF` near the end. JPEG/PNG: decode fully with Pillow (`Image.open(p).load()`).
- Old Office `.doc/.xls`: OLE header `d0cf11e0a1b11ae1`. Also flag any file that is all zeros.
- `~$name.docx` files are Office lock files and never valid documents; ignore them.

Look in particular at the files whose clusters came only from FAT 2. If they decode, the merge was right. And because those clusters sat near the end of the 8 GB, it also rules out a fake-capacity stick, where that area would hold copies of earlier data.

Result: all files decoded except one, where two embedded pictures failed their CRC in an area where both FAT copies agreed (damage that existed before, not caused by the merge). Word can usually open such a file with "recover unreadable content".

If chains stay broken after the merge, fall back to `testdisk` (lists and copies files, including deleted ones) and then `photorec` (recovers by file type, without names) on a copy of the image.

## 5. Repair the image, prove it, then write the stick

```bash
fat32-rescue.py fix stick.img fixed.img     # merged FAT in both copies, clean flags, free count, dirty bit
fsck.fat -n fixed.img                        # must report no chain or cluster problems
fat32-rescue.py check fixed.img --fat 1      # the plain FAT the OS will read: 0 bad, 0 cross-links
udisksctl loop-setup -r -f fixed.img        # real kernel mount, read-only (needs no sudo)
diff -r /media/$USER/<label> recovered/ && echo identical
cmp -l stick.img fixed.img | awk '{print int(($1-1)/512)}' | uniq | sed -n '1p;$p'   # changed sectors
```

`fsck.fat -n` may still mention that the boot-sector label has no matching volume-label entry in the root. That is cosmetic, so leave it.

The diff must be empty: every file, byte and empty folder the kernel sees in the repaired image matches what was extracted. `cmp` shows that only the boot sector and the FATs changed (here sectors 0 to 15377), never file data.

Only then write the stick, and only that range:

```bash
# guard: device is the same stick and unchanged since imaging
cmp <(sudo dd if=/dev/sdX bs=512 count=<first data sector> iflag=direct status=none) \
    <(dd if=stick.img bs=512 count=<first data sector> status=none)
sudo blockdev --setrw /dev/sdX
sudo dd if=fixed.img of=/dev/sdX bs=512 count=<last changed sector + 1> oflag=direct conv=notrunc,fsync
sudo blockdev --setro /dev/sdX; echo 3 | sudo tee /proc/sys/vm/drop_caches
sudo dd if=/dev/sdX bs=4M iflag=direct | sha256sum        # must equal sha256 of fixed.img
sudo fsck.fat -n /dev/sdX
udisksctl power-off -b /dev/sdX                          # then replug and open it normally
```

Reading the whole stick back with direct I/O (no cache) and matching the repaired image's checksum proves the write landed and that the stick returns what was written.

The same steps with the script (it finds the device by USB ID and size, and lists the differing sectors instead of just saying "mismatch"):

```bash
sudo bash stick-rescue.sh write --usb VID:PID --sectors N --dir . --from fixed.img --range 0-<last changed sector>
```

## 6. When the read-back does not match

On this stick the read-back did not match. Comparing it sector by sector (`stick-rescue.sh readback`, or `cmp`) told the story:

- The metadata that was written (sectors 0 to 15377) matched the repaired image exactly, so the write itself worked.
- About 2.3 MB of file data, in 13 runs between 375 and 392 MB into the stick, differed from **both** images. Nothing had written there. About two thirds of those sectors now read as zeros, and the rest held unrelated data.
- That area overlapped the only file damage found at the first read. So that region of flash was already failing and kept degrading between two reads an hour apart: a stick that loses data with no writes.

How to tell: if only the written range differs, the write did not land (a controller that ignores writes or has gone read-only). If something you did not write differs from the first image, the flash itself is unstable.

What to do then: the files extracted from the first image are the good copies (re-check the ones in the changed area with a strict test, such as `pdftotext`/`pdfinfo` for PDFs and a headless LibreOffice conversion for Office files). The affected range can be rewritten from the repaired image (`write --allow-changed`), but a stick that changes data by itself should not be trusted: hand the files back on other media and say the stick is failing.

Here the rewrite was tried: the rewritten range then read correctly, but about 0.9 MB of the backup FAT, which had been fine and was not written, turned to zeros. On a failing controller each write can disturb another area, so after one rewrite and read-back, stop writing. As long as the primary FAT and the files check out (`fat32-rescue.py extract <readback> --fat 1` then `diff -r` against the recovered copies), a damaged backup FAT does not stop the stick from opening.

## Lessons

- Unplugging a FAT stick while it is writing can corrupt the two FAT copies differently. Linux and Windows read only FAT 1, so one bad sector there makes the whole stick "unreadable" while every file is still present.
- Comparing both FAT copies and checking chain lengths against file sizes says clearly whether a merge is safe. Generic `fsck` repairs guess instead: on this stick, trusting FAT 1 would likely have cut 98 newer files short.
- Keep the master image read-only and checksummed, and do every experiment on copies.
- Always read the whole device back after a write and compare it sector by sector. A checksum alone says that something differs; the sector list says what kind of problem it is.
- Scripts that run for minutes should print each step before starting it. A silent `sha256sum` of an 8 GB image looks like a hang.
