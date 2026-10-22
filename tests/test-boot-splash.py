#!/usr/bin/env python3
"""Host tests for the framebuffer boot animation."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "tools/system/a7s-boot-splash.c"
SERVICE = ROOT / "tools/system/a7s-boot-splash.service"
RULES = ROOT / "tools/system/a7s-boot-splash.rules"
SHUTDOWN = ROOT / "tools/system/a7s-boot-splash-shutdown"


def compile_binary(output, cross=False):
    compiler = "aarch64-linux-gnu-gcc" if cross else "gcc"
    command = [
        compiler,
        "-O2",
        "-Wall",
        "-Wextra",
        "-Werror",
        "-std=gnu11",
    ]
    if cross:
        command.append("-static")
    command.extend(["-o", str(output), str(SOURCE), "-lm"])
    subprocess.run(command, check=True, timeout=60)


def read_ppm(path):
    data = path.read_bytes()
    magic, size, maximum, pixels = data.split(b"\n", 3)
    width, height = (int(value) for value in size.split())
    return magic, width, height, int(maximum), pixels


class BootSplashTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="a7s-boot-splash-")
        cls.dir = Path(cls.tmp.name)
        cls.native = cls.dir / "a7s-boot-splash"
        compile_binary(cls.native)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_binary(self, *args, expected=0):
        result = subprocess.run(
            [str(self.native), *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=30,
        )
        self.assertEqual(
            result.returncode,
            expected,
            result.stderr.decode("utf-8", "replace"),
        )
        return result

    def test_selftest(self):
        self.run_binary("--selftest")

    def test_usage_errors(self):
        self.run_binary(expected=2)
        self.run_binary("--unknown", expected=2)
        self.run_binary("--render-test", expected=2)

    def test_render_test_card(self):
        path = self.dir / "test.ppm"
        self.run_binary("--render-test", str(path))
        magic, width, height, maximum, pixels = read_ppm(path)
        self.assertEqual((magic, width, height, maximum), (b"P6", 1920, 1080, 255))
        self.assertEqual(len(pixels), width * height * 3)
        colors = {
            pixels[index:index + 3]
            for index in range(0, len(pixels), 3 * 997)
        }
        self.assertGreater(len(colors), 20)
        self.assertGreater(max(pixels), 240)

    def test_boot_frame_differs_from_test_card(self):
        test = self.dir / "test.ppm"
        boot = self.dir / "boot.ppm"
        self.run_binary("--render-test", str(test))
        self.run_binary("--render-boot", str(boot))
        test_data = read_ppm(test)[4]
        boot_data = read_ppm(boot)[4]
        self.assertEqual(len(test_data), len(boot_data))
        self.assertNotEqual(test_data, boot_data)

    def test_cross_binary_is_static_aarch64(self):
        cross = self.dir / "a7s-boot-splash-aarch64"
        compile_binary(cross, cross=True)
        self.assertLess(cross.stat().st_size, 2 * 1024 * 1024)
        description = subprocess.run(
            ["file", str(cross)],
            check=True,
            stdout=subprocess.PIPE,
            text=True,
            timeout=10,
        ).stdout
        self.assertIn("ARM aarch64", description)
        self.assertIn("statically linked", description)

    def test_udev_trigger_does_not_block_a_target(self):
        service = SERVICE.read_text(encoding="utf-8")
        rules = RULES.read_text(encoding="utf-8")
        self.assertIn("DefaultDependencies=no", service)
        self.assertIn("ExecStart=/usr/local/bin/a7s-boot-splash --boot", service)
        self.assertNotIn("WantedBy=", service)
        self.assertNotIn("Before=", service)
        self.assertIn('KERNEL=="fb0"', rules)
        self.assertIn(
            'ENV{SYSTEMD_WANTS}+="a7s-boot-splash.service"', rules
        )
        self.assertTrue(os.access(SHUTDOWN, os.R_OK))


if __name__ == "__main__":
    unittest.main()
