#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
DEFAULT_RELEASE=5.15.147-21-a733
DEFAULT_LOCALVERSION=-21-a733
IMAGE_REL=arch/arm64/boot/Image
DTB_REL=arch/arm64/boot/dts/allwinner/sun60i-a733-cubie-a7s.dtb
SUNXI_AUTOGEN_TEMPLATE="${A7S_SUNXI_AUTOGEN_TEMPLATE:-$SCRIPT_DIR/kernel/sunxi-autogen.h}"

KERNEL_DIR=""
ROOTFS=""
MANIFEST=""
RELEASE="$DEFAULT_RELEASE"
LOCALVERSION="$DEFAULT_LOCALVERSION"
KCONFIG_AUTOCONF_REL=include/generated/autoconf.h
KCONFIG_AUTO_CONF_REL=include/config/auto.conf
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
KCONFIG_AUTOCONF="$KERNEL_DIR/$KCONFIG_AUTOCONF_REL"
KCONFIG_AUTO_CONF="$KERNEL_DIR/$KCONFIG_AUTO_CONF_REL"
moddir="$ROOTFS/lib/modules/$RELEASE"

[ -s "$SUNXI_AUTOGEN_TEMPLATE" ] || \
	die "sunxi autogen template not found: $SUNXI_AUTOGEN_TEMPLATE"
AUTOGEN_DIR="$(mktemp -d "${TMPDIR:-/tmp}/a7s-kernel-autogen.XXXXXX")"
cleanup_autogen() {
	rm -rf "$AUTOGEN_DIR"
}
trap cleanup_autogen EXIT
install -m 644 "$SUNXI_AUTOGEN_TEMPLATE" "$AUTOGEN_DIR/sunxi-autogen.h"
autogen_hash="$(sha256sum "$AUTOGEN_DIR/sunxi-autogen.h" | awk '{print $1}')"
autogen_template_hash="$(sha256sum "$SUNXI_AUTOGEN_TEMPLATE" | awk '{print $1}')"
existing_autogen="$KERNEL_DIR/bsp/include/sunxi-autogen.h"
autogen_existing=missing
if [ -e "$existing_autogen" ]; then
	existing_hash="$(sha256sum "$existing_autogen" | awk '{print $1}')"
	[ "$existing_hash" = "$autogen_hash" ] || \
		die "kernel tree has an unexpected sunxi-autogen.h; refusing to reuse unknown old header: $existing_autogen"
	autogen_existing=matched
fi

MAKE_COMMON=(
	-C "$KERNEL_DIR"
	ARCH=arm64
	CROSS_COMPILE="${CROSS_COMPILE:-aarch64-linux-gnu-}"
	HOSTCC="${HOSTCC:-gcc}"
	BSP_TOP=bsp/
	KERNEL_SRC_DIR="$KERNEL_DIR"
	LOCALVERSION="$LOCALVERSION"
	KCFLAGS="-I$AUTOGEN_DIR${KCFLAGS:+ $KCFLAGS}"
)

config_before_hash="$(sha256sum "$KERNEL_DIR/.config" | awk '{print $1}')"
autoconf_before_hash=missing
auto_conf_before_hash=missing
autoconf_snapshot=""
auto_conf_snapshot=""
mkdir -p "$AUTOGEN_DIR/kconfig-before"
if [ -s "$KCONFIG_AUTOCONF" ]; then
	autoconf_before_hash="$(sha256sum "$KCONFIG_AUTOCONF" | awk '{print $1}')"
	autoconf_snapshot="$AUTOGEN_DIR/kconfig-before/autoconf.h"
	cp -a -- "$KCONFIG_AUTOCONF" "$autoconf_snapshot"
fi
if [ -s "$KCONFIG_AUTO_CONF" ]; then
	auto_conf_before_hash="$(sha256sum "$KCONFIG_AUTO_CONF" | awk '{print $1}')"
	auto_conf_snapshot="$AUTOGEN_DIR/kconfig-before/auto.conf"
	cp -a -- "$KCONFIG_AUTO_CONF" "$auto_conf_snapshot"
