#!/usr/bin/env python3
"""Host-only acceptance-script regressions; never access or modify a board.

The complete Bash script runs with only literal board paths relocated to a
temporary tree and the root check bypassed. External hardware probes are PATH
stubs. In particular, kmscube uses select(2) on the actual inherited stdin to
reproduce the SSH EOF failure, not a textual assertion about the shell code.
"""

import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "tools/a7s-verify.sh"
STUB = r'''#!/usr/bin/env python3
import json
import os
from pathlib import Path
import select
import sys
import time

name = Path(sys.argv[0]).name
args = sys.argv[1:]
with open(os.environ["VERIFY_CALLS"], "a") as log:
    log.write(json.dumps([name, *args]) + "\n")
def setting(key, default=""):
    return os.environ.get("VERIFY_" + key, default)
if name == "uname":
    print("5.15.147-21-a733" if "-r" in args else "Linux cubie-a7s 5.15.147-21-a733 aarch64")
elif name == "systemctl":
    if setting("SYSTEMCTL_RC"):
        print("Failed to connect to bus")
        sys.exit(int(setting("SYSTEMCTL_RC")))
    text = setting("FAILED_UNITS")
    if text:
        print(text)
    elif "--no-legend" not in args:
        print("  UNIT LOAD ACTIVE SUB DESCRIPTION\n0 loaded units listed.")
elif name == "dmesg":
    if setting("DMESG_RC"):
        print("dmesg: read kernel buffer failed", file=sys.stderr)
        sys.exit(int(setting("DMESG_RC")))
    text = setting("DMESG", "sunxi-wdt: initialized, timeout=16 sec")
    if any("level=" in arg for arg in args):
        text = setting("DMESG_WARN") if any("warn" in arg for arg in args) else setting("DMESG_ERR")
    if text:
        print(text)
elif name == "vpm_run":
    print("inference 2736 us")
    sys.exit(int(setting("NPU_RC", "0")))
elif name == "a7s-gpu-run":
    command = args[args.index("--") + 1:]
    os.execvp(command[0], command)
elif name == "a7s-gpu-native-smoke":
    print("PowerVR GLES smoke PASS")
    sys.exit(int(setting("GPU_RC", "0")))
elif name == "kmscube":
    if select.select([sys.stdin], [], [], 0)[0]:
        print("user interrupted!")
        sys.exit(0)
    if not setting("NO_FPS"):
        print(setting("FPS", "60.000311 fps"))
    sys.exit(int(setting("KMSCUBE_RC", "0")))
elif name == "ip":
    if "route" in args:
        if not setting("NO_GATEWAY"):
            print("default via 192.0.2.1 dev wlan0 proto dhcp metric 600")
    elif "addr" in args:
        print("3: wlan0    inet 192.0.2.23/24 brd 192.0.2.255 scope global wlan0")
elif name == "iw":
    print("Connected to 02:00:00:00:00:01 (on wlan0)")
elif name == "ping":
    if args[-1] not in ("192.0.2.1", "192.0.2.99") or "-I" not in args or "wlan0" not in args:
        print("wrong target or interface")
        sys.exit(1)
    if setting("PING_RC"):
        sys.exit(int(setting("PING_RC")))
    print("64 bytes from " + args[-1])
elif name == "lsblk":
    print("mmcblk0 59G\nmmcblk1 230G")
elif name == "findmnt":
    print("/dev/mmcblk0p1")
elif name == "tune2fs":
    if setting("TUNE2FS_RC"):
        print("tune2fs: cannot read superblock", file=sys.stderr)
        sys.exit(int(setting("TUNE2FS_RC")))
    print("Filesystem state:         " + setting("FS_STATE", "clean"))
    print("Block count:              15441403")
elif name == "sleep":
    # Hold only the display stdin pipe open. Idle thermal sampling is immediate.
    if args and args[0] == "50":
        time.sleep(5)
elif name == "a7s-dram-cache":
    if setting("DRAM_CACHE_RC"):
        print("a7s-dram-cache: /dev/mem unavailable", file=sys.stderr)
        sys.exit(int(setting("DRAM_CACHE_RC")))
    print("device: /dev/mmcblk0")
    print("boot0 state: %s (card 0)" % setting("DRAM_STATE", "HIT"))
    print("chip id crc: 12345678")
    print("base crc: 9abcdef0")
    print("slot 0: seq 3, failures 0")
    print("slot 1: empty")
elif name == "lsmod":
    print("pvrsrvkm 1000 0\nvipcore 1000 0")
else:
    raise AssertionError("unexpected fixture command: " + name)
'''


class VerifyTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="a7s-verify-test-")
        self.addCleanup(self.temporary.cleanup)
        self.work = Path(self.temporary.name)
        self.root = self.work / "root"
        self.bin = self.work / "bin"
        self.bin.mkdir()
        self.output = self.work / "evidence"
        self.calls = self.work / "calls.jsonl"
        self.calls.touch()
        for command in ("uname", "systemctl", "dmesg", "vpm_run", "a7s-gpu-run",
                        "a7s-gpu-native-smoke", "kmscube", "ip", "iw", "ping",
                        "lsblk", "findmnt", "tune2fs", "sleep", "lsmod",
                        "a7s-dram-cache"):
            path = self.bin / command
            path.write_text(STUB, encoding="ascii")
            path.chmod(0o755)
        self.env = {"PATH": str(self.bin) + os.pathsep + os.defpath,
                    "HOME": str(self.work), "LC_ALL": "C",
                    "VERIFY_CALLS": str(self.calls)}
        source = SCRIPT.read_text(encoding="utf-8")
        # Keep /dev/null and shell interpreters real; redirect data paths only.
        source = re.sub(r"/(?:sys/|proc/|usr/lib/|usr/share/a7s-npu/|dev/dri/)",
                        lambda match: str(self.root) + match.group(), source)
        source = source.replace("readlink /lib", "readlink " + str(self.root / "lib"))
        source = source.replace("$EUID", "0")
        self.script = self.work / "verify.sh"
        self.script.write_text(source, encoding="utf-8")
        self.normal()

    def put(self, name, text=""):
        path = self.root / name.lstrip("/")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="ascii")

    def normal(self):
        self.put("/usr/lib/ld-linux-aarch64.so.1")
        self.put("/usr/lib/modules/5.15.147-21-a733/modules.dep", "fixture.ko:\n")
        (self.root / "lib").symlink_to("usr/lib")
        for name, text in (("cmdline", "root=/dev/mmcblk0p1\n"),
                           ("mounts", "/dev/mmcblk0p1 / ext4 rw 0 0\n"),
                           ("asound/cards", " 0 [a7scodec ]: a7s-codec - a7s-codec\n")):
            self.put("/proc/" + name, text)
        self.put("/dev/dri/card0")
        self.put("/sys/class/drm/card0-DP-1/status", "connected\n")
        self.put("/sys/class/drm/card0-DP-1/modes", "1440x900\n1920x1080\n")
        self.put("/sys/class/net/wlan0/operstate", "up\n")
        self.put("/sys/class/bluetooth/hci0/address", "02:00:00:00:00:01\n")
        for number, cpus, maximum in ((0, "0 1 2 3 4 5", "1794000"), (6, "6 7", "1976000")):
            prefix = f"/sys/devices/system/cpu/cpufreq/policy{number}/"
            for key, value in (("related_cpus", cpus), ("scaling_governor", "ondemand"),
                               ("cpuinfo_max_freq", maximum), ("scaling_max_freq", maximum)):
                self.put(prefix + key, value + "\n")
        for number, zone in enumerate(("cpul", "cpub")):
            for key, value in (("type", zone), ("temp", "48000"), ("policy", "step_wise")):
                self.put(f"/sys/class/thermal/thermal_zone{number}/" + key, value + "\n")
        for key, value in (("type", "pwm-fan"), ("cur_state", "0"), ("max_state", "4")):
            self.put("/sys/class/thermal/cooling_device0/" + key, value + "\n")
        self.put("/sys/devices/system/cpu/cpuidle/current_driver", "none\n")
        for key, value in (("name", "fixture"), ("type", "MMC"), ("speed", "HS400"),
                           ("bus_width", "8"), ("clock", "200000000")):
            self.put("/sys/class/mmc_host/mmc1/mmc1:0001/" + key, value + "\n")
        self.put("/sys/block/mmcblk1/queue/scheduler", "mq-deadline [none]\n")
        self.put("/sys/class/regulator/regulator.0/name", "dcdc2\n")
        self.put("/sys/class/regulator/regulator.0/state", "enabled\n")

    def launch(self, *arguments, quick=True):
        command = ["bash", str(self.script), "--out", str(self.output)]
        if quick:
            command.append("--quick")
        return subprocess.run(command + list(arguments), cwd=self.work, env=self.env,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)

    def result(self, name):
        for line in (self.output / "summary.txt").read_text().splitlines():
            fields = line.split(maxsplit=2)
            if fields[1] == name:
                return fields[0], fields[2]
        self.fail("missing result: " + name)

    def commands(self, name):
        return [command for command in map(json.loads, self.calls.read_text().splitlines())
                if command[0] == name]

    def test_missing_option_arguments_are_usage_errors(self):
        for option in ("--out", "--baseline"):
            with self.subTest(option=option):
                completed = self.launch(option)
                self.assertEqual(completed.returncode, 2, completed.stderr)
                self.assertNotIn("unbound variable", completed.stderr)

    def test_full_run_with_ssh_eof_keeps_kmscube_stdin_open(self):
        completed = self.launch(quick=False)
        self.assertEqual(self.result("kmscube")[0], "PASS", completed.stdout)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertNotIn("-v", self.commands("kmscube")[0], "respect the monitor's default mode")

    def test_fps_does_not_override_kmscube_failure(self):
        self.env["VERIFY_KMSCUBE_RC"] = "7"
        self.launch(quick=False)
        self.assertEqual(self.result("kmscube")[0], "FAIL")
        self.assertIn("rc=7", (self.output / "kmscube.txt").read_text())

    def test_kmscube_without_fps_is_not_pass(self):
        self.env["VERIFY_NO_FPS"] = "1"
        self.assertEqual(self.launch(quick=False).returncode, 1)
        self.assertEqual(self.result("kmscube")[0], "FAIL")

    def test_cpufreq_detects_wrong_ceiling_and_exits_failure(self):
        self.put("/sys/devices/system/cpu/cpufreq/policy0/cpuinfo_max_freq", "416000\n")
        completed = self.launch()
        self.assertEqual(self.result("cpufreq_ceiling")[0], "FAIL", completed.stdout)
        self.assertEqual(completed.returncode, 1, completed.stdout)

    def test_missing_cpufreq_policy_is_not_pass(self):
        (self.root / "sys/devices/system/cpu/cpufreq/policy6").rename(self.work / "removed-policy")
        self.launch()
        self.assertEqual(self.result("cpufreq_ceiling")[0], "FAIL")

    def test_every_thermal_zone_must_use_step_wise(self):
        self.put("/sys/class/thermal/thermal_zone1/policy", "user_space\n")
        self.launch()
        self.assertEqual(self.result("thermal_policy")[0], "FAIL")

    def test_systemctl_failure_does_not_mean_no_failed_units(self):
        self.env["VERIFY_SYSTEMCTL_RC"] = "3"
        self.launch()
        self.assertEqual(self.result("systemd_failed")[0], "FAIL")

    def test_failed_units_are_counted_without_header(self):
        self.env["VERIFY_FAILED_UNITS"] = "broken.service loaded failed failed fixture"
        self.assertEqual(self.launch().returncode, 1)
        self.assertEqual(self.result("systemd_failed")[0], "FAIL")
        self.assertIn("1 failed", self.result("systemd_failed")[1])

    def test_wifi_uses_its_gateway_and_interface(self):
        self.launch()
        self.assertEqual(self.result("wifi")[0], "PASS")
        command = self.commands("ping")[0]
        self.assertEqual(command[-1], "192.0.2.1")
        self.assertIn("-I", command)
        self.assertIn("wlan0", command)

    def test_wifi_without_gateway_remains_unverified(self):
        self.env["VERIFY_NO_GATEWAY"] = "1"
        self.launch()
        self.assertEqual(self.result("wifi")[0], "INFO")
        self.assertEqual(self.commands("ping"), [])

    def test_explicit_ping_target_supports_routed_test_hosts(self):
        completed = self.launch("--ping-target", "192.0.2.99")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(self.commands("ping")[0][-1], "192.0.2.99")

    def test_disconnected_display_is_not_rendered_or_claimed_pass(self):
        self.put("/sys/class/drm/card0-DP-1/status", "disconnected\n")
        self.launch(quick=False)
        self.assertEqual(self.result("kmscube")[0], "INFO")
        self.assertEqual(self.commands("kmscube"), [])

    def test_missing_drm_node_is_not_called_no_display(self):
        (self.root / "dev/dri/card0").unlink()
        self.launch()
        self.assertEqual(self.result("drm_card0")[0], "FAIL")

    def test_presence_does_not_claim_bluetooth_or_audio_playback(self):
        self.launch()
        self.assertEqual(self.result("bluetooth_presence")[0], "PASS")
        self.assertEqual(self.result("bluetooth_function")[0], "INFO")
        self.assertEqual(self.result("audio_presence")[0], "PASS")
        self.assertEqual(self.result("audio_playback")[0], "INFO")

    def test_storage_probe_uses_posix_shell(self):
        self.launch()
        text = (self.output / "storage.txt").read_text()
        self.assertNotIn("[[: not found", text)
        self.assertIn("name=fixture type=MMC", text)

    def test_watchdog_timeout_banner_is_not_storage_error(self):
        self.launch()
        self.assertEqual(self.result("storage_errors")[0], "PASS")

    def test_mmc_timeout_is_not_lost(self):
        self.env["VERIFY_DMESG"] = "[1.0] mmcblk1: timed out waiting for hardware interrupt"
        self.launch()
        self.assertEqual(self.result("storage_errors")[0], "FAIL")

    def test_inaccessible_dmesg_does_not_claim_clean_storage(self):
        self.env["VERIFY_DMESG_RC"] = "1"
        self.launch()
        self.assertEqual(self.result("storage_errors")[0], "FAIL")

    def test_dirty_rootfs_is_failure(self):
        self.env["VERIFY_FS_STATE"] = "clean with errors"
        self.launch()
        self.assertEqual(self.result("rootfs_clean")[0], "FAIL")

    def test_quick_run_labels_accelerators_as_not_run(self):
        self.launch()
        for name in ("npu", "gpu", "kmscube"):
            self.assertEqual(self.result(name)[0], "INFO", name)

    def test_dram_cache_state_is_reported(self):
        # MISS is correct on the first boot after flashing, so no state may
        # become a failure; the line still has to carry what boot0 reported.
        for state in ("HIT", "MISS", "FALLBACK"):
            with self.subTest(state=state):
                self.env["VERIFY_DRAM_STATE"] = state
                completed = self.launch()
                self.assertEqual(completed.returncode, 0, completed.stdout)
                status, detail = self.result("dram_cache")
                self.assertEqual(status, "INFO", detail)
                self.assertIn("boot0 state " + state, detail)
                self.assertIn("slot 0: seq 3", detail)

    def test_unreadable_dram_cache_is_not_a_failure(self):
        self.env["VERIFY_DRAM_CACHE_RC"] = "1"
        completed = self.launch()
        self.assertEqual(completed.returncode, 0, completed.stdout)
        status, detail = self.result("dram_cache")
        self.assertEqual(status, "INFO", detail)
        self.assertIn("unavailable", detail)

    def test_relative_output_directory_works(self):
        completed = self.launch("--out", "relative-evidence")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertTrue((self.work / "relative-evidence/summary.txt").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
