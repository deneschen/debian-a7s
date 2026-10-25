# Write a verified image to the on-board eMMC

Run `a7s-flash` from an SD system or another rescue system. The command
refuses the current root disk. It selects the card by its `MMC` type and
the `4022000` controller, rather than by its `mmcblk` number.

The source must be a local `.img` or `.img.gz` file. Obtain its raw image
SHA-256 from the release manifest. A gzip file uses the hash of the
uncompressed image.

Preview the target and validate the complete source without writing:

```sh
sudo a7s-flash --target emmc --image /mnt/share/debian-trixie-a7s.img \
  --dry-run
```

This form reads `debian-trixie-a7s-current.sha256` beside the image.
If the manifest is elsewhere, provide the raw image hash:

```sh
sudo a7s-flash --target emmc --image /mnt/share/debian-trixie-a7s.img.gz \
  --sha256 RAW_IMAGE_SHA256 --dry-run
```

Replace `RAW_IMAGE_SHA256` with the full 64-character digest.

Write the image:

```sh
sudo a7s-flash --target emmc --image /mnt/share/debian-trixie-a7s.img \
  --yes
```

Writing replaces the eMMC partition table and the image-sized region.
Back up needed data before running this command.

The command refuses mounted partitions, active swap, device holders and
images stored on the target. It does not unmount them or provide a
`--force` override. It verifies the source before opening the target for
writing. It then checks the card identity again, writes the complete
image and flushes it.

Success requires a second SHA-256 computed from the exact image-sized
region of the target. The command uses direct I/O for this readback.
Unsupported direct I/O, short reads, short writes, gzip corruption and
hash mismatches return an error. There is no cached-read fallback.
Successful readback does not verify that the image can boot.

The command does not download images. Download a complete local file
before starting it. Keep the source file unchanged until readback ends.
The source must remain accessible if the eMMC is overwritten.

After successful verification, power off the board, remove the bootable
SD card and cold-start it. Check `findmnt /` to verify eMMC root selection.

Run the host refusal and file-copy tests:

```sh
python3 tests/test-flash.py -v
```

These tests never write a real block device. They do not replace a rescue
system test against an explicitly idle eMMC.
