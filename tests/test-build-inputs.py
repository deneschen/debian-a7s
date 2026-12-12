#!/usr/bin/env python3
"""Host-only tests for kernel, boot0 and FIP build-input handling."""

import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest


DEBIAN = Path(__file__).resolve().parents[1]
INSTALL_KERNEL = DEBIAN / "tools/install-kernel.sh"
BUILD_BOOT = DEBIAN / "tools/build-boot-chain.sh"
BUILD_IMAGE = DEBIAN / "build-image.sh"
VALIDATE_SEED = DEBIAN / "tools/validate-seed.sh"
GPU_MANIFEST = DEBIAN / "tools/write-gpu-manifest.sh"


FAKE_MAKE = r'''#!/usr/bin/env python3
import os
from pathlib import Path
import sys

with open(os.environ["MAKE_LOG"], "a", encoding="utf-8") as log:
    log.write(" ".join(sys.argv[1:]) + "\n")

args = sys.argv[1:]
kernel = Path(args[args.index("-C") + 1])
if "olddefconfig" in args:
    if os.environ.get("REQUIRE_GENERATED_MISSING") == "1":
        autoconf = kernel / "include/generated/autoconf.h"
        auto_conf = kernel / "include/config/auto.conf"
        if autoconf.exists() or auto_conf.exists():
            sys.exit(41)
    if os.environ.get("SKIP_CONFIG_SYNC") != "1":
        autoconf = kernel / "include/generated/autoconf.h"
        auto_conf = kernel / "include/config/auto.conf"
        autoconf.parent.mkdir(parents=True, exist_ok=True)
        auto_conf.parent.mkdir(parents=True, exist_ok=True)
        autoconf.write_bytes(b"#define CONFIG_TEST 1\n")
        auto_conf.write_bytes(b"CONFIG_TEST=y\n")
    sys.exit(0)
if os.environ.get("REQUIRE_AUTOGEN") == "1":
    kcflags = next(x.split("=", 1)[1] for x in args if x.startswith("KCFLAGS="))
    include = next(part[2:] for part in kcflags.split() if part.startswith("-I"))
    header = Path(include) / "sunxi-autogen.h"
    expected = (b'#define AW_BSP_VERSION "linux-5.15.147-a7s, '
                b'ported from linux-a733, RadxaOS SDK"\n')
    if header.read_bytes() != expected:
        sys.exit(31)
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
fail_restore = os.environ.get("MV_FAIL_RESTORE", "")
fail_dst = os.environ.get("MV_FAIL_DST", "")
log = os.environ.get("MV_LOG")
if log:
    with open(log, "a", encoding="utf-8") as stream:
        stream.write(" ".join(args) + "\n")
if (fail_new and fail_dst and len(args) >= 2 and
        fail_new in args[-2] and args[-1] == fail_dst):
    sys.exit(17)
if (fail_restore and fail_dst and len(args) >= 2 and
        fail_restore in args[-2] and args[-1] == fail_dst):
    sys.exit(18)
os.execv("/usr/bin/mv", ["/usr/bin/mv", *args])
'''


