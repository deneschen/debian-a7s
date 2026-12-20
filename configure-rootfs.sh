#!/bin/bash
set -euo pipefail
WORKDIR="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
A7S_ROOT="${A7S_ROOT:-$(cd "$WORKDIR/.." && pwd)}"
R="$WORKDIR/rootfs"
K="${A7S_KERNEL_DIR:-$A7S_ROOT/linux-5.15.147-a7s}"
OVERLAY="$WORKDIR/overlay"
DPKG_METADATA="$WORKDIR/tools/sync-dpkg-metadata.py"
AIC_FW="$WORKDIR/firmware/aic8800D80"
MODREL=5.15.147-21-a733
KERNEL_LOCALVERSION=-21-a733
KERNEL_MANIFEST="$WORKDIR/build/kernel-inputs.sha256"
GPU_MANIFEST="$WORKDIR/build/gpu-module.sha256"

ROOT_HASH='$6$Kv67mXwYXUa9jrBM$HtmmwOZY8JocqTY0N5xuWENEPFA8kXHbItPovt7mgTDuD5vMIPCUr3IBOpEPecTMffgaadIteVw9Kq49BvRFG/'
DEB_HASH='$6$cBG6tKuyfJA0U/pV$tc2jRdA34QvFrryN7lt5VVW1GxMI08ZSdn1Tpcr8.EdaDS.5RSa5lJtvtbrhqqbCbLlkZX.EQxTYZRnbjVkD6/'

cp -a "$R/usr/share/base-passwd/passwd.master" "$R/etc/passwd"
cp -a "$R/usr/share/base-passwd/group.master" "$R/etc/group"
# The base-passwd master keeps locked accounts as "*/!"; pam_unix then reads no
# shadow entry and rejects every password.  A normal install points all accounts
# at /etc/shadow instead.
sed -i 's/^\([^:]*\):[*!]:/\1:x:/' "$R/etc/passwd"

# extra users/groups needed by extracted packages
cat >>"$R/etc/passwd" <<'EOF'
messagebus:x:100:107::/nonexistent:/usr/sbin/nologin
sshd:x:101:65534::/run/sshd:/usr/sbin/nologin
systemd-network:x:102:103:systemd Network Management:/:/usr/sbin/nologin
systemd-timesync:x:103:104:systemd Time Synchronization:/:/usr/sbin/nologin
dhcpcd:x:104:65534:DHCP Client Daemon:/usr/lib/dhcpcd:/bin/false
debian:x:1000:1000:Debian User:/home/debian:/bin/bash
EOF
cat >>"$R/etc/group" <<'EOF'
messagebus:x:107:
systemd-journal:x:101:
systemd-network:x:103:
systemd-timesync:x:104:
input:x:104:
kvm:x:105:
render:x:106:
netdev:x:108:
ssh:x:109:
debian:x:1000:
EOF

# The desktop user needs the DRM device nodes: cardN is group video and
# renderD* is group render, so the GPU workload can run as a normal user.
sed -i 's/^video:\*:44:$/video:*:44:debian/' "$R/etc/group"
sed -i 's/^render:x:106:$/render:x:106:debian/' "$R/etc/group"
grep -q '^video:\*:44:debian$' "$R/etc/group"
grep -q '^render:x:106:debian$' "$R/etc/group"
# /dev/snd/* is group audio; the serial and SSH logins are not seat sessions,
# so logind's uaccess ACLs do not apply.  adm reads the journal and /var/log.
sed -i 's/^audio:\*:29:$/audio:*:29:debian/' "$R/etc/group"
sed -i 's/^adm:\*:4:$/adm:*:4:debian/' "$R/etc/group"
grep -q '^audio:\*:29:debian$' "$R/etc/group"
grep -q '^adm:\*:4:debian$' "$R/etc/group"

# shadow: root + debian with known passwords
{
  echo "root:${ROOT_HASH}:20000:0:99999:7:::"
  echo "daemon:*:20000:0:99999:7:::"
  echo "bin:*:20000:0:99999:7:::"
  echo "sys:*:20000:0:99999:7:::"
  echo "sync:*:20000:0:99999:7:::"
  echo "games:*:20000:0:99999:7:::"
  echo "man:*:20000:0:99999:7:::"
  echo "lp:*:20000:0:99999:7:::"
  echo "mail:*:20000:0:99999:7:::"
  echo "news:*:20000:0:99999:7:::"
  echo "uucp:*:20000:0:99999:7:::"
  echo "proxy:*:20000:0:99999:7:::"
  echo "www-data:*:20000:0:99999:7:::"
  echo "backup:*:20000:0:99999:7:::"
  echo "list:*:20000:0:99999:7:::"
  echo "irc:*:20000:0:99999:7:::"
  echo "_apt:*:20000:0:99999:7:::"
  echo "nobody:*:20000:0:99999:7:::"
  echo "messagebus:*:20000:0:99999:7:::"
  echo "sshd:*:20000:0:99999:7:::"
  echo "systemd-network:*:20000:0:99999:7:::"
  echo "systemd-timesync:*:20000:0:99999:7:::"
  echo "dhcpcd:*:20000:0:99999:7:::"
  echo "debian:${DEB_HASH}:20000:0:99999:7:::"
} >"$R/etc/shadow"
chmod 640 "$R/etc/shadow"
: >"$R/etc/gshadow"
chmod 640 "$R/etc/gshadow"

