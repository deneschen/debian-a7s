#!/bin/bash
# Repair the /lib usr-merge symlink on a mounted A7S rootfs and optionally
# deploy a new kernel Image, DTB and module tree onto it.
#
# The board-side `tar -C / -xzf mods.tgz` accident replaced /lib (a symlink to
# usr/lib) with a real directory.  Every dynamically linked binary on the board
# then fails with "required file not found", including sudo.
#
# This script works in both places:
#   build host : sudo bash sd-repair-deploy.sh /dev/sdX1 --deploy-dir DIR
#   board      : sudo bash a7s-rootfs-fix.sh --root /mnt/sd --deploy-dir ~/dep
#
# Requires root.  The target rootfs must not be in use by a running system.
set -euo pipefail

ROOT=
DEPLOY_DIR=
NO_DEPLOY=0
KVER=${KVER:-5.15.147-21-a733}

usage() {
  echo "usage: $0 --root MOUNTPOINT [--deploy-dir DIR] [--no-deploy] [--kver VER]" >&2
  exit 2
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --root) ROOT="$2"; shift 2 ;;
    --deploy-dir) DEPLOY_DIR="$2"; shift 2 ;;
    --kver) KVER="$2"; shift 2 ;;
    --no-deploy) NO_DEPLOY=1; shift ;;
    *) usage ;;
  esac
done

[[ -n "$ROOT" && -d "$ROOT" ]] || usage
[[ $EUID -eq 0 ]] || { echo "run this script as root" >&2; exit 2; }
ROOT=$(readlink -f "$ROOT")

echo "== rootfs: $ROOT =="
[[ -f "$ROOT/extlinux/extlinux.conf" ]] || {
  echo "not an A7S rootfs: no /extlinux/extlinux.conf" >&2; exit 1; }
grep -q '^ID=debian' "$ROOT/etc/os-release" 2>/dev/null || echo "warning: /etc/os-release is not Debian"

echo "== fix /lib =="
# A bad `tar -C /` can turn /lib into a real directory and a failed repair can
# leave that directory renamed to /lib.broken.  Fold both back into /usr/lib
# before restoring the usr-merge symlink.
for leftover in "$ROOT/lib" "$ROOT/lib.broken"; do
  [[ -d "$leftover" && ! -L "$leftover" ]] || continue
  if [[ -d "$leftover/modules" ]]; then
    mkdir -p "$ROOT/usr/lib/modules"
    echo "merging $leftover/modules into /usr/lib/modules"
    cp -a "$leftover/modules/." "$ROOT/usr/lib/modules/"
  fi
  if [[ -e "$leftover/ld-linux-aarch64.so.1" && ! -e "$ROOT/usr/lib/ld-linux-aarch64.so.1" ]]; then
    echo "restoring /usr/lib/ld-linux-aarch64.so.1 from $leftover"
    cp -a "$leftover/ld-linux-aarch64.so.1" "$ROOT/usr/lib/ld-linux-aarch64.so.1"
  fi
  if [[ -d "$leftover/aarch64-linux-gnu" && ! -d "$ROOT/usr/lib/aarch64-linux-gnu" ]]; then
    echo "restoring /usr/lib/aarch64-linux-gnu from $leftover"
    cp -a "$leftover/aarch64-linux-gnu" "$ROOT/usr/lib/"
  fi
  find "$leftover" -mindepth 1 -maxdepth 1 -printf 'removing leftover %p\n'
  rm -rf "$leftover"
done

if [[ -L "$ROOT/lib" ]]; then
  echo "/lib is already a symlink -> $(readlink "$ROOT/lib")"
elif [[ -d "$ROOT/lib" ]]; then
  rm -rf "$ROOT/lib"
  ln -s usr/lib "$ROOT/lib"
  echo "/lib repaired -> $(readlink "$ROOT/lib")"
else
  echo "/lib is missing; recreating the symlink"
  ln -s usr/lib "$ROOT/lib"
fi
# Without the interpreter every dynamic binary (including sudo) fails to start.
[[ -e "$ROOT/usr/lib/ld-linux-aarch64.so.1" ]] || {
  echo "FATAL: /usr/lib/ld-linux-aarch64.so.1 is missing; userspace will not boot" >&2
  exit 1
}
ls -ld "$ROOT/lib" "$ROOT/usr/lib"

if [[ $NO_DEPLOY -eq 0 ]]; then
  [[ -n "$DEPLOY_DIR" ]] || usage
  for f in Image sunxi.dtb mods.tgz; do
    [[ -f "$DEPLOY_DIR/$f" ]] || { echo "missing deploy input: $DEPLOY_DIR/$f" >&2; exit 1; }
  done
  echo "== deploy inputs =="
  ( cd "$DEPLOY_DIR" && sha256sum Image sunxi.dtb mods.tgz )

  echo "== modules $KVER =="
  TMP=$(mktemp -d /tmp/a7s-mods.XXXXXX)
  trap 'rm -rf "$TMP"' EXIT
  tar xzf "$DEPLOY_DIR/mods.tgz" -C "$TMP"
  # Accept both tar layouts: usr/lib/modules/... (correct) and lib/modules/...
  if [[ -d "$TMP/usr/lib/modules/$KVER" ]]; then
    SRC="$TMP/usr/lib/modules/$KVER"
  elif [[ -d "$TMP/lib/modules/$KVER" ]]; then
    SRC="$TMP/lib/modules/$KVER"
  else
    echo "mods.tgz does not contain $KVER" >&2; exit 1
  fi
  DST="$ROOT/usr/lib/modules/$KVER"
  mkdir -p "$(dirname "$DST")"
  rm -rf "$DST.new"
  cp -a "$SRC" "$DST.new"
  rm -rf "$DST"
  mv "$DST.new" "$DST"
  chown -R 0:0 "$DST"

  echo "== depmod $KVER =="
  depmod -b "$ROOT" -a "$KVER"
  chown 0:0 "$ROOT/usr/lib/modules/$KVER/modules."*.bin 2>/dev/null || true

  echo "== extlinux Image + sunxi.dtb =="
  STAMP=$(date +%Y%m%d-%H%M%S)
  for f in Image sunxi.dtb; do
    if [[ -f "$ROOT/extlinux/$f" ]]; then
      cp -a "$ROOT/extlinux/$f" "$ROOT/extlinux/$f.bak-$STAMP"
      echo "backed up $f -> $f.bak-$STAMP"
    fi
    cp -a "$DEPLOY_DIR/$f" "$ROOT/extlinux/$f"
    chown 0:0 "$ROOT/extlinux/$f"
    chmod 644 "$ROOT/extlinux/$f"
  done
  ( cd "$ROOT/extlinux" && sha256sum Image sunxi.dtb extlinux.conf )
else
  echo "--no-deploy: only /lib was repaired"
fi

sync
echo "== fix complete =="
