# USB SATA adapter: drive shows as 0 bytes (UAS)

Some USB-to-SATA adapters fail in UAS mode, the faster USB storage protocol. Seen with a JMicron JMS567 bridge (USB ID `152d:0562`) on Linux 6.17: a healthy SATA SSD showed as a 0-byte disk, the kernel logged `Sense Key : Hardware Error` and `Read Capacity(10) failed`, and `smartctl -d sat` failed with "medium or hardware error". The same drive worked at once with UAS turned off.

Check the adapter's ID with `lsusb`, then turn UAS off for it **before** plugging the drive in:

```bash
echo '152d:0562:u' | sudo tee /sys/module/usb_storage/parameters/quirks
```

The kernel log then says "UAS is ignored for this device, using usb-storage instead". This lasts until the next reboot. To keep it, add `usb-storage.quirks=152d:0562:u` to the kernel command line.

Do not judge a drive dead from a UAS failure alone: retry with UAS off first. A drive that reports a nonsense model name such as `SATAFIRM S11` is a different case: that is the drive's own controller in safe mode.
