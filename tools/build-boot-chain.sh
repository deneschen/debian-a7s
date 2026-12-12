#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
DEBIAN_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
A7S_ROOT="${A7S_ROOT:-$(cd "$DEBIAN_DIR/.." && pwd)}"
BOOT0_DIR="${A7S_BOOT0_DIR:-$A7S_ROOT/boot0-A7S}"
BOOT0_OVERRIDE="${A7S_BOOT0_BIN:-}"
FIP_OVERRIDE="${A7S_FIP_BIN:-}"
BUILDER=""
MANIFEST=""
SKIP_BUILD=0
BLOCK_SIZE=512
BOOT0_MAX_BYTES=$((256 * 1024))
FIP_MAX_BYTES=$((2 * 1024 * 1024))

usage() {
	cat <<'EOF'
Usage: build-boot-chain.sh --manifest FILE [--boot0-dir DIR] [--builder FILE]
                           [--skip-build]

Build boot0 and FIP unless --skip-build is explicit.  Validate sizes, 512-byte
alignment, boot0 eGON.BT0 magic and FIP TOC magic, then write a
sha256sum-compatible manifest with source provenance.
EOF
}

die() {
	printf 'ERROR: %s\n' "$*" >&2
	exit 1
}

while [ "$#" -gt 0 ]; do
	case "$1" in
		--boot0-dir) BOOT0_DIR="${2:-}"; shift 2 ;;
		--builder) BUILDER="${2:-}"; shift 2 ;;
		--manifest) MANIFEST="${2:-}"; shift 2 ;;
		--skip-build) SKIP_BUILD=1; shift ;;
		-h|--help) usage; exit 0 ;;
		*) die "unknown argument: $1" ;;
	esac
done

[ -n "$MANIFEST" ] || die "--manifest is required"
[ -d "$BOOT0_DIR" ] || die "boot0 tree not found: $BOOT0_DIR"
BOOT0_DIR="$(cd "$BOOT0_DIR" && pwd)"
[ -n "$BUILDER" ] || BUILDER="$BOOT0_DIR/build_boot.sh"
if [ -f "$BUILDER" ]; then
	BUILDER="$(cd "$(dirname "$BUILDER")" && pwd)/$(basename "$BUILDER")"
fi
BOOT0="${BOOT0_OVERRIDE:-$BOOT0_DIR/build/boot0_sdcard_sun60iw2p1.bin}"
FIP="${FIP_OVERRIDE:-$BOOT0_DIR/build/fip.bin}"

if [ "$SKIP_BUILD" -eq 0 ]; then
	[ -f "$BUILDER" ] || die "boot chain builder not found: $BUILDER"
	echo "=== boot chain build ==="
	(
		cd "$BOOT0_DIR"
		if [ -x "$BUILDER" ]; then
			"$BUILDER"
		else
			bash "$BUILDER"
		fi
	)
else
	echo "=== boot chain build skipped explicitly ==="
fi

[ -s "$BOOT0" ] || die "missing boot0: $BOOT0"
[ -s "$FIP" ] || die "missing FIP: $FIP"

boot0_size="$(stat -c %s "$BOOT0")"
fip_size="$(stat -c %s "$FIP")"
[ "$boot0_size" -le "$BOOT0_MAX_BYTES" ] || \
	die "boot0 exceeds $BOOT0_MAX_BYTES bytes: $boot0_size"
[ "$fip_size" -le "$FIP_MAX_BYTES" ] || \
	die "FIP exceeds $FIP_MAX_BYTES bytes: $fip_size"
[ $((boot0_size % BLOCK_SIZE)) -eq 0 ] || \
	die "boot0 is not 512-byte aligned: $boot0_size"
[ $((fip_size % BLOCK_SIZE)) -eq 0 ] || \
	die "FIP is not 512-byte aligned: $fip_size"

boot0_magic="$(dd if="$BOOT0" bs=1 skip=4 count=8 status=none)"
[ "$boot0_magic" = "eGON.BT0" ] || \
	die "boot0 magic is not eGON.BT0: $BOOT0"
fip_magic="$(dd if="$FIP" bs=1 count=4 status=none | od -An -tx1 | tr -d ' \n')"
[ "$fip_magic" = "010064aa" ] || \
	die "FIP magic is not 0xaa640001: $FIP"

mkdir -p "$(dirname "$MANIFEST")"
MANIFEST="$(cd "$(dirname "$MANIFEST")" && pwd)/$(basename "$MANIFEST")"
manifest_tmp="$MANIFEST.new"
{
	printf '# boot0_dir=%s\n' "$BOOT0_DIR"
	printf '# builder=%s\n' "$BUILDER"
	printf '# build_skipped=%s\n' "$SKIP_BUILD"
	if git -C "$BOOT0_DIR" rev-parse --verify HEAD >/dev/null 2>&1; then
		printf '# boot0_commit=%s\n' "$(git -C "$BOOT0_DIR" rev-parse HEAD)"
		if [ -n "$(git -C "$BOOT0_DIR" status --porcelain --untracked-files=no)" ]; then
			printf '# boot0_dirty=yes\n'
		else
			printf '# boot0_dirty=no\n'
		fi
	else
		printf '# boot0_commit=unknown\n'
		printf '# boot0_dirty=unknown\n'
	fi
	for entry in \
		"atf:$A7S_ROOT/arm-trusted-firmware" \
		"uboot:$A7S_ROOT/u-boot"; do
		key="${entry%%:*}"
		repo="${entry#*:}"
		printf '# %s_path=%s\n' "$key" "$repo"
		if [ -d "$repo" ] && git -C "$repo" rev-parse --verify HEAD >/dev/null 2>&1; then
			printf '# %s_commit=%s\n' "$key" "$(git -C "$repo" rev-parse HEAD)"
			if [ -n "$(git -C "$repo" status --porcelain --untracked-files=no)" ]; then
				printf '# %s_dirty=yes\n' "$key"
			else
				printf '# %s_dirty=no\n' "$key"
			fi
		else
			printf '# %s_commit=unknown\n' "$key"
			printf '# %s_dirty=unknown\n' "$key"
		fi
	done
	sha256sum "$BOOT0" "$FIP"
} >"$manifest_tmp"
mv -f "$manifest_tmp" "$MANIFEST"
sha256sum -c --quiet "$MANIFEST" || die "boot-chain artifact verification failed"

echo "boot-chain-ok: boot0=$boot0_size bytes fip=$fip_size bytes"
