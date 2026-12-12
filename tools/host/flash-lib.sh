#!/usr/bin/env bash
# Shared host-flash layout and copy primitives.

BLOCK_SIZE=512
BOOT0_SECTOR=256
FIP_PRIMARY_SECTOR=32800
FIP_BACKUP_SECTOR=24576
ROOTFS_SECTOR=65536
BOOT0_MAX_BYTES=$((256 * 1024))
FIP_MAX_BYTES=$((2 * 1024 * 1024))
MAX_DEVICE_BYTES=$((80 * 1000 * 1000 * 1000))
FULL_IMAGE_BLOCK_SIZE=$((4 * 1024 * 1024))
FIP_TOC_MAGIC=010064aa
MBR_MAGIC=55aa

EXTLINUX_SNAPSHOT=""
EXTLINUX_SNAPSHOT_SOURCE=""
EXTLINUX_SNAPSHOT_SHA256=""
EXTLINUX_SNAPSHOT_SIZE=0

die() {
	printf 'ERROR: %s\n' "$*" >&2
	exit 1
}

info() {
	printf '%s\n' "$*"
}

file_size() {
	stat -c '%s' "$1"
}

file_hash() {
	sha256sum "$1" | awk '{print $1}'
}

validate_boot0_file() {
	local image="$1" size magic
	[ -f "$image" ] || die "boot0 image not found: $image"
	size="$(file_size "$image")"
	[ "$size" -gt 0 ] || die "boot0 image is empty: $image"
	[ "$size" -le "$BOOT0_MAX_BYTES" ] || \
		die "boot0 image exceeds $BOOT0_MAX_BYTES bytes: $size"
	[ $((size % BLOCK_SIZE)) -eq 0 ] || \
		die "boot0 image is not 512-byte aligned: $size"
	magic="$(dd if="$image" bs=1 skip=4 count=8 status=none)"
	[ "$magic" = "eGON.BT0" ] || die "boot0 magic is not eGON.BT0: $image"
}

validate_fip_file() {
	local image="$1" size magic
	[ -f "$image" ] || die "FIP image not found: $image"
	size="$(file_size "$image")"
	[ "$size" -gt 0 ] || die "FIP image is empty: $image"
	[ "$size" -le "$FIP_MAX_BYTES" ] || \
		die "FIP image exceeds $FIP_MAX_BYTES bytes: $size"
	[ $((size % BLOCK_SIZE)) -eq 0 ] || \
		die "FIP image is not 512-byte aligned: $size"
	magic="$(dd if="$image" bs=1 count=4 status=none | od -An -tx1 | tr -d ' \n')"
	[ "$magic" = "$FIP_TOC_MAGIC" ] || die "FIP magic is not 0xaa640001: $image"
}

validate_disk_image_file() {
	local image="$1" size magic
	[ -f "$image" ] || die "disk image not found: $image"
	size="$(file_size "$image")"
	[ "$size" -gt "$FIP_MAX_BYTES" ] || \
		die "disk image is too small: $size bytes"
	[ $((size % BLOCK_SIZE)) -eq 0 ] || \
		die "disk image is not 512-byte aligned: $size"
	magic="$(dd if="$image" bs=1 skip=510 count=2 status=none | od -An -tx1 | tr -d ' \n')"
	[ "$magic" = "$MBR_MAGIC" ] || die "disk image has no MBR signature 0x55aa: $image"
}

mounted_device_paths() {
	local output
	output="$(lsblk -nrpo MOUNTPOINT "$1" 2>/dev/null)" || return 1
	[ -z "$output" ] || printf '%s\n' "$output"
}

