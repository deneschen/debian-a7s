#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=flash-lib.sh
source "$SCRIPT_DIR/flash-lib.sh"

DEFAULT_BOOT0="$SCRIPT_DIR/boot0_sdcard_sun60iw2p1.bin"
DEFAULT_FIP="$SCRIPT_DIR/fip.bin"
DEFAULT_EXTLINUX="$SCRIPT_DIR/extlinux.conf"

DRY_RUN=0
YES=0
FORCE=0
MODE=components
DEVICE=""
TARGET=""
PART_HINT=""
EXTLINUX_DIR=""
EXTLINUX_SOURCE=""
EXTLINUX_REL=""
DISK_IMAGE=""
DISK_IMAGE_SIZE=0
DISK_IMAGE_SHA256=""
DEVICE_SIZE=0

usage() {
	printf 'Usage: %s [--dry-run] [--yes] [--force] <sdcard-device> [disk-image.img]\n' "$0"
	printf '       %s [--dry-run] [--yes] [--force] <sdcard-device> [boot0-image] [fip-image]\n' "$0"
	printf '\n'
	printf 'Layout: boot0 LBA %s, FIP backup LBA %s, FIP primary LBA %s, rootfs LBA %s.\n' \
		"$BOOT0_SECTOR" "$FIP_BACKUP_SECTOR" "$FIP_PRIMARY_SECTOR" "$ROOTFS_SECTOR"
	printf 'Components are unmounted, written, direct-I/O read back, then extlinux.conf is published.\n'
}

looks_like_disk_image() {
	local image="$1" image_size magic
	case "$image" in
		*.img|*.IMG) return 0 ;;
	esac
	[ -f "$image" ] || return 1
	image_size="$(file_size "$image" 2>/dev/null || true)"
	[ -n "$image_size" ] || return 1
	[ "$image_size" -gt "$FIP_MAX_BYTES" ] || return 1
	magic="$(dd if="$image" bs=1 skip=510 count=2 status=none 2>/dev/null |
		od -An -tx1 | tr -d ' \n')"
	[ "$magic" = "$MBR_MAGIC" ]
}

parse_args() {
	while [ "$#" -gt 0 ]; do
		case "$1" in
			--dry-run) DRY_RUN=1 ;;
			--yes|-y) YES=1 ;;
			--force) FORCE=1 ;;
			--help|-h) usage; exit 0 ;;
			--) shift; break ;;
			-*) die "unknown option: $1" ;;
			*) break ;;
		esac
		shift
	done
	[ "$#" -ge 1 ] || { usage; exit 2; }
	[ "$#" -le 3 ] || die "too many arguments"
	DEVICE="$1"
	shift

	if [ "$#" -ge 1 ] && looks_like_disk_image "$1"; then
		[ "$#" -eq 1 ] || die "full-disk image mode accepts exactly one image"
		MODE=full-image
		DISK_IMAGE="$1"
	else
		MODE=components
		BOOT0_IMAGE="${1:-$DEFAULT_BOOT0}"
		FIP_IMAGE="${2:-$DEFAULT_FIP}"
	fi
	resolve_whole_disk
	TARGET="$DEVICE"
}

resolve_whole_disk() {
	local device_type parent
	[ -b "$DEVICE" ] || return 0
	device_type="$(lsblk -dnro TYPE "$DEVICE" 2>/dev/null || true)"
	[ "$device_type" = part ] || return 0
	parent="$(lsblk -dnro PKNAME "$DEVICE" 2>/dev/null || true)"
	[ -n "$parent" ] || die "cannot find parent disk for partition: $DEVICE"
	PART_HINT="$DEVICE"
	DEVICE="/dev/${parent}"
	info "partition $PART_HINT belongs to whole disk $DEVICE"
}

disk_name() {
	printf '%s\n' "${DEVICE#/dev/}"
}