mkdir -p "$R/home/debian"
cp -a "$OVERLAY/etc/." "$R/etc/"
install -d "$R/extlinux"
cp -a "$OVERLAY/extlinux/extlinux.conf" "$R/extlinux/extlinux.conf"
echo "=== kernel artifacts ==="
bash "$WORKDIR/tools/install-kernel.sh" \
  --kernel "$K" --rootfs "$R" --manifest "$KERNEL_MANIFEST" \
  --release "$MODREL" --localversion "$KERNEL_LOCALVERSION"

# The A7S onboard combo device enumerates as AIC8800D80 USB (A69C:8D80).
# The BSP USB loader uses /lib/firmware/aic8800D80/ and then the running
# device re-enumerates for the Wi-Fi and Bluetooth drivers.  Keep this exact
# D80 set separate from the vendor archive's SDIO/PCIe and D80N variants.
test -d "$AIC_FW"
install -d "$R/lib/firmware/aic8800D80"
install -m 644 "$AIC_FW"/* "$R/lib/firmware/aic8800D80/"
for aic_fw in \
  aic_userconfig_8800d80.txt \
  fmacfw_8800d80_u02.bin \
  fmacfw_8800d80_h_u02.bin \
  fw_adid_8800d80_u02.bin \
  fw_patch_8800d80_u02.bin \
  fw_patch_8800d80_u02_ext0.bin \
  fw_patch_table_8800d80_u02.bin \
  lmacfw_rf_8800d80_u02.bin; do
  test -s "$R/lib/firmware/aic8800D80/$aic_fw"
done

# Match what dhclient did under ifupdown:
#  - clientid: MAC-based client ID, so the router keeps the same lease
#  - background: ifup returns at once; an unplugged eth0 otherwise waits 30 s
#    and logs "timed out" at error priority
#  - ipv4only: ifupdown only asked for IPv4 ("inet dhcp")
#  - noarp: dhclient never ran RFC 5227 conflict probing; dhcpcd's probe holds
#    every lease (renewals at boot included) for ~5 s before the route exists
test -f "$R/etc/dhcpcd.conf"
sed -i 's/^duid$/clientid/' "$R/etc/dhcpcd.conf"
for opt in background ipv4only noarp; do
  grep -qx "$opt" "$R/etc/dhcpcd.conf" || sed -i "/^clientid$/a $opt" "$R/etc/dhcpcd.conf"
done
for opt in clientid background ipv4only noarp; do
  grep -qx "$opt" "$R/etc/dhcpcd.conf"
done

# Package extraction does not run maintainer scripts, so enable BlueZ's
# daemon explicitly once the bluez package has been added to the rootfs.
if [[ -f "$R/usr/lib/systemd/system/bluetooth.service" ]]; then
  mkdir -p "$R/etc/systemd/system/bluetooth.target.wants"
  ln -sfn /usr/lib/systemd/system/bluetooth.service \
    "$R/etc/systemd/system/bluetooth.target.wants/bluetooth.service"
fi
if [[ -f "$R/etc/bluetooth/main.conf" ]]; then
  # Power the AIC8800D80 controller on as soon as it is found.  The adapter
  # name comes from /etc/machine-info PRETTY_HOSTNAME via the BlueZ hostname
  # plugin (A7S), independent of the static hostname.
  sed -i 's/^#\?AutoEnable=.*/AutoEnable=true/' "$R/etc/bluetooth/main.conf"
fi

# Package extraction does not run maintainer scripts, so recreate the two
# artifacts that later dpkg runs depend on:
#  - the /usr/bin/awk alternatives link mawk's postinst would create
#    (locales.config and other maintainer scripts call awk; without the link
#    dpkg aborts with "awk: not found" / exit status 127)
#  - /etc/ca-certificates.conf, normally generated by ca-certificates'
#    postinst (the update-ca-certificates trigger reads it)
mkdir -p "$R/etc/alternatives"
if [[ -x "$R/usr/bin/mawk" && ! -e "$R/usr/bin/awk" ]]; then
  ln -sfn /usr/bin/mawk "$R/etc/alternatives/awk"
  ln -sfn /etc/alternatives/awk "$R/usr/bin/awk"