fi
echo "=== kernel config sync (forcing generated config rebuild) ==="
rm -f -- "$KCONFIG_AUTOCONF" "$KCONFIG_AUTO_CONF" \
	"${KCONFIG_AUTO_CONF}.cmd"
"$MAKE" "${MAKE_COMMON[@]}" olddefconfig
config_sync=generated
[ -s "$KCONFIG_AUTOCONF" ] || \
	die "kernel config sync produced no $KCONFIG_AUTOCONF_REL"
[ -s "$KCONFIG_AUTO_CONF" ] || \
	die "kernel config sync produced no $KCONFIG_AUTO_CONF_REL"
config_hash="$(sha256sum "$KERNEL_DIR/.config" | awk '{print $1}')"
autoconf_hash="$(sha256sum "$KCONFIG_AUTOCONF" | awk '{print $1}')"
auto_conf_hash="$(sha256sum "$KCONFIG_AUTO_CONF" | awk '{print $1}')"
config_sync_changed=no
if [ "$config_before_hash" != "$config_hash" ] || \
	[ "$autoconf_before_hash" != "$autoconf_hash" ] || \
	[ "$auto_conf_before_hash" != "$auto_conf_hash" ]; then
	config_sync_changed=yes
fi
config_mtime_preserved=no
if [ "$config_sync_changed" = no ] && \
	[ -n "$autoconf_snapshot" ] && [ -n "$auto_conf_snapshot" ] && \
	cmp -s -- "$autoconf_snapshot" "$KCONFIG_AUTOCONF" && \
	cmp -s -- "$auto_conf_snapshot" "$KCONFIG_AUTO_CONF"; then
	touch -r "$autoconf_snapshot" "$KCONFIG_AUTOCONF"
	touch -r "$auto_conf_snapshot" "$KCONFIG_AUTO_CONF"
	config_mtime_preserved=yes
fi

echo "=== kernel build: Image dtbs modules ==="
"$MAKE" "${MAKE_COMMON[@]}" -j"$JOBS" Image dtbs modules

IMAGE="$KERNEL_DIR/$IMAGE_REL"
DTB="$KERNEL_DIR/$DTB_REL"
for artifact in "$IMAGE" "$DTB"; do
	[ -s "$artifact" ] || die "missing kernel artifact after build: $artifact"
done
[ -s "$KERNEL_DIR/modules.order" ] || die "missing modules.order after modules build"
[ "$config_hash" = "$(sha256sum "$KERNEL_DIR/.config" | awk '{print $1}')" ] || \
	die "kernel .config changed during build"
[ "$autoconf_hash" = "$(sha256sum "$KCONFIG_AUTOCONF" | awk '{print $1}')" ] || \
	die "kernel generated autoconf changed during build"
[ "$auto_conf_hash" = "$(sha256sum "$KCONFIG_AUTO_CONF" | awk '{print $1}')" ] || \
	die "kernel generated auto.conf changed during build"

if [ -s "$KERNEL_DIR/include/config/kernel.release" ]; then
	built_release="$(cat "$KERNEL_DIR/include/config/kernel.release")"
	[ "$built_release" = "$RELEASE" ] || {
		die "kernel release mismatch: built '$built_release', expected '$RELEASE'"
	}
fi

image_before="$(sha256sum "$IMAGE" | awk '{print $1}')"
dtb_before="$(sha256sum "$DTB" | awk '{print $1}')"
install -d "$ROOTFS/extlinux" "$ROOTFS/lib/modules"

stage_root="$(mktemp -d "$ROOTFS/.a7s-kernel-stage.XXXXXX")"
txn_root="$(mktemp -d "$ROOTFS/.a7s-kernel-txn.XXXXXX")"
new_root="$txn_root/new"
backup_root="$txn_root/backup"
mkdir -p "$new_root/extlinux" "$new_root/lib/modules" \
	"$backup_root/extlinux" "$backup_root/lib/modules"

