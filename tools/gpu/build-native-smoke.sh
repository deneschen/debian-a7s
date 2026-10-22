#!/bin/bash
# Cross-build only; the executable must be accepted separately on the board.
set -euo pipefail

HERE=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
ROOTFS="$HERE/../../rootfs"
HEADERS="$HERE/include"
OUT=
usage() {
  echo "Usage: $0 --out-dir <build-dir> [--rootfs <arm64-rootfs>] [--headers <include-dir>]"
  echo "Headers must contain EGL/, GLES2/, KHR/; see README-native.md for pinned provenance."
}
while (($#)); do
  case "$1" in
    --headers|--rootfs|--out-dir)
      (($# >= 2)) || { usage >&2; exit 2; }
      case "$1" in
        --headers) HEADERS=$2 ;;
        --rootfs) ROOTFS=$2 ;;
        --out-dir) OUT=$2 ;;
      esac
      shift 2 ;;
    --help|-h) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
  esac
done
[[ -n $OUT ]] || { usage >&2; exit 2; }
HEADERS=$(realpath -- "$HEADERS")
ROOTFS=$(realpath -- "$ROOTFS")
mkdir -p -- "$OUT"
OUT=$(realpath -- "$OUT")
for H in EGL/egl.h EGL/eglext.h GLES2/gl2.h KHR/khrplatform.h; do
  test -f "$HEADERS/$H" || { echo "missing header: $H" >&2; exit 1; }
done
if [[ -f "$HEADERS/SHA256SUMS" ]]; then
  (cd -- "$HEADERS" && sha256sum -c SHA256SUMS)
fi
for L in libEGL.so libGLESv2.so; do
  test -f "$ROOTFS/opt/a7s-gpu/lib/$L" || { echo "missing private library: $L" >&2; exit 1; }
done
CC=${CROSS_COMPILE:-aarch64-linux-gnu-}gcc
READELF=${CROSS_COMPILE:-aarch64-linux-gnu-}readelf
OUTPUT="$OUT/a7s-gpu-native-smoke"
cd -- "$HERE"
"$CC" -std=c11 -O2 -g -Wall -Wextra -Werror -DEGL_NO_PLATFORM_SPECIFIC_TYPES \
  "-ffile-prefix-map=$HERE=." "-ffile-prefix-map=$HEADERS=./headers" \
  -I"$HEADERS" "$HERE/a7s-gpu-native-smoke.c" \
  -L"$ROOTFS/opt/a7s-gpu/lib" \
  -Wl,-rpath-link,"$ROOTFS/opt/a7s-gpu/lib" \
  -Wl,-rpath-link,"$ROOTFS/usr/lib/aarch64-linux-gnu" \
  -lEGL -lGLESv2 -o "$OUTPUT" 2>&1 | tee "$OUT/build.log"
"$READELF" -h "$OUTPUT" | tee "$OUT/elf-header.txt" | grep -q 'Machine:.*AArch64'
"$READELF" -d "$OUTPUT" > "$OUT/dynamic.txt"
"$READELF" --version-info "$OUTPUT" > "$OUT/versions.txt"
if grep -Eq '\((RPATH|RUNPATH)\)' "$OUT/dynamic.txt"; then
  echo "unexpected runtime library path in executable" >&2
  exit 1
fi
{
  "$CC" --version | head -1
  echo "Runtime: private vendor EGL/GLES via a7s-gpu-run; no preload."
  sha256sum "$HERE/a7s-gpu-native-smoke.c"
  for H in EGL/egl.h EGL/eglext.h EGL/eglplatform.h GLES2/gl2.h GLES2/gl2platform.h KHR/khrplatform.h; do
    sha256sum "$HEADERS/$H"
  done
  sha256sum "$ROOTFS/opt/a7s-gpu/lib/libEGL.so.1" "$ROOTFS/opt/a7s-gpu/lib/libGLESv2.so.2"
} > "$OUT/build-inputs.txt"
(cd -- "$OUT" && sha256sum a7s-gpu-native-smoke > SHA256SUMS)
cat "$OUT/SHA256SUMS"
echo "Built $OUTPUT; host checks do not establish board rendering or display output."
