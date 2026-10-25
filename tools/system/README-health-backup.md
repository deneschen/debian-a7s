# Record eMMC health and recover user files

`a7s-health-history` records eMMC health without reading user files.
`a7s-backup` copies a fixed list of user data and configuration files.
Neither command changes bootloader data or partitions.

## Inspect health history

The image starts `a7s-health-history.timer` one minute after boot and daily.
The timer calls `/usr/local/sbin/a7s-health-history collect`.
Records contain the device CID, controller, boot medium, raw health fields,
kernel error counts, and boot ID.

Run a sample manually:

```bash
sudo a7s-health-history collect
sudo a7s-health-history show --limit 20
sudo journalctl -u a7s-health-history --no-pager
```

Records live in `/var/lib/a7s-health/history.jsonl`.
The tool keeps up to 400 records within 512 KiB.
An unchanged sample in the same boot is suppressed for 20 hours.
Each new boot gets a sample.
The tool reports changes to health fields and increases in kernel error counts.
The timer service fails when the eMMC cannot be probed or the kernel log cannot
be read. A failed kernel log stores the error counts as `null`, not zero.
The tool does not convert raw eMMC fields into remaining days or a whole-device
wear percentage.

## Create a backup

Use a mounted USB drive or network share with a different filesystem.
The command compares the underlying block devices.
It rejects an output on another partition of the same source disk.
The archive contains credentials from network and SSH configuration.
The archive is unencrypted and uses mode `0600`.
Store the archive on a trusted destination.

```bash
sudo a7s-backup create --output /mnt/usb/a7s-backup.tar.gz
sudo a7s-backup verify /mnt/usb/a7s-backup.tar.gz
```

The default file list is:

- `/home/debian`
- `/etc/a7s`
- `/etc/network/interfaces` and `/etc/network/interfaces.d`
- `/etc/wpa_supplicant/wpa_supplicant-wlan0.conf`
- `/etc/NetworkManager/system-connections`
- `/etc/hostname` and `/etc/hosts`
- `/etc/systemd/network`
- `/etc/ssh/sshd_config`

Missing paths are skipped.
Symlinks and special files are omitted.
The manifest records each omitted path and reason.
The tool hashes every regular file and verifies the finished archive.
It replaces an existing archive only when `--force` is supplied.

## Restore into an empty directory

Restore to an empty directory on another filesystem.
The tool rejects `/`, the active root filesystem, and a nonempty directory.
The tool verifies the whole archive before writing restored files.
It rejects absolute paths, parent traversal, links, device nodes, unlisted
members, duplicate members, and hash mismatches.
Restore operations use directory file descriptors and reject replaced parent
directories, so a path swap cannot redirect writes outside the destination.

```bash
sudo a7s-backup restore /mnt/usb/a7s-backup.tar.gz \
  --destination /mnt/usb/a7s-restore
```

Inspect the recovered tree before copying individual files into a deployed
system.
The restore command does not overwrite a running system.
When root performs the restore, the command preserves numeric owners.
The command preserves ordinary permission bits and drops setuid, setgid, and
sticky bits.

## Host checks

These tests use temporary directories and fixture data:

```bash
python3 -B debian-a7s/tests/test-health-history.py -v
python3 -B debian-a7s/tests/test-backup.py -v
```

Complete board acceptance by recording an actual sample, checking the next
timer run, and restoring a real backup onto another filesystem.
