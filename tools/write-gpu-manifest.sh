#!/usr/bin/env bash
set -euo pipefail

MODE=write
SOURCE=""
INSTALLED=""
MANIFEST=""
RELEASE=""

usage() {
	cat <<'EOF'
Usage: write-gpu-manifest.sh --source FILE --installed FILE --manifest FILE
                             --release VERSION
       write-gpu-manifest.sh --verify --source FILE --installed FILE
                             --manifest FILE --release VERSION

Verify the installed GPU module is the built source module, check its vermagic,
then write a sha256sum-compatible manifest for both files.  With --verify,
require the existing manifest to bind exactly those two files and hashes.
EOF
}

die() {
	printf 'ERROR: %s\n' "$*" >&2
	exit 1
}

info() {
	printf '%s\n' "$*"
}

while [ "$#" -gt 0 ]; do
	case "$1" in
		--verify) MODE=verify; shift ;;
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

resolve_input() {
	local path="$1" missing="$2"
	[ -n "$path" ] || die "$missing"
	[ -f "$path" ] && [ -s "$path" ] || die "$missing"
	printf '%s/%s\n' "$(cd "$(dirname "$path")" && pwd)" "$(basename "$path")"
}

SOURCE="$(resolve_input "$SOURCE" "built GPU module not found: $SOURCE")"
INSTALLED="$(resolve_input "$INSTALLED" "installed GPU module not found: $INSTALLED")"

manifest_dir="$(dirname "$MANIFEST")"
if [ "$MODE" = write ]; then
	mkdir -p "$manifest_dir"
fi
[ -d "$manifest_dir" ] || die "GPU manifest directory not found: $manifest_dir"
MANIFEST="$(cd "$manifest_dir" && pwd)/$(basename "$MANIFEST")"

expected_vermagic="$RELEASE SMP preempt mod_unload aarch64"

check_module_pair() {
	local source_hash installed_hash vermagic

	cmp -s -- "$SOURCE" "$INSTALLED" || \
		die "installed GPU module differs from built source: $INSTALLED"
	vermagic="$(modinfo -F vermagic "$SOURCE")" || \
		die "cannot read GPU module vermagic: $SOURCE"
	[ "$vermagic" = "$expected_vermagic" ] || \
		die "GPU module vermagic mismatch: got '$vermagic', expected '$expected_vermagic'"
	source_hash="$(sha256sum "$SOURCE" | awk '{print $1}')"
	installed_hash="$(sha256sum "$INSTALLED" | awk '{print $1}')"
	[ "$source_hash" = "$installed_hash" ] || \
		die "installed GPU module hash differs from built source: $INSTALLED"
	MODULE_SOURCE_HASH="$source_hash"
	MODULE_INSTALLED_HASH="$installed_hash"
	MODULE_VERMAGIC="$vermagic"
}

manifest_field() {
	local key="$1" value
	value="$(awk -v prefix="# ${key}=" '
		index($0, prefix) == 1 {
			value = substr($0, length(prefix) + 1)
			count++
		}
		END {
			if (count != 1)
				exit 1
			print value
		}
	' "$MANIFEST")" || \
		die "GPU manifest must contain exactly one # ${key}= line: $MANIFEST"
	printf '%s\n' "$value"
}