unmount_device_tree() {
	local device="$1" output
	local -a mountpoints=()
	local index

	output="$(mounted_device_paths "$device")" || \
		die "cannot query mount points: $device"
	[ -z "$output" ] || mapfile -t mountpoints <<<"$output"
	for ((index = ${#mountpoints[@]} - 1; index >= 0; index--)); do
		[ -n "${mountpoints[index]:-}" ] || continue
		info "unmounting  : ${mountpoints[index]}"
		umount -- "${mountpoints[index]}" || \
			die "failed to unmount ${mountpoints[index]} from $device"
	done

	output="$(mounted_device_paths "$device")" || \
		die "cannot recheck mount points: $device"
	[ -z "$output" ] || die "target is still mounted at $output: $device"
}

sync_target() {
	sync "${TARGET:-${DEVICE:-}}" 2>/dev/null || sync
}

direct_io_error_is_unsupported() {
	local reason
	reason="$(printf '%s' "$1" | tr '[:upper:]' '[:lower:]')"
	case "$reason" in
		*"invalid input"*|*"invalid argument"*|*einval*|\
		*"not supported"*|*unsupported*)
			return 0
			;;
	esac
	return 1
}

target_size_bytes() {
	local target="$1"
	if [ -b "$target" ]; then
		blockdev --getsize64 "$target"
	else
		file_size "$target"
	fi
}

probe_direct_io() {
	local target="$1"
	local label="$2"
	local size block err reason

	[ -n "$target" ] || die "$label target is not set"
	[ -e "$target" ] || die "$label target not found: $target"
	size="$(target_size_bytes "$target")" || \
		die "cannot read $label target size: $target"
	[ "$size" -ge "$BLOCK_SIZE" ] || \
		die "$label target is too small for direct I/O: $size bytes"

	err="$(mktemp "${TMPDIR:-/tmp}/a7s-direct-probe-err.XXXXXX")"
	for block in "$BLOCK_SIZE" "$FULL_IMAGE_BLOCK_SIZE"; do
		[ "$size" -ge "$block" ] || continue
		if ! dd if="$target" of=/dev/null bs="$block" count=1 \
			iflag=direct status=none 2>"$err"; then
			reason="$(tr '\n' ' ' <"$err")"
			rm -f "$err"
			if direct_io_error_is_unsupported "$reason"; then
				die "direct I/O unsupported on $label ($target, block size $block): ${reason:-EINVAL}"
			fi
			die "direct I/O probe failed on $label ($target, block size $block): ${reason:-unknown error}"
		fi
	done
	rm -f "$err"
	info "direct I/O probe ok: $label ($size bytes)"
}

direct_readback_failure() {
	local label="$1"
	local reason="$2"
	if direct_io_error_is_unsupported "$reason"; then
		die "$label direct I/O readback unsupported: ${reason:-EINVAL}"
	fi
	die "$label direct readback failed: ${reason:-short read}"
}

write_verified_range() {
	local image="$1"
	local sector="$2"
	local label="$3"
	local target="${TARGET:-${DEVICE:-}}"
	local image_size blocks source_before source_after readback_hash
	local tmp err

	[ -n "$target" ] || die "$label target is not set"
	[ -f "$image" ] || die "$label source not found: $image"
	image_size="$(file_size "$image")"
	[ "$image_size" -gt 0 ] || die "$label source is empty: $image"
	[ $((image_size % BLOCK_SIZE)) -eq 0 ] || \
		die "$label source is not 512-byte aligned: $image_size"
	blocks=$((image_size / BLOCK_SIZE))

	source_before="$(file_hash "$image")"
	if ! dd if="$image" of="$target" bs="$BLOCK_SIZE" seek="$sector" \
		count="$blocks" conv=notrunc,fsync status=none; then
		die "$label write failed: $target at sector $sector"
	fi
	sync_target
	source_after="$(file_hash "$image")"
	[ "$source_before" = "$source_after" ] || \
		die "$label source changed during write: $image"

	tmp="$(mktemp "${TMPDIR:-/tmp}/a7s-flash-readback.XXXXXX")"
	err="$(mktemp "${TMPDIR:-/tmp}/a7s-flash-readback-err.XXXXXX")"
	if ! dd if="$target" of="$tmp" bs="$BLOCK_SIZE" skip="$sector" \
		count="$blocks" iflag=direct,fullblock status=none 2>"$err"; then
		local reason
		reason="$(tr '\n' ' ' <"$err")"
		rm -f "$tmp" "$err"
		direct_readback_failure "$label" "$reason"
	fi
	if [ "$(file_size "$tmp")" -ne "$image_size" ]; then
		rm -f "$tmp" "$err"
		die "$label short target readback at sector $sector"
	fi
	readback_hash="$(file_hash "$tmp")"
	if [ "$readback_hash" != "$source_before" ]; then
		rm -f "$tmp" "$err"
		die "$label readback SHA-256 mismatch at sector $sector"
	fi
	if ! cmp -s "$image" "$tmp"; then
		rm -f "$tmp" "$err"
		die "$label readback byte mismatch at sector $sector"
	fi
	rm -f "$tmp" "$err"
	info "$label verified at sector $sector: sha256=$source_before"
}

cleanup_extlinux_snapshot() {
	if [ -n "$EXTLINUX_SNAPSHOT" ]; then
		rm -f -- "$EXTLINUX_SNAPSHOT"
	fi
	EXTLINUX_SNAPSHOT=""
	EXTLINUX_SNAPSHOT_SOURCE=""
	EXTLINUX_SNAPSHOT_SHA256=""
	EXTLINUX_SNAPSHOT_SIZE=0
}

snapshot_extlinux() {
	local config="$1"
	local before after snapshot hash size

	cleanup_extlinux_snapshot
	[ -s "$config" ] || die "extlinux config not found: $config"
	if ! before="$(file_hash "$config")"; then
		die "cannot hash extlinux config: $config"
	fi
	snapshot="$(mktemp "${TMPDIR:-/tmp}/a7s-extlinux-snapshot.XXXXXX")" || \
		die "cannot create extlinux snapshot"
	if ! cp -- "$config" "$snapshot"; then
		rm -f -- "$snapshot"
		die "cannot copy extlinux config to snapshot: $config"
	fi
	sync "$snapshot" 2>/dev/null || sync
	if ! after="$(file_hash "$config")"; then
		rm -f -- "$snapshot"
		die "cannot rehash extlinux config: $config"
	fi
	if ! hash="$(file_hash "$snapshot")"; then
		rm -f -- "$snapshot"
		die "cannot hash extlinux snapshot: $snapshot"
	fi
	size="$(file_size "$snapshot")"
	if [ "$before" != "$after" ] || [ "$before" != "$hash" ]; then
		rm -f -- "$snapshot"
		die "extlinux config changed while taking preflight snapshot: $config"
	fi
	chmod 0444 "$snapshot" || {
		rm -f -- "$snapshot"
		die "cannot make extlinux snapshot read-only: $snapshot"
	}
	EXTLINUX_SNAPSHOT="$snapshot"
	EXTLINUX_SNAPSHOT_SOURCE="$config"
	EXTLINUX_SNAPSHOT_SHA256="$hash"
	EXTLINUX_SNAPSHOT_SIZE="$size"
	info "extlinux snapshot fixed: $snapshot sha256=$hash"
}

preflight_extlinux() {
	local source="$1"
	local relative_dir="$2"
	local config="$3"
	local mount_root destination probe

	[ -n "$source" ] || die "extlinux partition is not set"
	[ -n "$relative_dir" ] || die "extlinux relative directory is not set"
	snapshot_extlinux "$config"

	mount_root="$(mktemp -d "${TMPDIR:-/tmp}/a7s-flash-preflight.XXXXXX")"
	if ! mount -o rw "$source" "$mount_root"; then
		rm -rf "$mount_root"
		cleanup_extlinux_snapshot
		die "cannot mount extlinux partition for preflight: $source"
	fi
	destination="$mount_root/$relative_dir"
	if [ ! -d "$destination" ]; then
		if ! umount -- "$mount_root"; then
			cleanup_extlinux_snapshot
			die "extlinux directory is missing and unmount failed: $mount_root"
		fi
		rm -rf "$mount_root"
		cleanup_extlinux_snapshot
		die "extlinux directory is missing: $relative_dir on $source"
	fi
	probe="$destination/.a7s-flash-preflight.$$"
	if ! ( : >"$probe" ) 2>/dev/null; then
		if ! umount -- "$mount_root"; then
			cleanup_extlinux_snapshot
			die "extlinux directory is not writable and unmount failed: $mount_root"
		fi
		rm -rf "$mount_root"
		cleanup_extlinux_snapshot
		die "extlinux directory is not writable: $relative_dir on $source"
	fi
	if ! rm -f "$probe"; then
		if ! umount -- "$mount_root"; then
			cleanup_extlinux_snapshot
			die "cannot remove extlinux preflight probe and unmount failed: $mount_root"
		fi
		rm -rf "$mount_root"
		cleanup_extlinux_snapshot
		die "cannot remove extlinux preflight probe: $probe"
	fi
	if ! umount -- "$mount_root"; then
		cleanup_extlinux_snapshot
		die "cannot unmount extlinux partition after preflight; mount kept: $mount_root"
	fi
	rm -rf "$mount_root"
	info "extlinux preflight ok: $source/$relative_dir/extlinux.conf sha256=$EXTLINUX_SNAPSHOT_SHA256"
}

verify_extlinux_snapshot() {
	local config="${DEFAULT_EXTLINUX:-}"
	local current_hash current_size

	[ -n "$config" ] || die "extlinux config is not set"
	[ -n "$EXTLINUX_SNAPSHOT" ] || die "extlinux preflight snapshot is not set"
	[ "$EXTLINUX_SNAPSHOT_SOURCE" = "$config" ] || \
		die "extlinux preflight snapshot belongs to another config: $EXTLINUX_SNAPSHOT_SOURCE"
	[ -f "$EXTLINUX_SNAPSHOT" ] || \
		die "extlinux preflight snapshot disappeared: $EXTLINUX_SNAPSHOT"
	if ! current_hash="$(file_hash "$EXTLINUX_SNAPSHOT")"; then
		die "cannot hash extlinux preflight snapshot: $EXTLINUX_SNAPSHOT"
	fi
	current_size="$(file_size "$EXTLINUX_SNAPSHOT")"
	if [ "$current_hash" != "$EXTLINUX_SNAPSHOT_SHA256" ] || \
		[ "$current_size" -ne "$EXTLINUX_SNAPSHOT_SIZE" ]; then
		die "extlinux preflight snapshot changed: $EXTLINUX_SNAPSHOT"
	fi
	if [ ! -s "$config" ]; then
		die "extlinux config disappeared after preflight: $config"
	fi
	if ! current_hash="$(file_hash "$config")"; then
		die "extlinux config disappeared after preflight: $config"
	fi
	current_size="$(file_size "$config")"
	if [ "$current_hash" != "$EXTLINUX_SNAPSHOT_SHA256" ] || \
		[ "$current_size" -ne "$EXTLINUX_SNAPSHOT_SIZE" ]; then
		die "extlinux config changed after preflight: $config"
	fi
	info "extlinux pre-write check ok: sha256=$EXTLINUX_SNAPSHOT_SHA256"
}

publish_extlinux() {
	local source="$1"
	local relative_dir="$2"
	local config="$3"
	local mount_root destination staged

	[ -n "$source" ] || die "extlinux partition is not set"
	[ -n "$relative_dir" ] || die "extlinux relative directory is not set"
	[ -s "$config" ] || die "extlinux config not found: $config"
	if [ -n "$EXTLINUX_SNAPSHOT" ]; then
		[ "$config" = "$EXTLINUX_SNAPSHOT" ] || \
			die "extlinux publication requires the preflight snapshot: $config"
		[ "$(file_hash "$config")" = "$EXTLINUX_SNAPSHOT_SHA256" ] || \
			die "extlinux preflight snapshot changed before publication: $config"
		[ "$(file_size "$config")" -eq "$EXTLINUX_SNAPSHOT_SIZE" ] || \
			die "extlinux preflight snapshot size changed before publication: $config"
	fi

	mount_root="$(mktemp -d "${TMPDIR:-/tmp}/a7s-flash-mount.XXXXXX")"
	if ! mount -o rw "$source" "$mount_root"; then
		rm -rf "$mount_root"
		die "cannot mount extlinux partition: $source"
	fi
	destination="$mount_root/$relative_dir"
	if [ ! -d "$destination" ]; then
		if ! umount -- "$mount_root"; then
			die "extlinux directory is missing and unmount failed: $mount_root"
		fi
		rm -rf "$mount_root"
		die "extlinux directory disappeared: $relative_dir on $source"
	fi

	staged="$destination/.extlinux.conf.new.$$"
	if ! cp -- "$config" "$staged"; then
		if ! umount -- "$mount_root"; then
			die "cannot stage config and unmount failed: $mount_root"
		fi
		rm -rf "$mount_root"
		die "cannot stage extlinux config on $source"
	fi
	chmod 644 "$staged"
	sync "$staged" 2>/dev/null || sync
	if ! mv -f -- "$staged" "$destination/extlinux.conf"; then
		if ! umount -- "$mount_root"; then
			die "cannot publish config and unmount failed: $mount_root"
		fi
		rm -rf "$mount_root"
		die "cannot publish extlinux config on $source"
	fi
	sync "$destination/extlinux.conf" 2>/dev/null || sync
	if ! cmp -s "$config" "$destination/extlinux.conf"; then
		if ! umount -- "$mount_root"; then
			die "published config mismatch and unmount failed: $mount_root"
		fi
		rm -rf "$mount_root"
		die "published extlinux config does not match source"
	fi
	if ! umount -- "$mount_root"; then
		die "cannot unmount extlinux partition after publish; mount kept: $mount_root"
	fi
	rm -rf "$mount_root"
	info "extlinux.conf published to $source/$relative_dir/extlinux.conf"
}

_write_components_impl() {
	local target="${TARGET:-${DEVICE:-}}"
	cleanup_extlinux_snapshot
	validate_boot0_file "$BOOT0_IMAGE"
	validate_fip_file "$FIP_IMAGE"
	unmount_device_tree "$DEVICE"
	if [ -n "${EXTLINUX_SOURCE:-}" ]; then
		preflight_extlinux "$EXTLINUX_SOURCE" "$EXTLINUX_REL" "$DEFAULT_EXTLINUX"
	fi
	probe_direct_io "$target" target
	if [ -n "${EXTLINUX_SOURCE:-}" ]; then
		verify_extlinux_snapshot
	fi
	write_verified_range "$BOOT0_IMAGE" "$BOOT0_SECTOR" boot0
	write_verified_range "$FIP_IMAGE" "$FIP_PRIMARY_SECTOR" "fip primary"
	write_verified_range "$FIP_IMAGE" "$FIP_BACKUP_SECTOR" "fip backup"
	sync_target
	if [ -n "${EXTLINUX_SOURCE:-}" ]; then
		publish_extlinux "$EXTLINUX_SOURCE" "$EXTLINUX_REL" "$EXTLINUX_SNAPSHOT" || \
			die "boot images verified, but extlinux publication failed"
	fi
	info "PASS: boot0 and both FIP copies match their source SHA-256"
}

write_components() {
	if [ -n "${EXTLINUX_SOURCE:-}" ]; then
		(
			trap cleanup_extlinux_snapshot EXIT
			_write_components_impl
		)
	else
		_write_components_impl
	fi
}

verify_full_image() {
	local image="$1"
	local image_size full_blocks tail_bytes tail_blocks skip_sectors
	local target="${TARGET:-${DEVICE:-}}"
	local target_hash err reason

	[ -n "$target" ] || die "disk image target is not set"
	[ -f "$image" ] || die "disk image not found: $image"
	image_size="$(file_size "$image")"
	[ $((image_size % BLOCK_SIZE)) -eq 0 ] || \
		die "disk image is not 512-byte aligned: $image_size"
	full_blocks=$((image_size / FULL_IMAGE_BLOCK_SIZE))
	tail_bytes=$((image_size % FULL_IMAGE_BLOCK_SIZE))
	tail_blocks=$((tail_bytes / BLOCK_SIZE))
	skip_sectors=$((full_blocks * (FULL_IMAGE_BLOCK_SIZE / BLOCK_SIZE)))

	err="$(mktemp "${TMPDIR:-/tmp}/a7s-flash-full-readback-err.XXXXXX")"
	if ! target_hash="$({
		set -o pipefail
		if [ "$full_blocks" -gt 0 ]; then
			dd if="$target" bs="$FULL_IMAGE_BLOCK_SIZE" count="$full_blocks" \
				iflag=direct,fullblock status=none 2>"$err" || exit 1
		fi
		if [ "$tail_blocks" -gt 0 ]; then
			dd if="$target" bs="$BLOCK_SIZE" skip="$skip_sectors" \
				count="$tail_blocks" iflag=direct,fullblock status=none 2>>"$err" || exit 1
		fi
	} | sha256sum | awk '{print $1}')"; then
		reason="$(tr '\n' ' ' <"$err")"
		rm -f "$err"
		if direct_io_error_is_unsupported "$reason"; then
			die "disk image direct I/O readback unsupported: ${reason:-EINVAL}"
		fi
		die "disk image readback failed at $(file_size "$image") bytes: ${reason:-unknown error}"
	fi
	rm -f "$err"
	[ "$target_hash" = "$DISK_IMAGE_SHA256" ] || \
		die "disk image readback SHA-256 mismatch"
	info "disk image verified: sha256=$target_hash"
}

