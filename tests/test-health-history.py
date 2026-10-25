#!/usr/bin/env python3
"""Exercise eMMC health history without hardware or host probes."""

from datetime import datetime, timedelta, timezone
from contextlib import redirect_stdout
import io
from pathlib import Path
import runpy
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "tools/system/a7s-health-history"
HISTORY = runpy.run_path(str(SCRIPT), run_name="a7s_health_history_test")


class HealthHistoryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="a7s-health-history-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "root"
        self.state = Path(self.temporary.name) / "state"
        self.device = self.root / "devices/platform/4022000.sdmmc/mmc_host/mmc1/mmc1:0001"
        self.device.mkdir(parents=True)
        self.put(self.device / "type", "MMC")
        self.put(self.device / "cid", "12345678")
        self.put(self.device / "pre_eol_info", "0x03")
        self.put(self.device / "life_time", "0x01 0x00")
        self.put(self.root / "sys/class/block/mmcblk1/size", "247463936")
        self.put(self.root / "sys/class/block/mmcblk1/removable", "0")
        self.put(self.root / "proc/sys/kernel/random/boot_id", "boot-a")
        self.put(self.root / "proc/self/mounts",
                 "/dev/mmcblk1p1 / ext4 rw 0 0\n")
        device_link = self.root / "sys/class/block/mmcblk1/device"
        device_link.symlink_to(
            Path("../../../../devices/platform/4022000.sdmmc/"
                 "mmc_host/mmc1/mmc1:0001")
        )
        self.log = ""

    def put(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(value), encoding="utf-8")

    def probe(self):
        probe = HISTORY["Probe"](
            self.root,
        )
        probe.kernel_log = lambda: self.log
        return probe

    def now(self):
        return datetime(2026, 10, 25, 12, 0, tzinfo=timezone.utc)

    def test_records_controller_fields_and_deduplicates(self):
        result = HISTORY["record"](self.state, self.probe(), self.now())
        self.assertEqual(result.status, "collected")
        self.assertEqual(len(result.added), 1)
        self.assertEqual(result.alerts[0][1], ["initial sample"])
        sample = result.added[0]
        self.assertEqual(sample.device, "/dev/mmcblk1")
        self.assertEqual(sample.controller, "4022000")
        self.assertEqual(sample.boot_medium, "eMMC")
        self.assertEqual(sample.capacity_bytes, 247463936 * 512)
        self.assertEqual(sample.life_time, (1, 0))

        result = HISTORY["record"](
            self.state, self.probe(), self.now() + timedelta(hours=1)
        )
        self.assertEqual(result.status, "unchanged")
        self.assertEqual(result.added, [])
        self.assertEqual(result.alerts, [])
        self.assertEqual(len(HISTORY["load_history"](
            self.state / HISTORY["HISTORY_NAME"]
        )), 1)

    def test_daily_sample_and_health_change_alert(self):
        HISTORY["record"](self.state, self.probe(), self.now())
        self.put(self.device / "pre_eol_info", "0x02")
        result = HISTORY["record"](
            self.state, self.probe(), self.now() + timedelta(hours=24)
        )
        self.assertEqual(len(result.added), 1)
        self.assertIn("pre_eol_info", result.alerts[0][1])

    def test_error_increment_alerts_only_inside_same_boot(self):
        self.log = "mmcblk1: timeout\n"
        HISTORY["record"](self.state, self.probe(), self.now())
        self.log += "sunxi-mmc: CRC error\n"
        result = HISTORY["record"](
            self.state, self.probe(), self.now() + timedelta(hours=1)
        )
        self.assertEqual(len(result.added), 1)
        self.assertIn("mmc_error_count", result.alerts[0][1])

        self.put(self.root / "proc/sys/kernel/random/boot_id", "boot-b")
        self.log = "mmcblk1: timeout\nsunxi-mmc: CRC error\n"
        result = HISTORY["record"](
            self.state, self.probe(), self.now() + timedelta(hours=2)
        )
        self.assertEqual(len(result.added), 1)
        self.assertIn("mmc_error_count", result.alerts[0][1])

        self.put(self.root / "proc/sys/kernel/random/boot_id", "boot-c")
        self.log = ""
        result = HISTORY["record"](
            self.state, self.probe(), self.now() + timedelta(hours=3)
        )
        self.assertEqual(len(result.added), 1)
        self.assertEqual(result.alerts, [])

    def test_ignores_mmc_device_on_another_controller(self):
        other = self.root / "devices/platform/4020000.sdmmc/mmc_host/mmc0/mmc0:0001"
        other.mkdir(parents=True)
        self.put(other / "type", "MMC")
        self.put(self.root / "sys/class/block/mmcblk0/size", "1000")
        (self.root / "sys/class/block/mmcblk0/device").symlink_to(
            Path("../../../../devices/platform/4020000.sdmmc/"
                 "mmc_host/mmc0/mmc0:0001")
        )
        cards = self.probe().cards()
        self.assertEqual([card["device"] for card in cards], ["/dev/mmcblk1"])

    def test_malformed_history_is_reported(self):
        self.state.mkdir()
        (self.state / HISTORY["HISTORY_NAME"]).write_text(
            '{"schema":1,"timestamp":"not-a-time"}\n', encoding="utf-8"
        )
        with self.assertRaises(RuntimeError):
            HISTORY["record"](self.state, self.probe(), self.now())

    def test_missing_emmc_is_an_error_and_reports_a_previous_device(self):
        HISTORY["record"](self.state, self.probe(), self.now())
        probe = self.probe()
        probe.cards = lambda: []
        result = HISTORY["record"](
            self.state, probe, self.now() + timedelta(hours=1)
        )
        self.assertEqual(result.status, "unavailable")
        self.assertIn("/dev/mmcblk1 is missing", result.message)

        empty = HISTORY["Probe"](self.root / "empty-root")
        result = HISTORY["record"](
            self.state / "empty", empty, self.now() + timedelta(hours=2)
        )
        self.assertEqual(result.status, "unavailable")

    def test_unreadable_kernel_log_is_stored_as_unknown(self):
        probe = self.probe()
        probe.kernel_log = lambda: None
        result = HISTORY["record"](self.state, probe, self.now())
        self.assertEqual(result.status, "degraded")
        self.assertEqual(result.added[0].mmc_error_count, None)
        self.assertEqual(result.added[0].ext4_error_count, None)
        self.assertIn("kernel_log_unavailable", result.alerts[0][1])

    def test_collect_cli_fails_when_emmc_is_unavailable(self):
        empty = self.root / "empty-root"
        output = io.StringIO()
        with redirect_stdout(output):
            status = HISTORY["main"]([
                "collect",
                "--root", str(empty),
                "--state-dir", str(self.state / "empty"),
            ])
        self.assertEqual(status, 1)
        self.assertIn("ERROR: eMMC health is unavailable", output.getvalue())


if __name__ == "__main__":
    unittest.main()
