#!/bin/bash
# Download all arm64 debs for a Debian trixie minbase+system rootfs,
# retrying through a flaky proxy, then build a local file:// repo.
set -euo pipefail

WORKDIR=/home/denes/Allwinner/A7S/debian-a7s
MIRROR=${MIRROR:-http://deb.debian.org/debian}
KEYRING="$WORKDIR/tools/keyring/usr/share/keyrings/debian-archive-keyring.pgp"
APTDIR="$WORKDIR/apt-state"
REPODIR="$WORKDIR/local-repo"
POOL="$REPODIR/pool"

rm -rf "$APTDIR"
mkdir -p "$APTDIR/etc/apt/apt.conf.d" "$APTDIR/etc/apt/preferences.d" \
  "$APTDIR/var/lib/apt/lists/partial" "$APTDIR/var/cache/apt/archives/partial" \
  "$APTDIR/var/lib/dpkg" "$POOL"
: >"$APTDIR/var/lib/dpkg/status"

cat >"$APTDIR/etc/apt/sources.list" <<EOF
deb [trusted=yes] $MIRROR trixie main
EOF

APT=(apt-get
  -o "Dir=$APTDIR"
  -o "Dir::State=$APTDIR/var/lib/apt"
  -o "Dir::State::status=$APTDIR/var/lib/dpkg/status"
  -o "Dir::Cache=$APTDIR/var/cache/apt"
  -o "Dir::Etc=$APTDIR/etc/apt"
  -o "Dir::Etc::sourcelist=$APTDIR/etc/apt/sources.list"
  -o "Dir::Etc::sourceparts=/dev/null"
  -o "Dir::Etc::trusted=$KEYRING"
  -o "APT::Architecture=arm64"
  -o "APT::Architectures=arm64"
  -o "Acquire::Retries=8"
  -o "Acquire::http::Timeout=60"
  -o "APT::Install-Recommends=false"
)

echo "=== apt update ==="
"${APT[@]}" update

PKGS=(
  apt
  systemd systemd-sysv
  udev kmod
  sudo openssh-server
  iproute2 iputils-ping
  # dhclient times leases on the wall clock; the NTP step after boot (no RTC
  # battery) then drops the address.  dhcpcd uses the monotonic clock.
  dhcpcd-base
  bluez iw rfkill wpasupplicant wireless-regdb
  ca-certificates vim-tiny less wget
  locales dbus ifupdown netbase procps nano
  adduser passwd login systemd-timesyncd
  # logind sessions: XDG_RUNTIME_DIR and the per-user systemd manager.
  libpam-systemd
  python3
  e2fsprogs cloud-guest-utils
  bash-completion
  # GPU (IMG PowerVR BXM) userspace: vendor EGL/GLES links against
  # DRM/XCB/X11, and renderer enumeration uses libdrm + libxshmfence.
  libdrm2 libx11-6 libx11-xcb1 libxcb1
  libxcb-dri2-0 libxcb-dri3-0 libxcb-present0 libxcb-randr0
  libxcb-shm0 libxcb-sync1 libxcb-xfixes0 libxshmfence1
  # Vulkan/OpenCL API loaders and probes for the PowerVR runtime ICDs.
  libvulkan1 vulkan-tools clinfo ocl-icd-libopencl1
  # Board diagnostics: audio playback/mixer, USB/PCIe inventory, Ethernet link.
  alsa-utils usbutils pciutils ethtool
)

echo "=== print-uris ==="
"${APT[@]}" --print-uris install -y "${PKGS[@]}" >"$WORKDIR/print-uris.txt"
python3 - <<'PY'
from pathlib import Path
out = []
for line in Path("/home/denes/Allwinner/A7S/debian-a7s/print-uris.txt").read_text().splitlines():
    if not line.startswith("'http"):
        continue
    url = line.split("'")[1]
    name = url.rsplit("/", 1)[-1]
    out.append(f"{url} {name}")
Path("/home/denes/Allwinner/A7S/debian-a7s/deb-urls.txt").write_text("\n".join(out) + "\n")
print(len(out), "debs")
PY

echo "=== download ==="
while read -r url filename; do
  [ -z "${url:-}" ] && continue
  dest="$POOL/$filename"
  if [ -s "$dest" ]; then
    echo "have $filename"
    continue
  fi
  echo "get $filename"
  curl -fL --retry 20 --retry-delay 2 --retry-all-errors -o "$dest.part" "$url"
  mv "$dest.part" "$dest"
done <"$WORKDIR/deb-urls.txt"

echo "=== scan packages ==="
(cd "$REPODIR" && dpkg-scanpackages -m pool /dev/null > Packages)
gzip -c "$REPODIR/Packages" >"$REPODIR/Packages.gz"
echo "local repo ready: $REPODIR"
du -sh "$POOL"
