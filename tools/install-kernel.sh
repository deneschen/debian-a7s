#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
DEFAULT_RELEASE=5.15.147-21-a733
DEFAULT_LOCALVERSION=-21-a733
IMAGE_REL=arch/arm64/boot/Image
DTB_REL=arch/arm64/boot/dts/allwinner/sun60i-a733-cubie-a7s.dtb

KERNEL_DIR=""
ROOTFS=""
MANIFEST=""
RELEASE="$DEFAULT_RELEASE"
LOCALVERSION="$DEFAULT_LOCALVERSION"
JOBS="${JOBS:-$(nproc 2>/dev/null || echo 1)}"
MAKE="${MAKE:-make}"

usage() {
	cat <<'EOF'
Usage: install-kernel.sh --kernel DIR --rootfs DIR --manifest FILE
                         [--release VERSION] [--localversion SUFFIX] [--jobs N]

Build Image, DTBs and modules in one make invocation.  Install the Image and
DTB into the rootfs, stage modules_install, verify hashes, then replace the
old modules tree.  The manifest is sha256sum-compatible.
EOF
}

die() {
	printf 'ERROR: %s\n' "$*" >&2
	exit 1
}

while [ "$#" -gt 0 ]; do
	case "$1" in
		--kernel) KERNEL_DIR="${2:-}"; shift 2 ;;
		--rootfs) ROOTFS="${2:-}"; shift 2 ;;
		--manifest) MANIFEST="${2:-}"; shift 2 ;;
		--release) RELEASE="${2:-}"; shift 2 ;;
		--localversion) LOCALVERSION="${2:-}"; shift 2 ;;
		--jobs) JOBS="${2:-}"; shift 2 ;;
		-h|--help) usage; exit 0 ;;
		*) die "unknown argument: $1" ;;
	esac
done

[ -n "$KERNEL_DIR" ] || die "--kernel is required"
[ -n "$ROOTFS" ] || die "--rootfs is required"
[ -n "$MANIFEST" ] || die "--manifest is required"
[ -d "$KERNEL_DIR" ] || die "kernel tree not found: $KERNEL_DIR"
[ -d "$ROOTFS" ] || die "rootfs not found: $ROOTFS"
[ -s "$KERNEL_DIR/.config" ] || die "kernel .config not found: $KERNEL_DIR/.config"

KERNEL_DIR="$(cd "$KERNEL_DIR" && pwd)"
ROOTFS="$(cd "$ROOTFS" && pwd)"
mkdir -p "$(dirname "$MANIFEST")"
MANIFEST="$(cd "$(dirname "$MANIFEST")" && pwd)/$(basename "$MANIFEST")"

MAKE_COMMON=(
	-C "$KERNEL_DIR"
	ARCH=arm64
	CROSS_COMPILE="${CROSS_COMPILE:-aarch64-linux-gnu-}"
	HOSTCC="${HOSTCC:-gcc}"
	BSP_TOP=bsp/
	KERNEL_SRC_DIR="$KERNEL_DIR"
	LOCALVERSION="$LOCALVERSION"
)

echo "=== kernel build: Image dtbs modules ==="
"$MAKE" "${MAKE_COMMON[@]}" -j"$JOBS" Image dtbs modules

IMAGE="$KERNEL_DIR/$IMAGE_REL"
DTB="$KERNEL_DIR/$DTB_REL"
for artifact in "$IMAGE" "$DTB"; do
	[ -s "$artifact" ] || die "missing kernel artifact after build: $artifact"
done
[ -s "$KERNEL_DIR/modules.order" ] || die "missing modules.order after modules build"

if [ -s "$KERNEL_DIR/include/config/kernel.release" ]; then
	built_release="$(cat "$KERNEL_DIR/include/config/kernel.release")"
	[ "$built_release" = "$RELEASE" ] || {
		die "kernel release mismatch: built '$built_release', expected '$RELEASE'"
	}
fi

image_before="$(sha256sum "$IMAGE" | awk '{print $1}')"
dtb_before="$(sha256sum "$DTB" | awk '{print $1}')"
install -d "$ROOTFS/extlinux"
install -m 644 "$IMAGE" "$ROOTFS/extlinux/Image"
install -m 644 "$DTB" "$ROOTFS/extlinux/sunxi.dtb"
cmp -s "$IMAGE" "$ROOTFS/extlinux/Image" || die "installed Image differs from source"
cmp -s "$DTB" "$ROOTFS/extlinux/sunxi.dtb" || die "installed DTB differs from source"
[ "$image_before" = "$(sha256sum "$IMAGE" | awk '{print $1}')" ] || \
	die "kernel Image changed during copy"
[ "$dtb_before" = "$(sha256sum "$DTB" | awk '{print $1}')" ] || \
	die "kernel DTB changed during copy"

stage="$(mktemp -d "$ROOTFS/.a7s-modules.XXXXXX")"
cleanup() {
	rm -rf "$stage"
}
trap cleanup EXIT

echo "=== modules_install (staged) ==="
"$MAKE" "${MAKE_COMMON[@]}" \
	KERNELRELEASE="$RELEASE" \
	INSTALL_MOD_PATH="$stage" \
	modules_install

staged_moddir="$stage/lib/modules/$RELEASE"
[ -d "$staged_moddir" ] || die "modules_install produced no tree: $staged_moddir"

moddir="$ROOTFS/lib/modules/$RELEASE"
mkdir -p "$ROOTFS/lib/modules"
rm -rf "$moddir"
mv "$staged_moddir" "$moddir"
rm -f "$moddir/build" "$moddir/source"
module_count="$(find "$moddir" -type f \( -name '*.ko' -o -name '*.ko.xz' \) |
	LC_ALL=C sort | wc -l)"
[ "$module_count" -gt 0 ] || die "installed module tree contains no .ko files"
[ "$image_before" = "$(sha256sum "$IMAGE" | awk '{print $1}')" ] || \
	die "kernel Image changed during module installation"
[ "$dtb_before" = "$(sha256sum "$DTB" | awk '{print $1}')" ] || \
	die "kernel DTB changed during module installation"

manifest_tmp="$MANIFEST.new"
{
	printf '# kernel=%s\n' "$KERNEL_DIR"
	printf '# kernel_release=%s\n' "$RELEASE"
	printf '# kernel_localversion=%s\n' "$LOCALVERSION"
	if git -C "$KERNEL_DIR" rev-parse --verify HEAD >/dev/null 2>&1; then
		printf '# kernel_commit=%s\n' \
			"$(git -C "$KERNEL_DIR" rev-parse HEAD)"
		if [ -n "$(git -C "$KERNEL_DIR" status --porcelain --untracked-files=no)" ]; then
			printf '# kernel_dirty=yes\n'
		else
			printf '# kernel_dirty=no\n'
		fi
	else
		printf '# kernel_commit=unknown\n'
		printf '# kernel_dirty=unknown\n'
	fi
	sha256sum "$IMAGE" "$DTB" \
		"$ROOTFS/extlinux/Image" "$ROOTFS/extlinux/sunxi.dtb"
	find "$moddir" -type f \( -name '*.ko' -o -name '*.ko.xz' \) -print0 |
		LC_ALL=C sort -z | xargs -0 -r sha256sum
} >"$manifest_tmp"
mv -f "$manifest_tmp" "$MANIFEST"
sha256sum -c --quiet "$MANIFEST" || die "kernel artifact verification failed"

echo "configure-kernel-ok: $RELEASE"
