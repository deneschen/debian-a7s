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

normalize_file() {
	local path="$1"
	[ -f "$path" ] || return 1
	printf '%s/%s\n' "$(cd "$(dirname "$path")" && pwd)" "$(basename "$path")"
}

source_fingerprint() {
	local repo="$1"
	(
		cd "$repo" || exit 1
		{
			git rev-parse HEAD
			git status --porcelain=v1 --untracked-files=normal
			git diff --binary --no-ext-diff HEAD
			git ls-files -z --others --exclude-standard |
				xargs -0 -r sha256sum
		} | sha256sum | awk '{print $1}'
	)
}

source_snapshot() {
	local entry key repo commit dirty fingerprint
	for entry in \
		"boot0:$BOOT0_DIR" \
		"atf:$A7S_ROOT/arm-trusted-firmware" \
		"uboot:$A7S_ROOT/u-boot"; do
		key="${entry%%:*}"
		repo="${entry#*:}"
		[ -d "$repo" ] || die "boot chain source path not found: $repo"
		git -C "$repo" rev-parse --verify HEAD >/dev/null 2>&1 || \
			die "boot chain source is not a git repository: $repo"
		commit="$(git -C "$repo" rev-parse HEAD)"
		if [ -n "$(git -C "$repo" status --porcelain --untracked-files=no)" ]; then
			dirty=yes
		else
			dirty=no
		fi
		fingerprint="$(source_fingerprint "$repo")" || \
			die "cannot fingerprint boot chain source: $repo"
		printf '%s_path=%s\n' "$key" "$repo"
		printf '%s_commit=%s\n' "$key" "$commit"
		printf '%s_dirty=%s\n' "$key" "$dirty"
		printf '%s_fingerprint=%s\n' "$key" "$fingerprint"
	done
}

work_tmp="$(mktemp -d "${TMPDIR:-/tmp}/a7s-boot-provenance.XXXXXX")"
cleanup_work_tmp() {
	rm -rf "$work_tmp"
}
trap cleanup_work_tmp EXIT

if [ "$SKIP_BUILD" -eq 0 ]; then
	[ -f "$BUILDER" ] || die "boot chain builder not found: $BUILDER"
	source_snapshot >"$work_tmp/source-before" || \
		die "cannot snapshot boot chain sources"
	echo "=== boot chain build ==="
	marker="$work_tmp/build-marker"
	: >"$marker"
	(
		cd "$BOOT0_DIR"
		if [ -x "$BUILDER" ]; then
			"$BUILDER"
		else
			bash "$BUILDER"
		fi
	)
	BOOT0="$(normalize_file "$BOOT0")" || \
		die "builder produced no boot0: $BOOT0"
	FIP="$(normalize_file "$FIP")" || \
		die "builder produced no FIP: $FIP"
	[ "$BOOT0" -nt "$marker" ] || \
		die "stale boot0 artifact: builder did not update $BOOT0"
	[ "$FIP" -nt "$marker" ] || \
		die "stale FIP artifact: builder did not update $FIP"
	source_snapshot >"$work_tmp/source-after" || \
		die "cannot re-snapshot boot chain sources"
	if ! cmp -s "$work_tmp/source-before" "$work_tmp/source-after"; then
		die "boot chain source changed during build"
	fi
	WRITE_MANIFEST=1
else
	[ -s "$MANIFEST" ] || \
		die "--skip-build requires an existing successful manifest: $MANIFEST"
	MANIFEST="$(cd "$(dirname "$MANIFEST")" && pwd)/$(basename "$MANIFEST")"
	grep -qx '# build_skipped=0' "$MANIFEST" || \
		die "--skip-build manifest was not produced by a real build: $MANIFEST"
	grep -qx '# artifact_fresh=yes' "$MANIFEST" || \
		die "--skip-build manifest does not prove fresh artifacts: $MANIFEST"
	sha256sum -c --quiet "$MANIFEST" || \
		die "existing boot artifacts do not match manifest: $MANIFEST"
	source_snapshot >"$work_tmp/source-current" || \
		die "cannot snapshot boot chain sources"
	grep -E '^# (boot0|atf|uboot)_(path|commit|dirty|fingerprint)=' \
		"$MANIFEST" | sed 's/^# //' >"$work_tmp/source-manifest"
	if ! cmp -s "$work_tmp/source-current" "$work_tmp/source-manifest"; then
		die "boot chain sources do not match manifest: $MANIFEST"
	fi
	echo "=== boot chain build skipped; manifest and sources verified ==="
	WRITE_MANIFEST=0
fi

[ -s "$BOOT0" ] || die "missing boot0: $BOOT0"
[ -s "$FIP" ] || die "missing FIP: $FIP"
BOOT0="$(normalize_file "$BOOT0")" || die "missing boot0: $BOOT0"
FIP="$(normalize_file "$FIP")" || die "missing FIP: $FIP"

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

if [ "$WRITE_MANIFEST" -eq 1 ]; then
	mkdir -p "$(dirname "$MANIFEST")"
	MANIFEST="$(cd "$(dirname "$MANIFEST")" && pwd)/$(basename "$MANIFEST")"
	manifest_tmp="$MANIFEST.new"
	{
		printf '# boot0_dir=%s\n' "$BOOT0_DIR"
		printf '# builder=%s\n' "$BUILDER"
		printf '# build_skipped=%s\n' "$SKIP_BUILD"
		printf '# artifact_fresh=yes\n'
		sed 's/^/# /' "$work_tmp/source-after"
		sha256sum "$BOOT0" "$FIP"
	} >"$manifest_tmp"
	mv -f "$manifest_tmp" "$MANIFEST"
	sha256sum -c --quiet "$MANIFEST" || die "boot-chain artifact verification failed"
fi

trap - EXIT
rm -rf "$work_tmp"
echo "boot-chain-ok: boot0=$boot0_size bytes fip=$fip_size bytes"
