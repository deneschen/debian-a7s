#!/usr/bin/env python3
"""Exercise a7s-fan against a fake sysfs tree; no board and no root needed."""

from contextlib import redirect_stderr, redirect_stdout
import errno
import importlib.machinery
import importlib.util
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / "tools/system/a7s-fan"
LOADER = importlib.machinery.SourceFileLoader("a7s_fan", str(SCRIPT))
SPEC = importlib.util.spec_from_loader(LOADER.name, LOADER)
fan = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = fan
LOADER.exec_module(fan)

COOLING_LEVELS = (0, 50, 102, 170, 255)
# (type, temperature, hysteresis) like the board device tree.
TRIPS = (("active", 50000, 5000), ("passive", 75000, 2000), ("critical", 110000, 0),
         ("active", 60000, 5000), ("active", 67000, 5000), ("active", 72000, 5000))


class FakeKernel:
    """A /sys stand-in that reacts to pwm1 and pwm1_enable like pwm-fan."""

    def __init__(self, root):
        self.root = Path(root)
        self.requests = []
        self.hwmon = self.root / "class/hwmon/hwmon9"
        self.hwmon.mkdir(parents=True)
        (self.hwmon / "name").write_text("pwmfan\n")
        (self.hwmon / "pwm1").write_text("0\n")
        (self.hwmon / "pwm1_enable").write_text("2\n")
        other = self.root / "class/hwmon/hwmon0"
        other.mkdir()
        (other / "name").write_text("cpub_thermal_zone\n")
        for index, kind in enumerate(("cpul_thermal_zone", "cpub_thermal_zone")):
            zone = self.root / ("class/thermal/thermal_zone%d" % index)
            zone.mkdir(parents=True)
            (zone / "type").write_text(kind + "\n")
            (zone / "temp").write_text("42000\n")
            for trip, (trip_type, temp, hyst) in enumerate(TRIPS):
                (zone / ("trip_point_%d_type" % trip)).write_text(trip_type + "\n")
                (zone / ("trip_point_%d_temp" % trip)).write_text("%d\n" % temp)
                (zone / ("trip_point_%d_hyst" % trip)).write_text("%d\n" % hyst)
        self.cooling = self.root / "class/thermal/cooling_device2"
        self.cooling.mkdir()
        (self.cooling / "type").write_text("pwm-fan\n")
        (self.cooling / "cur_state").write_text("0\n")
        (self.cooling / "max_state").write_text("4\n")

    def value(self, name):
        return int((self.hwmon / name).read_text())

    def set_temperature(self, milli_celsius):
        for zone in (self.root / "class/thermal").glob("thermal_zone*"):
            (zone / "temp").write_text("%d\n" % milli_celsius)

    def set_cooling_state(self, state):
        (self.cooling / "cur_state").write_text("%d\n" % state)

    def write(self, path, value):
        path = Path(path)
        self.requests.append((path.name, value))
        value = int(value)
        if path.name == "pwm1":
            if not 0 <= value <= 255:
                raise OSError(errno.EINVAL, "out of range")
            (self.hwmon / "pwm1").write_text("%d\n" % value)
            (self.hwmon / "pwm1_enable").write_text("1\n")
        elif path.name == "pwm1_enable":
            if value == 0:
                (self.hwmon / "pwm1").write_text("255\n")
            elif value == 2:
                state = int((self.cooling / "cur_state").read_text())
                (self.hwmon / "pwm1").write_text("%d\n" % COOLING_LEVELS[state])
            elif value != 1:
                raise OSError(errno.EINVAL, "bad mode")
            (self.hwmon / "pwm1_enable").write_text("%d\n" % value)
        else:
            raise AssertionError("unexpected write to %s" % path)


class FanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.kernel = FakeKernel(self.tmp.name)
        for target, value in (("SYSFS", self.kernel.root), ("sysfs_write", self.kernel.write)):
            patcher = mock.patch.object(fan, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(fan.os, "geteuid", return_value=0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_tool(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = fan.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_status_reports_auto_mode_curve_and_temperatures(self):
        code, out, err = self.run_tool("status")
        self.assertEqual(code, 0, err)
        self.assertIn("mode: auto\n", out)
        self.assertIn("pwm: 0\n", out)
        self.assertIn("cooling_state: 0/4", out)
        self.assertIn("fan_trips: 50C(-5) 60C(-5) 67C(-5) 72C(-5)\n", out)
        self.assertIn("cpul_thermal_zone: 42.0 C", out)
        self.assertIn("cpub_thermal_zone: 42.0 C", out)
        self.assertEqual(self.kernel.requests, [])

    def test_set_writes_pwm1_and_reports_manual(self):
        code, out, err = self.run_tool("set", "128")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.kernel.requests, [("pwm1", 128)])
        self.assertEqual(self.kernel.value("pwm1"), 128)
        self.assertEqual(self.kernel.value("pwm1_enable"), 1)
        self.assertIn("mode: manual\n", out)
        self.assertIn("pwm: 128\n", out)

    def test_set_accepts_full_range(self):
        for pwm in (0, 255):
            code, _, err = self.run_tool("set", str(pwm))
            self.assertEqual(code, 0, err)
            self.assertEqual(self.kernel.value("pwm1"), pwm)

    def test_set_rejects_out_of_range_pwm(self):
        for pwm in ("256", "-1"):
            code, _, err = self.run_tool("set", pwm)
            self.assertEqual(code, 1)
            self.assertIn("0..255", err)
        self.assertEqual(self.kernel.requests, [])
        self.assertEqual(self.kernel.value("pwm1_enable"), 2)

    def test_set_rejects_non_integer_pwm(self):
        with self.assertRaises(SystemExit) as caught:
            self.run_tool("set", "fast")
        self.assertEqual(caught.exception.code, 2)
        self.assertEqual(self.kernel.requests, [])

    def test_set_refuses_hot_cpu_unless_forced(self):
        self.kernel.set_temperature(76000)
        code, _, err = self.run_tool("set", "0")
        self.assertEqual(code, 1)
        self.assertIn("guard 75.0 C", err)
        self.assertEqual(self.kernel.requests, [])
        code, _, err = self.run_tool("set", "0", "--force")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.kernel.value("pwm1"), 0)

    def test_set_requires_root(self):
        with mock.patch.object(fan.os, "geteuid", return_value=1000):
            code, _, err = self.run_tool("set", "255")
        self.assertEqual(code, 1)
        self.assertIn("root is required", err)
        self.assertEqual(self.kernel.requests, [])

    def test_auto_returns_to_cooling_level(self):
        self.assertEqual(self.run_tool("set", "200")[0], 0)
        self.kernel.set_cooling_state(2)
        self.kernel.requests.clear()
        code, out, err = self.run_tool("auto")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.kernel.requests, [("pwm1_enable", 2)])
        self.assertIn("mode: auto\n", out)
        self.assertIn("pwm: 102\n", out)
        self.assertIn("cooling_state: 2/4", out)

    def test_auto_in_auto_mode_reports_auto(self):
        code, out, err = self.run_tool("auto")
        self.assertEqual(code, 0, err)
        self.assertIn("mode: auto\n", out)

    def test_status_reports_full_speed_mode(self):
        self.kernel.write(self.kernel.hwmon / "pwm1_enable", 0)
        code, out, err = self.run_tool("status")
        self.assertEqual(code, 0, err)
        self.assertIn("mode: full\n", out)
        self.assertIn("pwm: 255\n", out)

    def test_missing_hwmon_is_an_error(self):
        (self.kernel.hwmon / "name").write_text("other\n")
        for argv in (("status",), ("set", "100"), ("auto",)):
            code, _, err = self.run_tool(*argv)
            self.assertEqual(code, 1)
            self.assertIn("'pwmfan' not found", err)

    def test_kernel_without_pwm1_enable(self):
        (self.kernel.hwmon / "pwm1_enable").unlink()
        code, out, err = self.run_tool("status")
        self.assertEqual(code, 0, err)
        self.assertIn("mode: n/a (kernel has no pwm1_enable)", out)
        for argv in (("set", "100"), ("auto",)):
            code, _, err = self.run_tool(*argv)
            self.assertEqual(code, 1)
            self.assertIn("pwm1_enable is missing", err)
        self.assertEqual(self.kernel.requests, [])

    def test_readback_mismatch_is_an_error(self):
        def keep_auto(path, value):
            self.kernel.requests.append((Path(path).name, value))
            (self.kernel.hwmon / "pwm1").write_text("%s\n" % value)

        with mock.patch.object(fan, "sysfs_write", keep_auto):
            code, _, err = self.run_tool("set", "255")
        self.assertEqual(code, 1)
        self.assertIn("readback", err)

    def test_write_error_is_reported(self):
        def refuse(path, value):
            raise fan.FanError("cannot write %s: [Errno 95] Operation not supported" % path)

        with mock.patch.object(fan, "sysfs_write", refuse):
            code, _, err = self.run_tool("auto")
        self.assertEqual(code, 1)
        self.assertIn("Operation not supported", err)


if __name__ == "__main__":
    unittest.main()