fi
if [[ ! -e "$R/etc/ca-certificates.conf" && -d "$R/usr/share/ca-certificates/mozilla" ]]; then
  {
    printf '%s\n' \
      '# Generated during the debian-a7s image build: enable the Mozilla CA' \
      '# certificates shipped in /usr/share/ca-certificates.'
    (cd "$R/usr/share/ca-certificates/mozilla" &&
      find . -maxdepth 1 -name '*.crt' -printf 'mozilla/%f\n' | LC_ALL=C sort)
  } >"$R/etc/ca-certificates.conf"
fi

# Packages were extracted without dpkg, so rebuild the metadata that makes
# package queries and future upgrades work on the target.
echo "=== dpkg metadata ==="
python3 "$DPKG_METADATA" "$R" "$WORKDIR/local-repo/pool"
bash "$WORKDIR/tests/test-rootfs-package-db.sh" "$R"

# Install the current diagnostics, rather than retaining an old rootfs copy.
install -m 755 "$WORKDIR/tools/emmc-diagnostic/a7s-emmc-diagnose" \
  "$WORKDIR/tools/emmc-diagnostic/a7s-emmc-read-test" \
  "$WORKDIR/tools/emmc-diagnostic/a7s-emmc-regdiag" "$R/usr/local/bin/"
aarch64-linux-gnu-gcc -static -O2 -Wall -Wextra -Werror \
  "$WORKDIR/tools/emmc-diagnostic/read-pio.c" -o "$R/usr/local/bin/a7s-read-pio"

# Grow the root partition and filesystem after flashing the 4 GiB image to a
# larger eMMC/SD card (online growpart + resize2fs, no reboot needed).
install -m 755 "$WORKDIR/tools/system/a7s-expand-rootfs" "$R/usr/local/bin/"
install -d "$R/usr/local/sbin" "$R/usr/lib/systemd/system" \
  "$R/etc/systemd/system/multi-user.target.wants" "$R/etc/profile.d"
install -m 755 "$WORKDIR/tools/system/a7s-firstboot" "$R/usr/local/sbin/"
install -m 644 "$WORKDIR/tools/system/a7s-firstboot.service" "$R/usr/lib/systemd/system/"
ln -sfn /usr/lib/systemd/system/a7s-firstboot.service \
  "$R/etc/systemd/system/multi-user.target.wants/a7s-firstboot.service"
install -m 755 "$WORKDIR/tools/system/a7s-health" "$R/usr/local/bin/"
install -m 755 "$WORKDIR/tools/system/a7s-flash" \
  "$WORKDIR/tools/system/a7s-health-history" \
  "$WORKDIR/tools/system/a7s-backup" "$R/usr/local/sbin/"
install -m 644 "$WORKDIR/tools/system/a7s-health-history.service" \
  "$WORKDIR/tools/system/a7s-health-history.timer" \
  "$R/usr/lib/systemd/system/"
install -d "$R/etc/systemd/system/timers.target.wants"
ln -sfn /usr/lib/systemd/system/a7s-health-history.timer \
  "$R/etc/systemd/system/timers.target.wants/a7s-health-history.timer"
# Closed-loop board acceptance check (see tools/a7s-verify.sh).
install -m 755 "$WORKDIR/tools/a7s-verify.sh" "$R/usr/local/bin/a7s-verify"

# PWM fan control (see tools/system/a7s-fan and README-fan.md).  The tool
# uses the pwm-fan hwmon attributes pwm1 (manual duty cycle) and
# pwm1_enable (2 = thermal governor), which need the patched pwm-fan driver.
install -m 755 "$WORKDIR/tools/system/a7s-fan" "$R/usr/local/sbin/"

# Hand the DRAM training result of this boot back to boot0 (see
# boot0-A7S/src/dram_cache_a733.c).  The record lives in two raw sectors
# outside the root partition, so it survives a root filesystem reflash and
# is invalidated by a checksum whenever the boot0 parameters change.
install -m 755 "$WORKDIR/tools/system/a7s-dram-cache" "$R/usr/local/sbin/"
install -m 644 "$WORKDIR/tools/system/a7s-dram-cache.service" \
  "$R/usr/lib/systemd/system/a7s-dram-cache.service"
ln -sfn /usr/lib/systemd/system/a7s-dram-cache.service \
  "$R/etc/systemd/system/multi-user.target.wants/a7s-dram-cache.service"