FAKE_BOOT_BUILDER = r'''#!/usr/bin/env python3
import os
from pathlib import Path
import sys

root = Path(os.getcwd())
with open(os.environ["BOOT_LOG"], "a", encoding="utf-8") as log:
    log.write("builder\n")
if os.environ.get("STALE_BUILD") == "1":
    sys.exit(0)
boot0 = root / "build/boot0_sdcard_sun60iw2p1.bin"
fip = root / "build/fip.bin"
boot0.parent.mkdir(parents=True, exist_ok=True)
data = bytearray(512)
data[4:12] = b"eGON.BT0" if os.environ.get("BAD_BOOT0") != "1" else b"BAD.BT0!"
boot0.write_bytes(data)
data = bytearray(512)
data[0:4] = b"\x01\x00\x64\xaa" if os.environ.get("BAD_FIP") != "1" else b"nope"
fip.write_bytes(data)
if os.environ.get("MUTATE_SOURCE") == "1":
    with (root / "tracked.txt").open("a", encoding="ascii") as stream:
        stream.write("changed during build\n")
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
        (self.kernel / "include/generated").mkdir(parents=True)
        (self.kernel / "include/config").mkdir(parents=True)
        (self.kernel / "include/generated/autoconf.h").write_text(
            "#define CONFIG_TEST 1\n", encoding="ascii")
        (self.kernel / "include/config/auto.conf").write_text(
            "CONFIG_TEST=y\n", encoding="ascii")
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

    def test_generates_missing_autoconf_before_build(self):
        autoconf = self.kernel / "include/generated/autoconf.h"
        auto_conf = self.kernel / "include/config/auto.conf"
        autoconf.unlink()
        auto_conf.unlink()
        completed = self.run_install()
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        calls = self.make_calls()
        syncs = [i for i, line in enumerate(calls)
                 if line.rstrip().endswith("olddefconfig")]
        builds = [i for i, line in enumerate(calls)
                  if line.rstrip().endswith("Image dtbs modules")]
        self.assertEqual(len(syncs), 1, calls)
        self.assertEqual(len(builds), 1, calls)
        self.assertLess(syncs[0], builds[0], calls)
        manifest = self.manifest.read_text(encoding="utf-8")
        self.assertIn("# kernel_config_sync_changed=yes", manifest)
        self.assertIn("# kernel_autoconf_before_sha256=missing", manifest)
        self.assertIn("# kernel_auto_conf_before_sha256=missing", manifest)
        self.assertTrue(autoconf.is_file())
        self.assertTrue(auto_conf.is_file())
        manifest = self.manifest.read_text(encoding="utf-8")
        self.assertIn("# kernel_config_sync=generated", manifest)
        for path in (self.kernel / ".config", autoconf, auto_conf):
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertIn(f"# {self._hash_key(path)}={digest}", manifest)

    def test_missing_autoconf_after_sync_fails_before_build(self):
        (self.kernel / "include/generated/autoconf.h").unlink()
        (self.kernel / "include/config/auto.conf").unlink()
        completed = self.run_install({"SKIP_CONFIG_SYNC": "1"})
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("kernel config sync produced no", completed.stderr)
        self.assertFalse(any(line.rstrip().endswith("Image dtbs modules")
                             for line in self.make_calls()))
        self.assertFalse((self.rootfs / "extlinux/Image").exists())

    def test_config_sync_runs_even_when_generated_files_exist(self):
        autoconf = self.kernel / "include/generated/autoconf.h"
        auto_conf = self.kernel / "include/config/auto.conf"
        os.utime(autoconf, (1_000_000_000, 1_000_000_000))
        os.utime(auto_conf, (1_000_000_001, 1_000_000_001))
        completed = self.run_install()
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        calls = self.make_calls()
        syncs = [i for i, line in enumerate(calls)
                 if line.rstrip().endswith("olddefconfig")]
        builds = [i for i, line in enumerate(calls)
                  if line.rstrip().endswith("Image dtbs modules")]
        self.assertEqual(len(syncs), 1, calls)
        self.assertEqual(len(builds), 1, calls)
        self.assertLess(syncs[0], builds[0], calls)
        manifest = self.manifest.read_text(encoding="utf-8")
        self.assertIn("# kernel_config_sync_changed=no", manifest)
        self.assertIn("# kernel_config_mtime_preserved=yes", manifest)
        self.assertEqual(autoconf.stat().st_mtime, 1_000_000_000)
        self.assertEqual(auto_conf.stat().st_mtime, 1_000_000_001)

    def test_existing_generated_config_is_removed_before_sync(self):
        completed = self.run_install({"REQUIRE_GENERATED_MISSING": "1"})
        self.assertEqual(completed.returncode, 0,
                         completed.stdout + completed.stderr)
        calls = self.make_calls()
        syncs = [line for line in calls if line.rstrip().endswith("olddefconfig")]
        self.assertEqual(len(syncs), 1, calls)

    def test_stale_generated_config_is_regenerated_before_build(self):
        autoconf = self.kernel / "include/generated/autoconf.h"
        auto_conf = self.kernel / "include/config/auto.conf"
        autoconf.write_text("#define CONFIG_TAMPERED 1\n", encoding="ascii")
        auto_conf.write_text("CONFIG_TAMPERED=y\n", encoding="ascii")
        autoconf_before = hashlib.sha256(autoconf.read_bytes()).hexdigest()
        auto_conf_before = hashlib.sha256(auto_conf.read_bytes()).hexdigest()
        completed = self.run_install()
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertEqual(autoconf.read_text(encoding="ascii"),
                         "#define CONFIG_TEST 1\n")
        self.assertEqual(auto_conf.read_text(encoding="ascii"), "CONFIG_TEST=y\n")
        manifest = self.manifest.read_text(encoding="utf-8")
        self.assertNotIn("CONFIG_TAMPERED", manifest)
        self.assertIn("# kernel_config_sync=generated", manifest)
        self.assertIn("# kernel_config_sync_changed=yes", manifest)
        self.assertIn("# kernel_config_mtime_preserved=no", manifest)
        self.assertIn(
            f"# kernel_autoconf_before_sha256={autoconf_before}", manifest)
        self.assertIn(
            f"# kernel_auto_conf_before_sha256={auto_conf_before}", manifest)
        for path in (self.kernel / ".config", autoconf, auto_conf):
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertIn(f"# {self._hash_key(path)}={digest}", manifest)

    @staticmethod
    def _hash_key(path):
        if path.name == ".config":
            return "kernel_config_sha256"
        if path.name == "autoconf.h":
            return "kernel_autoconf_sha256"
        return "kernel_auto_conf_sha256"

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

    def test_module_restore_failure_keeps_backup_and_reports_path(self):
        image, dtb, old_module = self.write_old_state()
        completed = self.run_install({
            "MV_FAIL_NEW": "/new/lib/modules/",
            "MV_FAIL_RESTORE": "/backup/modules",
            "MV_FAIL_DST": str(self.rootfs / "lib/modules/5.15.147-21-a733"),
            "MV_LOG": str(self.root / "mv.log"),
        })
        self.assertNotEqual(completed.returncode, 0)
        self.assertEqual(image.read_bytes(), b"old-image\n")
        self.assertEqual(dtb.read_bytes(), b"old-dtb\n")
        self.assertFalse(old_module.exists())
        transactions = list(self.rootfs.glob(".a7s-kernel-txn.*"))
        self.assertEqual(len(transactions), 1, completed.stderr)
        backup = transactions[0] / "backup/modules/kernel/drivers/old/old.ko"
        self.assertTrue(backup.exists(), completed.stderr)
        self.assertIn(str(transactions[0]), completed.stderr)
        self.assertIn("rollback incomplete", completed.stderr)
        self.assertIn("old module tree", completed.stderr)
        self.assertFalse(list(self.rootfs.glob(".a7s-kernel-stage.*")))
        self.assertEqual(self.manifest.read_text(encoding="ascii"),
                         "# old manifest\n")

    def test_image_rename_failure_rolls_back_all_paths(self):
        image, dtb, old_module = self.write_old_state()
        completed = self.run_install({
            "MV_FAIL_NEW": "/new/extlinux/Image",
            "MV_FAIL_DST": str(self.rootfs / "extlinux/Image"),
        })
        self.assertNotEqual(completed.returncode, 0)
        self.assert_old_state(image, dtb, old_module)

    def test_clean_tree_generates_sunxi_autogen_header(self):
        header = self.kernel / "bsp/include/sunxi-autogen.h"
        self.assertFalse(header.exists())
        completed = self.run_install({"REQUIRE_AUTOGEN": "1"})
        self.assertEqual(completed.returncode, 0,
                         completed.stdout + completed.stderr)
        self.assertFalse(header.exists())
        manifest = self.manifest.read_text(encoding="utf-8")
        self.assertIn("# kernel_autogen_existing=missing", manifest)
        self.assertIn("# kernel_autogen_template_sha256=", manifest)
        self.assertIn("# kernel_autogen_sha256=", manifest)

    def test_matching_existing_sunxi_autogen_header_is_accepted(self):
        header = self.kernel / "bsp/include/sunxi-autogen.h"
        header.parent.mkdir(parents=True)
        header.write_text(
            '#define AW_BSP_VERSION "linux-5.15.147-a7s, '
            'ported from linux-a733, RadxaOS SDK"\n',
            encoding="ascii")
        completed = self.run_install({"REQUIRE_AUTOGEN": "1"})
        self.assertEqual(completed.returncode, 0,
                         completed.stdout + completed.stderr)
        self.assertIn("# kernel_autogen_existing=matched",
                      self.manifest.read_text(encoding="utf-8"))

    def test_unexpected_existing_sunxi_autogen_header_is_rejected(self):
        header = self.kernel / "bsp/include/sunxi-autogen.h"
        header.parent.mkdir(parents=True)
        header.write_text("unknown\n", encoding="ascii")
        completed = self.run_install()
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("refusing to reuse unknown old header", completed.stderr)
        self.assertEqual(self.make_calls(), [])

    def test_missing_sunxi_autogen_template_is_rejected(self):
        completed = self.run_install({
            "A7S_SUNXI_AUTOGEN_TEMPLATE": str(self.root / "missing.h")})
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("sunxi autogen template not found", completed.stderr)
        self.assertEqual(self.make_calls(), [])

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

    def test_configure_rootfs_and_build_image_include_gpu_manifest(self):
        configure = (DEBIAN / "configure-rootfs.sh").read_text(encoding="utf-8")
        build = BUILD_IMAGE.read_text(encoding="utf-8")
        self.assertIn("tools/write-gpu-manifest.sh", configure)
        self.assertIn("gpu-module.sha256", configure)
        self.assertIn("gpu-module.sha256", build)
        self.assertIn('grep -v \'^#\' "$GPU_MANIFEST"', build)


class GpuManifestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="a7s-gpu-manifest-")
        self.root = Path(self.tmp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.source = self.root / "pvrsrvkm.ko"
        self.installed = self.root / "extra/pvrsrvkm.ko"
        self.installed.parent.mkdir(parents=True)
        self.manifest = self.root / "gpu-module.sha256"
        self.payload = b"GPU module payload\n"
        self.source.write_bytes(self.payload)
        self.installed.write_bytes(self.payload)
        modinfo = self.bin / "modinfo"
        modinfo.write_text(
            "#!/bin/sh\nprintf '%s\\n' \"${MODINFO_VALUE:-}\"\n",
            encoding="ascii")
        modinfo.chmod(0o755)
        self.env = {
            "PATH": str(self.bin) + os.pathsep + os.defpath,
            "LC_ALL": "C",
            "MODINFO_VALUE":
                "5.15.147-21-a733 SMP preempt mod_unload aarch64",
        }

    def tearDown(self):
        self.tmp.cleanup()

    def run_helper(self, extra_env=None, *extra_args):
        env = dict(self.env)
        env.update(extra_env or {})
        return subprocess.run(
            ["bash", str(GPU_MANIFEST),
             *extra_args,
             "--source", str(self.source),
             "--installed", str(self.installed),
             "--manifest", str(self.manifest),
             "--release", "5.15.147-21-a733"],
            env=env, capture_output=True, text=True, timeout=20)

    def test_hashes_source_and_installed_module(self):
        completed = self.run_helper()
        self.assertEqual(completed.returncode, 0,
                         completed.stdout + completed.stderr)
        digest = hashlib.sha256(self.payload).hexdigest()
        manifest = self.manifest.read_text(encoding="utf-8")
        self.assertIn("# gpu_module_release=5.15.147-21-a733", manifest)
        self.assertIn(f"# gpu_module_source={self.source}", manifest)
        self.assertIn(f"# gpu_module_source_sha256={digest}", manifest)
        self.assertIn(f"# gpu_module_installed={self.installed}", manifest)
        self.assertIn(f"# gpu_module_installed_sha256={digest}", manifest)
        self.assertIn(
            "# gpu_module_vermagic="
            "5.15.147-21-a733 SMP preempt mod_unload aarch64", manifest)
        hash_lines = [line for line in manifest.splitlines()
                      if line and not line.startswith("#")]
        self.assertEqual(len(hash_lines), 2, hash_lines)
        check = subprocess.run(
            ["sha256sum", "-c", str(self.manifest)],
            cwd=self.root, capture_output=True, text=True)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)

    def test_installed_module_must_match_built_source(self):
        self.installed.write_bytes(b"different\n")
        completed = self.run_helper()
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("installed GPU module differs from built source",
                      completed.stderr)
        self.assertFalse(self.manifest.exists())

    def test_wrong_vermagic_is_rejected(self):
        completed = self.run_helper({"MODINFO_VALUE": "different"})
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("GPU module vermagic mismatch", completed.stderr)
        self.assertFalse(self.manifest.exists())

    def test_verify_accepts_generated_manifest(self):
        completed = self.run_helper()
        self.assertEqual(completed.returncode, 0,
                         completed.stdout + completed.stderr)
        completed = self.run_helper(None, "--verify")
        self.assertEqual(completed.returncode, 0,
                         completed.stdout + completed.stderr)
        self.assertIn("gpu-module-manifest-ok", completed.stdout)

    def test_verify_rejects_unrelated_manifest_entry(self):
        completed = self.run_helper()
        self.assertEqual(completed.returncode, 0, completed.stderr)
        unrelated = self.root / "unrelated.bin"
        unrelated.write_bytes(b"unrelated\n")
        digest = hashlib.sha256(unrelated.read_bytes()).hexdigest()
        with self.manifest.open("a", encoding="ascii") as stream:
            stream.write(f"{digest}  {unrelated}\n")
        completed = self.run_helper(None, "--verify")
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("exactly two artifact hashes", completed.stderr)

    def test_verify_rejects_changed_installed_module(self):
        completed = self.run_helper()
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.installed.write_bytes(b"changed after manifest\n")
        completed = self.run_helper(None, "--verify")
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("differs from built source", completed.stderr)

    def test_verify_rejects_wrong_release_header(self):
        completed = self.run_helper()
        self.assertEqual(completed.returncode, 0, completed.stderr)
        text = self.manifest.read_text(encoding="ascii")
        self.manifest.write_text(
            text.replace("# gpu_module_release=5.15.147-21-a733",
                         "# gpu_module_release=wrong"),
            encoding="ascii")
        completed = self.run_helper(None, "--verify")
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("release mismatch", completed.stderr)


class BootChainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="a7s-boot-inputs-")
        self.root = Path(self.tmp.name)
        self.boot0_dir = self.root / "boot0-A7S"
        (self.boot0_dir / "build").mkdir(parents=True)
        for repo in (self.boot0_dir, self.root / "arm-trusted-firmware",
                     self.root / "u-boot"):
            self.init_repo(repo)
        (self.boot0_dir / ".gitignore").write_text("build/\n", encoding="ascii")
        subprocess.run(["git", "-C", str(self.boot0_dir), "add", ".gitignore"],
                       check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.boot0_dir), "commit", "-qm",
                        "ignore build"], check=True, capture_output=True)
        self.builder = self.boot0_dir / "build_boot.sh"
        self.builder.write_text(FAKE_BOOT_BUILDER, encoding="utf-8")
        self.builder.chmod(0o755)
        self.manifest = self.root / "boot-inputs.sha256"
        self.log = self.root / "boot.log"
        self.env = {"BOOT_LOG": str(self.log), "LC_ALL": "C",
                    "A7S_ROOT": str(self.root)}

    @staticmethod
    def init_repo(path):
        path.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q", str(path)], check=True,
                       capture_output=True)
        subprocess.run(["git", "-C", str(path), "config", "user.email",
                        "test@example.invalid"], check=True,
                       capture_output=True)
        subprocess.run(["git", "-C", str(path), "config", "user.name",
                        "A7S Test"], check=True, capture_output=True)
        (path / "tracked.txt").write_text("clean\n", encoding="ascii")
        subprocess.run(["git", "-C", str(path), "add", "tracked.txt"],
                       check=True, capture_output=True)
        subprocess.run(["git", "-C", str(path), "commit", "-qm", "initial"],
                       check=True, capture_output=True)

    def boot0_artifact(self):
        return self.boot0_dir / "build/boot0_sdcard_sun60iw2p1.bin"

    def fip_artifact(self):
        return self.boot0_dir / "build/fip.bin"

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
        manifest = self.manifest.read_text(encoding="utf-8")
        self.assertIn("# build_skipped=0", manifest)
        self.assertIn("# artifact_fresh=yes", manifest)
        self.assertIn("# boot0_fingerprint=", manifest)
        self.assertIn("# atf_fingerprint=", manifest)
        self.assertIn("# uboot_fingerprint=", manifest)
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
        self.assertFalse(self.manifest.exists())
        self.log.unlink(missing_ok=True)
        completed = self.run_boot("--skip-build")
        self.assertNotEqual(completed.returncode, 0)
        self.assertFalse(self.log.exists())

    def test_default_build_rejects_stale_artifacts(self):
        for artifact, payload in (
                (self.boot0_artifact(), bytearray(512)),
                (self.fip_artifact(), bytearray(512))):
            artifact.parent.mkdir(parents=True, exist_ok=True)
            if artifact == self.boot0_artifact():
                payload[4:12] = b"eGON.BT0"
            else:
                payload[0:4] = b"\x01\x00\x64\xaa"
            artifact.write_bytes(payload)
            os.utime(artifact, (1_600_000_000, 1_600_000_000))
        completed = self.run_boot(env={"STALE_BUILD": "1"})
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("stale boot0 artifact", completed.stderr)
        self.assertFalse(self.manifest.exists())

    def test_default_build_rejects_source_changed_during_build(self):
        completed = self.run_boot(env={"MUTATE_SOURCE": "1"})
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("source changed during build", completed.stderr)
        self.assertFalse(self.manifest.exists())

    def test_skip_build_accepts_matching_manifest_without_builder(self):
        completed = self.run_boot()
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.log.unlink(missing_ok=True)
        completed = self.run_boot("--skip-build")
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertFalse(self.log.exists())

    def test_skip_build_rejects_changed_source(self):
        completed = self.run_boot()
        self.assertEqual(completed.returncode, 0, completed.stderr)
        with (self.boot0_dir / "tracked.txt").open("a", encoding="ascii") as stream:
            stream.write("dirty\n")
        self.log.unlink(missing_ok=True)
        completed = self.run_boot("--skip-build")
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("sources do not match manifest", completed.stderr)
        self.assertFalse(self.log.exists())

    def test_skip_build_rejects_changed_artifact(self):
        completed = self.run_boot()
        self.assertEqual(completed.returncode, 0, completed.stderr)
        artifact = self.boot0_artifact()
        artifact.write_bytes(artifact.read_bytes()[:-1] + b"X")
        completed = self.run_boot("--skip-build")
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("do not match manifest", completed.stderr)

    def test_skip_build_rejects_incomplete_manifest(self):
        completed = self.run_boot()
        self.assertEqual(completed.returncode, 0, completed.stderr)
        lines = self.manifest.read_text(encoding="utf-8").splitlines()
        index = next(index for index, line in enumerate(lines)
                     if not line.startswith("#"))
        digest, path = lines[index].split(maxsplit=1)
        lines[index] = "0" * len(digest) + "  " + path
        self.manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")
        completed = self.run_boot("--skip-build")
        self.assertNotEqual(completed.returncode, 0)

    def test_skip_build_rejects_manifest_without_freshness(self):
        completed = self.run_boot()
        self.assertEqual(completed.returncode, 0, completed.stderr)
        manifest = self.manifest.read_text(encoding="utf-8")
        self.manifest.write_text(manifest.replace("# artifact_fresh=yes",
                                                  "# artifact_fresh=no"),
                                 encoding="utf-8")
        completed = self.run_boot("--skip-build")
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("fresh artifacts", completed.stderr)

    def test_skip_build_rejects_manifest_from_skipped_build(self):
        completed = self.run_boot()
        self.assertEqual(completed.returncode, 0, completed.stderr)
        manifest = self.manifest.read_text(encoding="utf-8")
        self.manifest.write_text(manifest.replace("# build_skipped=0",
                                                  "# build_skipped=1"),
                                 encoding="utf-8")
        completed = self.run_boot("--skip-build")
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("not produced by a real build", completed.stderr)


class SeedValidationTests(unittest.TestCase):
    SIZE = 33554432

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="a7s-seed-validation-")
        self.root = Path(self.tmp.name)
        self.seed = self.root / "boot-seed-32M.img"

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def partition_entry(boot=0x80, kind=0x83, start=65536, sectors=8323072):
        return (bytes([boot, 0, 0, 0, kind, 0, 0, 0]) +
                struct.pack("<II", start, sectors))

    def make_seed(self, size=None, entry=None, magic=b"\x55\xaa"):
        with self.seed.open("wb") as stream:
            stream.truncate(self.SIZE if size is None else size)
            if magic is not None and size is None:
                stream.seek(510)
                stream.write(magic)
            if entry is not None and size is None:
                stream.seek(446)
                stream.write(entry)

    def run_validator(self):
        return subprocess.run(
            ["bash", str(VALIDATE_SEED), str(self.seed)],
            capture_output=True, text=True, timeout=20, cwd=self.root)

    def test_accepts_known_good_layout(self):
        self.make_seed(entry=self.partition_entry())
        completed = self.run_validator()
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("seed-ok", completed.stdout)

    def test_rejects_empty_and_short_seed(self):
        for size in (0, 1, 511, 4096):
            with self.subTest(size=size):
                self.make_seed(size=size)
                completed = self.run_validator()
                self.assertNotEqual(completed.returncode, 0)
                self.assertIn("must be exactly", completed.stderr)

    def test_rejects_oversized_seed(self):
        self.make_seed(size=self.SIZE + 1)
        completed = self.run_validator()
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("must be exactly", completed.stderr)

    def test_rejects_missing_mbr_signature(self):
        self.make_seed(entry=self.partition_entry(), magic=None)
        completed = self.run_validator()
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("MBR signature", completed.stderr)

    def test_rejects_invalid_partition_fields(self):
        cases = {
            "boot": self.partition_entry(boot=0),
            "type": self.partition_entry(kind=0x0c),
            "start": self.partition_entry(start=2048),
            "sectors": self.partition_entry(sectors=127),
        }
        for name, entry in cases.items():
            with self.subTest(name=name):
                self.make_seed(entry=entry)
                completed = self.run_validator()
                self.assertNotEqual(completed.returncode, 0)
                self.assertIn("seed partition", completed.stderr)

    def test_rejects_nonempty_extra_partition_entry(self):
        data = bytearray(self.partition_entry() + b"\0" * 48)
        data[16:32] = self.partition_entry(boot=0, kind=0x83,
                                           start=1, sectors=1)
        self.make_seed(entry=bytes(data))
        completed = self.run_validator()
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("entries 2-4", completed.stderr)

    def test_build_image_validates_seed_before_boot_build(self):
        workdir = self.root / "debian-a7s"
        (workdir / "tools").mkdir(parents=True)
        shutil.copy2(BUILD_IMAGE, workdir / "build-image.sh")
        shutil.copy2(VALIDATE_SEED, workdir / "tools/validate-seed.sh")
        shutil.copy2(BUILD_BOOT, workdir / "tools/build-boot-chain.sh")
        (workdir / "boot-seed-32M.img").write_bytes(b"")
        builder_log = self.root / "builder.log"
        builder = self.root / "builder.sh"
        builder.write_text("#!/usr/bin/env bash\n"
                           f"printf builder > {str(builder_log)!r}\n",
                           encoding="utf-8")
        builder.chmod(0o755)
        boot0 = self.root / "boot0-A7S"
        boot0.mkdir()
        completed = subprocess.run(
            ["bash", str(workdir / "build-image.sh")],
            capture_output=True, text=True, timeout=20,
            env={**os.environ,
                 "A7S_ROOT": str(self.root),
                 "A7S_BOOT0_DIR": str(boot0),
                 "A7S_BOOT_BUILDER": str(builder),
                 "LC_ALL": "C"})
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("seed image", completed.stderr)
        self.assertFalse(builder_log.exists())


class BuildImageInsideFakerootTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="a7s-build-image-")
        self.root = Path(self.tmp.name)
        self.workdir = self.root / "debian-a7s"
        (self.workdir / "tools").mkdir(parents=True)
        (self.workdir / "tests").mkdir()
        (self.workdir / "build").mkdir()
        shutil.copy2(BUILD_IMAGE, self.workdir / "build-image.sh")
        shutil.copy2(VALIDATE_SEED, self.workdir / "tools/validate-seed.sh")
        shutil.copy2(GPU_MANIFEST,
                     self.workdir / "tools/write-gpu-manifest.sh")
        (self.workdir / "tests/test-rootfs-image-metadata.sh").write_text(
            "#!/usr/bin/env bash\nexit 0\n", encoding="ascii")
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.mke2fs_log = self.root / "mke2fs.log"
        self.write_executable("mke2fs", (
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            f"printf '%s\\n' \"$*\" > {str(self.mke2fs_log)!r}\n"
            "out=\"${@: -2:1}\"\n"
            "truncate -s 1048576 \"$out\"\n"
        ))
        self.write_executable("e2fsck", "#!/usr/bin/env bash\nexit 0\n")
        self.write_executable(
            "modinfo", "#!/bin/sh\nprintf '%s\\n' \"${MODINFO_VALUE:-}\"\n")
        self.seed = self.workdir / "boot-seed-32M.img"
        self.write_seed()
        self.boot0 = self.root / "boot0.bin"
        self.fip = self.root / "fip.bin"
        boot0 = bytearray(512)
        boot0[4:12] = b"eGON.BT0"
        self.boot0.write_bytes(boot0)
        fip = bytearray(512)
        fip[0:4] = b"\x01\x00\x64\xaa"
        self.fip.write_bytes(fip)
        self.kernel_manifest = self.workdir / "build/kernel-inputs.sha256"
        self.kernel_image = self.root / "Image"
        self.kernel_image.write_bytes(b"kernel-image\n")
        kernel_hash = hashlib.sha256(self.kernel_image.read_bytes()).hexdigest()
        self.kernel_manifest.write_text(
            "# kernel=test\n"
            f"{kernel_hash}  {self.kernel_image}\n",
            encoding="ascii")
        self.gpu_manifest = self.workdir / "build/gpu-module.sha256"
        self.release = "5.15.147-21-a733"
        self.kernel = self.root / "linux-5.15.147-a7s"
        self.gpu_source = (
            self.kernel / "bsp/modules/gpu/img-bxm/linux/rogue_km/"
            "binary_sunxi_linux_nulldrmws_release/target_aarch64/kbuild/"
            "pvrsrvkm.ko")
        self.gpu_source.parent.mkdir(parents=True)
        self.gpu_source.write_bytes(b"gpu-module\n")
        self.gpu_installed = (
            self.workdir / f"rootfs/lib/modules/{self.release}/extra/"
            "pvrsrvkm.ko")
        self.gpu_installed.parent.mkdir(parents=True)
        self.gpu_installed.write_bytes(b"gpu-module\n")
        self.write_gpu_manifest()
        self.boot_manifest = self.workdir / "build/boot-inputs.sha256"
        self.write_boot_manifest()
        self.make_rootfs()

    def tearDown(self):
        self.tmp.cleanup()

    def write_executable(self, name, text):
        path = self.bin / name
        path.write_text(text, encoding="ascii")
        path.chmod(0o755)

    def write_seed(self):
        entry = SeedValidationTests.partition_entry()
        with self.seed.open("wb") as stream:
            stream.truncate(SeedValidationTests.SIZE)
            stream.seek(446)
            stream.write(entry)
            stream.seek(510)
            stream.write(b"\x55\xaa")

    def write_boot_manifest(self):
        boot0_hash = hashlib.sha256(self.boot0.read_bytes()).hexdigest()
        fip_hash = hashlib.sha256(self.fip.read_bytes()).hexdigest()
        self.boot_manifest.write_text(
            "# boot0_dir=/tmp/boot0\n"
            "# builder=/tmp/boot0/build_boot.sh\n"
            "# build_skipped=0\n"
            "# artifact_fresh=yes\n"
            f"# boot0_path={self.boot0}\n"
            "# boot0_commit=1111111111111111111111111111111111111111\n"
            "# boot0_dirty=no\n"
            "# boot0_fingerprint=2222222222222222222222222222222222222222222222222222222222222222\n"
            "# atf_path=/tmp/atf\n"
            "# atf_commit=3333333333333333333333333333333333333333\n"
            "# atf_dirty=no\n"
            "# atf_fingerprint=4444444444444444444444444444444444444444444444444444444444444444\n"
            "# uboot_path=/tmp/uboot\n"
            "# uboot_commit=5555555555555555555555555555555555555555\n"
            "# uboot_dirty=no\n"
            "# uboot_fingerprint=6666666666666666666666666666666666666666666666666666666666666666\n"
            f"{boot0_hash}  {self.boot0}\n"
            f"{fip_hash}  {self.fip}\n",
            encoding="ascii")

    def write_gpu_manifest(self):
        source_hash = hashlib.sha256(self.gpu_source.read_bytes()).hexdigest()
        installed_hash = hashlib.sha256(
            self.gpu_installed.read_bytes()).hexdigest()
        self.gpu_manifest.write_text(
            f"# gpu_module_release={self.release}\n"
            f"# gpu_module_source={self.gpu_source}\n"
            f"# gpu_module_source_sha256={source_hash}\n"
            f"# gpu_module_installed={self.gpu_installed}\n"
            f"# gpu_module_installed_sha256={installed_hash}\n"
            f"# gpu_module_vermagic={self.release} SMP preempt mod_unload aarch64\n"
            f"{source_hash}  {self.gpu_source}\n"
            f"{installed_hash}  {self.gpu_installed}\n",
            encoding="ascii")

    def make_rootfs(self):
        rootfs = self.workdir / "rootfs"
        for directory in ("etc", "home/debian", "tmp", "run/lock",
                          "etc/bluetooth", "dev/hugepages", "dev/mqueue",
                          "sys/kernel/debug", "sys/kernel/tracing",
                          "sys/kernel/config"):
            (rootfs / directory).mkdir(parents=True, exist_ok=True)
        (rootfs / "etc/shadow").write_text("", encoding="ascii")
        (rootfs / "etc/gshadow").write_text("", encoding="ascii")

    def run_build(self, provenance=True):
        env = {**os.environ,
               "PATH": str(self.bin) + os.pathsep + os.defpath,
               "A7S_ROOT": str(self.root),
               "A7S_BOOT0_BIN": str(self.boot0),
               "A7S_FIP_BIN": str(self.fip),
               "MODINFO_VALUE":
                   "5.15.147-21-a733 SMP preempt mod_unload aarch64",
               "LC_ALL": "C"}
        if provenance:
            env["A7S_BOOT_PROVENANCE_OK"] = "1"
        else:
            env.pop("A7S_BOOT_PROVENANCE_OK", None)
        return subprocess.run(
            ["bash", str(self.workdir / "build-image.sh"),
             "--inside-fakeroot"],
            capture_output=True, text=True, timeout=60,
            env=env)

    def test_inside_mode_requires_provenance_marker(self):
        completed = self.run_build(provenance=False)
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("without proven boot inputs", completed.stderr)
        self.assertFalse(self.mke2fs_log.exists())

    def test_valid_inputs_build_a_verified_image(self):
        completed = self.run_build()
        self.assertEqual(completed.returncode, 0,
                         completed.stdout + completed.stderr)
        self.assertTrue(self.mke2fs_log.exists())
        image = self.workdir / "debian-trixie-a7s.img"
        self.assertEqual(image.stat().st_size, 4294967296)
        with image.open("rb") as stream:
            stream.seek(131072)
            self.assertEqual(stream.read(512), self.boot0.read_bytes())
            stream.seek(12582912)
            self.assertEqual(stream.read(512), self.fip.read_bytes())
            stream.seek(16793600)
            self.assertEqual(stream.read(512), self.fip.read_bytes())
            stream.seek(33554432)
            self.assertEqual(stream.read(1048576), b"\0" * 1048576)

    def test_empty_seed_fails_before_mke2fs(self):
        self.seed.write_bytes(b"")
        completed = self.run_build()
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("must be exactly", completed.stderr)
        self.assertFalse(self.mke2fs_log.exists())

    def test_bad_seed_layout_fails_before_mke2fs(self):
        with self.seed.open("r+b") as stream:
            stream.seek(446)
            stream.write(b"\x00" + b"\0" * 15)
        completed = self.run_build()
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("not marked bootable", completed.stderr)
        self.assertFalse(self.mke2fs_log.exists())

    def test_stale_boot_manifest_fails_before_mke2fs(self):
        manifest = self.boot_manifest.read_text(encoding="ascii")
        self.boot_manifest.write_text(
            manifest.replace("# artifact_fresh=yes", "# artifact_fresh=no"),
            encoding="ascii")
        completed = self.run_build()
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("does not prove fresh artifacts", completed.stderr)
        self.assertFalse(self.mke2fs_log.exists())

    def test_skipped_boot_manifest_fails_before_mke2fs(self):
        manifest = self.boot_manifest.read_text(encoding="ascii")
        self.boot_manifest.write_text(
            manifest.replace("# build_skipped=0", "# build_skipped=1"),
            encoding="ascii")
        completed = self.run_build()
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("not produced by a real build", completed.stderr)
        self.assertFalse(self.mke2fs_log.exists())

    def test_boot_artifact_hash_mismatch_fails_before_mke2fs(self):
        self.fip.write_bytes(self.fip.read_bytes()[:-1] + b"X")
        completed = self.run_build()
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("FAILED", completed.stdout + completed.stderr)
        self.assertFalse(self.mke2fs_log.exists())

    def test_gpu_manifest_is_required_before_mke2fs(self):
        self.gpu_manifest.unlink()
        completed = self.run_build()
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("missing build provenance", completed.stderr)
        self.assertFalse(self.mke2fs_log.exists())

    def test_missing_gpu_source_file_fails_before_mke2fs(self):
        self.gpu_source.unlink()
        completed = self.run_build()
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("built GPU module not found", completed.stderr)
        self.assertFalse(self.mke2fs_log.exists())

    def test_missing_installed_gpu_module_fails_before_mke2fs(self):
        self.gpu_installed.unlink()
        completed = self.run_build()
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("installed GPU module not found", completed.stderr)
        self.assertFalse(self.mke2fs_log.exists())

    def test_gpu_artifact_hash_mismatch_fails_before_mke2fs(self):
        self.gpu_installed.write_bytes(b"changed\n")
        completed = self.run_build()
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("differs from built source",
                      completed.stdout + completed.stderr)
        self.assertFalse(self.mke2fs_log.exists())

    def test_unrelated_gpu_entry_fails_before_mke2fs(self):
        unrelated = self.root / "unrelated.bin"
        unrelated.write_bytes(b"unrelated\n")
        digest = hashlib.sha256(unrelated.read_bytes()).hexdigest()
        self.gpu_manifest.write_text(
            f"# gpu_module_release={self.release}\n"
            f"{digest}  {unrelated}\n",
            encoding="ascii")
        completed = self.run_build()
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("GPU manifest", completed.stderr)
        self.assertFalse(self.mke2fs_log.exists())

    def test_gpu_manifest_missing_source_hash_fails_before_mke2fs(self):
        text = self.gpu_manifest.read_text(encoding="ascii")
        lines = [
            line for line in text.splitlines()
            if not line.endswith(f"  {self.gpu_source}")
        ]
        self.gpu_manifest.write_text("\n".join(lines) + "\n",
                                     encoding="ascii")
        completed = self.run_build()
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("GPU manifest", completed.stderr)
        self.assertFalse(self.mke2fs_log.exists())

    def test_gpu_manifest_missing_installed_hash_fails_before_mke2fs(self):
        text = self.gpu_manifest.read_text(encoding="ascii")
        lines = [
            line for line in text.splitlines()
            if not line.endswith(f"  {self.gpu_installed}")
        ]
        self.gpu_manifest.write_text("\n".join(lines) + "\n",
                                     encoding="ascii")
        completed = self.run_build()
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("GPU manifest", completed.stderr)
        self.assertFalse(self.mke2fs_log.exists())

    def test_gpu_manifest_wrong_release_fails_before_mke2fs(self):
        text = self.gpu_manifest.read_text(encoding="ascii")
        self.gpu_manifest.write_text(
            text.replace(f"# gpu_module_release={self.release}",
                         "# gpu_module_release=0.0.0-wrong"),
            encoding="ascii")
        completed = self.run_build()
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("release mismatch", completed.stderr)
        self.assertFalse(self.mke2fs_log.exists())

    def test_gpu_manifest_wrong_vermagic_fails_before_mke2fs(self):
        text = self.gpu_manifest.read_text(encoding="ascii")
        self.gpu_manifest.write_text(
            text.replace(
                f"# gpu_module_vermagic={self.release} "
                "SMP preempt mod_unload aarch64",
                "# gpu_module_vermagic=wrong"),
            encoding="ascii")
        completed = self.run_build()
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("vermagic", completed.stderr)
        self.assertFalse(self.mke2fs_log.exists())

    def test_gpu_manifest_self_consistent_content_mismatch_is_rejected(self):
        self.gpu_installed.write_bytes(b"tampered installed module\n")
        installed_hash = hashlib.sha256(
            self.gpu_installed.read_bytes()).hexdigest()
        text = self.gpu_manifest.read_text(encoding="ascii")
        lines = []
        for line in text.splitlines():
            if line.startswith("# gpu_module_installed_sha256="):
                lines.append(f"# gpu_module_installed_sha256={installed_hash}")
            elif line.endswith(f"  {self.gpu_installed}"):
                lines.append(f"{installed_hash}  {self.gpu_installed}")
            else:
                lines.append(line)
        self.gpu_manifest.write_text("\n".join(lines) + "\n",
                                     encoding="ascii")
        completed = self.run_build()
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("differs from built source", completed.stderr)
        self.assertFalse(self.mke2fs_log.exists())

    def test_gpu_manifest_path_must_match_expected_source(self):
        alias = self.root / "alias-pvrsrvkm.ko"
        alias.write_bytes(self.gpu_source.read_bytes())
        digest = hashlib.sha256(alias.read_bytes()).hexdigest()
        text = self.gpu_manifest.read_text(encoding="ascii")
        lines = []
        for line in text.splitlines():
            if line.startswith("# gpu_module_source="):
                lines.append(f"# gpu_module_source={alias}")
            elif line.endswith(f"  {self.gpu_source}"):
                lines.append(f"{digest}  {alias}")
            else:
                lines.append(line)
        self.gpu_manifest.write_text("\n".join(lines) + "\n",
                                     encoding="ascii")
        completed = self.run_build()
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("source path mismatch", completed.stderr)
        self.assertFalse(self.mke2fs_log.exists())

    def test_gpu_manifest_missing_header_fails_before_mke2fs(self):
        text = self.gpu_manifest.read_text(encoding="ascii")
        lines = [
            line for line in text.splitlines()
            if not line.startswith("# gpu_module_vermagic=")
        ]
        self.gpu_manifest.write_text("\n".join(lines) + "\n",
                                     encoding="ascii")
        completed = self.run_build()
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("gpu_module_vermagic", completed.stderr)
        self.assertFalse(self.mke2fs_log.exists())


if __name__ == "__main__":
    unittest.main()
