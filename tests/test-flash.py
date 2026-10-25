#!/usr/bin/env python3
"""Check flash refusal paths and exact image copies without block writes."""

from contextlib import ExitStack
import gzip
import hashlib
import importlib.machinery
import importlib.util
import io
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / "tools/system/a7s-flash"
LOADER = importlib.machinery.SourceFileLoader("a7s_flash", str(SCRIPT))
SPEC = importlib.util.spec_from_loader(LOADER.name, LOADER)
flash = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = flash
LOADER.exec_module(flash)
MOUNTED_DEVICES = flash.mounted_devices
SWAP_DEVICES = flash.swap_devices

ROOT = os.makedev(179, 1)
TARGET = os.makedev(179, 8)
PARTITION = os.makedev(179, 9)
OTHER = os.makedev(8, 1)


class FakeView:
    def __init__(self):
        self.identity = Path("/dev/mmcblk1"), TARGET, "test-cid", 8 * 1024 * 1024
        self.members = {TARGET, PARTITION}
        self.active_holders = False

    def candidates(self):
        return [Path("mmcblk1")]

    def target_info(self, name):
        return self.identity

    def descendants(self, name):
        return self.members

    def holders(self, name):
        return self.active_holders


class FlashTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="a7s-flash-test-")
        self.root = Path(self.tmp.name)
        self.image = self.root / "test.img"
        self.data = bytearray((2 * 1024 * 1024) + 512)
        self.data[0:4] = b"BOOT"
        self.data[510:512] = b"\x55\xaa"
        self.data[-10:] = b"IMAGE-END!"
        self.image.write_bytes(self.data)
        self.sha = hashlib.sha256(self.data).hexdigest()
        self.view = FakeView()
        self.patches = ExitStack()
        self.patches.enter_context(mock.patch.object(
            flash, "mounted_devices", return_value=set()))
        self.patches.enter_context(mock.patch.object(
            flash, "swap_devices", return_value=set()))

    def tearDown(self):
        self.patches.close()
        self.tmp.cleanup()

    def plan(self):
        return flash.plan_flash(self.image, self.sha, self.view, ROOT)

    def test_verified_raw_plan(self):
        plan = self.plan()
        self.assertEqual(plan.target, Path("/dev/mmcblk1"))
        self.assertEqual(plan.image_size, len(self.data))
        self.assertEqual(plan.controller, "4022000")

    def test_manifest_raw_digest(self):
        manifest = self.root / "debian-trixie-a7s-current.sha256"
        manifest.write_text(self.sha + "  test.img\n")
        self.assertEqual(flash.expected_hash(self.image, None), self.sha)
        compressed = self.root / "test.img.gz"
        self.assertEqual(flash.expected_hash(compressed, None), self.sha)

    def test_reject_missing_duplicate_or_bad_digest(self):
        with self.assertRaises(flash.FlashError):
            flash.expected_hash(self.image, None)
        with self.assertRaises(flash.FlashError):
            flash.expected_hash(self.image, "bad")
        manifest = self.root / "debian-trixie-a7s-current.sha256"
        manifest.write_text((self.sha + "  test.img\n") * 2)
        with self.assertRaises(flash.FlashError):
            flash.expected_hash(self.image, None)

    def test_bad_hash_rejected_before_opening_target(self):
        with mock.patch.object(flash.os, "open") as opener:
            with self.assertRaisesRegex(flash.FlashError, "source.*mismatch"):
                flash.plan_flash(self.image, "0" * 64, self.view, ROOT)
            opener.assert_not_called()

    def test_bad_mbr(self):
        self.data[510] = 0
        self.image.write_bytes(self.data)
        with self.assertRaisesRegex(flash.FlashError, "MBR"):
            flash.check_image(self.image, self.sha, len(self.data))

    def test_unaligned_image(self):
        self.image.write_bytes(self.data + b"x")
        with self.assertRaisesRegex(flash.FlashError, "alignment"):
            flash.check_image(self.image, self.sha, len(self.data) + 1)

    def test_image_too_large(self):
        with self.assertRaisesRegex(flash.FlashError, "capacity"):
            flash.check_image(self.image, self.sha, len(self.data) - 512)

    def test_gzip_copy_and_crc(self):
        compressed = self.root / "test.img.gz"
        compressed.write_bytes(gzip.compress(self.data))
        size = flash.check_image(compressed, self.sha, len(self.data))
        self.assertEqual(size, len(self.data))
        target = self.root / "target"
        with target.open("wb", buffering=0) as output:
            flash.write_stream(compressed, output, size, self.sha)
        self.assertEqual(target.read_bytes(), self.data)
        flash.readback(target, size, self.sha, direct=False)

    def test_gzip_truncated_before_write(self):
        compressed = self.root / "test.img.gz"
        compressed.write_bytes(gzip.compress(self.data)[:-5])
        with self.assertRaises(flash.FlashError):
            flash.check_image(compressed, self.sha, len(self.data))

    def test_current_root_disk(self):
        with self.assertRaisesRegex(flash.FlashError, "running root"):
            flash.check_unused(self.view, "mmcblk1", PARTITION, OTHER)

    def test_image_on_target_disk(self):
        with self.assertRaisesRegex(flash.FlashError, "image resides"):
            flash.check_unused(self.view, "mmcblk1", ROOT, PARTITION)

    def test_mounted_partition(self):
        with mock.patch.object(flash, "mounted_devices",
                               return_value={PARTITION}):
            with self.assertRaisesRegex(flash.FlashError, "mounted"):
                flash.check_unused(self.view, "mmcblk1", ROOT, OTHER)

    def test_active_swap(self):
        with mock.patch.object(flash, "swap_devices",
                               return_value={PARTITION}):
            with self.assertRaisesRegex(flash.FlashError, "swap"):
                flash.check_unused(self.view, "mmcblk1", ROOT, OTHER)

    def test_holders(self):
        self.view.active_holders = True
        with self.assertRaisesRegex(flash.FlashError, "holders"):
            flash.check_unused(self.view, "mmcblk1", ROOT, OTHER)

    def test_changed_cid_refused(self):
        plan = self.plan()
        target, number, _, capacity = self.view.identity
        self.view.identity = target, number, "different", capacity
        with self.assertRaisesRegex(flash.FlashError, "identity changed"):
            flash.assert_same_target(plan, self.view)

    def test_new_mount_before_write_refused(self):
        plan = self.plan()
        with mock.patch.object(flash, "mounted_devices",
                               return_value={PARTITION}):
            with self.assertRaisesRegex(flash.FlashError, "mounted"):
                flash.assert_same_target(plan, self.view)

    def test_source_changed_after_plan_refused(self):
        plan = self.plan()
        self.image.write_bytes(self.data[:-512])
        with self.assertRaisesRegex(flash.FlashError, "source changed"):
            flash.assert_same_target(plan, self.view)

    def test_regular_file_not_accepted_as_target(self):
        sysblock = self.root / "4022000.sdmmc" / "mmcblk1"
        sysblock.joinpath("device").mkdir(parents=True)
        sysblock.joinpath("device/type").write_text("MMC")
        sysblock.joinpath("device/cid").write_text("test")
        sysblock.joinpath("size").write_text("8192")
        sysblock.joinpath("ro").write_text("0")
        devdir = self.root / "dev"
        devdir.mkdir()
        devdir.joinpath("mmcblk1").touch()
        view = flash.DeviceView(sysblock.parent, devdir)
        with self.assertRaisesRegex(flash.FlashError, "not a block"):
            view.target_info("mmcblk1")

    def test_card_type_and_controller(self):
        for controller, cardtype in [("4020000.sdmmc", "MMC"),
                                     ("4022000.sdmmc", "SD"),
                                     ("14022000.sdmmc", "MMC")]:
            parent = self.root / controller
            device = parent / "mmcblk9/device"
            device.mkdir(parents=True, exist_ok=True)
            device.joinpath("type").write_text(cardtype)
            self.assertIsNone(flash.DeviceView(parent).target_info("mmcblk9"))

    def test_boot_partitions_not_auto_selected(self):
        for name in ["mmcblk1", "mmcblk1boot0", "mmcblk1boot1", "mmcblk1p1"]:
            self.root.joinpath(name).touch()
        names = [x.name for x in flash.DeviceView(self.root).candidates()]
        self.assertEqual(names, ["mmcblk1"])

    def test_ambiguous_or_absent_emmc(self):
        with mock.patch.object(self.view, "candidates", return_value=[]):
            with self.assertRaises(flash.FlashError):
                flash.select_target(self.view)
        with mock.patch.object(self.view, "candidates",
                               return_value=[Path("mmcblk1"), Path("mmcblk2")]):
            with self.assertRaises(flash.FlashError):
                flash.select_target(self.view)

    def test_exact_raw_copy_and_readback(self):
        target = self.root / "target"
        with target.open("wb", buffering=0) as output:
            flash.write_stream(self.image, output, len(self.data), self.sha)
        self.assertEqual(target.read_bytes(), self.data)
        flash.readback(target, len(self.data), self.sha, direct=False)

    def test_copy_handles_partial_writes(self):
        target = self.root / "target"
        with target.open("wb", buffering=0) as fd:
            class ShortWriter:
                def write(self, data):
                    return fd.write(data[:4096])

                def flush(self):
                    return fd.flush()

                def fileno(self):
                    return fd.fileno()
            flash.write_stream(self.image, ShortWriter(), len(self.data), self.sha)
        self.assertEqual(target.read_bytes(), self.data)

    def test_no_progress_write_fails(self):
        writer = mock.Mock()
        writer.write.return_value = 0
        with self.assertRaisesRegex(flash.FlashError, "short target write"):
            flash.write_stream(self.image, writer, len(self.data), self.sha)

    def test_short_readback_fails(self):
        target = self.root / "target"
        target.write_bytes(self.data[:-512])
        with self.assertRaisesRegex(flash.FlashError, "short target readback"):
            flash.readback(target, len(self.data), self.sha, direct=False)

    def test_direct_readback_has_no_cached_fallback(self):
        target = self.root / "target"
        target.write_bytes(self.data)
        original = os.open
        flags_seen = []

        def open_direct(path, flags):
            flags_seen.append(flags)
            return original(path, flags & ~os.O_DIRECT)

        with mock.patch.object(flash.os, "open", side_effect=open_direct):
            flash.readback(target, len(self.data), self.sha)
        self.assertTrue(flags_seen[0] & os.O_DIRECT)
        with mock.patch.object(flash.os, "open",
                               side_effect=OSError("direct IO unavailable")):
            with self.assertRaises(OSError):
                flash.readback(target, len(self.data), self.sha)

    def test_source_truncation_during_write_fails(self):
        self.image.write_bytes(self.data[:-512])
        with (self.root / "target").open("wb", buffering=0) as output:
            with self.assertRaisesRegex(flash.FlashError, "source changed"):
                flash.write_stream(self.image, output, len(self.data), self.sha)

    def test_corruption_fails_readback(self):
        target = self.root / "target"
        self.data[1000] = 5
        target.write_bytes(self.data)
        with self.assertRaisesRegex(flash.FlashError, "readback.*mismatch"):
            flash.readback(target, len(self.data), self.sha, direct=False)

    def test_swaps_file_uses_backing_device(self):
        swapfile = self.root / "swapfile"
        swapfile.touch()
        swaps = self.root / "swaps"
        swaps.write_text("Filename Type Size Used Priority\n"
                         f"{swapfile} file 1024 0 -2\n")
        self.assertEqual(SWAP_DEVICES(swaps), {swapfile.stat().st_dev})

    def test_mountinfo_major_minor(self):
        info = self.root / "mountinfo"
        info.write_text("24 0 179:9 / /mnt rw - ext4 /dev/mmcblk1p1 rw\n")
        self.assertEqual(MOUNTED_DEVICES(info), {PARTITION})

    def test_cli_requires_explicit_write_authorization(self):
        with self.assertRaises(SystemExit) as error:
            flash.main(["--target", "emmc", "--image", str(self.image)])
        self.assertEqual(error.exception.code, 2)

    def test_dry_run_does_not_open_device(self):
        plan = self.plan()
        with mock.patch.object(flash, "plan_flash", return_value=plan), \
                mock.patch.object(flash, "flash") as writer, \
                mock.patch.object(flash.os, "open") as opener, \
                mock.patch("sys.stdout", new=io.StringIO()):
            self.assertEqual(flash.main(["--target", "emmc", "--image",
                                        str(self.image), "--sha256",
                                        self.sha, "--dry-run"]), 0)
        writer.assert_not_called()
        opener.assert_not_called()


if __name__ == "__main__":
    unittest.main()