# The DRM driver exposes fb0, but no framebuffer console is bound.  Paint the
# boot animation from udev as soon as fb0 appears, without adding a target
# dependency that would make boot wait for the animation to finish.
install -d "$R/etc/udev/rules.d" "$R/usr/lib/systemd/system-shutdown"
aarch64-linux-gnu-gcc -static -O2 -s -Wall -Wextra -Werror -std=gnu11 \
  -o "$R/usr/local/bin/a7s-boot-splash" \
  "$WORKDIR/tools/system/a7s-boot-splash.c" -lm
chmod 755 "$R/usr/local/bin/a7s-boot-splash"
install -m 644 "$WORKDIR/tools/system/a7s-boot-splash.service" \
  "$R/usr/lib/systemd/system/a7s-boot-splash.service"
ln -sfn /usr/lib/systemd/system/a7s-boot-splash.service \
  "$R/etc/systemd/system/multi-user.target.wants/a7s-boot-splash.service"
install -m 644 "$WORKDIR/tools/system/a7s-boot-splash.rules" \
  "$R/etc/udev/rules.d/90-a7s-boot-splash.rules"
install -m 755 "$WORKDIR/tools/system/a7s-boot-splash-shutdown" \
  "$R/usr/lib/systemd/system-shutdown/a7s-boot-splash-shutdown"
chmod 644 "$R/etc/profile.d/a7s-health.sh"

# alsa-utils 1.2.14-1 declares the restore label twice as "alsa_restore_go",
# so udev drops both GOTO="alsa_restore_std" lines with a warning on every
# boot.  Override the rule with the second label renamed, while the packaged
# file still has the typo.
ALSA_RULES=usr/lib/udev/rules.d/90-alsa-restore.rules
rm -f "$R/etc/udev/rules.d/90-alsa-restore.rules"
if [[ $(grep -c '^LABEL="alsa_restore_go"$' "$R/$ALSA_RULES") == 2 ]] &&
   ! grep -q '^LABEL="alsa_restore_std"$' "$R/$ALSA_RULES"; then
  awk '/^LABEL="alsa_restore_go"$/ && ++n == 2 { print "LABEL=\"alsa_restore_std\""; next } { print }' \
    "$R/$ALSA_RULES" >"$R/etc/udev/rules.d/90-alsa-restore.rules"
  chmod 644 "$R/etc/udev/rules.d/90-alsa-restore.rules"
fi
# A733 NPU (Vivante VIP9000 / VIPLite v2.0) userspace from Radxa's ai-sdk.
# Remove the temporary library/module/kernel comparison payloads.
rm -rf "$R/usr/lib/a7s-npu-sets" "$R/usr/lib/a7s-npu/mod" \
  "$R/usr/share/a7s-vendor-kernel" "$R/lib/modules/5.15.147-18-a733" \
  "$R/usr/share/a7s-npu/models"
install -d "$R/usr/lib/a7s-npu" "$R/usr/share/a7s-npu"
install -m 644 "$WORKDIR/tools/npu/sets/gnu-release/libNBGlinker.so" \
  "$WORKDIR/tools/npu/sets/gnu-release/libVIPhal.so" "$R/usr/lib/a7s-npu/"
rm -f "$R/usr/local/bin/a7s-npu-"* "$R/usr/local/bin/a7s-kernel-vendor"
install -m 755 "$WORKDIR/tools/npu/bin/vpm_run" \
  "$WORKDIR/tools/npu/bin/a7s-npu-test" \
  "$WORKDIR/tools/npu/bin/a7s-npu-snapshot" "$R/usr/local/bin/"
install -m 644 "$WORKDIR/tools/npu/share/network_binary.nb" \
  "$WORKDIR/tools/npu/share/input_0.dat" \
  "$WORKDIR/tools/npu/share/sample.txt" \
  "$WORKDIR/tools/npu/share/readme.txt" "$R/usr/share/a7s-npu/"
echo 'export LD_LIBRARY_PATH=/usr/lib/a7s-npu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}' \
  > "$R/etc/profile.d/a7s-npu.sh"
chmod 644 "$R/etc/profile.d/a7s-npu.sh"
# vpm_run's DT_RUNPATH only covers its direct dependency libNBGlinker.so;
# libVIPhal.so is a second-level dependency, so link both into the default
# loader search dir (sudo drops LD_LIBRARY_PATH, profile.d does not apply).
ln -sf ../a7s-npu/libNBGlinker.so "$R/usr/lib/aarch64-linux-gnu/libNBGlinker.so"
ln -sf ../a7s-npu/libVIPhal.so "$R/usr/lib/aarch64-linux-gnu/libVIPhal.so"
echo '/usr/lib/a7s-npu' > "$R/etc/ld.so.conf.d/a7s-npu.conf"