verify_manifest() {
	local header_release header_source header_source_hash
	local header_installed header_installed_hash header_vermagic
	local manifest_hash_before manifest_hash_after
	local source_hash installed_hash
	local line hash path
	local -a lines=()
	local -A seen=()

	[ -s "$MANIFEST" ] || die "GPU manifest not found: $MANIFEST"
	manifest_hash_before="$(sha256sum "$MANIFEST" | awk '{print $1}')"

	header_release="$(manifest_field gpu_module_release)"
	header_source="$(manifest_field gpu_module_source)"
	header_source_hash="$(manifest_field gpu_module_source_sha256)"
	header_installed="$(manifest_field gpu_module_installed)"
	header_installed_hash="$(manifest_field gpu_module_installed_sha256)"
	header_vermagic="$(manifest_field gpu_module_vermagic)"

	[ "$header_release" = "$RELEASE" ] || \
		die "GPU manifest release mismatch: got '$header_release', expected '$RELEASE'"
	[ "$header_source" = "$SOURCE" ] || \
		die "GPU manifest source path mismatch: got '$header_source', expected '$SOURCE'"
	[ "$header_installed" = "$INSTALLED" ] || \
		die "GPU manifest installed path mismatch: got '$header_installed', expected '$INSTALLED'"

	source_hash="$(sha256sum "$SOURCE" | awk '{print $1}')"
	installed_hash="$(sha256sum "$INSTALLED" | awk '{print $1}')"
	[ "$header_source_hash" = "$source_hash" ] || \
		die "GPU manifest source hash mismatch: got '$header_source_hash', expected '$source_hash'"
	[ "$header_installed_hash" = "$installed_hash" ] || \
		die "GPU manifest installed hash mismatch: got '$header_installed_hash', expected '$installed_hash'"
	[ "$header_vermagic" = "$expected_vermagic" ] || \
		die "GPU manifest vermagic mismatch: got '$header_vermagic', expected '$expected_vermagic'"

	mapfile -t lines < <(grep -v '^#' "$MANIFEST" | sed '/^[[:space:]]*$/d')
	[ "${#lines[@]}" -eq 2 ] || \
		die "GPU manifest must contain exactly two artifact hashes: $MANIFEST"
	for line in "${lines[@]}"; do
		[[ "$line" =~ ^([0-9a-f]{64})\ [\ *](.+)$ ]] || \
			die "invalid GPU manifest hash line: $line"
		hash="${BASH_REMATCH[1]}"
		path="${BASH_REMATCH[2]}"
		case "$path" in
			"$SOURCE")
				[ "$hash" = "$source_hash" ] || \
					die "GPU manifest source hash line mismatch: $SOURCE"
				;;
			"$INSTALLED")
				[ "$hash" = "$installed_hash" ] || \
					die "GPU manifest installed hash line mismatch: $INSTALLED"
				;;
			*)
				die "GPU manifest lists an unexpected path: $path"
				;;
		esac
		[ -z "${seen[$path]:-}" ] || \
			die "GPU manifest repeats path: $path"
		seen[$path]=1
	done
	[ -n "${seen[$SOURCE]:-}" ] || \
		die "GPU manifest is missing the built source hash: $SOURCE"
	[ -n "${seen[$INSTALLED]:-}" ] || \
		die "GPU manifest is missing the installed module hash: $INSTALLED"

	sha256sum -c --quiet "$MANIFEST" || \
		die "GPU module manifest verification failed"

	[ "$(sha256sum "$SOURCE" | awk '{print $1}')" = "$source_hash" ] || \
		die "built GPU module changed during verification: $SOURCE"
	[ "$(sha256sum "$INSTALLED" | awk '{print $1}')" = "$installed_hash" ] || \
		die "installed GPU module changed during verification: $INSTALLED"
	manifest_hash_after="$(sha256sum "$MANIFEST" | awk '{print $1}')"
	[ "$manifest_hash_before" = "$manifest_hash_after" ] || \
		die "GPU manifest changed during verification: $MANIFEST"

	info "gpu-module-manifest-ok: $MANIFEST"
}

check_module_pair

if [ "$MODE" = verify ]; then
	verify_manifest
	exit 0
fi

tmp="$MANIFEST.new.$$"
trap 'rm -f -- "$tmp"' EXIT
{
	printf '# gpu_module_release=%s\n' "$RELEASE"
	printf '# gpu_module_source=%s\n' "$SOURCE"
	printf '# gpu_module_source_sha256=%s\n' "$MODULE_SOURCE_HASH"
	printf '# gpu_module_installed=%s\n' "$INSTALLED"
	printf '# gpu_module_installed_sha256=%s\n' "$MODULE_INSTALLED_HASH"
	printf '# gpu_module_vermagic=%s\n' "$MODULE_VERMAGIC"
	sha256sum "$SOURCE" "$INSTALLED"
} >"$tmp"
chmod 644 "$tmp"
sha256sum -c --quiet "$tmp" || die "GPU module manifest verification failed"
mv -f -- "$tmp" "$MANIFEST"
trap - EXIT
verify_manifest
