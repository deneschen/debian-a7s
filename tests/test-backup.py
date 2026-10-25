#!/usr/bin/env python3
"""Exercise bounded backup creation, verification, and safe restore."""

import io
import hashlib
import json
import os
from pathlib import Path
import runpy
import tarfile
import tempfile
import unittest
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / "tools/system/a7s-backup"
BACKUP = runpy.run_path(str(SCRIPT), run_name="a7s_backup_test")


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="a7s-backup-test-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "source"
        self.work = Path(self.temporary.name) / "work"
        self.work.mkdir()
        self.root.mkdir()
        self.put("home/debian/notes.txt", "keep this\n")
        self.put("etc/a7s/firstboot.json", '{"version":1,"hostname":"a7s"}\n')
        self.put("etc/network/interfaces", "auto lo\n")
        (self.root / "home/debian/link").symlink_to("notes.txt")
        os.mkfifo(self.root / "home/debian/pipe")
        self.archive = self.work / "backup.tar.gz"

    def put(self, name, value):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value, encoding="utf-8")

    def create(self):
        return BACKUP["create_backup"](
            self.archive,
            self.root,
            enforce_other_device=False,
        )

    def test_create_verify_and_restore(self):
        digest = self.create()
        self.assertEqual(len(digest), 64)
        self.assertEqual(oct(self.archive.stat().st_mode & 0o777), "0o600")
        manifest = BACKUP["inspect_archive"](self.archive)
        paths = {entry["path"] for entry in manifest["entries"]}
        self.assertIn("root/home/debian/notes.txt", paths)
        self.assertIn("root/etc/a7s/firstboot.json", paths)
        reasons = {entry["path"]: entry["reason"] for entry in manifest["omitted"]}
        self.assertEqual(reasons[str(self.root / "home/debian/link")], "symlink")
        self.assertEqual(reasons[str(self.root / "home/debian/pipe")], "special file")

        destination = self.work / "restore"
        BACKUP["restore_backup"](
            self.archive,
            destination,
            enforce_other_device=False,
        )
        self.assertEqual(
            (destination / "home/debian/notes.txt").read_text(encoding="utf-8"),
            "keep this\n",
        )
        self.assertEqual(
            (destination / "etc/a7s/firstboot.json").read_text(encoding="utf-8"),
            '{"version":1,"hostname":"a7s"}\n',
        )
        self.assertFalse((destination / "home/debian/link").exists())

    def test_existing_archive_requires_force(self):
        self.create()
        with self.assertRaises(BACKUP["BackupError"]):
            self.create()
        BACKUP["create_backup"](
            self.archive,
            self.root,
            force=True,
            enforce_other_device=False,
        )

    def test_output_inside_source_is_rejected(self):
        with self.assertRaises(BACKUP["BackupError"]):
            BACKUP["create_backup"](
                self.root / "home/debian/backup.tar.gz",
                self.root,
                enforce_other_device=False,
            )

    def test_nonempty_destination_is_rejected(self):
        self.create()
        destination = self.work / "restore"
        destination.mkdir()
        (destination / "existing").write_text("x", encoding="utf-8")
        with self.assertRaises(BACKUP["BackupError"]):
            BACKUP["restore_backup"](
                self.archive,
                destination,
                enforce_other_device=False,
            )

    def test_archive_member_traversal_is_rejected(self):
        malicious = self.work / "malicious.tar.gz"
        manifest = {
            "schema": 1,
            "entries": [{
                "path": "root/ok",
                "type": "file",
                "mode": 0o600,
                "uid": os.getuid(),
                "gid": os.getgid(),
                "size": 1,
                "sha256": "0" * 64,
            }],
        }
        with tarfile.open(malicious, "w:gz") as archive:
            info = tarfile.TarInfo("../escape")
            info.size = 1
            archive.addfile(info, io.BytesIO(b"x"))
            payload = json.dumps(manifest).encode()
            info = tarfile.TarInfo(BACKUP["MANIFEST_NAME"])
            info.size = len(payload)
            archive.addfile(info, io.BytesIO(payload))
        with self.assertRaises(BACKUP["BackupError"]):
            BACKUP["inspect_archive"](malicious)

    def test_symlink_member_is_rejected(self):
        malicious = self.work / "symlink.tar.gz"
        manifest = {
            "schema": 1,
            "entries": [{
                "path": "root/link",
                "type": "file",
                "mode": 0o600,
                "uid": os.getuid(),
                "gid": os.getgid(),
                "size": 0,
                "sha256": hashlib.sha256(b"").hexdigest(),
            }],
        }
        with tarfile.open(malicious, "w:gz") as archive:
            info = tarfile.TarInfo("root/link")
            info.type = tarfile.SYMTYPE
            info.linkname = "../../etc/shadow"
            archive.addfile(info)
            payload = json.dumps(manifest).encode()
            info = tarfile.TarInfo(BACKUP["MANIFEST_NAME"])
            info.size = len(payload)
            archive.addfile(info, io.BytesIO(payload))
        with self.assertRaises(BACKUP["BackupError"]):
            BACKUP["inspect_archive"](malicious)

    def test_same_filesystem_guard_is_default(self):
        with self.assertRaises(BACKUP["BackupError"]):
            BACKUP["create_backup"](self.archive, self.root)

    def test_partitions_on_the_same_disk_share_physical_storage(self):
        sys_dev = self.work / "sys-dev-block"
        disk = self.work / "devices/platform/4022000.sdmmc/block/mmcblk1"
        disk.joinpath("mmcblk1p1").mkdir(parents=True)
        disk.joinpath("mmcblk1p2").mkdir()
        sys_dev.mkdir()
        sys_dev.joinpath("179:1").symlink_to(disk / "mmcblk1p1")
        sys_dev.joinpath("179:2").symlink_to(disk / "mmcblk1p2")
        self.assertEqual(
            BACKUP["block_storage"](179, 1, sys_dev),
            {"block:mmcblk1"},
        )
        self.assertEqual(
            BACKUP["block_storage"](179, 2, sys_dev),
            {"block:mmcblk1"},
        )
        self.assertEqual(
            BACKUP["block_storage"](0, 50, self.work / "missing-sys-dev"),
            {"fs:0:50"},
        )

    def test_hash_mismatch_is_rejected_before_restore_writes(self):
        invalid = self.work / "invalid-hash.tar.gz"
        manifest = {
            "schema": 1,
            "entries": [{
                "path": "root/home/debian/notes.txt",
                "type": "file",
                "mode": 0o600,
                "uid": os.getuid(),
                "gid": os.getgid(),
                "size": 1,
                "sha256": "0" * 64,
            }],
        }
        with tarfile.open(invalid, "w:gz") as archive:
            info = tarfile.TarInfo("root/home/debian/notes.txt")
            info.size = 1
            archive.addfile(info, io.BytesIO(b"x"))
            payload = json.dumps(manifest).encode()
            info = tarfile.TarInfo(BACKUP["MANIFEST_NAME"])
            info.size = len(payload)
            archive.addfile(info, io.BytesIO(payload))
        destination = self.work / "restore"
        with self.assertRaises(BACKUP["BackupError"]):
            BACKUP["restore_backup"](
                invalid, destination, enforce_other_device=False
            )
        self.assertFalse(destination.exists())

    def test_directory_mode_is_preserved_without_special_bits(self):
        os.chmod(self.root / "home/debian", 0o2750)
        self.create()
        destination = self.work / "restore"
        BACKUP["restore_backup"](
            self.archive, destination, enforce_other_device=False
        )
        mode = (destination / "home/debian").stat().st_mode & 0o7777
        self.assertEqual(mode, 0o750)

    def test_parent_directory_swap_cannot_escape_restore_root(self):
        self.create()
        destination = self.work / "restore"
        outside = self.work / "outside"
        outside.mkdir()
        original_open = os.open
        swapped = False

        def racing_open(path, flags, mode=0o777, *, dir_fd=None):
            nonlocal swapped
            if dir_fd is not None and path == "notes.txt" and not swapped:
                home = destination / "home"
                home.rename(destination / "home-original")
                home.symlink_to(outside, target_is_directory=True)
                swapped = True
            if dir_fd is None:
                return original_open(path, flags, mode)
            return original_open(path, flags, mode, dir_fd=dir_fd)

        with mock.patch.object(BACKUP["os"], "open", side_effect=racing_open):
            with self.assertRaises(BACKUP["BackupError"]):
                BACKUP["restore_backup"](
                    self.archive, destination, enforce_other_device=False
                )
        self.assertFalse((outside / "notes.txt").exists())
        self.assertEqual(
            (destination / "home-original/debian/notes.txt").read_text(
                encoding="utf-8"
            ),
            "keep this\n",
        )


if __name__ == "__main__":
    unittest.main()
