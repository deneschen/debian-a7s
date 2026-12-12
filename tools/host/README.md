# Host flash candidate

## Source authority

`Share/flash.sh` is the only current host-flash implementation. It is not
tracked by the `debian-a7s` repository. The reference copy used for this
candidate has:

- size: 14915 bytes
- mtime: 2026-08-23 05:42:09 -0700
- sha256: `be3dfc01f7445a79d3bb5c125a14f85c984bc8519750f66619fb14e266cfe04e`

This worktree does not modify `Share`. It keeps the candidate in
`tools/host/flash.sh` and `tools/host/flash-lib.sh`. The generated
`Share-flash.diff` records the difference from the reference copy.

## Layout

The host candidate uses the same raw layout as `Share/flash.sh`, `build-image.sh`
and the release notes:

| Item | Location |
|---|---:|
| boot0 | LBA 256 |
| FIP backup | LBA 24576 |
| FIP primary | LBA 32800 |
| rootfs | LBA 65536 |
| boot0 limit | 256 KiB |
| FIP limit | 2 MiB |

It validates the eGON.BT0 magic, FIP TOC magic, 512-byte alignment and size
limits. Full-disk images must contain the MBR signature.

## Difference from Share/flash.sh

- It removes the old `update_extlinux` call from before unmount.
- It unmounts the complete target tree first. An unmount failure stops the run
  before any boot0, FIP or extlinux write.
- It writes boot0, FIP primary and FIP backup with exact block counts.
- It reads every written range back with direct I/O. It fails on a short read,
  digest mismatch or byte mismatch.
- It publishes `extlinux.conf` only after all component readbacks pass. It
  mounts the recorded partition, writes a same-directory temporary file, then
  uses an atomic rename and verifies the result.
- It verifies the complete full-disk image with a direct-I/O SHA-256 readback.
- It does not delete a failed mount point. A failed unmount reports the mount
  path and leaves it mounted.

The candidate keeps the existing command shape:

```sh
bash tools/host/flash.sh --dry-run /dev/sdX image.img
sudo bash tools/host/flash.sh --yes /dev/sdX image.img
sudo bash tools/host/flash.sh --yes /dev/sdX boot0.bin fip.bin
```

Deploy both `flash.sh` and `flash-lib.sh` to the same directory. Do not replace
`Share/flash.sh` until a board test has used an explicitly idle SD card.

## Host tests

```sh
pytest -q tests/test-host-flash.py
```

The tests use shell stubs and ordinary temporary files. They do not open a real
block device, mount a real filesystem, publish a release, reboot a board or
modify the current board.

## Not verified

No board write, physical SD-card test, cold boot or release publication was
performed. A successful host test does not prove that a card can boot.