# A733 GPU (IMG PowerVR BXM-4-64, DDK 24.2@6603887): userspace runtime and
# firmware from the matching official Radxa prebuilt.  Everything is kept
# under the private prefix /opt/a7s-gpu so it cannot shadow the system
# GL/EGL libraries; see tools/gpu/README.md for provenance and hashes.
echo "=== GPU userspace ==="
GPU_RUNTIME="$WORKDIR/tools/gpu/dist/a733-gpu-runtime.tar.gz"
test -s "$GPU_RUNTIME"
rm -rf "$R/opt/a7s-gpu"
install -d "$R/opt/a7s-gpu" "$R/lib/firmware" "$R/usr/local/bin" \
  "$R/etc/modules-load.d"
tar -xzf "$GPU_RUNTIME" -C "$R/opt/a7s-gpu" --strip-components=1 runtime
tar -xzf "$GPU_RUNTIME" -C "$R/lib/firmware" --strip-components=1 firmware
install -m 755 "$WORKDIR/tools/gpu/a7s-gpu-test" "$R/opt/a7s-gpu/a7s-gpu-test"
ln -sfn /opt/a7s-gpu/a7s-gpu-test "$R/usr/local/bin/a7s-gpu-test"
install -m 755 "$WORKDIR/tools/gpu/a7s-gpu-run" "$R/usr/local/bin/"
(
  cd "$WORKDIR/tools/gpu/dist"
  sha256sum -c kmscube.sha256
)
install -d "$R/opt/a7s-gpu/bin" "$R/usr/share/doc/a7s-gpu"
install -m 755 "$WORKDIR/tools/gpu/dist/kmscube" "$R/opt/a7s-gpu/bin/"
ln -sfn /opt/a7s-gpu/bin/kmscube "$R/usr/local/bin/kmscube"
install -m 644 "$WORKDIR/tools/gpu/dist/kmscube-COPYING" \
  "$WORKDIR/tools/gpu/dist/kmscube-manifest.json" "$R/usr/share/doc/a7s-gpu/"
printf '%s\n' pvrsrvkm >"$R/etc/modules-load.d/a7s-gpu.conf"
# Vulkan and OpenCL: the runtime ships one IMG ICD per API.  Register both
# with the system loaders (libvulkan1, ocl-icd-libopencl1).  The Vulkan
# loader skips an ICD JSON that has no api_version field.
install -d "$R/usr/share/vulkan/icd.d" "$R/etc/OpenCL/vendors"
cat >"$R/usr/share/vulkan/icd.d/img-bxm.json" <<'EOF'
{
    "file_format_version": "1.0.0",
    "ICD": {
        "library_path": "/opt/a7s-gpu/lib/libVK_IMG.so.1",
        "api_version": "1.3.0"
    }
}
EOF
echo /opt/a7s-gpu/lib/libPVROCL.so.1 >"$R/etc/OpenCL/vendors/pvr.icd"
# The umask may give group write; keep the loader configs world-readable only.
chmod 0644 "$R/usr/share/vulkan/icd.d/img-bxm.json" \
  "$R/etc/OpenCL/vendors/pvr.icd"
test -s "$R/opt/a7s-gpu/dri/pvr_dri.so"
test -e "$R/opt/a7s-gpu/lib/libEGL.so.1"
test -e "$R/opt/a7s-gpu/lib/libVK_IMG.so.1"
test -e "$R/opt/a7s-gpu/lib/libPVROCL.so.1"
test -s "$R/lib/firmware/rgx.fw.36.56.104.183"
test -s "$R/lib/firmware/rgx.sh.36.56.104.183"
# The vendor EGL library links against DRM/XCB/X11; these packages must be
# extracted into the rootfs first:
#   bash fetch-debs.sh
#   bash install-debs-into-rootfs.sh libdrm2 libx11-6 libx11-xcb1 libxcb1 \
#     libxcb-dri2-0 libxcb-dri3-0 libxcb-present0 libxcb-randr0 libxcb-shm0 \
#     libxcb-sync1 libxcb-xfixes0 libxshmfence1 \
#     libvulkan1 vulkan-tools clinfo ocl-icd-libopencl1
for soname in libdrm.so.2 libxcb.so.1 libX11.so.6 libX11-xcb.so.1 \
  libxshmfence.so.1 libvulkan.so.1 libOpenCL.so.1; do
  test -e "$R/usr/lib/aarch64-linux-gnu/$soname" || {
    echo "missing GPU runtime dependency: $soname (see comment above)" >&2
    exit 1
  }
done

