#!/usr/bin/env python3
"""Rebuild dpkg/info metadata for packages already recorded as installed."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

INFO_SUFFIXES = (
    "config",
    "conffiles",
    "control",
    "disappears",
    "list",
    "maintscript",
    "md5sums",
    "postinst",
    "postrm",
    "preinst",
    "prerm",
    "shlibs",
    "symbols",
    "templates",
    "triggers",
)


def field(stanza: str, name: str) -> str:
    match = re.search(rf"^{re.escape(name)}: (.*)$", stanza, re.MULTILINE)
    if not match:
        raise SystemExit(f"status entry has no {name}: {stanza.splitlines()[0]}")
    return match.group(1)


def deb_fields(path: Path) -> tuple[str, str, str]:
    output = subprocess.check_output(
        [
            "dpkg-deb",
            "--show",
            "--showformat=${Package}\\n${Version}\\n${Architecture}\\n",
            str(path),
        ],
        text=True,
    ).splitlines()
    if len(output) != 3:
        raise SystemExit(f"invalid package metadata: {path}")
    return tuple(output)  # type: ignore[return-value]


def package_files(path: Path) -> list[str]:
    """Return the paths dpkg would write to the package .list file."""
    process = subprocess.Popen(
        ["dpkg-deb", "--fsys-tarfile", str(path)], stdout=subprocess.PIPE
    )
    assert process.stdout is not None
    names: list[str] = []
    try:
        with tarfile.open(fileobj=process.stdout, mode="r|*") as archive:
            for member in archive:
                name = member.name
                if name in ("", ".", "./"):
                    name = "/."
                elif name.startswith("./"):
                    name = "/" + name[2:]
                elif not name.startswith("/"):
                    name = "/" + name
                names.append(name)
    finally:
        process.stdout.close()
    if process.wait() != 0:
        raise SystemExit(f"cannot read package payload: {path}")
    return list(dict.fromkeys(names))


def atomic_write(path: Path, content: str, mode: int = 0o644) -> None:
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            output.write(content)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def main() -> int:
    if len(sys.argv) != 3:
        print(f"usage: {sys.argv[0]} ROOTFS DEB_POOL", file=sys.stderr)
        return 2

    root = Path(sys.argv[1])
    pool = Path(sys.argv[2])
    status_path = root / "var/lib/dpkg/status"
    info = root / "var/lib/dpkg/info"
    if not status_path.is_file():
        raise SystemExit(f"missing dpkg status: {status_path}")
    if not pool.is_dir():
        raise SystemExit(f"missing package pool: {pool}")
    info.mkdir(parents=True, exist_ok=True)

    index: dict[tuple[str, str, str], Path] = {}
    for deb in sorted(pool.rglob("*.deb")):
        key = deb_fields(deb)
        if key in index:
            raise SystemExit(f"duplicate package metadata for {key}: {deb}")
        index[key] = deb

    installed: list[tuple[str, str, str, Path]] = []
    for stanza in status_path.read_text(encoding="utf-8", errors="replace").split(
        "\n\n"
    ):
        if not stanza.strip() or field(stanza, "Status") != "install ok installed":
            continue
        package = field(stanza, "Package")
        version = field(stanza, "Version")
        architecture = field(stanza, "Architecture")
        deb = index.get((package, version, architecture))
        if deb is None and architecture != "all":
            deb = index.get((package, version, "all"))
        if deb is None:
            raise SystemExit(
                f"no local .deb for installed package {package}={version}:{architecture}"
            )
        installed.append((package, version, architecture, deb))

    for package, version, _architecture, deb in installed:
        # Remove only this package's known metadata names.  A broad
        # ``package.*`` glob would also delete packages whose names extend it
        # (for example, ``python3`` vs ``python3.13-minimal``).
        for suffix in INFO_SUFFIXES:
            old = info / f"{package}.{suffix}"
            if old.is_file() or old.is_symlink():
                old.unlink()

        files = package_files(deb)
        if not files:
            raise SystemExit(f"package has no filesystem entries: {deb}")
        entries = "\n".join(files) + "\n"
        atomic_write(info / f"{package}.list", entries)

        with tempfile.TemporaryDirectory(prefix="dpkg-control-") as directory:
            subprocess.check_call(["dpkg-deb", "-e", str(deb), directory])
            control_dir = Path(directory)
            for source in sorted(control_dir.iterdir()):
                target_name = "control" if source.name == "control" else source.name
                target = info / f"{package}.{target_name}"
                if source.is_file():
                    shutil.copy2(source, target)
                elif source.is_symlink():
                    target.symlink_to(os.readlink(source))

    print(f"dpkg metadata synchronized: {len(installed)} installed packages")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
