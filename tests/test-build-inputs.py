#!/usr/bin/env python3
"""Host-only tests for kernel, boot0 and FIP build-input handling."""

import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


DEBIAN = Path(__file__).resolve().parents[1]
INSTALL_KERNEL = DEBIAN / "tools/install-kernel.sh"
BUILD_BOOT = DEBIAN / "tools/build-boot-chain.sh"


FAKE_MAKE = r'''#!/usr/bin/env python3
import os
from pathlib import Path
import sys

with open(os.environ["MAKE_LOG"], "a", encoding="utf-8") as log:
    log.write(" ".join(sys.argv[1:]) + "\n")

args = sys.argv[1:]
kernel = Path(args[args.index("-C") + 1])
if "modules_install" in args:
    if os.environ.get("FAIL_MODULES_INSTALL") == "1":
        sys.exit(9)
    observe = os.environ.get("ROOTFS_OBSERVE")
    if observe:
        rootfs = Path(observe)
        image = rootfs / "extlinux/Image"
        dtb = rootfs / "extlinux/sunxi.dtb"
        old_module = (rootfs / "lib/modules/5.15.147-21-a733/"
                      "kernel/drivers/old/old.ko")
        if image.read_bytes() != b"old-image\n":
            sys.exit(23)
        if dtb.read_bytes() != b"old-dtb\n":
            sys.exit(24)
        if old_module.read_bytes() != b"old-module\n":
            sys.exit(25)
    release = next(x.split("=", 1)[1] for x in args if x.startswith("KERNELRELEASE="))
    install = Path(next(x.split("=", 1)[1] for x in args if x.startswith("INSTALL_MOD_PATH=")))
    module = install / "lib/modules" / release / "kernel/drivers/test/test.ko"
    module.parent.mkdir(parents=True, exist_ok=True)
    module.write_bytes(b"module\n")
    sys.exit(0)

if os.environ.get("FAIL_BUILD") == "1":
    sys.exit(9)

image = kernel / "arch/arm64/boot/Image"
image.parent.mkdir(parents=True, exist_ok=True)
image.write_bytes(b"kernel-image\n")
if os.environ.get("SKIP_DTB") != "1":
    dtb = kernel / "arch/arm64/boot/dts/allwinner/sun60i-a733-cubie-a7s.dtb"
    dtb.parent.mkdir(parents=True, exist_ok=True)
    dtb.write_bytes(b"kernel-dtb\n")
(kernel / "modules.order").write_text("kernel/drivers/test/test.ko\n", encoding="ascii")
'''


FAKE_MV = r'''#!/usr/bin/env python3
import os
from pathlib import Path
import sys

args = sys.argv[1:]
fail_new = os.environ.get("MV_FAIL_NEW", "")
fail_dst = os.environ.get("MV_FAIL_DST", "")
log = os.environ.get("MV_LOG")
if log:
    with open(log, "a", encoding="utf-8") as stream:
        stream.write(" ".join(args) + "\n")
if (fail_new and fail_dst and len(args) >= 2 and
        fail_new in args[-2] and args[-1] == fail_dst):
    sys.exit(17)
os.execv("/usr/bin/mv", ["/usr/bin/mv", *args])
'''


FAKE_BOOT_BUILDER = r'''#!/usr/bin/env python3
import os
from pathlib import Path
import sys

root = Path(os.getcwd())
with open(os.environ["BOOT_LOG"], "a", encoding="utf-8") as log:
    log.write("builder\n")
boot0 = root / "build/boot0_sdcard_sun60iw2p1.bin"
fip = root / "build/fip.bin"
boot0.parent.mkdir(parents=True, exist_ok=True)
data = bytearray(512)
data[4:12] = b"eGON.BT0" if os.environ.get("BAD_BOOT0") != "1" else b"BAD.BT0!"
boot0.write_bytes(data)
data = bytearray(512)
data[0:4] = b"\x01\x00\x64\xaa" if os.environ.get("BAD_FIP") != "1" else b"nope"
fip.write_bytes(data)
'''


class KernelInstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="a7s-kernel-inputs-")
        self.root = Path(self.tmp.name)
        self.kernel = self.root / "linux"
        self.rootfs = self.root / "rootfs"
        self.bin = self.root / "bin"
        self.manifest = self.root / "kernel-inputs.sha256"
        self.log = self.root / "make.log"
        self.kernel.mkdir()
        (self.kernel / ".config").write_text("CONFIG_TEST=y\n", encoding="ascii")
        (self.rootfs / "extlinux").mkdir(parents=True)
        (self.rootfs / "lib/modules").mkdir(parents=True)
        self.bin.mkdir()
        make = self.bin / "make"
        make.write_text(FAKE_MAKE, encoding="utf-8")
        make.chmod(0o755)
        mv = self.bin / "mv"
        mv.write_text(FAKE_MV, encoding="utf-8")
        mv.chmod(0o755)
        self.env = {
            "PATH": str(self.bin) + os.pathsep + os.defpath,
            "MAKE_LOG": str(self.log),
            "JOBS": "1",
            "LC_ALL": "C",
        }

    def tearDown(self):
        self.tmp.cleanup()

    def run_install(self, extra_env=None):
        env = dict(self.env)
        env.update(extra_env or {})
        return subprocess.run(
            ["bash", str(INSTALL_KERNEL), "--kernel", str(self.kernel),
             "--rootfs", str(self.rootfs), "--manifest", str(self.manifest),
             "--release", "5.15.147-21-a733"],
            env=env, capture_output=True, text=True, timeout=20)

    def make_calls(self):
        if not self.log.exists():
            return []
        return self.log.read_text(encoding="utf-8").splitlines()

    def write_old_state(self):
        image = self.rootfs / "extlinux/Image"
        dtb = self.rootfs / "extlinux/sunxi.dtb"
        image.write_bytes(b"old-image\n")
        dtb.write_bytes(b"old-dtb\n")
        old_module = (self.rootfs / "lib/modules/5.15.147-21-a733/"
                      "kernel/drivers/old/old.ko")
        old_module.parent.mkdir(parents=True)
        old_module.write_bytes(b"old-module\n")
        self.manifest.write_text("# old manifest\n", encoding="ascii")
        return image, dtb, old_module

    def assert_old_state(self, image, dtb, old_module):
        self.assertEqual(image.read_bytes(), b"old-image\n")
        self.assertEqual(dtb.read_bytes(), b"old-dtb\n")
        self.assertEqual(old_module.read_bytes(), b"old-module\n")
        self.assertEqual(self.manifest.read_text(encoding="ascii"),
                         "# old manifest\n")
        self.assertEqual(list(self.rootfs.glob(".a7s-kernel-*")), [])

    def test_builds_image_dtbs_and_modules_before_modules_install(self):
        completed = self.run_install()
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        calls = self.make_calls()
        builds = [i for i, line in enumerate(calls)
                  if line.rstrip().endswith("Image dtbs modules")]
        installs = [i for i, line in enumerate(calls) if "modules_install" in line]
        self.assertEqual(len(builds), 1, calls)
        self.assertEqual(len(installs), 1, calls)
        self.assertLess(builds[0], installs[0], calls)
        self.assertIn("BSP_TOP=bsp/", calls[builds[0]])
        self.assertIn("KERNEL_SRC_DIR=", calls[builds[0]])

    def test_copies_only_built_artifacts_and_hashes_them(self):
        completed = self.run_install()
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        for name, payload in (("Image", b"kernel-image\n"),
                              ("sunxi.dtb", b"kernel-dtb\n")):
            self.assertEqual((self.rootfs / "extlinux" / name).read_bytes(), payload)
        lines = [line for line in self.manifest.read_text(encoding="utf-8").splitlines()
                 if line and not line.startswith("#")]
        self.assertGreaterEqual(len(lines), 5, lines)
        self.assertTrue(any(line.endswith("/kernel/drivers/test/test.ko") for line in lines),
                        lines)
        check = subprocess.run(["sha256sum", "-c", str(self.manifest)],
                               cwd=self.root, capture_output=True, text=True)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)

    def test_missing_dtb_fails_before_install(self):
        completed = self.run_install({"SKIP_DTB": "1"})
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("missing kernel artifact", completed.stderr)
        self.assertFalse(any("modules_install" in line for line in self.make_calls()))
        self.assertFalse((self.rootfs / "extlinux/Image").exists())

    def test_build_failure_leaves_no_partial_module_tree(self):
        completed = self.run_install({"FAIL_BUILD": "1"})
        self.assertNotEqual(completed.returncode, 0)
        self.assertFalse(any("modules_install" in line for line in self.make_calls()))
        self.assertFalse((self.rootfs / "lib/modules/5.15.147-21-a733").exists())

    def test_modules_install_failure_preserves_old_state(self):
        image, dtb, old_module = self.write_old_state()
        completed = self.run_install({"FAIL_MODULES_INSTALL": "1"})
        self.assertNotEqual(completed.returncode, 0)
        self.assert_old_state(image, dtb, old_module)

    def test_modules_install_sees_only_old_artifacts(self):
        image, dtb, old_module = self.write_old_state()
        completed = self.run_install({"ROOTFS_OBSERVE": str(self.rootfs)})
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertFalse(old_module.exists())
        self.assertEqual(image.read_bytes(), b"kernel-image\n")
        self.assertEqual(dtb.read_bytes(), b"kernel-dtb\n")

    def test_module_tree_rename_failure_rolls_back_all_paths(self):
        image, dtb, old_module = self.write_old_state()
        mv_log = self.root / "mv.log"
        completed = self.run_install({
            "MV_FAIL_NEW": "/new/lib/modules/",
            "MV_FAIL_DST": str(self.rootfs / "lib/modules/5.15.147-21-a733"),
            "MV_LOG": str(mv_log),
        })
        self.assertNotEqual(completed.returncode, 0)
        self.assert_old_state(image, dtb, old_module)
        self.assertTrue(mv_log.exists())
        self.assertIn("/new/lib/modules/", mv_log.read_text(encoding="utf-8"))

    def test_image_rename_failure_rolls_back_all_paths(self):
        image, dtb, old_module = self.write_old_state()
        completed = self.run_install({
            "MV_FAIL_NEW": "/new/extlinux/Image",
            "MV_FAIL_DST": str(self.rootfs / "extlinux/Image"),
        })
        self.assertNotEqual(completed.returncode, 0)
        self.assert_old_state(image, dtb, old_module)

    def test_removes_old_module_tree_only_after_staged_install(self):
        old = self.rootfs / "lib/modules/5.15.147-21-a733/old.ko"
        old.parent.mkdir(parents=True)
        old.write_bytes(b"old")
        completed = self.run_install()
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertFalse(old.exists())
        self.assertTrue((self.rootfs / "lib/modules/5.15.147-21-a733/"
                         "kernel/drivers/test/test.ko").exists())

    def test_manifest_detects_changed_installed_artifact(self):
        completed = self.run_install()
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        (self.rootfs / "extlinux/Image").write_bytes(b"changed\n")
        check = subprocess.run(["sha256sum", "-c", str(self.manifest)],
                               cwd=self.root, capture_output=True, text=True)
        self.assertNotEqual(check.returncode, 0)

    def test_configure_rootfs_uses_the_same_installer(self):
        source = (DEBIAN / "configure-rootfs.sh").read_text(encoding="utf-8")
        self.assertIn("tools/install-kernel.sh", source)
        self.assertNotIn('INSTALL_MOD_PATH="$R" \\\n  modules_install', source)

    def test_build_image_builds_boot_chain_and_checks_manifests(self):
        source = (DEBIAN / "build-image.sh").read_text(encoding="utf-8")
        self.assertIn("tools/build-boot-chain.sh", source)
        self.assertIn("--skip-boot-build", source)
        self.assertIn('sha256sum -c --quiet "$INPUT_MANIFEST"', source)
        self.assertIn("debian-trixie-a7s-current.sha256", source)


class BootChainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="a7s-boot-inputs-")
        self.root = Path(self.tmp.name)
        self.boot0_dir = self.root / "boot0-A7S"
        (self.boot0_dir / "build").mkdir(parents=True)
        self.builder = self.boot0_dir / "build_boot.sh"
        self.builder.write_text(FAKE_BOOT_BUILDER, encoding="utf-8")
        self.builder.chmod(0o755)
        self.manifest = self.root / "boot-inputs.sha256"
        self.log = self.root / "boot.log"
        self.env = {"BOOT_LOG": str(self.log), "LC_ALL": "C"}

    def tearDown(self):
        self.tmp.cleanup()

    def run_boot(self, *extra, env=None):
        merged = dict(self.env)
        merged.update(env or {})
        return subprocess.run(
            ["bash", str(BUILD_BOOT), "--boot0-dir", str(self.boot0_dir),
             "--builder", str(self.builder), "--manifest", str(self.manifest),
             *extra],
            env=merged, capture_output=True, text=True, timeout=20)

    def test_builds_and_hashes_boot0_and_fip(self):
        completed = self.run_boot()
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertEqual(self.log.read_text(encoding="utf-8").strip(), "builder")
        check = subprocess.run(["sha256sum", "-c", str(self.manifest)],
                               cwd=self.root, capture_output=True, text=True)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)

    def test_bad_boot0_magic_is_rejected(self):
        completed = self.run_boot(env={"BAD_BOOT0": "1"})
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("boot0 magic", completed.stderr)
        self.assertFalse(self.manifest.exists())

    def test_bad_fip_magic_is_rejected(self):
        completed = self.run_boot(env={"BAD_FIP": "1"})
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("FIP magic", completed.stderr)
        self.assertFalse(self.manifest.exists())

    def test_skip_build_still_validates_existing_artifacts(self):
        completed = self.run_boot(env={"BAD_BOOT0": "1"})
        self.assertNotEqual(completed.returncode, 0)
        self.log.unlink(missing_ok=True)
        completed = self.run_boot("--skip-build")
        self.assertNotEqual(completed.returncode, 0)
        self.assertFalse(self.log.exists())


if __name__ == "__main__":
    unittest.main()