# Build the ordinary ELF test as well as the ctypes smoke test.  Vendored
# Khronos headers make this offline and keep stale test binaries out of images.
GPU_TEST_BUILD=$(mktemp -d)
trap 'rm -rf "$GPU_TEST_BUILD"' EXIT
bash "$WORKDIR/tools/gpu/build-native-smoke.sh" --rootfs "$R" --out-dir "$GPU_TEST_BUILD"
install -m 755 "$GPU_TEST_BUILD/a7s-gpu-native-smoke" "$R/opt/a7s-gpu/"
ln -sfn /opt/a7s-gpu/a7s-gpu-native-smoke "$R/usr/local/bin/a7s-gpu-native-smoke"
install -d "$R/usr/share/doc/a7s-experience"
install -m 644 "$WORKDIR/tools/system/README-firstboot.md" \
  "$WORKDIR/tools/system/README-flash.md" \
  "$WORKDIR/tools/system/README-health-backup.md" \
  "$WORKDIR/tools/system/README-fan.md" \
  "$WORKDIR/tools/gpu/README-native.md" "$WORKDIR/tools/gpu/README-kmscube.md" \
  "$R/usr/share/doc/a7s-experience/"
rm -rf "$GPU_TEST_BUILD"
trap - EXIT

# The rootfs is assembled by extracting packages, so package postinst scripts
# have not created Debian's shared PAM stacks. Generate them with the target
# pam-auth-update and keep its debconf database inside the target rootfs.
echo "=== PAM configuration ==="
test -x "$R/usr/sbin/pam-auth-update"
DEBIAN_FRONTEND=noninteractive \
DEBCONF_DB_REPLACE="File{filename:$R/var/cache/debconf/config.dat}" \
  "$R/usr/sbin/pam-auth-update" --root "$R" --package --force
for pam_file in common-auth common-account common-session \
  common-session-noninteractive common-password; do
  test -s "$R/etc/pam.d/$pam_file"
done

# ssh
mkdir -p "$R/etc/ssh" "$R/run/sshd" \
  "$R/etc/systemd/system/ssh.service.d"
# openssh-server ships the stock sshd_config under /usr/share/openssh and its
# postinst normally copies it into /etc/ssh.  Use it as the base whenever the
# /etc file is missing or is the minimal fallback written by earlier builds
# (the fallback has no "Include /etc/ssh/sshd_config.d/*.conf" line).
if [ -f "$R/usr/share/openssh/sshd_config" ] &&
   { [ ! -f "$R/etc/ssh/sshd_config" ] || ! grep -q '^Include ' "$R/etc/ssh/sshd_config"; }; then
  install -m 644 "$R/usr/share/openssh/sshd_config" "$R/etc/ssh/sshd_config"
fi
if [ ! -f "$R/etc/ssh/sshd_config" ]; then
  printf '%s\n' 'PermitRootLogin yes' 'PasswordAuthentication yes' 'UsePAM yes' \
    'Subsystem sftp /usr/lib/openssh/sftp-server' >"$R/etc/ssh/sshd_config"
fi
sed -i 's/^#\?PermitRootLogin .*/PermitRootLogin yes/' "$R/etc/ssh/sshd_config"
sed -i 's/^#\?PasswordAuthentication .*/PasswordAuthentication yes/' "$R/etc/ssh/sshd_config"
sed -i 's/^#\?UsePAM .*/UsePAM yes/' "$R/etc/ssh/sshd_config"
cat >"$R/etc/systemd/system/ssh.service.d/host-keys.conf" <<'EOF'
[Service]
ExecStartPre=
ExecStartPre=/usr/bin/ssh-keygen -A
ExecStartPre=/usr/sbin/sshd -t
EOF

# serial console + ssh + timesync
mkdir -p "$R/etc/systemd/system/getty.target.wants" \
  "$R/etc/systemd/system/multi-user.target.wants" \
  "$R/etc/systemd/system/sysinit.target.wants"
rm -f "$R/etc/systemd/system/getty.target.wants/serial-getty@ttyS0.service"
ln -sfn /usr/lib/systemd/system/serial-getty@.service \
  "$R/etc/systemd/system/getty.target.wants/serial-getty@ttyAS0.service"
if [ -f "$R/usr/lib/systemd/system/ssh.service" ]; then
  ln -sfn /usr/lib/systemd/system/ssh.service \
    "$R/etc/systemd/system/multi-user.target.wants/ssh.service"
fi
if [ -f "$R/usr/lib/systemd/system/systemd-timesyncd.service" ]; then
  ln -sfn /usr/lib/systemd/system/systemd-timesyncd.service \
    "$R/etc/systemd/system/sysinit.target.wants/systemd-timesyncd.service"
fi

# No battery-backed RTC: systemd-timesyncd restores the clock from the mtime
# of /var/lib/systemd/timesync/clock at boot (otherwise it only advances to
# its compiled-in build time).  Bake the image build time so a freshly
# flashed board starts with a sane clock - apt's sqv backend rejects Debian
# repository signatures that are newer than the system time ("Not live
# until ...", reported as "repository is not signed").
install -d -m 0755 "$R/var/lib/systemd/timesync"
touch "$R/var/lib/systemd/timesync/clock"
chmod 0644 "$R/var/lib/systemd/timesync/clock"

