#!/bin/bash
# Extract packages (plus their dependencies) from the local deb repo into the
# master rootfs, the same way the rootfs was originally assembled (no
# maintainer scripts are run, so the configure-rootfs.sh fixups still apply).
#
# Usage:
#   bash install-debs-into-rootfs.sh [package ...]     # default: python3
#
# Existing packages are left alone unless the repo has a newer version.
set -euo pipefail

WORKDIR=/home/denes/Allwinner/A7S/debian-a7s
R="$WORKDIR/rootfs"
APTDIR="$WORKDIR/apt-state"
KEYRING="$WORKDIR/tools/keyring/usr/share/keyrings/debian-archive-keyring.pgp"
POOL="$WORKDIR/local-repo/pool"
DPKG_METADATA="$WORKDIR/tools/sync-dpkg-metadata.py"

PKGS=("$@")
[ ${#PKGS[@]} -gt 0 ] || PKGS=(python3)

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
  -o "APT::Install-Recommends=false"
)

URIS="$(mktemp)"
trap 'rm -f "$URIS" "$URIS.files"' EXIT
"${APT[@]}" --print-uris install -y "${PKGS[@]}" >"$URIS"

grep -o 'pool/[^'"'"']*\.deb' "$URIS" | sed 's|.*/||' >"$URIS.files"
[ -s "$URIS.files" ] || { echo "no debs resolved for: ${PKGS[*]}" >&2; exit 1; }

python3 - "$R" "$POOL" "$URIS.files" <<'PY'
import os
import re
import subprocess
import sys

root, pool, listfile = sys.argv[1], sys.argv[2], sys.argv[3]
status_path = os.path.join(root, "var/lib/dpkg/status")

with open(status_path, encoding="utf-8", errors="replace") as fh:
    stanzas = fh.read().split("\n\n")
stanzas = [s for s in stanzas if s.strip()]


def find(name):
    for i, stanza in enumerate(stanzas):
        m = re.search(r"^Package: (\S+)", stanza, re.M)
        if m and m.group(1) == name:
            return i, stanza
    return None, None


with open(listfile) as fh:
    names = [line.strip() for line in fh if line.strip()]

changed = False
for name in names:
    path = os.path.join(pool, name)
    if not os.path.exists(path):
        sys.exit("missing from local repo: %s (run fetch-debs.sh)" % name)
    control = subprocess.check_output(
        ["dpkg-deb", "-f", path]).decode("utf-8", "replace")
    pkg = re.search(r"^Package: (\S+)", control, re.M).group(1)
    ver = re.search(r"^Version: (\S+)", control, re.M).group(1)
    index, stanza = find(pkg)
    current = None
    if stanza is not None:
        current = re.search(r"^Version: (\S+)", stanza, re.M).group(1)
        if subprocess.call(
                ["dpkg", "--compare-versions", current, "lt", ver]) != 0:
            print("keep    %-24s %s" % (pkg, current))
            continue
    action = "extract" if current is None else "upgrade"
    print("%-7s %-24s %s%s" % (
        action, pkg, ver, "" if current is None else " (was %s)" % current))
    subprocess.check_call(["dpkg-deb", "-x", path, root])
    entry = control.rstrip("\n") + "\nStatus: install ok installed"
    if index is None:
        stanzas.append(entry)
    else:
        stanzas[index] = entry
    changed = True

if changed:
    with open(status_path, "w", encoding="utf-8") as fh:
        fh.write("\n\n".join(stanzas) + "\n")
PY

python3 "$DPKG_METADATA" "$R" "$POOL"

echo "rootfs updated; rebuild the image with: bash $WORKDIR/build-image.sh"
