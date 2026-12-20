# A733 PowerVR GPU bring-up

PowerVR BXM GPU support for the A7S `5.15.147-21-a733` kernel.
`debian-a7s/configure-rootfs.sh` now integrates the whole stack into the
image build (module, firmware, userspace, autoload, groups); the
board-side steps below remain useful for updating existing installations
without rebuilding the image.

## Matched components

- GPU: PowerVR B-Series BXM-4-64; BVNC `36.56.104.183`.
- Kernel driver and userspace: DDK `24.2@6603887`, release.
- Official userspace/firmware source:
  <https://github.com/radxa-pkg/allwinner-prebuilt/releases/download/1.4.10-2/xserver-xorg-img-bxm_1.21.1-2_arm64.deb>
- Original package SHA256:
  `c8e606db1abdea40a5b97f7905ea86901b50c5fe1b76a55356ab70dde3304c3a`.

Do not install the complete upstream package: it also replaces Xorg,
LightDM and global library-search settings. The runtime archive contains
only libraries and firmware, with no test code. Proprietary library
copies have their fixed `/usr/local/lib` RPATH converted to
`RUNPATH=$ORIGIN`; the manifest records both source and deployed hashes.
The original package is unchanged.

## Verified Board Result (2026-10-14)

Validated on a live Cubie A7S booted from SD (`/dev/mmcblk0p1`, kernel
`5.15.147-21-a733`, module vermagic matches):

- Module probe reads BVNC `36.56.104.183` from the hardware registers;
  firmware and shader binaries `rgx.{fw,sh}.36.56.104.183` load.
- `a7s-gpu-test` (16x16 GLES2 pbuffer, four-color full-pixel readback)
  passes as root and as `debian`; EGL selects `/dev/dri/renderD128` and
  reports `PowerVR B-Series BXM-4-64`, `OpenGL ES 3.2 build 24.2@6603887`.
- 300 s loop: 275,132 frames, every readback PASS, `Server Errors: 0`,
  `HWR Event Count: 0`; the pvrsrvkm IRQ line grew from 30 to 825,430
  during the run.
- Fresh reboot: `pvrsrvkm` autoloads (probe at ~5.5 s), `renderD128`
  exists, and the GLES2 test passes again; no MMC/ext4/I/O errors.
- GPU thermal zone stayed around 58-64 C during the 5-minute loop with
  the stock fan.

Deployment bundle: `dist/` contains the built module
(`pvrsrvkm.ko`, SHA256 `07c9420132ba735b9832af05627c1750c7dee153bd69d21c45ab0c78168568af`),
the runtime archive (`a733-gpu-runtime.tar.gz`, 31,172,029 bytes, SHA256
`06b93f0e745f80467d25ae9c92bfd10b55d19d1d15576b45e14f6d5097dbe5c7`),
one frozen snapshot of the test script, the manifests and `SHA256SUMS`.
Evidence logs stay on the board under `/home/debian/a7s-gpu-20261014/`.
Only the SD system has this add-on so far; the eMMC system does not.
Kernel/DTB/boot0/FIP are unchanged.

Display update (2026-10-15): the board kernel with the integrated GPU tools
drives Type-C DP to HDMI. `a7s-gpu-run --backend gbm -- kmscube` presents
through `/dev/dri/card0`, and the final kernel passes the PowerVR
native-smoke test. Vulkan, OpenCL and a desktop compositor remain
unvalidated, as does a cold first boot of the complete 2026-10-15 image.

Vulkan/OpenCL update (2026-12-19): the runtime already ships one IMG ICD
per API (`libVK_IMG.so.1`, `libPVROCL.so.1`). Registering them with the
system loaders (`libvulkan1`, `ocl-icd-libopencl1`) makes both work as a
normal user on the 2026-12-19 image:

- `/usr/share/vulkan/icd.d/img-bxm.json` points at
  `/opt/a7s-gpu/lib/libVK_IMG.so.1` with `api_version` `1.3.0` (the
  loader skips an ICD JSON without that field).
- `/etc/OpenCL/vendors/pvr.icd` contains `/opt/a7s-gpu/lib/libPVROCL.so.1`.
- `vulkaninfo` exits 0 and reports `PowerVR B-Series BXM-4-64 MC1`,
  API 1.3.277, driver 24.2@6603887. `clinfo` reports one platform
  `PowerVR`, OpenCL 3.0 EMBEDDED_PROFILE. A 1024-element float vector-add
  kernel builds and returns the expected sums.

## Build The Module

Run from the host with the prepared, matching kernel build tree:

```bash
K=/home/denes/Allwinner/A7S/linux-5.15.147-a7s
rtk make -C "$K/bsp/modules/gpu" build \
  ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- HOSTCC=gcc \
  BSP_TOP=bsp/ LOCALVERSION=-21-a733 \
  KERNEL_SRC_DIR="$K" KERNEL_OUT_DIR="$K" KERNELDIR="$K" \
  CONFIG_OS_TYPE=linux GPU_BUILD_TYPE=release MESA_EGL=1 \
  LICHEE_TOOLCHAIN_PATH=/usr \
  LICHEE_CROSS_COMPILER=aarch64-linux-gnu \
  KCFLAGS=-Wno-error=type-limits -j8
```

Output:
`bsp/modules/gpu/img-bxm/linux/rogue_km/binary_sunxi_linux_nulldrmws_release/target_aarch64/kbuild/pvrsrvkm.ko`.

The narrow warning override is for old kernel headers with GCC 15.
Two local DDK aggregate initializers use `{0}` instead of `{{0}}` to
retain full zero initialization without disabling missing-field warnings.
No firmware structures, bridge ABI, DTS or clock/voltage tables change.

