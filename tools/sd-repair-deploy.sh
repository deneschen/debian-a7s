#!/bin/bash
# Repair the /lib usr-merge symlink on an A7S SD/eMMC rootfs and deploy a new
# kernel Image, DTB and module tree onto it, all from the build host.
#
# Why: a board-side `tar -C / -xzf mods.tgz` replaced /lib (symlink to usr/lib)
# with a real directory, so every dynamically linked binary on the board fails
# with "required file not found" and sudo can no longer run.
#
# Usage:
#   sudo bash sd-repair-deploy.sh /dev/sdX1 [--deploy-dir DIR] [--no-deploy]
#
# DIR defaults to /tmp/a7s-deploy-074740 and must hold Image, sunxi.dtb and
# mods.tgz.  The script runs e2fsck before and after, so the board must be
# powered off and the card removed first.
set -euo pipefail

DEV="${1:-}"
DEPLOY_DIR=/tmp/a7s-deploy-074740
DO_DEPLOY=1
shift || true
while [[ $# -gt 0 ]]; do
  case "$1" in
    --deploy-dir) DEPLOY_DIR="$2"; shift 2 ;;
    --no-deploy) DO_DEPLOY=0; shift ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

KVER=5.15.147-21-a733
MNT=$(mktemp -d /tmp/a7s-sd-mnt.XXXXXX)
mounted=0
cleanup() {
  [[ $mounted -eq 1 ]] && sync && umount "$MNT" || true
  rmdir "$MNT" 2>/dev/null || true
}
trap cleanup EXIT

[[ -n "$DEV" && -b "$DEV" ]] || { echo "usage: $0 /dev/sdX1 [--deploy-dir DIR] [--no-deploy]" >&2; exit 2; }
[[ $EUID -eq 0 ]] || { echo "run this script as root" >&2; exit 2; }

echo "== target $DEV =="
blkid "$DEV" || true
echo "== pass 1: e2fsck -f =="
e2fsck -f -y "$DEV"

echo "== mount =="
mount "$DEV" "$MNT"
mounted=1

echo "== repair + deploy (a7s-rootfs-fix.sh) =="
fix_args=( --root "$MNT" --kver "$KVER" )
if [[ $DO_DEPLOY -eq 1 ]]; then
  fix_args+=( --deploy-dir "$DEPLOY_DIR" )
else
  fix_args+=( --no-deploy )
fi
bash "$(dirname "$(readlink -f "$0")")/a7s-rootfs-fix.sh" "${fix_args[@]}"

echo "== sync + unmount =="
sync
umount "$MNT"
mounted=0

echo "== pass 2: e2fsck -f =="
e2fsck -f -y "$DEV" | tail -5

echo "== done. put the card back and cold boot the board. =="
