#!/usr/bin/env bash
set -euo pipefail

SOURCE=""
INSTALLED=""
MANIFEST=""
RELEASE=""

usage() {
	cat <<'EOF'
Usage: write-gpu-manifest.sh --source FILE --installed FILE --manifest FILE
                             --release VERSION

Verify the installed GPU module is the built source module, check its vermagic,
then write a sha256sum-compatible manifest for both files.
EOF
}

die() {
	printf 'ERROR: %s\n' "$*" >&2
	exit 1
}

while [ "$#" -gt 0 ]; do
	case "$1" in
		--source) SOURCE="${2:-}"; shift 2 ;;
		--installed) INSTALLED="${2:-}"; shift 2 ;;
		--manifest) MANIFEST="${2:-}"; shift 2 ;;
		--release) RELEASE="${2:-}"; shift 2 ;;
		-h|--help) usage; exit 0 ;;
		*) die "unknown argument: $1" ;;
	esac
done

[ -n "$SOURCE" ] || die "--source is required"
[ -n "$INSTALLED" ] || die "--installed is required"
[ -n "$MANIFEST" ] || die "--manifest is required"
[ -n "$RELEASE" ] || die "--release is required"
[ -s "$SOURCE" ] || die "built GPU module not found: $SOURCE"
[ -s "$INSTALLED" ] || die "installed GPU module not found: $INSTALLED"

SOURCE="$(cd "$(dirname "$SOURCE")" && pwd)/$(basename "$SOURCE")"
INSTALLED="$(cd "$(dirname "$INSTALLED")" && pwd)/$(basename "$INSTALLED")"
mkdir -p "$(dirname "$MANIFEST")"
MANIFEST="$(cd "$(dirname "$MANIFEST")" && pwd)/$(basename "$MANIFEST")"

cmp -s -- "$SOURCE" "$INSTALLED" || \
	die "installed GPU module differs from built source: $INSTALLED"

expected_vermagic="$RELEASE SMP preempt mod_unload aarch64"
vermagic="$(modinfo -F vermagic "$SOURCE")" || \
	die "cannot read GPU module vermagic: $SOURCE"
[ "$vermagic" = "$expected_vermagic" ] || \
	die "GPU module vermagic mismatch: got '$vermagic', expected '$expected_vermagic'"

source_hash="$(sha256sum "$SOURCE" | awk '{print $1}')"
installed_hash="$(sha256sum "$INSTALLED" | awk '{print $1}')"
[ "$source_hash" = "$installed_hash" ] || \
	die "installed GPU module hash differs from built source: $INSTALLED"

tmp="$MANIFEST.new.$$"
trap 'rm -f -- "$tmp"' EXIT
{
	printf '# gpu_module_release=%s\n' "$RELEASE"
	printf '# gpu_module_source=%s\n' "$SOURCE"
	printf '# gpu_module_source_sha256=%s\n' "$source_hash"
	printf '# gpu_module_installed=%s\n' "$INSTALLED"
	printf '# gpu_module_installed_sha256=%s\n' "$installed_hash"
	printf '# gpu_module_vermagic=%s\n' "$vermagic"
	sha256sum "$SOURCE" "$INSTALLED"
} >"$tmp"
chmod 644 "$tmp"
sha256sum -c --quiet "$tmp" || die "GPU module manifest verification failed"
mv -f -- "$tmp" "$MANIFEST"
trap - EXIT
printf 'gpu-module-manifest-ok: %s\n' "$MANIFEST"
