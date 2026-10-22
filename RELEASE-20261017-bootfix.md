# debian-trixie-a7s 2026-10-17 boot-media error cleanup release

Image: `debian-trixie-a7s.img`
sha256 `29fa6a65f7ac05901dff566ce2bb2e19fa0a251efd57af565d3c25982c214ea6`

Previous image (`bb93db06...`, zero-warning release) and its notes are in
`archive-20261017-bootfix/`.

## Components

| Component | sha256 | Change |
|---|---|---|
| boot0 | `513a90184c402eba...` | media type and absent RMCA handling |
| FIP (BL31 + U-Boot) | `e9163c2a2cab0bc1...` | restored original U-Boot probe order |
| Kernel Image (#24) | `12ee63156b41aa33...` | unchanged |
| DTB | `92f6d32d24044a18...` | unchanged |
| rootfs.ext4 | `16c124cd9c9c5011...` | rebuilt; functional content unchanged |
| boot seed | `be95731d46a96903...` | updated boot0 and FIP |

The image contains boot0 at LBA 256, FIP at LBA 24576 and 32800, and the
root filesystem at LBA 65536. `e2fsck -fn` is clean. Embedded
`/extlinux/Image` and `/extlinux/sunxi.dtb` match the component hashes.

## boot0 changes

- SDC0 now starts with media type `SD`.
- SDC2 now starts with media type `MMC`.
- The vendor blob no longer reports `Wrong media type 0x0`.
- LBA 24504 without a valid `acmm` record is treated as "not present".
- The boot log no longer reports `region magic is not right`,
  `RMCA FAIL!`, or `mmc read timing info fail`.

The FIP restores the original U-Boot behavior. The experimental PF6
card-detect change was reverted because it could skip a valid SD card.

## Board verification

New boot0 and FIP were written to both SD and eMMC, then read back and
hashed:

```text
boot0 LBA 256:  513a90184c402eba6dfbad140f9ee3f245263584d4df72425095ff8d00d0eaf3
FIP LBA 24576:  e9163c2a2cab0bc180e01080aa3a859ee9676fbae678e5155caedd2d1baa64e3
FIP LBA 32800:  e9163c2a2cab0bc180e01080aa3a859ee9676fbae678e5155caedd2d1baa64e3
```

Warm reboot with the SD card inserted booted from SD:

- boot0 selected `card no is 0`;
- no media-type or RMCA error appeared;
- U-Boot scanned `mmc 0:1`;
- kernel root was `/dev/mmcblk0p1`.

`a7s-verify.sh` returned `FAIL lines: 0`:

- NPU inference: 2702 us;
- GPU smoke test: PASS;
- `kmscube`: 60.000350 fps;
- Wi-Fi, Bluetooth and ALSA: PASS;
- `step_wise`, CPU ceilings and root filesystem: PASS;
- dmesg error and warning counts: 0 and 0;
- MMC, ext4 and I/O errors: none.

Raw board evidence: `a7s-verify-20261017-bootfix.tgz`
(sha256 `61260401e584fc2d...`).

## Not verified

- eMMC-only cold boot of this exact boot0.
- Physical cold power cycle after the final image build.

When the SD card is absent, U-Boot still prints
`Card did not respond to voltage select! : -110` while probing the empty SD
slot. It then falls back to eMMC. This message is expected until the
separate U-Boot card-detect path is corrected.

## Update

Use the complete image for a clean installation:

```sh
sudo bash flash.sh --yes /dev/sdX debian-trixie-a7s.img
```

The image already contains the matching boot0 and both FIP copies.

## Board note

`a7s-health` still reports eMMC `pre_eol_info=0x03` (urgent). Back up
important data before flashing or prolonged write tests.