source_on_target_disk() {
	local source="$1" parent
	[ -n "$source" ] || return 1
	[ -b "$source" ] || return 1
	[ "$source" = "$DEVICE" ] && return 0
	parent="$(lsblk -dnro PKNAME "$source" 2>/dev/null || true)"
	[ "$parent" = "$(disk_name)" ]
}

is_system_mount() {
	local mountpoint="$1"
	[ -n "$mountpoint" ] || return 0
	case "$mountpoint" in
		/|/boot|/boot/*|/home|/usr|/usr/*|/var|/var/*|/etc|/etc/*|\
		/opt|/opt/*|/root|/root/*|/tmp|/tmp/*|/srv|/srv/*|/snap|/snap/*|\
		/sys|/sys/*|/proc|/proc/*|/dev|/dev/*|/lib|/lib/*|/lib64|/lib64/*|\
		/bin|/bin/*|/sbin|/sbin/*)
			return 0
			;;
		/run/media/*|/media/*|/mnt/*)
			return 1
			;;
		/run|/run/*)
			return 0
			;;
	esac
	return 1
}

check_device_size() {
	DEVICE_SIZE="$(blockdev --getsize64 "$DEVICE" 2>/dev/null || true)"
	[ -n "$DEVICE_SIZE" ] || die "cannot read target capacity: $DEVICE"
	info "device size : $DEVICE_SIZE bytes"
	if [ "$FORCE" -eq 0 ] && [ "$DEVICE_SIZE" -ge "$MAX_DEVICE_BYTES" ]; then
		die "target is >= 80GB, not treating it as an SD card without --force: $DEVICE"
	fi
}

validate_device() {
	local device_type removable transport
	if [ "$DRY_RUN" -eq 1 ]; then
		[ ! -b "$DEVICE" ] || check_device_size
		return
	fi
	[ "$(id -u)" -eq 0 ] || die "run as root: sudo bash $0 $DEVICE"
	[ -b "$DEVICE" ] || die "target is not a block device: $DEVICE"
	device_type="$(lsblk -dnro TYPE "$DEVICE" 2>/dev/null || true)"
	[ "$device_type" = disk ] || die "target must be a whole disk device: $DEVICE"
	removable="$(lsblk -dnro RM "$DEVICE" 2>/dev/null || true)"
	transport="$(lsblk -dnro TRAN "$DEVICE" 2>/dev/null || true)"
	if [ "$FORCE" -eq 0 ] && [ "$removable" != 1 ] && [ "$transport" != usb ]; then
		die "target does not look removable/USB; use --force only for the SD card: $DEVICE"
	fi
	check_device_size
}

discover_extlinux() {
	local mountpoint source found_conf="" found_dir="" found_rel=""
	EXTLINUX_DIR=""
	EXTLINUX_SOURCE=""
	EXTLINUX_REL=""
	[ -b "$DEVICE" ] || return 0
	while IFS= read -r mountpoint; do
		[ -n "$mountpoint" ] || continue
		if is_system_mount "$mountpoint"; then
			info "skip system mount: $mountpoint"
			continue
		fi
		source="$(findmnt -n -o SOURCE --target "$mountpoint" 2>/dev/null || true)"
		if ! source_on_target_disk "$source"; then
			info "skip mount not on $DEVICE: $mountpoint ($source)"
			continue
		fi
		if [ -f "$mountpoint/extlinux/extlinux.conf" ]; then
			found_conf="$mountpoint/extlinux"
			found_rel="extlinux"
		elif [ -d "$mountpoint/extlinux" ]; then
			found_dir="$mountpoint/extlinux"
			found_rel="extlinux"
		elif [ -f "$mountpoint/boot/extlinux/extlinux.conf" ]; then
			found_conf="$mountpoint/boot/extlinux"
			found_rel="boot/extlinux"
		elif [ -d "$mountpoint/boot/extlinux" ]; then
			found_dir="$mountpoint/boot/extlinux"
			found_rel="boot/extlinux"
		else
			continue
		fi
		EXTLINUX_SOURCE="$source"
		EXTLINUX_REL="$found_rel"
		if [ -n "$found_conf" ]; then
			EXTLINUX_DIR="$found_conf"
			break
		fi
		EXTLINUX_DIR="$found_dir"
	done < <(mounted_device_paths "$DEVICE")
	if [ -n "$EXTLINUX_DIR" ]; then
		info "found extlinux: $EXTLINUX_DIR ($EXTLINUX_SOURCE)"
	else
		info "no extlinux directory mounted on $DEVICE"
	fi
}

validate_disk_image_target() {
	[ "$MODE" = full-image ] || return 0
	DISK_IMAGE_SIZE="$(file_size "$DISK_IMAGE")"
	if [ "$DEVICE_SIZE" -gt 0 ] && [ "$DISK_IMAGE_SIZE" -gt "$DEVICE_SIZE" ]; then
		die "disk image ($DISK_IMAGE_SIZE bytes) is larger than target ($DEVICE_SIZE bytes)"
	fi
	[ -b "$DEVICE" ] || return 0
	local source
	source="$(findmnt -n -o SOURCE --target "$DISK_IMAGE" 2>/dev/null || true)"
	if source_on_target_disk "$source"; then
		die "disk image is stored on target device $DEVICE: $DISK_IMAGE"
	fi
}

show_plan() {
	if [ "$MODE" = full-image ]; then
		info "mode        : full-disk image"
		info "disk image  : $DISK_IMAGE"
		info "image size  : $DISK_IMAGE_SIZE bytes"
		info "sha256      : $DISK_IMAGE_SHA256"
		info "target      : $DEVICE"
		info "write       : whole image, then direct-I/O SHA-256 readback"
		if [ "$DRY_RUN" -eq 1 ]; then
			info "DRY RUN: no data written"
		fi
		return
	fi
	info "mode        : boot0/FIP update"
	info "boot0 image : $BOOT0_IMAGE ($(file_size "$BOOT0_IMAGE") bytes)"
	info "boot0 sha256: $(file_hash "$BOOT0_IMAGE")"
	info "fip image   : $FIP_IMAGE ($(file_size "$FIP_IMAGE") bytes)"
	info "fip sha256  : $(file_hash "$FIP_IMAGE")"
	info "target      : $DEVICE"
	info "layout      : boot0 @ $BOOT0_SECTOR, fip @ $FIP_PRIMARY_SECTOR primary / $FIP_BACKUP_SECTOR backup"
	if [ -n "$EXTLINUX_SOURCE" ]; then
		info "extlinux    : $EXTLINUX_DIR, published after component verification"
	else
		info "extlinux    : not found on $DEVICE; no config update"
	fi
	if [ "$DRY_RUN" -eq 1 ]; then
		info "DRY RUN: no data written"
	fi
}

confirm_write() {
	[ "$YES" -eq 1 ] && return
	if [ "$MODE" = full-image ]; then
		printf 'Overwrite the entire device %s? Type YES: ' "$DEVICE"
	else
		printf 'Overwrite boot0 and FIP on %s? Type YES: ' "$DEVICE"
	fi
	read -r answer
	[ "$answer" = YES ] || die "aborted"
}

parse_args "$@"
validate_device
if [ "$MODE" = full-image ]; then
	validate_disk_image_file "$DISK_IMAGE"
	DISK_IMAGE_SIZE="$(file_size "$DISK_IMAGE")"
	DISK_IMAGE_SHA256="$(file_hash "$DISK_IMAGE")"
	validate_disk_image_target
else
	validate_boot0_file "$BOOT0_IMAGE"
	validate_fip_file "$FIP_IMAGE"
	discover_extlinux
fi
show_plan
[ "$DRY_RUN" -eq 1 ] && exit 0
confirm_write
if [ "$MODE" = full-image ]; then
	write_full_image "$DISK_IMAGE"
else
	write_components
fi