# sudoers for debian
mkdir -p "$R/etc/sudoers.d"
rm -f "$R/etc/sudoers.d/debian"
printf '%s\n' 'debian ALL=(ALL:ALL) ALL' >"$R/etc/sudoers.d/debian"
chmod 440 "$R/etc/sudoers.d/debian"

# locale
echo 'en_US.UTF-8 UTF-8' >"$R/etc/locale.gen"
# trixie's systemd tmpfiles (debian.conf: L+ /etc/default/locale) replaces
# /etc/default/locale with a link to ../locale.conf at boot, so the locale
# must live in /etc/locale.conf.  pam_env also reads /etc/environment.
echo 'LANG=C.UTF-8' >"$R/etc/locale.conf"
chmod 644 "$R/etc/locale.conf"
rm -f "$R/etc/default/locale"
ln -sfn ../locale.conf "$R/etc/default/locale"
[ -e "$R/etc/environment" ] || : >"$R/etc/environment"
chmod 644 "$R/etc/environment"

# cfg80211 verifies regulatory.db against the compiled-in upstream (sforshee)
# key; the -debian copy is signed with Debian's key and is rejected as
# "malformed or signature is missing/invalid".  update-alternatives normally
# picks this, but package extraction does not run maintainer scripts.
for regdb in regulatory.db regulatory.db.p7s; do
  test -s "$R/usr/lib/firmware/$regdb-upstream"
  ln -sfn "$regdb-upstream" "$R/usr/lib/firmware/$regdb"
done

# Persistent journal so the previous boot's log survives a reboot/crash.
install -d -m 0755 "$R/etc/systemd/journald.conf.d"
printf '%s\n' '[Journal]' 'Storage=persistent' 'SystemMaxUse=64M' \
  >"$R/etc/systemd/journald.conf.d/a7s.conf"
install -d -m 2755 "$R/var/log/journal"

# Weekly TRIM for the SD/eMMC root filesystem.
mkdir -p "$R/etc/systemd/system/timers.target.wants"
ln -sfn /usr/lib/systemd/system/fstrim.timer \
  "$R/etc/systemd/system/timers.target.wants/fstrim.timer"

# AIC8800 vendor drivers default to verbose logging (~400 dmesg lines/boot);
# keep errors only.  Raise at runtime via /sys/module/*/parameters.
install -d -m 0755 "$R/etc/modprobe.d"
printf '%s\n' 'options aic_load_fw aicwf_dbg_level=1' \
  'options aic8800_fdrv aicwf_dbg_level=1' >"$R/etc/modprobe.d/a7s-aic8800.conf"

# Unprivileged ICMP sockets: iputils ping has no setuid/file capability here
# (linux-sysctl-defaults is not installed), so plain `ping` failed for users.
install -d -m 0755 "$R/etc/sysctl.d"
printf '%s\n' 'net.ipv4.ping_group_range = 0 2147483647' \
  >"$R/etc/sysctl.d/50-a7s-ping.conf"

# timezone: Asia/Shanghai so `date` and the serial logs show local time
# (CST, UTC+8) instead of UTC.  The kernel clock itself stays UTC.
ln -sfn /usr/share/zoneinfo/Asia/Shanghai "$R/etc/localtime"
printf '%s\n' 'Asia/Shanghai' >"$R/etc/timezone"

# shell: package extraction left /etc/profile missing, so /etc/profile.d/*
# (bash-completion, a7s-npu.sh, ...) was never sourced for login shells, and
# Debian's /etc/bash.bashrc ships the bash-completion hook commented out.
if [ ! -e "$R/etc/profile" ]; then
  cat >"$R/etc/profile" <<'EOF'
# /etc/profile: system-wide .profile file for the Bourne shell (sh(1))
# and compatible shells (bash(1), ksh(1), ash(1), ...).

if [ "${PS1-}" ]; then
  if [ "${BASH-}" ] && [ "${BASH}" != "/bin/sh" ]; then
    if [ -r /etc/bash.bashrc ]; then
      . /etc/bash.bashrc
    fi
  elif [ "$(id -u)" -eq 0 ]; then
    PS1='# '
  else
    PS1='$ '
  fi
fi

if [ "$(id -u)" -eq 0 ]; then
  PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
else
  PATH=/usr/local/bin:/usr/bin:/bin:/usr/local/games:/usr/games
fi
export PATH

