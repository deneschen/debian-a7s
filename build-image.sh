#!/bin/bash
set -euo pipefail

WORKDIR=/home/denes/Allwinner/A7S/debian-a7s
ROOTFS="$WORKDIR/rootfs"
ROOTFS_IMAGE="$WORKDIR/rootfs.ext4"
DISK_IMAGE="$WORKDIR/debian-trixie-a7s.img"
SEED_IMAGE="$WORKDIR/boot-seed-32M.img"
BOOT0=/home/denes/Allwinner/A7S/boot0-A7S/build/boot0_sdcard_sun60iw2p1.bin
FIP=/home/denes/Allwinner/A7S/boot0-A7S/build/fip.bin
ROOTFS_UUID=4c019f55-8036-4a4b-a647-9dd7ba694228
ROOTFS_BLOCKS=1040384

if [[ ${1:-} != --inside-fakeroot ]]; then
  bash "$WORKDIR/configure-rootfs.sh"
  exec fakeroot -- bash "$0" --inside-fakeroot
fi

for input in "$SEED_IMAGE" "$BOOT0" "$FIP"; do
  if [[ ! -f "$input" ]]; then
    echo "missing build input: $input" >&2
    exit 1
  fi
done

ROOTFS_TMP="$ROOTFS_IMAGE.new"
DISK_TMP="$DISK_IMAGE.new"
rm -f "$ROOTFS_TMP" "$DISK_TMP"

# Package extraction and modules_install run as the host user.  Normalize the
# virtual ownership immediately before mke2fs, in this same fakeroot session.
#
# Ubuntu's uutils chown currently reports EINVAL under libfakeroot after it has
# successfully recorded the virtual ownership.  Ignore that known return code;
# the image-level regression test below verifies the resulting inode metadata.
chown -R 0:0 "$ROOTFS" 2>/dev/null || true
chown -R 1000:1000 "$ROOTFS/home/debian" 2>/dev/null || true
chown 0:42 "$ROOTFS/etc/shadow" "$ROOTFS/etc/gshadow" 2>/dev/null || true
chmod 640 "$ROOTFS/etc/shadow" "$ROOTFS/etc/gshadow"
chmod 1777 "$ROOTFS/tmp"
chmod 775 "$ROOTFS/run/lock"
chmod 755 "$ROOTFS/home/debian"
# bluetooth.service declares ConfigurationDirectoryMode=0555 and warns when
# /etc/bluetooth differs.
chmod 555 "$ROOTFS/etc/bluetooth"
chmod 755 "$ROOTFS/dev/hugepages" "$ROOTFS/dev/mqueue" \
  "$ROOTFS/sys/kernel/debug" "$ROOTFS/sys/kernel/tracing" \
  "$ROOTFS/sys/kernel/config"

mke2fs -t ext4 -F -b 4096 -L rootfs -U "$ROOTFS_UUID" \
  -d "$ROOTFS" "$ROOTFS_TMP" "$ROOTFS_BLOCKS"
e2fsck -fn "$ROOTFS_TMP"
bash "$WORKDIR/tests/test-rootfs-image-metadata.sh" "$ROOTFS_TMP"

truncate -s 4294967296 "$DISK_TMP"
dd if="$SEED_IMAGE" of="$DISK_TMP" bs=1M count=32 conv=notrunc,fsync status=none
dd if="$ROOTFS_TMP" of="$DISK_TMP" bs=4M seek=8 \
  conv=notrunc,sparse,fsync status=progress
dd if="$BOOT0" of="$DISK_TMP" bs=512 seek=256 conv=notrunc,fsync status=none
dd if="$FIP" of="$DISK_TMP" bs=512 seek=24576 conv=notrunc,fsync status=none
dd if="$FIP" of="$DISK_TMP" bs=512 seek=32800 conv=notrunc,fsync status=none

cmp -n "$(stat -c %s "$BOOT0")" -i 0:131072 "$BOOT0" "$DISK_TMP"
cmp -n "$(stat -c %s "$FIP")" -i 0:12582912 "$FIP" "$DISK_TMP"
cmp -n "$(stat -c %s "$FIP")" -i 0:16793600 "$FIP" "$DISK_TMP"
cmp -n "$(stat -c %s "$ROOTFS_TMP")" -i 0:33554432 "$ROOTFS_TMP" "$DISK_TMP"
# A released image must start with an empty DRAM training cache: boot0 checks
# a stored record against the chip id and the DRAM parameters before using it,
# so a record left over from another board would only waste a boot.  LBA 24320,
# two sectors; see boot0-A7S/include/dram_cache_a733.h.
if ! cmp -s -n 1024 -i 0:12451840 /dev/zero "$DISK_TMP"; then
  echo "the DRAM training cache region at LBA 24320 is not zero" >&2
  exit 1
fi

mv -f "$ROOTFS_TMP" "$ROOTFS_IMAGE"
mv -f "$DISK_TMP" "$DISK_IMAGE"

echo "built: $ROOTFS_IMAGE"
echo "built: $DISK_IMAGE"
