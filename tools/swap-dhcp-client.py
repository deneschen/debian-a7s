#!/usr/bin/env python3
"""Replace isc-dhcp-client with dhcpcd-base in the extracted master rootfs.

The rootfs is assembled with dpkg-deb -x and no maintainer scripts, so there
is no dpkg to remove a package.  This drops the files and dpkg metadata that
isc-dhcp-client owns, then extracts dhcpcd-base through
install-debs-into-rootfs.sh.  Rerunning after success changes nothing.
"""

import re
import subprocess
import sys
from pathlib import Path

WORKDIR = Path(__file__).resolve().parent.parent
ROOT = WORKDIR / "rootfs"
STATUS = ROOT / "var/lib/dpkg/status"
INFO = ROOT / "var/lib/dpkg/info"
OLD = "isc-dhcp-client"


def remove_old():
    stanzas = [s for s in STATUS.read_text().split("\n\n") if s.strip()]
    kept = [s for s in stanzas if re.search(r"^Package: (\S+)", s, re.M).group(1) != OLD]
    if len(kept) == len(stanzas):
        print("%s not in dpkg status" % OLD)
        return
    listing = INFO / (OLD + ".list")
    paths = listing.read_text().splitlines() if listing.exists() else []
    # Delete deepest paths first so emptied directories can go too; keep any
    # directory that still has content from other packages.
    for name in sorted(paths, key=len, reverse=True):
        target = ROOT / name.lstrip("/")
        if target.is_symlink() or target.is_file():
            target.unlink()
        elif target.is_dir():
            try:
                target.rmdir()
            except OSError:
                pass
    for meta in INFO.glob(OLD + ".*"):
        meta.unlink()
    STATUS.write_text("\n\n".join(kept) + "\n")
    print("removed %s (%d paths)" % (OLD, len(paths)))


def main():
    remove_old()
    subprocess.check_call(["bash", str(WORKDIR / "install-debs-into-rootfs.sh"), "dhcpcd-base"])
    status = STATUS.read_text()
    if re.search(r"^Package: %s$" % OLD, status, re.M) or not (ROOT / "usr/sbin/dhcpcd").is_file():
        sys.exit("swap incomplete")


if __name__ == "__main__":
    main()