if [ -d /etc/profile.d ]; then
  for i in /etc/profile.d/*.sh; do
    if [ -r "$i" ]; then
      . "$i"
    fi
  done
  unset i
fi
EOF
fi
if [ -f "$R/etc/bash.bashrc" ]; then
  # Keep the title commented, including staging trees damaged by the old rule.
  sed -i \
    -e 's/^enable bash completion in interactive shells$/# enable bash completion in interactive shells/' \
    -e '/^# enable bash completion in interactive shells$/,/^#\{0,1\}fi$/ {
      /^# enable bash completion in interactive shells$/! s/^# \{0,1\}//
    }' \
    "$R/etc/bash.bashrc"
fi

# resolv + machine-id
echo 'nameserver 1.1.1.1' >"$R/etc/resolv.conf"
: >"$R/etc/machine-id"
rm -f "$R/var/lib/dbus/machine-id"
ln -sfn /etc/machine-id "$R/var/lib/dbus/machine-id" 2>/dev/null || true

# util-linux mount helpers expect the standard mtab link, and systemd's API
# filesystem mount units require these mount points to exist in the image.
ln -sfn /proc/mounts "$R/etc/mtab"
mkdir -p "$R/dev/hugepages" "$R/dev/mqueue" \
  "$R/sys/kernel/debug" "$R/sys/kernel/tracing" "$R/sys/kernel/config" \
  "$R/run/lock" "$R/tmp"

# host CA bundle so apt/wget work before first-boot update-ca-certificates
if [ -f /etc/ssl/certs/ca-certificates.crt ]; then
  mkdir -p "$R/etc/ssl/certs"
  cp -a /etc/ssl/certs/ca-certificates.crt "$R/etc/ssl/certs/ca-certificates.crt"
fi

# systemd default.target
mkdir -p "$R/etc/systemd/system"
ln -sfn /usr/lib/systemd/system/multi-user.target "$R/etc/systemd/system/default.target"

# nologin helper
mkdir -p "$R/usr/sbin"
if [ ! -e "$R/usr/sbin/nologin" ]; then
  printf '#!/bin/sh\necho "This account is currently not available."\nexit 1\n' >"$R/usr/sbin/nologin"
  chmod 755 "$R/usr/sbin/nologin"
fi

# install-kernel.sh built and installed the modules tree above.  Only the
# standalone GPU module remains.
MODDIR="$R/lib/modules/$MODREL"
test -d "$MODDIR"

# GPU kernel module (IMG PowerVR BXM, DDK 24.2@6603887).  The DDK is a
# standalone build tree under bsp/modules/gpu, not an obj-m Kbuild target, so
# the kernel's modules_install does not cover it.  Build it off the same
# kernel tree and install it before depmod runs.  The two {0} initializers in
# the DDK are GCC 15 compatibility edits (same all-zero semantics); the build
# downgrades only the harmless -Wtype-limits warnings coming from the old
# 5.15 headers.
echo "=== GPU kernel module (pvrsrvkm) ==="
make -C "$K/bsp/modules/gpu" build \
  ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- HOSTCC=gcc \
  BSP_TOP=bsp/ LOCALVERSION=-21-a733 \
  KERNEL_SRC_DIR="$K" KERNEL_OUT_DIR="$K" KERNELDIR="$K" \
  CONFIG_OS_TYPE=linux GPU_BUILD_TYPE=release MESA_EGL=1 \
  LICHEE_TOOLCHAIN_PATH=/usr LICHEE_CROSS_COMPILER=aarch64-linux-gnu \
  KCFLAGS=-Wno-error=type-limits -j"$(nproc)"
GPU_KO="$K/bsp/modules/gpu/img-bxm/linux/rogue_km/binary_sunxi_linux_nulldrmws_release/target_aarch64/kbuild/pvrsrvkm.ko"
test -s "$GPU_KO"
install -D -m 644 "$GPU_KO" "$MODDIR/extra/pvrsrvkm.ko"
bash "$WORKDIR/tools/write-gpu-manifest.sh" \
  --source "$GPU_KO" \
  --installed "$MODDIR/extra/pvrsrvkm.ko" \
  --manifest "$GPU_MANIFEST" \
  --release "$MODREL"

depmod -a -b "$R" "$MODREL"
test -s "$MODDIR/modules.dep"
test -s "$MODDIR/modules.alias"
grep -q '^extra/pvrsrvkm\.ko:' "$MODDIR/modules.dep"
VIPCORE="$MODDIR/kernel/bsp/drivers/npu/aw_nna_vip/vip2/vipcore.ko.xz"
test -s "$VIPCORE"
cmp <(xz -dc "$VIPCORE") "$K/bsp/drivers/npu/aw_nna_vip/vip2/vipcore.ko"

echo "=== rootfs size ==="
du -sh "$R"
test -x "$R/usr/bin/bash"
test -e "$R/usr/lib/systemd/systemd"
test -f "$R/extlinux/Image"
test -d "$MODDIR"
echo configure-ok
