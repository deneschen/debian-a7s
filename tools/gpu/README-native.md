# Native EGL/GLES2 Application Test

`a7s-gpu-native-smoke.c` is an ordinary native application directly linked
against `libEGL.so.1` and `libGLESv2.so.2`. It does not reproduce Python's
manual library loading, use `LD_PRELOAD`, or install global GPU settings.
It selects a PVR-bound EGL device (or surfaceless EGL when device enumeration
is unavailable), draws a triangle in four colors, and verifies every pixel.
It rejects software/non-PowerVR renderers and requires an open PVR render node.
PASS is printed only after EGL teardown succeeds. It does not present a frame
on a monitor, exercise every GLES feature, or provide a performance score.

## Header Provenance

The six unmodified Khronos EGL/GLES2/KHR headers are vendored under `include/`.
They come from Ubuntu's `libglvnd` source package version `1.7.0-3`. The three
binary packages below were downloaded and extracted into a temporary directory,
never installed. Their AMD64 library files are not used: the headers are
platform-neutral and all linked GPU libraries come from the existing ARM64
private runtime in the A7S rootfs.

Pinned package URLs (same pool path under the Ubuntu archive):

```text
https://archive.ubuntu.com/ubuntu/pool/main/libg/libglvnd/libegl-dev_1.7.0-3_amd64.deb
https://archive.ubuntu.com/ubuntu/pool/main/libg/libglvnd/libgl-dev_1.7.0-3_amd64.deb
https://archive.ubuntu.com/ubuntu/pool/main/libg/libglvnd/libgles-dev_1.7.0-3_amd64.deb
```

Verify these packages against `native-headers.sha256` before extracting them
with `dpkg-deb -x <package> <temporary-directory>` when refreshing provenance.
`include/SHA256SUMS` pins every copied header and license notice and is checked
by the build script. `include/COPYRIGHT.libglvnd` is the unmodified package
copyright file; `include/LICENSE.Apache-2.0` supplies the full Apache license.
The EGL headers and `GLES2/gl2platform.h` declare Apache-2.0; `GLES2/gl2.h`
declares MIT; `KHR/khrplatform.h` retains its complete permissive Khronos notice.
All header notices remain intact. No development libraries or platform-specific
GPU implementation are vendored. No network or global package installation is
needed for subsequent builds.

## Build And Run

```bash
rtk proxy bash debian-a7s/tools/gpu/build-native-smoke.sh \
  --rootfs debian-a7s/rootfs --out-dir /tmp/a7s-native-build
```

The script records compiler version, source/header/library hashes, ELF
dependencies and GLIBC version requirements. It uses the vendored headers by
default (`--headers` can select an explicitly prepared alternative directory).
It rejects a non-ARM64 output
or embedded RPATH/RUNPATH. `CROSS_COMPILE` defaults to `aarch64-linux-gnu-`.
The executable relies on the launcher's private environment, not a build-host
path. Dependencies are the matching private EGL/GLES runtime plus its existing
Debian dependencies and the target ARM64 libc/loader; inspect `dynamic.txt`
and `versions.txt` for the exact build.

On the board, as an ordinary freshly logged-in `video,render` user:

```bash
timeout 30 a7s-gpu-run --backend surfaceless -- a7s-gpu-native-smoke
timeout 30 a7s-gpu-run --backend surfaceless -- a7s-gpu-native-smoke \
  --width 640 --height 480 --seconds 10
```

Default size is 16x16; dimensions are limited to 1..4096 and duration to
0..3600 seconds. The four-color cycle runs at least once. Larger surfaces still
test correctness with synchronous full readback, not normal application FPS.
Use an external timeout because an EGL/driver call can block indefinitely.
The `--self-test` option tests C pixel/renderer helpers without creating an
EGL context; it does not validate GPU operation. Frame scanout, display mode,
EDID and physical monitor output require a separate KMS/GBM application test.
