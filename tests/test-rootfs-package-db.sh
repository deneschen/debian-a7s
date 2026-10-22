#!/bin/bash
set -euo pipefail

ROOT=${1:-rootfs}
STATUS="$ROOT/var/lib/dpkg/status"
INFO="$ROOT/var/lib/dpkg/info"

[[ -f "$STATUS" ]] || { echo "missing dpkg status: $STATUS" >&2; exit 1; }
[[ -d "$INFO" ]] || { echo "missing dpkg info directory: $INFO" >&2; exit 1; }

python3 - "$STATUS" "$INFO" <<'PY'
import re
import sys
from pathlib import Path

status_path, info_path = map(Path, sys.argv[1:])
installed = []
for stanza in status_path.read_text(encoding="utf-8", errors="replace").split("\n\n"):
    if not stanza.strip():
        continue
    fields = dict(re.findall(r"^([A-Za-z0-9-]+): (.*)$", stanza, re.MULTILINE))
    if fields.get("Status") != "install ok installed":
        continue
    installed.append(fields)

if not installed:
    raise SystemExit("dpkg status has no installed packages")

for package in installed:
    name = package["Package"]
    version = package["Version"]
    control = info_path / f"{name}.control"
    listing = info_path / f"{name}.list"
    if not control.is_file():
        raise SystemExit(f"missing control metadata: {control}")
    if not listing.is_file() or not listing.stat().st_size:
        raise SystemExit(f"missing file list: {listing}")
    control_fields = dict(
        re.findall(r"^([A-Za-z0-9-]+): (.*)$", control.read_text(), re.MULTILINE)
    )
    if control_fields.get("Package") != name:
        raise SystemExit(f"control package mismatch: {control}")
    if control_fields.get("Version") != version:
        raise SystemExit(
            f"version mismatch for {name}: status={version} control={control_fields.get('Version')}"
        )
    lines = listing.read_text().splitlines()
    if not lines or lines[0] != "/.":
        raise SystemExit(f"file list does not start with /: {listing}")

print(f"dpkg package database checks passed: {len(installed)} installed packages")
PY

# This is the user-visible regression: dpkg-query must be able to resolve a
# package's files instead of reporting a missing .list file.
dpkg-query --admindir="$ROOT/var/lib/dpkg" -L libc6 >/dev/null