image_backed_up=0
dtb_backed_up=0
modules_backed_up=0
image_installed=0
dtb_installed=0
modules_installed=0
manifest_backed_up=0
manifest_absent=0
manifest_replaced=0
manifest_tmp=""

rollback() {
	local rc=$?
	local restore_failed=0
	trap - EXIT
	set +e
	printf 'ERROR: kernel installation failed; rolling back\n' >&2
	if [ "$image_installed" -eq 1 ]; then
		rm -rf "$ROOTFS/extlinux/Image" || restore_failed=1
	fi
	if [ "$dtb_installed" -eq 1 ]; then
		rm -rf "$ROOTFS/extlinux/sunxi.dtb" || restore_failed=1
	fi
	if [ "$modules_installed" -eq 1 ]; then
		rm -rf "$moddir" || restore_failed=1
	fi
	if [ "$image_backed_up" -eq 1 ]; then
		if ! mv -- "$backup_root/extlinux/Image" "$ROOTFS/extlinux/Image"; then
			printf 'ERROR: cannot restore old Image from %s\n' \
				"$backup_root/extlinux/Image" >&2
			restore_failed=1
		fi
	fi
	if [ "$dtb_backed_up" -eq 1 ]; then
		if ! mv -- "$backup_root/extlinux/sunxi.dtb" \
			"$ROOTFS/extlinux/sunxi.dtb"; then
			printf 'ERROR: cannot restore old DTB from %s\n' \
				"$backup_root/extlinux/sunxi.dtb" >&2
			restore_failed=1
		fi
	fi
	if [ "$modules_backed_up" -eq 1 ]; then
		if ! mv -- "$backup_root/modules" "$moddir"; then
			printf 'ERROR: cannot restore old module tree from %s\n' \
				"$backup_root/modules" >&2
			restore_failed=1
		fi
	fi
	if [ "$manifest_replaced" -eq 1 ]; then
		if [ "$manifest_backed_up" -eq 1 ]; then
			if ! cp -a "$backup_root/manifest" "$MANIFEST"; then
				printf 'ERROR: cannot restore old manifest from %s\n' \
					"$backup_root/manifest" >&2
				restore_failed=1
			fi
		elif [ "$manifest_absent" -eq 1 ]; then
			rm -f "$MANIFEST" || restore_failed=1
		fi
	fi
	rm -f "$manifest_tmp"
	rm -rf "$stage_root"
	rm -rf "$AUTOGEN_DIR"
	if [ "$restore_failed" -ne 0 ]; then
		printf 'ERROR: rollback incomplete; transaction backup retained at: %s\n' \
			"$txn_root" >&2
		if [ "$modules_backed_up" -eq 1 ]; then
			printf 'ERROR: old module tree backup retained at: %s\n' \
				"$backup_root/modules" >&2
			printf 'Restore it with: mv -- %q %q\n' \
				"$backup_root/modules" "$moddir" >&2
		fi
		[ "$rc" -ne 0 ] || rc=1
		exit "$rc"
	fi
	rm -rf "$txn_root"
	exit "$rc"
}
trap rollback EXIT

install -m 644 "$IMAGE" "$new_root/extlinux/Image"
install -m 644 "$DTB" "$new_root/extlinux/sunxi.dtb"
cmp -s "$IMAGE" "$new_root/extlinux/Image" || \
	die "staged Image differs from source"
cmp -s "$DTB" "$new_root/extlinux/sunxi.dtb" || \
	die "staged DTB differs from source"

echo "=== modules_install (staged) ==="
"$MAKE" "${MAKE_COMMON[@]}" \
	KERNELRELEASE="$RELEASE" \
	INSTALL_MOD_PATH="$stage_root" \
	modules_install

