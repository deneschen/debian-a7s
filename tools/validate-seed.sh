#!/usr/bin/env bash
set -euo pipefail

SEED_BYTES=33554432
ROOTFS_START_LBA=65536
ROOTFS_SECTORS=8323072
IMAGE_SECTORS=8388608
MBR_MAGIC=55aa

die() {
	printf 'ERROR: %s\n' "$*" >&2
	exit 1
}

usage() {
	printf 'Usage: %s boot-seed-32M.img\n' "$0"
}

[ "$#" -eq 1 ] || {
	usage
	exit 2
}

seed="$1"
[ -f "$seed" ] || die "seed image not found: $seed"

size="$(stat -c '%s' "$seed")"
[ "$size" -eq "$SEED_BYTES" ] || \
	die "seed image must be exactly $SEED_BYTES bytes: $size"

read_hex() {
	dd if="$seed" bs=1 skip="$1" count="$2" status=none |
		od -An -v -tx1 | tr -d ' \n'
}

read_u32_le() {
	local hex
	hex="$(read_hex "$1" 4)"
	printf '%u\n' "$((16#${hex:6:2}${hex:4:2}${hex:2:2}${hex:0:2}))"
}

[ "$(read_hex 510 2)" = "$MBR_MAGIC" ] || \
	die "seed image has no MBR signature 0x55aa"
[ "$(read_hex 446 1)" = "80" ] || \
	die "seed partition 1 is not marked bootable"
[ "$(read_hex 450 1)" = "83" ] || \
	die "seed partition 1 type is not 0x83"

start_lba="$(read_u32_le 454)"
sectors="$(read_u32_le 458)"
[ "$start_lba" -eq "$ROOTFS_START_LBA" ] || \
	die "seed partition 1 start LBA is $start_lba, expected $ROOTFS_START_LBA"
[ "$sectors" -eq "$ROOTFS_SECTORS" ] || \
	die "seed partition 1 sector count is $sectors, expected $ROOTFS_SECTORS"
[ $((start_lba + sectors)) -eq "$IMAGE_SECTORS" ] || \
	die "seed partition 1 does not cover the 4 GiB image"

other_entries="$(read_hex 462 48)"
[ "$other_entries" = "$(printf '%096d' 0)" ] || \
	die "seed partition entries 2-4 are not empty"

printf 'seed-ok: %s (%s bytes, rootfs LBA %s + %s sectors)\n' \
	"$seed" "$size" "$start_lba" "$sectors"
