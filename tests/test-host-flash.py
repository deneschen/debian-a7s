#!/usr/bin/env python3
"""Host-only checks for the isolated Share/flash.sh replacement candidate."""

import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


DEBIAN = Path(__file__).resolve().parents[1]
LIBRARY = DEBIAN / "tools/host/flash-lib.sh"
SCRIPT = DEBIAN / "tools/host/flash.sh"


class HostFlashTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="a7s-host-flash-")
        self.root = Path(self.tmp.name)
        self.log = self.root / "calls.log"

    def tearDown(self):
        self.tmp.cleanup()

    def run_shell(self, body, *args, env=None):
        harness = self.root / "harness.sh"
        harness.write_text(
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            f"source {str(LIBRARY)!r}\n"
            f"LOG={str(self.log)!r}\n"
            + body,
            encoding="utf-8")
        merged = dict(os.environ)
        merged["LC_ALL"] = "C"
        merged.update(env or {})
        return subprocess.run(["bash", str(harness), *args],
                              env=merged, capture_output=True, text=True,
                              timeout=20)

    def calls(self):
        if not self.log.exists():
            return []
        return self.log.read_text(encoding="utf-8").splitlines()

    def require_direct_io(self):
        probe = self.root / "direct-probe.bin"
        probe.write_bytes(b"\0" * 4096)
        completed = subprocess.run(
            ["dd", f"if={probe}", "of=/dev/null", "bs=512", "count=1",
             "iflag=direct", "status=none"],
            capture_output=True, text=True, timeout=20)
        if completed.returncode != 0:
            self.skipTest("target filesystem does not support 512-byte O_DIRECT")

    def make_component_rollback_case(self):
        partition = self.root / "partition"
        (partition / "extlinux").mkdir(parents=True)
        (partition / "extlinux/extlinux.conf").write_text(
            "old\n", encoding="ascii")
        config = self.root / "extlinux.conf"
        config.write_text("new\n", encoding="ascii")
        boot0 = self.root / "boot0.bin"
        boot0_data = bytearray(1536)
        boot0_data[4:12] = b"eGON.BT0"
        boot0_data[-8:] = b"BOOT0END"
        boot0.write_bytes(boot0_data)
        fip = self.root / "fip.bin"
        fip_data = bytearray(77 * 512)
        fip_data[0:4] = b"\x01\x00\x64\xaa"
        fip_data[-8:] = b"FIPEND!!"
        fip.write_bytes(fip_data)
        target = self.root / "target.bin"
        original = bytes((index * 29 + 5) & 0xff
                         for index in range(20 * 1024 * 1024))
        target.write_bytes(original)
        temp = self.root / "temp"
        temp.mkdir()
        return partition, config, boot0, fip, target, original, temp

    def test_layout_matches_share_flash_contract(self):
        completed = self.run_shell(
            'printf "%s\\n" "$BLOCK_SIZE" "$BOOT0_SECTOR" '
            '"$FIP_PRIMARY_SECTOR" "$FIP_BACKUP_SECTOR" "$ROOTFS_SECTOR" '
            '"$BOOT0_MAX_BYTES" "$FIP_MAX_BYTES"\n')
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout.splitlines(),
                         ["512", "256", "32800", "24576", "65536",
                          "262144", "2097152"])

    def test_unmount_failure_stops_before_writes(self):
        completed = self.run_shell(
            'mounted_device_paths() { printf "%s\\n" /mnt/card; }\n'
            'umount() { printf "umount:%s\\n" "$*" >>"$LOG"; return 7; }\n'
            'unmount_device_tree /dev/fake\n'
            'printf "unreachable\\n"\n')
        self.assertNotEqual(completed.returncode, 0)
        self.assertEqual(self.calls(), ["umount:-- /mnt/card"])
        self.assertNotIn("unreachable", completed.stdout)

    def test_still_mounted_after_unmount_is_fatal(self):
        completed = self.run_shell(
            'mounted_device_paths() { printf "%s\\n" /mnt/card; }\n'
            'umount() { return 0; }\n'
            'unmount_device_tree /dev/fake\n'
            'printf "unreachable\\n"\n')
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("still mounted", completed.stderr)
        self.assertNotIn("unreachable", completed.stdout)

    def test_component_order_is_unmount_write_verify_then_config(self):
        completed = self.run_shell(
            'mounted_device_paths() { :; }\n'
            'validate_boot0_file() { :; }\n'
            'validate_fip_file() { :; }\n'
            'unmount_device_tree() { printf "unmount\\n" >>"$LOG"; }\n'
            'preflight_extlinux() { printf "preflight\\n" >>"$LOG"; }\n'
            'probe_direct_io() { printf "probe\\n" >>"$LOG"; }\n'
            'verify_extlinux_snapshot() { printf "verify\\n" >>"$LOG"; }\n'
            'begin_component_transaction() { printf "backup\\n" >>"$LOG"; }\n'
            'write_verified_range() { printf "write:%s:%s\\n" "$3" "$2" >>"$LOG"; }\n'
            'sync_target() { printf "sync\\n" >>"$LOG"; }\n'
            'publish_extlinux() { printf "publish\\n" >>"$LOG"; }\n'
            'commit_component_transaction() { printf "commit\\n" >>"$LOG"; }\n'
            'DEVICE=/dev/fake\n'
            'BOOT0_IMAGE=/tmp/boot0\n'
            'FIP_IMAGE=/tmp/fip\n'
            'EXTLINUX_SOURCE=/dev/fake1\n'
            'EXTLINUX_REL=extlinux\n'
            'DEFAULT_EXTLINUX=/tmp/extlinux.conf\n'
            'write_components\n')
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(self.calls(), [
            "unmount",
            "preflight",
            "probe",
            "verify",
            "backup",
            "write:boot0:256",
            "write:fip primary:32800",
            "write:fip backup:24576",
            "sync",
            "publish",
            "commit",
        ])

    def test_unmount_failure_prevents_component_writes(self):
        completed = self.run_shell(
            'validate_boot0_file() { :; }\n'
            'validate_fip_file() { :; }\n'
            'unmount_device_tree() { printf "unmount\\n" >>"$LOG"; return 1; }\n'
            'preflight_extlinux() { printf "preflight\\n" >>"$LOG"; }\n'
            'write_verified_range() { printf "write\\n" >>"$LOG"; }\n'
            'publish_extlinux() { printf "publish\\n" >>"$LOG"; }\n'
            'DEVICE=/dev/fake\n'
            'BOOT0_IMAGE=/tmp/boot0\n'
            'FIP_IMAGE=/tmp/fip\n'
            'write_components\n')
        self.assertNotEqual(completed.returncode, 0)
        self.assertEqual(self.calls(), ["unmount"])

    def test_deleted_config_after_preflight_has_zero_component_writes(self):
        partition = self.root / "partition"
        (partition / "extlinux").mkdir(parents=True)
        (partition / "extlinux/extlinux.conf").write_text(
            "old\n", encoding="ascii")
        config = self.root / "extlinux.conf"
        config.write_text("new\n", encoding="ascii")
        temp = self.root / "temp"
        temp.mkdir()
        completed = self.run_shell(
            'validate_boot0_file() { :; }\n'
            'validate_fip_file() { :; }\n'
            'unmount_device_tree() { printf "unmount\\n" >>"$LOG"; }\n'
            'mount() { MOUNT_POINT="${@: -1}"; cp -a "$PARTITION/." "$MOUNT_POINT/"; }\n'
            'umount() { cp -a "$MOUNT_POINT/." "$PARTITION/"; }\n'
            'probe_direct_io() { rm -f -- "$CONFIG"; }\n'
            'write_verified_range() { printf "write:%s\\n" "$3" >>"$LOG"; }\n'
            'DEVICE=/dev/fake\n'
            'BOOT0_IMAGE=/tmp/boot0\n'
            'FIP_IMAGE=/tmp/fip\n'
            'EXTLINUX_SOURCE=/dev/fake1\n'
            'EXTLINUX_REL=extlinux\n'
            f'DEFAULT_EXTLINUX={str(config)!r}\n'
            f'PARTITION={str(partition)!r}\n'
            f'CONFIG={str(config)!r}\n'
            'write_components\n',
            env={"TMPDIR": str(temp)})
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("extlinux config disappeared after preflight",
                      completed.stderr)
        self.assertEqual(self.calls(), ["unmount"])
        self.assertEqual(
            (partition / "extlinux/extlinux.conf").read_text(encoding="ascii"),
            "old\n")
        self.assertEqual(list(temp.glob("a7s-extlinux-snapshot.*")), [])

    def test_changed_config_after_preflight_has_zero_component_writes(self):
        partition = self.root / "partition"
        (partition / "extlinux").mkdir(parents=True)
        (partition / "extlinux/extlinux.conf").write_text(
            "old\n", encoding="ascii")
        config = self.root / "extlinux.conf"
        config.write_text("new\n", encoding="ascii")
        temp = self.root / "temp"
        temp.mkdir()
        completed = self.run_shell(
            'validate_boot0_file() { :; }\n'
            'validate_fip_file() { :; }\n'
            'unmount_device_tree() { printf "unmount\\n" >>"$LOG"; }\n'
            'mount() { MOUNT_POINT="${@: -1}"; cp -a "$PARTITION/." "$MOUNT_POINT/"; }\n'
            'umount() { cp -a "$MOUNT_POINT/." "$PARTITION/"; }\n'
            'probe_direct_io() { printf "drifted\\n" >"$CONFIG"; }\n'
            'write_verified_range() { printf "write:%s\\n" "$3" >>"$LOG"; }\n'
            'DEVICE=/dev/fake\n'
            'BOOT0_IMAGE=/tmp/boot0\n'
            'FIP_IMAGE=/tmp/fip\n'
            'EXTLINUX_SOURCE=/dev/fake1\n'
            'EXTLINUX_REL=extlinux\n'
            f'DEFAULT_EXTLINUX={str(config)!r}\n'
            f'PARTITION={str(partition)!r}\n'
            f'CONFIG={str(config)!r}\n'
            'write_components\n',
            env={"TMPDIR": str(temp)})
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("extlinux config changed after preflight",
                      completed.stderr)
        self.assertEqual(self.calls(), ["unmount"])
        self.assertEqual(
            (partition / "extlinux/extlinux.conf").read_text(encoding="ascii"),
            "old\n")
        self.assertEqual(list(temp.glob("a7s-extlinux-snapshot.*")), [])

    def test_publish_uses_preflight_snapshot_after_source_changes(self):
        partition = self.root / "partition"
        (partition / "extlinux").mkdir(parents=True)
        (partition / "extlinux/extlinux.conf").write_text(
            "old\n", encoding="ascii")
        config = self.root / "extlinux.conf"
        config.write_text("new\n", encoding="ascii")
        temp = self.root / "temp"
        temp.mkdir()
        completed = self.run_shell(
            'validate_boot0_file() { :; }\n'
            'validate_fip_file() { :; }\n'
            'unmount_device_tree() { printf "unmount\\n" >>"$LOG"; }\n'
            'mount() { MOUNT_POINT="${@: -1}"; cp -a "$PARTITION/." "$MOUNT_POINT/"; }\n'
            'umount() { cp -a "$MOUNT_POINT/." "$PARTITION/"; }\n'
            'probe_direct_io() { :; }\n'
            'begin_component_transaction() { :; }\n'
            'commit_component_transaction() { :; }\n'
            'write_verified_range() {\n'
            '  printf "write:%s\\n" "$3" >>"$LOG"\n'
            '  if [ ! -e "$ROOT/wrote" ]; then\n'
            '    : >"$ROOT/wrote"\n'
            '    printf "drifted\\n" >"$CONFIG"\n'
            '  fi\n'
            '}\n'
            'DEVICE=/dev/fake\n'
            'BOOT0_IMAGE=/tmp/boot0\n'
            'FIP_IMAGE=/tmp/fip\n'
            'EXTLINUX_SOURCE=/dev/fake1\n'
            'EXTLINUX_REL=extlinux\n'
            f'DEFAULT_EXTLINUX={str(config)!r}\n'
            f'PARTITION={str(partition)!r}\n'
            f'CONFIG={str(config)!r}\n'
            f'ROOT={str(self.root)!r}\n'
            'write_components\n',
            env={"TMPDIR": str(temp)})
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(
            (partition / "extlinux/extlinux.conf").read_text(encoding="ascii"),
            "new\n")
        self.assertEqual(config.read_text(encoding="ascii"), "drifted\n")
        self.assertEqual(list(temp.glob("a7s-extlinux-snapshot.*")), [])

    def test_snapshot_tamper_after_write_restores_component_ranges(self):
        self.require_direct_io()
        partition, config, boot0, fip, target, original, temp = \
            self.make_component_rollback_case()
        completed = self.run_shell(
            'unmount_device_tree() { printf "unmount\\n" >>"$LOG"; }\n'
            'mount() { MOUNT_POINT="${@: -1}"; cp -a "$PARTITION/." "$MOUNT_POINT/"; }\n'
            'umount() { cp -a "$MOUNT_POINT/." "$PARTITION/"; }\n'
            'dd() {\n'
            '  command dd "$@"; local rc=$?\n'
            '  case " $* " in\n'
            '    *" of=$TARGET "*) if [ ! -e "$MUTATED" ]; then\n'
            '      : >"$MUTATED"\n'
            '      chmod u+w "$EXTLINUX_SNAPSHOT"\n'
            '      printf "tampered\\n" >"$EXTLINUX_SNAPSHOT"\n'
            '    fi ;;\n'
            '  esac\n'
            '  return "$rc"\n'
            '}\n'
            'DEVICE=/dev/fake\n'
            f'TARGET={str(target)!r}\n'
            f'BOOT0_IMAGE={str(boot0)!r}\n'
            f'FIP_IMAGE={str(fip)!r}\n'
            'EXTLINUX_SOURCE=/dev/fake1\n'
            'EXTLINUX_REL=extlinux\n'
            f'DEFAULT_EXTLINUX={str(config)!r}\n'
            f'PARTITION={str(partition)!r}\n'
            f'MUTATED={str(self.root / "mutated")!r}\n'
            'write_components\n',
            env={"TMPDIR": str(temp)})
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("preflight snapshot changed before publication",
                      completed.stderr)
        self.assertEqual(target.read_bytes(), original)
        self.assertEqual(
            (partition / "extlinux/extlinux.conf").read_text(encoding="ascii"),
            "old\n")
        self.assertEqual(list(temp.glob("a7s-extlinux-snapshot.*")), [])
        self.assertEqual(list(temp.glob("a7s-flash-txn.*")), [])

    def test_publish_mount_failure_restores_component_ranges(self):
        self.require_direct_io()
        partition, config, boot0, fip, target, original, temp = \
            self.make_component_rollback_case()
        completed = self.run_shell(
            'unmount_device_tree() { printf "unmount\\n" >>"$LOG"; }\n'
            'mount() {\n'
            '  local count=0\n'
            '  [ -f "$MOUNT_COUNT" ] && count="$(cat "$MOUNT_COUNT")"\n'
            '  count=$((count + 1))\n'
            '  printf "%s\\n" "$count" >"$MOUNT_COUNT"\n'
            '  if [ "$count" -ge 2 ]; then return 9; fi\n'
            '  MOUNT_POINT="${@: -1}"\n'
            '  cp -a "$PARTITION/." "$MOUNT_POINT/"\n'
            '}\n'
            'umount() { cp -a "$MOUNT_POINT/." "$PARTITION/"; }\n'
            'DEVICE=/dev/fake\n'
            f'TARGET={str(target)!r}\n'
            f'BOOT0_IMAGE={str(boot0)!r}\n'
            f'FIP_IMAGE={str(fip)!r}\n'
            'EXTLINUX_SOURCE=/dev/fake1\n'
            'EXTLINUX_REL=extlinux\n'
            f'DEFAULT_EXTLINUX={str(config)!r}\n'
            f'PARTITION={str(partition)!r}\n'
            f'MOUNT_COUNT={str(self.root / "mount-count")!r}\n'
            'write_components\n',
            env={"TMPDIR": str(temp)})
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("cannot mount extlinux partition", completed.stderr)
        self.assertEqual(target.read_bytes(), original)
        self.assertEqual(
            (partition / "extlinux/extlinux.conf").read_text(encoding="ascii"),
            "old\n")
        self.assertEqual(list(temp.glob("a7s-flash-txn.*")), [])

    def test_snapshot_tamper_during_publish_mount_is_not_published(self):
        self.require_direct_io()
        partition, config, boot0, fip, target, original, temp = \
            self.make_component_rollback_case()
        completed = self.run_shell(
            'unmount_device_tree() { printf "unmount\\n" >>"$LOG"; }\n'
            'mount() {\n'
            '  local count=0\n'
            '  [ -f "$MOUNT_COUNT" ] && count="$(cat "$MOUNT_COUNT")"\n'
            '  count=$((count + 1))\n'
            '  printf "%s\\n" "$count" >"$MOUNT_COUNT"\n'
            '  MOUNT_POINT="${@: -1}"\n'
            '  if [ "$count" -ge 2 ]; then\n'
            '    chmod u+w "$EXTLINUX_SNAPSHOT"\n'
            '    printf "tampered\\n" >"$EXTLINUX_SNAPSHOT"\n'
            '  fi\n'
            '  cp -a "$PARTITION/." "$MOUNT_POINT/"\n'
            '}\n'
            'umount() { cp -a "$MOUNT_POINT/." "$PARTITION/"; }\n'
            'DEVICE=/dev/fake\n'
            f'TARGET={str(target)!r}\n'
            f'BOOT0_IMAGE={str(boot0)!r}\n'
            f'FIP_IMAGE={str(fip)!r}\n'
            'EXTLINUX_SOURCE=/dev/fake1\n'
            'EXTLINUX_REL=extlinux\n'
            f'DEFAULT_EXTLINUX={str(config)!r}\n'
            f'PARTITION={str(partition)!r}\n'
            f'MOUNT_COUNT={str(self.root / "mount-count")!r}\n'
            'write_components\n',
            env={"TMPDIR": str(temp)})
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("staged extlinux config does not match preflight snapshot",
                      completed.stderr)
        self.assertEqual(target.read_bytes(), original)
        self.assertEqual(
            (partition / "extlinux/extlinux.conf").read_text(encoding="ascii"),
            "old\n")
        self.assertEqual(list(temp.glob("a7s-flash-txn.*")), [])

    def test_later_component_failure_rolls_back_earlier_write(self):
        self.require_direct_io()
        partition, config, boot0, fip, target, original, temp = \
            self.make_component_rollback_case()
        completed = self.run_shell(
            'unmount_device_tree() { printf "unmount\\n" >>"$LOG"; }\n'
            'mount() { MOUNT_POINT="${@: -1}"; cp -a "$PARTITION/." "$MOUNT_POINT/"; }\n'
            'umount() { cp -a "$MOUNT_POINT/." "$PARTITION/"; }\n'
            'dd() {\n'
            '  case " $* " in\n'
            '    *" if=$FIP_IMAGE "*" seek=32800 "*) return 1 ;;\n'
            '  esac\n'
            '  command dd "$@"\n'
            '}\n'
            'DEVICE=/dev/fake\n'
            f'TARGET={str(target)!r}\n'
            f'BOOT0_IMAGE={str(boot0)!r}\n'
            f'FIP_IMAGE={str(fip)!r}\n'
            'EXTLINUX_SOURCE=/dev/fake1\n'
            'EXTLINUX_REL=extlinux\n'
            f'DEFAULT_EXTLINUX={str(config)!r}\n'
            f'PARTITION={str(partition)!r}\n'
            'write_components\n',
            env={"TMPDIR": str(temp)})
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("fip primary write failed", completed.stderr)
        self.assertEqual(target.read_bytes(), original)
        self.assertEqual(
            (partition / "extlinux/extlinux.conf").read_text(encoding="ascii"),
            "old\n")
        self.assertEqual(list(temp.glob("a7s-flash-txn.*")), [])

    def test_restore_failure_retains_backup_and_reports_recovery(self):
        self.require_direct_io()
        partition, config, boot0, fip, target, original, temp = \
            self.make_component_rollback_case()
        completed = self.run_shell(
            'unmount_device_tree() { printf "unmount\\n" >>"$LOG"; }\n'
            'mount() { MOUNT_POINT="${@: -1}"; cp -a "$PARTITION/." "$MOUNT_POINT/"; }\n'
            'umount() { cp -a "$MOUNT_POINT/." "$PARTITION/"; }\n'
            'dd() {\n'
            '  case " $* " in\n'
            '    *" if=$FIP_IMAGE "*" seek=32800 "*) return 1 ;;\n'
            '    *" if=$TMPDIR/"*" of=$TARGET "*) return 1 ;;\n'
            '  esac\n'
            '  command dd "$@"\n'
            '}\n'
            'DEVICE=/dev/fake\n'
            f'TARGET={str(target)!r}\n'
            f'BOOT0_IMAGE={str(boot0)!r}\n'
            f'FIP_IMAGE={str(fip)!r}\n'
            'EXTLINUX_SOURCE=/dev/fake1\n'
            'EXTLINUX_REL=extlinux\n'
            f'DEFAULT_EXTLINUX={str(config)!r}\n'
            f'PARTITION={str(partition)!r}\n'
            'write_components\n',
            env={"TMPDIR": str(temp)})
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("rollback incomplete", completed.stderr)
        self.assertIn("Restore it with:", completed.stderr)
        transactions = list(temp.glob("a7s-flash-txn.*"))
        self.assertEqual(len(transactions), 1, transactions)
        self.assertTrue((transactions[0] / "backup/boot0.bin").exists())
        self.assertTrue((transactions[0] / "backup/fip-primary.bin").exists())
        self.assertTrue((transactions[0] / "backup/fip-backup.bin").exists())
        self.assertIn(str(transactions[0] / "backup/boot0.bin"),
                      completed.stderr)
        self.assertNotEqual(target.read_bytes(), original)

    def test_component_backup_uses_direct_io_and_is_removed_on_success(self):
        self.require_direct_io()
        partition, config, boot0, fip, target, original, temp = \
            self.make_component_rollback_case()
        dd_log = self.root / "dd.log"
        completed = self.run_shell(
            'unmount_device_tree() { printf "unmount\\n" >>"$LOG"; }\n'
            'mount() { MOUNT_POINT="${@: -1}"; cp -a "$PARTITION/." "$MOUNT_POINT/"; }\n'
            'umount() { cp -a "$MOUNT_POINT/." "$PARTITION/"; }\n'
            'dd() { printf "%s\\n" "$*" >>"$DDLOG"; command dd "$@"; }\n'
            'DEVICE=/dev/fake\n'
            f'TARGET={str(target)!r}\n'
            f'BOOT0_IMAGE={str(boot0)!r}\n'
            f'FIP_IMAGE={str(fip)!r}\n'
            'EXTLINUX_SOURCE=/dev/fake1\n'
            'EXTLINUX_REL=extlinux\n'
            f'DEFAULT_EXTLINUX={str(config)!r}\n'
            f'PARTITION={str(partition)!r}\n'
            'write_components\n',
            env={"TMPDIR": str(temp), "DDLOG": str(dd_log)})
        self.assertEqual(completed.returncode, 0, completed.stderr)
        backup_lines = [
            line for line in dd_log.read_text(encoding="utf-8").splitlines()
            if f"of={temp}/a7s-flash-txn" in line
        ]
        self.assertEqual(len(backup_lines), 3, backup_lines)
        for sector in ("256", "24576", "32800"):
            matching = [line for line in backup_lines
                        if f"skip={sector}" in line]
            self.assertEqual(len(matching), 1, (sector, backup_lines))
            self.assertIn("iflag=direct", matching[0])
            self.assertIn(f"if={target}", matching[0])
        self.assertEqual(list(temp.glob("a7s-flash-txn.*")), [])
        contents = target.read_bytes()
        occupied = bytearray(len(contents))
        boot0_payload = boot0.read_bytes()
        fip_payload = fip.read_bytes()
        occupied[256 * 512:256 * 512 + len(boot0_payload)] = \
            b"\x01" * len(boot0_payload)
        for sector in (24576, 32800):
            start = sector * 512
            occupied[start:start + len(fip_payload)] = \
                b"\x01" * len(fip_payload)
        for index, changed in enumerate(occupied):
            if not changed:
                self.assertEqual(contents[index], original[index], index)

    def test_real_preflight_write_and_publish_with_regular_files(self):
        self.require_direct_io()
        partition = self.root / "partition"
        (partition / "extlinux").mkdir(parents=True)
        (partition / "extlinux/extlinux.conf").write_text(
            "old\n", encoding="ascii")
        config = self.root / "extlinux.conf"
        config.write_text("new\n", encoding="ascii")
        boot0 = self.root / "boot0.bin"
        fip = self.root / "fip.bin"
        boot0_data = bytearray(512)
        boot0_data[4:12] = b"eGON.BT0"
        boot0.write_bytes(boot0_data)
        fip_data = bytearray(512)
        fip_data[0:4] = b"\x01\x00\x64\xaa"
        fip.write_bytes(fip_data)
        target = self.root / "target.bin"
        target.write_bytes(b"\xa5" * (20 * 1024 * 1024))
        temp = self.root / "temp"
        temp.mkdir()
        completed = self.run_shell(
            'unmount_device_tree() { printf "unmount\\n" >>"$LOG"; }\n'
            'mount() { MOUNT_POINT="${@: -1}"; cp -a "$PARTITION/." "$MOUNT_POINT/"; }\n'
            'umount() { cp -a "$MOUNT_POINT/." "$PARTITION/"; }\n'
            'DEVICE=/dev/fake\n'
            f'TARGET={str(target)!r}\n'
            f'BOOT0_IMAGE={str(boot0)!r}\n'
            f'FIP_IMAGE={str(fip)!r}\n'
            'EXTLINUX_SOURCE=/dev/fake1\n'
            'EXTLINUX_REL=extlinux\n'
            f'DEFAULT_EXTLINUX={str(config)!r}\n'
            f'PARTITION={str(partition)!r}\n'
            'write_components\n',
            env={"TMPDIR": str(temp)})
        self.assertEqual(completed.returncode, 0, completed.stderr)
        contents = target.read_bytes()
        self.assertEqual(contents[256 * 512:256 * 512 + 512], boot0_data)
        self.assertEqual(contents[24576 * 512:24576 * 512 + 512], fip_data)
        self.assertEqual(contents[32800 * 512:32800 * 512 + 512], fip_data)
        self.assertEqual(
            (partition / "extlinux/extlinux.conf").read_text(encoding="ascii"),
            "new\n")
        self.assertEqual(list(temp.glob("a7s-extlinux-snapshot.*")), [])

    def test_missing_extlinux_config_stops_before_component_writes(self):
        completed = self.run_shell(
            'validate_boot0_file() { :; }\n'
            'validate_fip_file() { :; }\n'
            'unmount_device_tree() { printf "unmount\\n" >>"$LOG"; }\n'
            'write_verified_range() { printf "write\\n" >>"$LOG"; }\n'
            'publish_extlinux() { printf "publish\\n" >>"$LOG"; }\n'
            'DEVICE=/dev/fake\n'
            'BOOT0_IMAGE=/tmp/boot0\n'
            'FIP_IMAGE=/tmp/fip\n'
            'EXTLINUX_SOURCE=/dev/fake1\n'
            'EXTLINUX_REL=extlinux\n'
            'DEFAULT_EXTLINUX=/nonexistent/extlinux.conf\n'
            'write_components\n')
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("extlinux config not found", completed.stderr)
        self.assertEqual(self.calls(), ["unmount"])

    def test_extlinux_mount_preflight_failure_stops_before_writes(self):
        config = self.root / "extlinux.conf"
        config.write_text("new\n", encoding="ascii")
        completed = self.run_shell(
            'validate_boot0_file() { :; }\n'
            'validate_fip_file() { :; }\n'
            'unmount_device_tree() { printf "unmount\\n" >>"$LOG"; }\n'
            'mount() { return 9; }\n'
            'write_verified_range() { printf "write\\n" >>"$LOG"; }\n'
            'publish_extlinux() { printf "publish\\n" >>"$LOG"; }\n'
            'DEVICE=/dev/fake\n'
            'BOOT0_IMAGE=/tmp/boot0\n'
            'FIP_IMAGE=/tmp/fip\n'
            'EXTLINUX_SOURCE=/dev/fake1\n'
            'EXTLINUX_REL=extlinux\n'
            f'DEFAULT_EXTLINUX={str(config)!r}\n'
            'write_components\n')
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("cannot mount extlinux partition", completed.stderr)
        self.assertEqual(self.calls(), ["unmount"])

    def test_extlinux_preflight_probe_failure_stops_before_writes(self):
        partition = self.root / "partition"
        (partition / "extlinux").mkdir(parents=True)
        config = self.root / "extlinux.conf"
        config.write_text("new\n", encoding="ascii")
        completed = self.run_shell(
            'validate_boot0_file() { :; }\n'
            'validate_fip_file() { :; }\n'
            'unmount_device_tree() { printf "unmount\\n" >>"$LOG"; }\n'
            'mount() { MOUNT_POINT="${@: -1}"; cp -a "$PARTITION/." "$MOUNT_POINT/"; chmod a-w "$MOUNT_POINT/extlinux"; }\n'
            'umount() { chmod u+w "$MOUNT_POINT/extlinux"; cp -a "$MOUNT_POINT/." "$PARTITION/"; }\n'
            'write_verified_range() { printf "write\\n" >>"$LOG"; }\n'
            'publish_extlinux() { printf "publish\\n" >>"$LOG"; }\n'
            'DEVICE=/dev/fake\n'
            'BOOT0_IMAGE=/tmp/boot0\n'
            'FIP_IMAGE=/tmp/fip\n'
            'EXTLINUX_SOURCE=/dev/fake1\n'
            'EXTLINUX_REL=extlinux\n'
            f'DEFAULT_EXTLINUX={str(config)!r}\n'
            f'PARTITION={str(partition)!r}\n'
            'write_components\n')
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("extlinux directory is not writable", completed.stderr)
        self.assertEqual(self.calls(), ["unmount"])

    def test_direct_io_probe_failure_stops_before_writes(self):
        target = self.root / "target.img"
        target.write_bytes(b"\0" * 4096)
        completed = self.run_shell(
            'validate_boot0_file() { :; }\n'
            'validate_fip_file() { :; }\n'
            'unmount_device_tree() { printf "unmount\\n" >>"$LOG"; }\n'
            'preflight_extlinux() { printf "preflight\\n" >>"$LOG"; }\n'
            'dd() {\n'
            '  case " $* " in *" iflag=direct"*) '
            'printf "dd: IO error: Invalid input\\n" >&2; return 1;; esac\n'
            '  command dd "$@";\n'
            '}\n'
            'write_verified_range() { printf "write\\n" >>"$LOG"; }\n'
            'publish_extlinux() { printf "publish\\n" >>"$LOG"; }\n'
            'DEVICE=/dev/fake\n'
            'TARGET=' + repr(str(target)) + '\n'
            'BOOT0_IMAGE=/tmp/boot0\n'
            'FIP_IMAGE=/tmp/fip\n'
            'write_components\n')
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("direct I/O unsupported", completed.stderr)
        self.assertEqual(self.calls(), ["unmount"])

    def test_direct_readback_unsupported_is_not_a_hash_mismatch(self):
        source = self.root / "component.bin"
        target = self.root / "target.bin"
        source.write_bytes(b"A" * 512)
        target.write_bytes(b"\0" * 512)
        completed = self.run_shell(
            'dd() {\n'
            '  case " $* " in *" iflag=direct"*) '
            'printf "dd: IO error: Invalid input\\n" >&2; return 1;; esac\n'
            '  command dd "$@";\n'
            '}\n'
            f'TARGET={str(target)!r}\n'
            f'write_verified_range {str(source)!r} 0 test\n')
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("direct I/O readback unsupported", completed.stderr)
        self.assertNotIn("SHA-256 mismatch", completed.stderr)

    def test_component_readback_mismatch_is_fatal(self):
        self.require_direct_io()
        source = self.root / "component.bin"
        target = self.root / "target.bin"
        source.write_bytes(b"A" * 512)
        target.write_bytes(b"B" * 512)
        completed = self.run_shell(
            'dd() {\n'
            '  command dd "$@"; local rc=$?\n'
            '  case " $* " in *" of=$TARGET "*) '
            'command dd if=/dev/zero of="$TARGET" bs=1 count=1 conv=notrunc status=none;; esac\n'
            '  return $rc\n'
            '}\n'
            f'TARGET={str(target)!r}\n'
            f'write_verified_range {str(source)!r} 0 test\n')
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("readback SHA-256 mismatch", completed.stderr)

    def test_short_readback_is_fatal(self):
        self.require_direct_io()
        source = self.root / "component.bin"
        target = self.root / "target.bin"
        source.write_bytes(b"A" * 1024)
        target.write_bytes(b"A" * 512)
        completed = self.run_shell(
            'dd() {\n'
            '  command dd "$@"; local rc=$?\n'
            '  case " $* " in *" of=$TARGET "*) truncate -s 512 "$TARGET";; esac\n'
            '  return $rc\n'
            '}\n'
            f'TARGET={str(target)!r}\n'
            f'write_verified_range {str(source)!r} 0 test\n')
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("readback", completed.stderr)

    def test_write_failure_is_fatal(self):
        source = self.root / "component.bin"
        target = self.root / "target.bin"
        source.write_bytes(b"A" * 512)
        target.write_bytes(b"\0" * 512)
        completed = self.run_shell(
            'dd() { return 1; }\n'
            f'TARGET={str(target)!r}\n'
            f'write_verified_range {str(source)!r} 0 test\n')
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("write failed", completed.stderr)

    def test_publish_extlinux_replaces_config_only_after_mount(self):
        partition = self.root / "partition"
        (partition / "extlinux").mkdir(parents=True)
        (partition / "extlinux/extlinux.conf").write_text("old\n", encoding="ascii")
        new = self.root / "extlinux.conf"
        new.write_text("new\n", encoding="ascii")
        completed = self.run_shell(
            'mount() { MOUNT_POINT="${@: -1}"; cp -a "$PARTITION/." "$MOUNT_POINT/"; }\n'
            'umount() { cp -a "$MOUNT_POINT/." "$PARTITION/"; }\n'
            f'PARTITION={str(partition)!r}\n'
            f'publish_extlinux {str(partition)!r} extlinux {str(new)!r}\n')
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual((partition / "extlinux/extlinux.conf").read_text(), "new\n")

    def test_publish_extlinux_mount_failure_keeps_old_config(self):
        partition = self.root / "partition"
        (partition / "extlinux").mkdir(parents=True)
        old = partition / "extlinux/extlinux.conf"
        old.write_text("old\n", encoding="ascii")
        new = self.root / "extlinux.conf"
        new.write_text("new\n", encoding="ascii")
        completed = self.run_shell(
            'mount() { return 9; }\n'
            'umount() { return 0; }\n'
            f'publish_extlinux {str(partition)!r} extlinux {str(new)!r}\n')
        self.assertNotEqual(completed.returncode, 0)
        self.assertEqual(old.read_text(), "old\n")

    def test_full_image_copy_and_direct_readback(self):
        self.require_direct_io()
        image = self.root / "disk.img"
        target = self.root / "target.img"
        data = bytearray(4 * 1024 * 1024 + 512)
        data[0:4] = b"TEST"
        data[510:512] = b"\x55\xaa"
        data[-4:] = b"TAIL"
        image.write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        sentinel = b"SENTINEL" * 512
        target.write_bytes(b"\0" * len(data) + sentinel)
        completed = self.run_shell(
            'unmount_device_tree() { printf "unmount\\n" >>"$LOG"; }\n'
            'DEVICE=/dev/fake\n'
            f'TARGET={str(target)!r}\n'
            f'DISK_IMAGE_SHA256={digest!r}\n'
            f'write_full_image {str(image)!r}\n')
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(target.read_bytes()[:len(data)], bytes(data))
        self.assertEqual(target.read_bytes()[len(data):], sentinel)
        self.assertEqual(self.calls(), ["unmount"])

    def test_full_image_tail_uses_input_skip_and_preserves_sentinel(self):
        self.require_direct_io()
        for tail_blocks in (1, 2048, 3):
            with self.subTest(tail_blocks=tail_blocks):
                image = self.root / f"disk-{tail_blocks}.img"
                target = self.root / f"target-{tail_blocks}.img"
                size = 4 * 1024 * 1024 + tail_blocks * 512
                data = bytearray((index * 37 + 11) & 0xff for index in range(size))
                data[510:512] = b"\x55\xaa"
                image.write_bytes(data)
                digest = hashlib.sha256(data).hexdigest()
                sentinel = bytes((index * 19 + 3) & 0xff for index in range(8192))
                target.write_bytes(b"\xa5" * size + sentinel)
                completed = self.run_shell(
                    'unmount_device_tree() { printf "unmount\\n" >>"$LOG"; }\n'
                    'DEVICE=/dev/fake\n'
                    f'TARGET={str(target)!r}\n'
                    f'DISK_IMAGE_SHA256={digest!r}\n'
                    f'write_full_image {str(image)!r}\n')
                self.assertEqual(completed.returncode, 0, completed.stderr)
                result = target.read_bytes()
                self.assertEqual(len(result), size + len(sentinel))
                self.assertEqual(result[:size], bytes(data))
                self.assertEqual(result[size:], sentinel)

    def test_full_image_five_mib_tail_is_copied_from_the_tail(self):
        self.require_direct_io()
        image = self.root / "disk-5m.img"
        target = self.root / "target-5m.img"
        size = 5 * 1024 * 1024
        data = bytearray((index * 13 + 7) & 0xff for index in range(size))
        data[510:512] = b"\x55\xaa"
        image.write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        target.write_bytes(b"\0" * size)
        completed = self.run_shell(
            'unmount_device_tree() { :; }\n'
            'DEVICE=/dev/fake\n'
            f'TARGET={str(target)!r}\n'
            f'DISK_IMAGE_SHA256={digest!r}\n'
            f'write_full_image {str(image)!r}\n')
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(target.read_bytes(), bytes(data))
        self.assertEqual(target.read_bytes()[4 * 1024 * 1024:],
                         bytes(data[4 * 1024 * 1024:]))

    def test_full_image_readback_mismatch_is_fatal(self):
        self.require_direct_io()
        image = self.root / "disk.img"
        target = self.root / "target.img"
        data = bytearray(4 * 1024 * 1024 + 512)
        data[510:512] = b"\x55\xaa"
        image.write_bytes(data)
        target.write_bytes(b"\0" * len(data))
        digest = hashlib.sha256(data).hexdigest()
        completed = self.run_shell(
            'unmount_device_tree() { :; }\n'
            'DEVICE=/dev/fake\n'
            'dd() {\n'
            '  command dd "$@"; local rc=$?\n'
            '  case " $* " in *" of=$TARGET "*) '
            'printf X | command dd of="$TARGET" bs=1 seek=16 conv=notrunc status=none;; esac\n'
            '  return $rc\n'
            '}\n'
            f'TARGET={str(target)!r}\n'
            f'DISK_IMAGE_SHA256={digest!r}\n'
            f'write_full_image {str(image)!r}\n')
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("readback SHA-256 mismatch", completed.stderr)

    def test_dry_run_accepts_regular_file_and_does_not_modify_it(self):
        target = self.root / "target.img"
        target.write_bytes(b"T" * 4096)
        image = self.root / "disk.img"
        data = bytearray(2 * 1024 * 1024 + 512)
        data[510:512] = b"\x55\xaa"
        image.write_bytes(data)
        before = target.read_bytes()
        completed = subprocess.run(
            ["bash", str(SCRIPT), "--dry-run", str(target), str(image)],
            capture_output=True, text=True, timeout=20,
            env={**os.environ, "LC_ALL": "C"})
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("DRY RUN", completed.stdout)
        self.assertEqual(target.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