Before installation, check ELF architecture, `modinfo` vermagic and
SHA256. Do not use the GPU wrapper's `modules_install` target: it moves
the build output rather than copying it.

## Board Layout

- `/lib/modules/5.15.147-21-a733/extra/pvrsrvkm.ko`
- `/lib/firmware/rgx.fw.36.56.104.183`
- `/lib/firmware/rgx.sh.36.56.104.183`
- `/opt/a7s-gpu/lib/`: private Mesa and proprietary libraries/symlinks
- `/opt/a7s-gpu/dri/pvr_dri.so`
- `/opt/a7s-gpu/a7s-gpu-test`
- `/usr/local/bin/a7s-gpu-test`: symlink to the test
- `/etc/modules-load.d/a7s-gpu.conf`: `pvrsrvkm`

The standard Debian EGL dependencies include `libdrm2`, `libx11-xcb1`,
`libxcb1`, `libxcb-dri2-0`, `libxcb-dri3-0`, `libxcb-randr0`,
`libxcb-xfixes0`, `libxcb-present0`, `libxcb-sync1` and `libxshmfence1`.
APT also resolves `libx11-6`, `libx11-data`, `libxau6`, `libxdmcp6` and
`libdrm-common`. Optional userspace APIs can require `libxcb-shm0`.
Review an APT simulation before installation; do not upgrade the kernel
or unrelated base packages for this test.

Use `install` to copy the module, run `depmod -a`, then `modprobe
pvrsrvkm`. Unpack `runtime/.` into `/opt/a7s-gpu/` and install the two
firmware files separately. Verify the supplied archive/file hashes
before copying anything. Add the ordinary user to `video,render` and
start a fresh login; existing shells do not gain new groups automatically.
Do not globally replace EGL/GLES/GBM or add a GLVND JSON pointing to the
vendor Mesa EGL implementation.

The vendor driver selects clock and voltage through its existing OPP
table. The bring-up does not manually change a regulator or OPP.

## Functional Verification

On the host, without GPU libraries:

```bash
rtk proxy python3 debian-a7s/tools/gpu/a7s-gpu-test --self-test
```

On the board, with a fresh ordinary-user login:

```bash
timeout 60 a7s-gpu-test
timeout 330 a7s-gpu-test --seconds 300
```

The test starts a fresh process with private library paths, chooses a
PVR-bound EGL device when supported, creates an offscreen GLES2 pbuffer,
compiles shaders, draws a fullscreen triangle in four colors, and checks
every RGBA8 pixel. It rejects software renderers, unbound/wrong DRM
devices and GPU library mappings outside the private prefix. PASS is
printed only after EGL teardown returns. A missing dependency, shader
error or wrong readback returns a nonzero exit code.

Use an external timeout: Python cannot interrupt a wedged C driver call.
The default surface is 16x16, so the duration option exercises repeated
submission/readback correctness, not peak fill rate or sustained full-load
thermal performance.

Additional evidence:

```bash
sudo cat /sys/kernel/debug/pvr/version
sudo cat /sys/kernel/debug/pvr/status
grep pvrsrvkm /proc/interrupts
cat /sys/class/devfreq/1800000.gpu/cur_freq
```

Require Driver/Firmware Status OK, no server errors or HWR increase,
growing GPU IRQ counts and no new PVR/MMU/storage errors in dmesg.
This GLES2 functional test does not certify all GLES 3.2 features,
Vulkan/OpenCL feature coverage, desktop acceleration, HDMI presentation
or long-duration high-load stability.

## Rollback And Image Integration

To disable autoload on the board without deleting the runtime, rename
`/etc/modules-load.d/a7s-gpu.conf` to a filename not ending in `.conf`,
then reboot when safe. Do not unload the module while a GPU client runs.
Firmware and private libraries need not affect non-GPU applications.

## Image Integration

`debian-a7s/configure-rootfs.sh` builds and installs the GPU stack on
every image build:

- `pvrsrvkm.ko` is built from `linux-5.15.147-a7s/bsp/modules/gpu`
  (release, `MESA_EGL=1`, `KCFLAGS=-Wno-error=type-limits`) and
  installed as `.../extra/pvrsrvkm.ko` before `depmod` runs, with a
  vermagic check against `5.15.147-21-a733`.
- The runtime archive is unpacked to `/opt/a7s-gpu/` and the two
  firmware files to `/lib/firmware/`; the test script is installed as
  `/opt/a7s-gpu/a7s-gpu-test` plus a `/usr/local/bin/a7s-gpu-test`
  symlink.
- `/etc/modules-load.d/a7s-gpu.conf` autoloads `pvrsrvkm`, and the
  `debian` user is added to the `video` and `render` groups.
- The Vulkan/OpenCL ICD files are written to `/usr/share/vulkan/icd.d/`
  and `/etc/OpenCL/vendors/`; `libvulkan1`, `vulkan-tools`, `clinfo` and
  `ocl-icd-libopencl1` are in `debian-a7s/fetch-debs.sh`.
- The EGL/XCB/DRM dependency packages are listed in
  `debian-a7s/fetch-debs.sh` and must be extracted into the rootfs with
  `install-debs-into-rootfs.sh`; the build fails with a clear message if
  they are missing.
- The image metadata test (`tests/test-rootfs-image-metadata.sh`) checks
  the module, firmware, userspace, autoload file and group membership.

The two GCC15 compatibility edits in the DDK sources must be present in
the kernel worktree (`{{0}}` to `{0}` in `rgxfwcmnctx.c` and
`rgxta3d.c`).
