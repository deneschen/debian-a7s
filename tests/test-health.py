#!/usr/bin/env python3
"""Exercise a7s-health without root, hardware, or host subprocess probes."""

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "tools/system/a7s-health"
HEALTH = runpy.run_path(str(SCRIPT), run_name="a7s_health_test")
Probe = HEALTH["Probe"]


class HealthTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="a7s-health-test-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.probe = Probe(self.root)

    def put(self, name, value):
        path = self.root / name.lstrip("/")
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(value, bytes):
            path.write_bytes(value)
        else:
            path.write_text(str(value), encoding="utf-8")

    def collect(self):
        with patch("subprocess.run", side_effect=AssertionError("fixture must not launch subprocesses")):
            return self.probe.collect()

    def normal(self):
        cpu = "/sys/devices/system/cpu/cpufreq/policy0/"
        for key, value in {"related_cpus": "0 1 2 3 4 5", "scaling_cur_freq": 416000,
                           "scaling_max_freq": 1794000, "cpuinfo_max_freq": 1794000,
                           "scaling_governor": "ondemand"}.items():
            self.put(cpu + key, value)
        thermal = "/sys/class/thermal/"
        for key, value in {"thermal_zone0/type": "cpul", "thermal_zone0/temp": 55000,
                           "thermal_zone0/policy": "step_wise", "cooling_device0/type": "thermal-cpufreq-0",
                           "cooling_device0/cur_state": 0, "cooling_device0/max_state": 6}.items():
            self.put(thermal + key, value)
        self.put("/sys/class/drm/card0/device/uevent", "DRIVER=sunxi-drm\nPRIVATE_TOKEN=ignore-me\n")
        self.put("/sys/class/drm/card1/device/uevent", "DRIVER=pvrsrvkm\n")
        self.connector("connected")
        self.put("/sys/class/extcon/extcon2/name", "drm-dp")
        self.put("/sys/class/extcon/extcon2/state", "DP=1\nVIDEO-OUT=1\n")
        self.put("/dev/dri/renderD128", "")
        self.put("/dev/vipcore", "")
        self.put("/sys/class/net/wlan0/operstate", "up")
        self.put("/sys/class/net/lo/operstate", "unknown")
        # Current aliases differ from the old image. Identification must use type.
        self.put("/sys/class/block/mmcblk0/device/type", "SD")
        self.put("/sys/class/block/mmcblk0/device/pre_eol_info", "0x03")
        self.put("/sys/class/block/mmcblk1/device/type", "MMC")
        self.put("/sys/class/block/mmcblk1/device/pre_eol_info", "0x01")
        self.put("/sys/class/block/mmcblk1/device/life_time", "0x01 0x00")

    def connector(self, state):
        base = "/sys/class/drm/card0-DP-1/"
        self.put(base + "status", state)
        self.put(base + "enabled", "enabled")
        self.put(base + "edid", bytes(range(256)) if state == "connected" else b"")
        self.put(base + "modes", "1920x1080\n1280x720\n" if state == "connected" else "")

    def codes(self, report):
        return [item["code"] for item in report["warnings"]]

    def test_empty_fixture_explicitly_unavailable_and_no_subprocess(self):
        report = self.collect()
        for section in ("cpu", "thermal", "display", "gpu", "npu", "root_filesystem", "network", "emmc"):
            self.assertEqual(report[section]["status"], "unavailable", section)
        self.assertEqual(report["warnings"], [])
        self.assertIn("unavailable", HEALTH["brief"](report))

    def test_normal_inventory_does_not_confuse_idle_frequency_with_throttling(self):
        self.normal()
        report = self.collect()
        self.assertEqual(report["cpu"]["policies"][0]["current_khz"], 416000)
        self.assertEqual(report["thermal"]["zones"][0]["temperature_millicelsius"], 55000)
        self.assertEqual(report["display"]["cards"][0]["driver"], "sunxi-drm")
        self.assertEqual(report["display"]["connectors"][0]["edid_bytes"], 256)
        self.assertEqual(report["display"]["connectors"][0]["modes"], ["1920x1080", "1280x720"])
        self.assertEqual(report["gpu"]["renderer_test"], "not_run")
        self.assertEqual(report["npu"]["inference_test"], "not_run")
        self.assertEqual(report["display"]["scanout_test"], "not_run")
        self.assertEqual(report["network"]["interfaces"][1]["ipv4"], None)
        self.assertEqual(report["warnings"], [])

    def test_emmc_type_discovery_urgent_and_missing_registers(self):
        self.normal()
        self.put("/sys/class/block/mmcblk1/device/pre_eol_info", "0x03")
        self.put("/sys/class/block/mmcblk7/device/type", "MMC")
        self.put("/sys/class/block/mmcblk7p1/device/type", "MMC")
        report = self.collect()
        self.assertEqual([card["device"] for card in report["emmc"]["cards"]],
                         ["/dev/mmcblk1", "/dev/mmcblk7"])
        self.assertEqual(report["emmc"]["cards"][0]["life_time"], [1, 0])
        self.assertIsNone(report["emmc"]["cards"][1]["pre_eol_info"])
        self.assertIn("emmc_pre_eol_urgent", self.codes(report))
        self.assertIn("urgent", HEALTH["brief"](report))

    def test_cpu_cooling_and_policy_limit_warn_but_not_fan_activity(self):
        self.normal()
        self.put("/sys/class/thermal/cooling_device0/cur_state", 3)
        self.put("/sys/devices/system/cpu/cpufreq/policy0/scaling_max_freq", 1014000)
        self.put("/sys/class/thermal/cooling_device1/type", "pwm-fan")
        self.put("/sys/class/thermal/cooling_device1/cur_state", 4)
        self.put("/sys/class/thermal/cooling_device1/max_state", 4)
        codes = self.codes(self.collect())
        self.assertEqual(codes.count("cpu_thermal_throttling"), 1)
        self.assertIn("cpu_maximum_limited", codes)

    def test_connected_but_enabled_is_not_scanout_success(self):
        self.normal()
        self.put("/sys/class/extcon/extcon2/state", "DP=1\nVIDEO-OUT=0\n")
        report = self.collect()
        self.assertEqual(report["display"]["connectors"][0]["kms_enabled"], "enabled")
        self.assertIn("dp_video_out_unconfirmed", self.codes(report))
        self.assertEqual(report["display"]["scanout_test"], "not_run")
        self.put("/sys/class/extcon/extcon2/state", "DP=1\n")
        self.assertIn("dp_video_out_unconfirmed", self.codes(self.collect()))
        self.connector("disconnected")
        self.assertNotIn("dp_video_out_unconfirmed", self.codes(self.collect()))

    def test_no_secrets_or_unfiltered_command_output(self):
        self.normal()
        secrets = ["SSID-PRIVATE-ONE", "PSK-DO-NOT-PRINT", "PROC-CMDLINE-TOKEN", "ENV-PRIVATE-KEY"]
        self.put("/etc/NetworkManager/system-connections/private.nmconnection",
                 "ssid=" + secrets[0] + "\npsk=" + secrets[1])
        self.put("/proc/cmdline", "token=" + secrets[2])
        self.put("/proc/environ", "API_KEY=" + secrets[3])
        self.put("/sys/class/net/wlan0/wireless/ssid", secrets[0])
        with patch.dict("os.environ", {"PRIVATE_KEY": secrets[3]}):
            report = self.collect()
        output = json.dumps(report) + HEALTH["brief"](report)
        for secret in secrets + ["ignore-me", "PRIVATE_TOKEN", "PRIVATE_KEY"]:
            self.assertNotIn(secret, output)
        self.assertNotIn("ssid", output.lower())
        self.assertNotIn("psk", output.lower())

    def test_blocked_and_malformed_reads_are_tolerated(self):
        self.normal()
        self.put("/sys/devices/system/cpu/cpufreq/policy0/scaling_cur_freq", "broken")
        self.put("/sys/class/block/mmcblk1/device/life_time", "broken")
        original = Path.open

        def deny(path, *args, **kwargs):
            if path.name in ("edid", "temp", "pre_eol_info"):
                raise PermissionError("blocked fixture")
            return original(path, *args, **kwargs)

        with patch.object(Path, "open", deny):
            report = self.collect()
        self.assertIsNone(report["display"]["connectors"][0]["edid_bytes"])
        self.assertIsNone(report["cpu"]["policies"][0]["current_khz"])
        self.assertIsNone(report["thermal"]["zones"][0]["temperature_millicelsius"])
        self.assertIsNone(report["emmc"]["cards"][0]["life_time"])
        self.assertIsNone(report["emmc"]["cards"][0]["pre_eol_info"])
        self.assertIn("unavailable", HEALTH["brief"](report))

    def test_fake_symlink_cannot_escape_to_host_files(self):
        (self.root / "sys").mkdir()
        (self.root / "sys/class").symlink_to("/sys/class", target_is_directory=True)
        self.assertEqual(self.collect()["display"]["status"], "unavailable")

    def test_cli_json_and_default_brief(self):
        self.normal()
        with patch("subprocess.run", side_effect=AssertionError("fixture subprocess")):
            for arguments in (["--root", str(self.root), "--json"],
                              ["--root", str(self.root)],
                              ["--root", str(self.root), "--brief"]):
                output = io.StringIO()
                with redirect_stdout(output):
                    self.assertEqual(HEALTH["main"](arguments), 0)
                if "--json" in arguments:
                    self.assertEqual(json.loads(output.getvalue())["mode"], "fixture")
                else:
                    self.assertIn("rendering untested", output.getvalue())
                    self.assertNotIn("PASS", output.getvalue())

    def test_live_probes_extract_only_allowed_fields(self):
        probe = Probe()
        findmnt = {"filesystems": [{"source": "/dev/mmcblk1p1", "fstype": "ext4", "target": "/",
                                    "options": "secret-option=DO-NOT-PRINT"}]}
        addresses = [{"ifname": "wlan0", "address": "DO-NOT-PRINT-MAC", "ssid": "DO-NOT-PRINT-SSID",
                      "addr_info": [{"family": "inet", "local": "192.0.2.5", "prefixlen": 24,
                                     "label": "DO-NOT-PRINT-LABEL"},
                                    {"family": "inet6", "local": "2001:db8::1", "prefixlen": 64}]}]

        def command(arguments, **kwargs):
            self.assertEqual(kwargs["timeout"], 3)
            return subprocess.CompletedProcess(arguments, 0,
                                               json.dumps(findmnt if arguments[0] == "findmnt" else addresses), "")

        with patch("subprocess.run", side_effect=command), \
                patch.object(probe, "entries", return_value=["wlan0"]), \
                patch.object(probe, "text", return_value="up"):
            report = {"root": probe.root_filesystem(), "network": probe.network()}
        self.assertEqual(report["root"]["source"], "/dev/mmcblk1p1")
        self.assertEqual(report["network"]["interfaces"][0]["ipv4"], ["192.0.2.5/24"])
        self.assertNotIn("DO-NOT-PRINT", json.dumps(report))

    def test_live_command_failure_remains_unavailable(self):
        probe = Probe()
        with patch("subprocess.run", side_effect=PermissionError("private error contents")), \
                patch.object(probe, "entries", return_value=[]):
            report = {"root": probe.root_filesystem(), "network": probe.network()}
        self.assertEqual(report["root"]["status"], "unavailable")
        self.assertNotIn("private error", json.dumps(report))


if __name__ == "__main__":
    unittest.main()
