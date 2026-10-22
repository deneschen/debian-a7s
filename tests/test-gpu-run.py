#!/usr/bin/env python3
"""Host-only tests for the private GPU launcher; no GPU libraries are loaded."""

import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "tools/gpu/a7s-gpu-run"
MODULE = runpy.run_path(str(SCRIPT))
Failure = MODULE["Failure"]
private_prefix = MODULE["private_prefix"]
private_environment = MODULE["private_environment"]


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="a7s-gpu-launch-test-")
        self.addCleanup(self.directory.cleanup)
        self.prefix = Path(self.directory.name) / "private runtime"
        for relative in MODULE["REQUIRED"]:
            path = self.prefix / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()

    def launch(self, *arguments, env=None):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--prefix", str(self.prefix), *arguments],
            env=env, capture_output=True, text=True)

    def test_complete_private_runtime(self):
        self.assertEqual(private_prefix(str(self.prefix)), self.prefix)

    def test_missing_runtime_file_rejected(self):
        (self.prefix / "dri/pvr_dri.so").unlink()
        with self.assertRaises(OSError):
            private_prefix(str(self.prefix))

    def test_library_symlink_inside_prefix_accepted(self):
        link = self.prefix / "lib/libEGL.so.1"
        link.rename(link.with_name("libEGL.so.1.0.0"))
        link.symlink_to("libEGL.so.1.0.0")
        self.assertEqual(private_prefix(str(self.prefix)), self.prefix)

    def test_file_symlink_outside_prefix_rejected(self):
        outside = Path(self.directory.name) / "external.so"
        outside.touch()
        link = self.prefix / "lib/libEGL.so.1"
        link.unlink()
        link.symlink_to(outside)
        with self.assertRaises(Failure):
            private_prefix(str(self.prefix))

    def test_directory_symlink_outside_prefix_rejected(self):
        old = self.prefix / "dri"
        old.rename(self.prefix.parent / "external-dri")
        old.symlink_to(self.prefix.parent / "external-dri", target_is_directory=True)
        with self.assertRaises(Failure):
            private_prefix(str(self.prefix))

    def test_prefix_path_separator_rejected(self):
        bad = self.prefix.with_name("bad:prefix")
        self.prefix.rename(bad)
        with self.assertRaises(Failure):
            private_prefix(str(bad))

    def test_prefix_alternative_loader_separator_rejected(self):
        bad = self.prefix.with_name("bad;prefix")
        self.prefix.rename(bad)
        with self.assertRaises(Failure):
            private_prefix(str(bad))

    def test_prefix_loader_token_rejected(self):
        bad = self.prefix.with_name("bad$ORIGIN")
        self.prefix.rename(bad)
        with self.assertRaises(Failure):
            private_prefix(str(bad))

    def test_inherited_gpu_overrides_replaced_without_preload(self):
        inherited = {
            "PATH": "/usr/bin:/bin", "HOME": "/home/test", "LANG": "C",
            "LD_PRELOAD": "/bad.so", "LD_AUDIT": "/bad-audit.so",
            "LD_LIBRARY_PATH": "/bad/lib", "LIBGL_ALWAYS_SOFTWARE": "1",
            "LIBGL_ALWAYS_INDIRECT": "1", "GALLIUM_DRIVER": "llvmpipe",
            "MESA_LOADER_DRIVER_OVERRIDE": "swrast", "DRI_PRIME": "1",
            "MESA_EXTENSION_OVERRIDE": "bad", "MESA_GLES_VERSION_OVERRIDE": "9.9",
            "__EGL_VENDOR_LIBRARY_FILENAMES": "/bad.json",
            "__GLX_VENDOR_LIBRARY_NAME": "bad", "GBM_BACKEND": "bad",
            "GBM_BACKENDS_PATH": "/bad", "EGL_PLATFORM": "wayland",
            "EGL_DISPLAY": "bad", "DISPLAY": ":1", "WAYLAND_DISPLAY": "wayland-1",
            "XAUTHORITY": "/secret-cookie-path",
        }
        original = dict(inherited)
        env, settings, cleared = private_environment(self.prefix, "surfaceless", inherited)
        self.assertEqual(inherited, original)
        self.assertEqual(env, {"PATH": "/usr/bin:/bin", "HOME": "/home/test",
                               "LANG": "C", **settings})
        self.assertEqual(env["LD_LIBRARY_PATH"], str(self.prefix / "lib"))
        self.assertEqual(env["MESA_LOADER_DRIVER_OVERRIDE"], "pvr")
        self.assertIn("LD_PRELOAD", cleared)
        self.assertNotIn("LD_PRELOAD", env)
        self.assertNotIn("LD_AUDIT", env)

    def test_gbm_uses_mesa_drm_name(self):
        env, _, _ = private_environment(self.prefix, "gbm", {})
        self.assertEqual(env["EGL_PLATFORM"], "drm")
        self.assertFalse(any("DEVICE" in name for name in env))

    def test_x11_preserves_only_its_display_transport(self):
        inherited = {"DISPLAY": ":2", "XAUTHORITY": "/tmp/cookie",
                     "WAYLAND_DISPLAY": "wayland-0", "XDG_RUNTIME_DIR": "/run/user/1000"}
        env, _, _ = private_environment(self.prefix, "x11", inherited)
        self.assertEqual(env["DISPLAY"], ":2")
        self.assertEqual(env["XAUTHORITY"], "/tmp/cookie")
        self.assertNotIn("WAYLAND_DISPLAY", env)
        with self.assertRaises(Failure):
            private_environment(self.prefix, "x11", {})

    def test_wayland_requires_transport_and_preserves_runtime(self):
        inherited = {"WAYLAND_DISPLAY": "wayland-0", "XDG_RUNTIME_DIR": "/run/user/1000",
                     "DISPLAY": ":2", "XAUTHORITY": "/tmp/cookie"}
        env, _, _ = private_environment(self.prefix, "wayland", inherited)
        self.assertEqual(env["WAYLAND_DISPLAY"], "wayland-0")
        self.assertEqual(env["XDG_RUNTIME_DIR"], "/run/user/1000")
        self.assertNotIn("DISPLAY", env)
        self.assertNotIn("XAUTHORITY", env)
        for values in ({}, {"WAYLAND_DISPLAY": "wayland-0"},
                       {"WAYLAND_DISPLAY": "wayland-0", "XDG_RUNTIME_DIR": "relative"}):
            with self.assertRaises(Failure):
                private_environment(self.prefix, "wayland", values)

    def test_dry_run_does_not_execute_or_dump_other_environment(self):
        marker = self.prefix / "must-not-exist"
        result = self.launch("--dry-run", "--backend", "gbm", "--", sys.executable,
                             "-c", "from pathlib import Path; Path(%r).touch()" % str(marker),
                             env={"PATH": os.defpath, "PRIVATE_TOKEN": "not-for-output"})
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["settings"]["EGL_PLATFORM"], "drm")
        self.assertNotIn("PRIVATE_TOKEN", result.stdout)
        self.assertNotIn("not-for-output", result.stdout)
        self.assertFalse(marker.exists())

    def test_exec_preserves_arguments_environment_and_exit_status(self):
        program = ("import json, os, sys; print(json.dumps([sys.argv[1:], "
                   "os.environ['LD_LIBRARY_PATH'], os.environ['EGL_PLATFORM']])); sys.exit(17)")
        arguments = ["a space", "$HOME", ";not-a-shell-command", "--flag=value"]
        result = self.launch("--backend", "surfaceless", "--", sys.executable,
                             "-c", program, *arguments, env={"PATH": os.defpath})
        self.assertEqual(result.returncode, 17, result.stderr)
        self.assertEqual(json.loads(result.stdout),
                         [arguments, str(self.prefix / "lib"), "surfaceless"])

    def test_missing_application_and_unknown_backend_are_errors(self):
        self.assertEqual(self.launch().returncode, 2)
        self.assertEqual(self.launch("--backend", "auto", "--", "true").returncode, 2)
        self.assertEqual(self.launch("--", "/a7s-missing-application").returncode, 127)


if __name__ == "__main__":
    unittest.main(verbosity=2)
