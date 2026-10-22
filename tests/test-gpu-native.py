#!/usr/bin/env python3
"""Host-only native GPU helper and pinned display-artifact checks; no GPU use."""

import ctypes.util
import hashlib
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import unittest


GPU = Path(__file__).resolve().parents[1] / "tools/gpu"
DIST = GPU / "dist"
KMSCUBE_SHA256 = "44cde9a52f4b348f5376bca49c04c1bd24592385b5fea8ba0ac0bd0446a331ed"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def checksums(directory, manifest):
    for line in (directory / manifest).read_text().splitlines():
        checksum, name = line.split("  ", 1)
        path = directory / name
        if not path.resolve().is_relative_to(directory.resolve()):
            raise ValueError("checksum entry escapes its directory")
        yield checksum, path


class BuildInputTests(unittest.TestCase):
    def test_vendored_header_checksums(self):
        entries = list(checksums(GPU / "include", "SHA256SUMS"))
        self.assertEqual(len(entries), 8)
        for expected, path in entries:
            with self.subTest(path=path.name):
                self.assertEqual(digest(path), expected)

    def test_builder_help_and_syntax(self):
        script = str(GPU / "build-native-smoke.sh")
        subprocess.run(["bash", "-n", script], check=True, capture_output=True)
        result = subprocess.run(["bash", script, "--help"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--out-dir", result.stdout)

    def test_builder_rejects_tampered_header_before_compilation(self):
        with tempfile.TemporaryDirectory(prefix="a7s-header-integrity-") as directory:
            temporary = Path(directory)
            headers = temporary / "include"
            shutil.copytree(GPU / "include", headers)
            with (headers / "GLES2/gl2.h").open("a") as output:
                output.write("\n/* integrity test mutation */\n")
            rootfs = temporary / "rootfs"
            rootfs.mkdir()
            build = temporary / "build"
            result = subprocess.run(
                ["bash", str(GPU / "build-native-smoke.sh"), "--headers", str(headers),
                 "--rootfs", str(rootfs), "--out-dir", str(build)],
                capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("GLES2/gl2.h: FAILED", result.stdout)
            self.assertFalse((build / "a7s-gpu-native-smoke").exists())


class NativeHelperTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compiler = shutil.which("cc")
        egl = ctypes.util.find_library("EGL")
        gles = ctypes.util.find_library("GLESv2")
        if not compiler or not egl or not gles:
            raise unittest.SkipTest("host C compiler and EGL/GLES runtime libraries required")
        cls.directory = tempfile.TemporaryDirectory(prefix="a7s-native-host-test-")
        cls.addClassCleanup(cls.directory.cleanup)
        cls.binary = Path(cls.directory.name) / "native-host"
        result = subprocess.run(
            [compiler, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
             "-DEGL_NO_PLATFORM_SPECIFIC_TYPES", "-I" + str(GPU / "include"),
             str(GPU / "a7s-gpu-native-smoke.c"), "-Wl,-l:" + egl,
             "-Wl,-l:" + gles, "-o", str(cls.binary)], capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError("host helper compilation failed: " + result.stderr)

    def run_helper(self, *arguments):
        return subprocess.run([str(self.binary), *arguments], capture_output=True,
                              text=True, timeout=10)

    def test_self_test_never_creates_gpu_context(self):
        result = self.run_helper("--self-test")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("SELF-TEST PASS", result.stdout)
        self.assertNotIn("EGL platform=", result.stdout)

    def test_invalid_arguments_fail_before_gpu_context(self):
        invalid = [("--width", "0"), ("--width", "4097"), ("--height", "-1"),
                   ("--height", "4097"), ("--seconds", "-1"), ("--seconds", "3601"),
                   ("--width", "1x"), ("--height", ""), ("--seconds", "1.5"),
                   ("--width", "999999999999999999999999"), ("--unknown",),
                   ("--width",), ("positional",)]
        for arguments in invalid:
            with self.subTest(arguments=arguments):
                result = self.run_helper(*arguments)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertNotIn("EGL platform=", result.stdout)

    def test_valid_boundary_arguments_and_help(self):
        for arguments in (("--width", "1", "--height", "4096", "--seconds", "3600"),
                          ("--width", "4096", "--height", "1", "--seconds", "0")):
            result = self.run_helper(*arguments, "--self-test")
            self.assertEqual(result.returncode, 0, result.stderr)
        result = self.run_helper("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("No display scanout", result.stdout)
        self.assertIn("not a performance benchmark", result.stdout)


class KmscubeArtifactTests(unittest.TestCase):
    def test_independent_checksums_and_manifest_agree(self):
        entries = list(checksums(DIST, "kmscube.sha256"))
        self.assertEqual({path.name for _, path in entries},
                         {"kmscube", "kmscube-manifest.json", "kmscube-COPYING",
                          "kmscube-build.log"})
        for expected, path in entries:
            with self.subTest(path=path.name):
                self.assertEqual(digest(path), expected)
        manifest = json.loads((DIST / "kmscube-manifest.json").read_text())
        self.assertEqual(manifest["artifact"]["sha256"], KMSCUBE_SHA256)
        self.assertEqual(digest(DIST / "kmscube"), KMSCUBE_SHA256)
        self.assertEqual(manifest["artifact"]["bytes"], (DIST / "kmscube").stat().st_size)
        self.assertFalse(manifest["source"]["modifications"])
        self.assertFalse(manifest["build"]["features"]["gstreamer_video_decoder"])

    def test_binary_is_arm64_with_private_runtime_dependencies(self):
        elf = (DIST / "kmscube").read_bytes()
        self.assertEqual(elf[:6], b"\x7fELF\x02\x01")
        self.assertEqual(struct.unpack_from("<H", elf, 18)[0], 183)
        tool = shutil.which("readelf")
        if not tool:
            self.skipTest("readelf unavailable; ELF identity checked")
        dynamic = subprocess.check_output([tool, "-d", str(DIST / "kmscube")], text=True)
        needed = re.findall(r"Shared library: \[(.*?)\]", dynamic)
        manifest = json.loads((DIST / "kmscube-manifest.json").read_text())
        self.assertEqual(needed, manifest["build"]["needed"])
        self.assertTrue({"libgbm.so.1", "libEGL.so.1", "libGLESv2.so.2",
                         "libdrm.so.2"}.issubset(needed))
        self.assertNotRegex(dynamic, r"\((RPATH|RUNPATH)\)")

    def test_required_copyright_notices_are_retained(self):
        notice = (DIST / "kmscube-COPYING").read_text()
        for owner in ("Rob Clark", "Arvin Schnell", "Intel Corporation", "Google, Inc.",
                      "Aaftab Munshi", "Khronos", "Apache License"):
            with self.subTest(owner=owner):
                self.assertIn(owner, notice)


if __name__ == "__main__":
    unittest.main(verbosity=2)