staged_moddir="$stage_root/lib/modules/$RELEASE"
[ -d "$staged_moddir" ] || die "modules_install produced no tree: $staged_moddir"
rm -f "$staged_moddir/build" "$staged_moddir/source"
module_count="$(find "$staged_moddir" -type f \( -name '*.ko' -o -name '*.ko.xz' \) |
	LC_ALL=C sort | wc -l)"
[ "$module_count" -gt 0 ] || die "installed module tree contains no .ko files"
mv "$staged_moddir" "$new_root/lib/modules/$RELEASE"
[ "$image_before" = "$(sha256sum "$IMAGE" | awk '{print $1}')" ] || \
	die "kernel Image changed during module installation"
[ "$dtb_before" = "$(sha256sum "$DTB" | awk '{print $1}')" ] || \
	die "kernel DTB changed during module installation"

echo "=== replacing kernel artifacts ==="
if [ -e "$ROOTFS/extlinux/Image" ]; then
	mv "$ROOTFS/extlinux/Image" "$backup_root/extlinux/Image"
	image_backed_up=1
fi
if [ -e "$ROOTFS/extlinux/sunxi.dtb" ]; then
	mv "$ROOTFS/extlinux/sunxi.dtb" "$backup_root/extlinux/sunxi.dtb"
	dtb_backed_up=1
fi
if [ -e "$moddir" ]; then
	mv "$moddir" "$backup_root/modules"
	modules_backed_up=1
fi

mv "$new_root/extlinux/Image" "$ROOTFS/extlinux/Image"
image_installed=1
mv "$new_root/extlinux/sunxi.dtb" "$ROOTFS/extlinux/sunxi.dtb"
dtb_installed=1
mv "$new_root/lib/modules/$RELEASE" "$moddir"
modules_installed=1

manifest_tmp="$MANIFEST.new"
{
	printf '# kernel=%s\n' "$KERNEL_DIR"
	printf '# kernel_release=%s\n' "$RELEASE"
	printf '# kernel_localversion=%s\n' "$LOCALVERSION"
	printf '# kernel_autogen_template=%s\n' "$SUNXI_AUTOGEN_TEMPLATE"
	printf '# kernel_autogen_template_sha256=%s\n' "$autogen_template_hash"
	printf '# kernel_autogen_sha256=%s\n' "$autogen_hash"
	printf '# kernel_autogen_existing=%s\n' "$autogen_existing"
	printf '# kernel_config_sha256=%s\n' "$config_hash"
	printf '# kernel_autoconf_sha256=%s\n' "$autoconf_hash"
	printf '# kernel_auto_conf_sha256=%s\n' "$auto_conf_hash"
	printf '# kernel_config_sync=%s\n' "$config_sync"
	printf '# kernel_config_sync_changed=%s\n' "$config_sync_changed"
	printf '# kernel_config_mtime_preserved=%s\n' "$config_mtime_preserved"
	printf '# kernel_config_before_sha256=%s\n' "$config_before_hash"
	printf '# kernel_autoconf_before_sha256=%s\n' "$autoconf_before_hash"
	printf '# kernel_auto_conf_before_sha256=%s\n' "$auto_conf_before_hash"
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
sha256sum -c --quiet "$manifest_tmp" || die "kernel artifact verification failed"

if [ -e "$MANIFEST" ]; then
	cp -a "$MANIFEST" "$backup_root/manifest" || \
		die "cannot back up old kernel manifest: $MANIFEST"
	manifest_backed_up=1
else
	manifest_absent=1
fi
mv -f "$manifest_tmp" "$MANIFEST"
manifest_replaced=1
sha256sum -c --quiet "$MANIFEST" || die "kernel manifest verification failed"
trap - EXIT
rm -rf "$stage_root" "$txn_root"
rm -rf "$AUTOGEN_DIR"

echo "configure-kernel-ok: $RELEASE"