write_full_image() {
	local image="$1"
	local image_size full_blocks tail_bytes tail_blocks skip_sectors
	local target="${TARGET:-${DEVICE:-}}"

	unmount_device_tree "$DEVICE"
	probe_direct_io "$target" target
	image_size="$(file_size "$image")"
	[ $((image_size % BLOCK_SIZE)) -eq 0 ] || \
		die "disk image is not 512-byte aligned: $image_size"
	full_blocks=$((image_size / FULL_IMAGE_BLOCK_SIZE))
	tail_bytes=$((image_size % FULL_IMAGE_BLOCK_SIZE))
	tail_blocks=$((tail_bytes / BLOCK_SIZE))
	skip_sectors=$((full_blocks * (FULL_IMAGE_BLOCK_SIZE / BLOCK_SIZE)))
	if [ "$full_blocks" -gt 0 ]; then
		dd if="$image" of="$target" bs="$FULL_IMAGE_BLOCK_SIZE" \
			count="$full_blocks" conv=notrunc,fsync status=none || \
			die "disk image write failed"
	fi
	if [ "$tail_blocks" -gt 0 ]; then
		dd if="$image" of="$target" bs="$BLOCK_SIZE" \
			skip="$skip_sectors" seek="$skip_sectors" \
			count="$tail_blocks" conv=notrunc,fsync status=none || \
			die "disk image tail write failed"
	fi
	sync_target
	verify_full_image "$image"
	info "PASS: full disk image matches source SHA-256"
}
