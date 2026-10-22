# Private GBM/KMS Display Test

`dist/kmscube` is an ARM64 build of unmodified upstream kmscube. It is a real
EGL/GLES application: it renders a rotating cube, allocates GBM buffers, and
presents them through DRM/KMS. It does not install a desktop, validate video
decoding, or establish that an arbitrary X11/Wayland application will work.

The image installs it under `/opt/a7s-gpu/bin/kmscube`, with a command symlink in
`/usr/local/bin`. Always launch it through `a7s-gpu-run --backend gbm` so its
EGL/GLES/GBM dependencies resolve inside the private runtime. The launcher maps
the GBM backend to the vendor EGL platform name `drm`. There is no global
GLVND/GBM alias, loader configuration, or `LD_PRELOAD` change.

## On The Board

Use a freshly logged-in user with `video,render` membership. Stop any display
server or existing KMS test first: access to a device node does not by itself
grant DRM master. Select the connected display card and a mode reported by
that connector's EDID; do not assume `card0`, a connector ID, or a resolution
is stable across board configurations.

For example, on the tested A7S Type-C-to-HDMI connection, the display device is
`/dev/dri/card0` (`sunxi-drm`). The monitor's EDID native mode is `1440x900`,
while the vendor DTS `quirk-prefer-fhd` policy makes the kernel boot in
`1920x1080`; select the native mode explicitly for the sharpest picture. The
GPU's separate render node is not the KMS display card. After verifying those
values:

```bash
timeout --signal=INT --kill-after=5 60 \
  a7s-gpu-run --backend gbm -- kmscube -D /dev/dri/card0 -v 1440x900
```

In this upstream version `-v` selects the display mode; `-M` selects the shader
mode, not the monitor mode. `-c` selects a frame count. The program also exits
when stdin becomes readable. Do not send further serial-console commands while
it is running. For unattended serial tests, a silent pipe keeps stdin open:

```bash
sleep 65 | timeout --signal=INT --kill-after=5 60 \
  a7s-gpu-run --backend gbm -- kmscube -D /dev/dri/card0 -v 1440x900
```

The timeout limits the test duration; exit status 124 then means the time limit
was reached, not an automatic GPU failure. A GPU/driver hang can outlive a
userspace timeout. Check that no previous test retains DRM master before
retrying. This upstream demo does not restore all previous display state; use
the normal display service or explicitly restore the intended KMS state after
testing. Do not run the whole launcher with `sudo` merely to hide a permissions
or competing-master problem.

Acceptance requires all of: the expected PowerVR renderer, repeated successful
presentation without new kernel errors, and a person seeing the rotating cube
on the intended monitor. A frame counter, a nonzero CRTC framebuffer, link
training, or a hardware color-bar test alone does not prove visible application
output. Frame rates from this demo are smoke-test observations, not a sustained
GPU performance or desktop benchmark. Record mode, duration, output, and visual
confirmation separately.

## Artifact Provenance

`dist/kmscube.sha256` independently pins the executable and its provenance
files; the existing vendor-runtime archive and `dist/SHA256SUMS` are unchanged.
`dist/kmscube-manifest.json` records the exact executable hash, upstream source
archive and distribution source descriptor hashes, compiler, build inputs,
dynamic dependencies, and the limits of validation. `dist/kmscube-build.log`
contains the compile recipe and complete compiler diagnostics.
`dist/kmscube-COPYING` preserves upstream COPYING and the copyright/license
notices from the compiled sources and included headers. Install that notice
alongside the program's documentation when redistributing the executable.

The source is Ubuntu's unchanged upstream tarball, version
`0.0.0~git20210103`, whose SHA256 matches its distribution `.dsc` descriptor.
The descriptor's signature was not independently verified. This minimal build
does not compile GStreamer/video-decoder or PNG/texturator support. Header
packages were only extracted on the host, not installed on the board; no host
AMD64 libraries are linked into the ARM64 executable. Rebuilding uses the
existing ARM64 private runtime and records its library hashes. The exact
compiler invocation was repeated with the same inputs/paths and produced a
byte-identical executable; debug paths mean arbitrary directory layouts need
not yield identical bytes. This is a pinned prebuilt artifact, not an assertion
of a fully hermetic toolchain.

Host integrity check:

```bash
rtk proxy bash -lc 'cd debian-a7s/tools/gpu/dist && sha256sum -c kmscube.sha256'
```

The independent checksum is also checked during image configuration. Host
integrity and image installation do not replace a cold-boot display test of
the final image on the actual cable/monitor.
