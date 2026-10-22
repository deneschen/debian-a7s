#!/usr/bin/env python3
"""Exercise first-boot behavior against an isolated filesystem and runner."""

import importlib.machinery
import importlib.util
import base64
import contextlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import struct
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "tools/system/a7s-firstboot"
loader = importlib.machinery.SourceFileLoader("a7s_firstboot", str(SCRIPT))
spec = importlib.util.spec_from_loader(loader.name, loader)
firstboot = importlib.util.module_from_spec(spec)
loader.exec_module(firstboot)

KEY_BLOB = base64.b64encode(
    struct.pack(">I", 11) + b"ssh-ed25519" + struct.pack(">I", 32) + bytes(range(32))
).decode("ascii")
PUBLIC_KEY = "ssh-ed25519 " + KEY_BLOB + " user-laptop"
PASSWORD_HASH = "$6$testsalt$" + "A" * 86
USER_UID = os.getuid() or 1000
USER_GID = os.getgid() or 1000


class RecordingRunner:
    def __init__(self):
        self.calls = []
        self.failures = []

    def __call__(self, argv, *, input=None):
        self.calls.append((list(argv), input))
        failed = bool(self.failures) and self.failures.pop(0)
        return subprocess.CompletedProcess(argv, int(failed), "", "")


class FirstBootTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="a7s-firstboot-test-")
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        (self.root / "etc").mkdir()
        (self.root / "etc/hostname").write_text("original-host\n")
        (self.root / "etc/passwd").write_text(
            f"debian:x:{USER_UID}:{USER_GID}:Debian:/home/debian:/bin/bash\n"
        )
        (self.root / "etc/shadow").write_text("unchanged account data\n")
        self.runner = RecordingRunner()
        self.messages = []
        self.app = firstboot.FirstBoot(
            root=self.root, runner=self.runner, trusted_uid=os.getuid(),
            emit=self.messages.append,
        )

    def config(self, values, path="etc/a7s/firstboot.json", mode=0o600):
        config = self.root / path
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(json.dumps({"version": 1, **values}))
        config.chmod(mode)
        return config

    def test_no_config_expands_once_without_changing_login_or_network(self):
        self.assertEqual(self.app.run(), 0)
        self.assertEqual(self.app.run(), 0)
        self.assertEqual(self.runner.calls, [(["/usr/local/bin/a7s-expand-rootfs"], None)])
        self.assertEqual((self.root / "etc/hostname").read_text(), "original-host\n")
        self.assertEqual((self.root / "etc/shadow").read_text(), "unchanged account data\n")
        self.assertFalse((self.root / "etc/wpa_supplicant").exists())
        self.assertEqual(self.app.status(), {"version": 1, "expanded": True, "provisioned": False})

    def test_later_hostname_config_is_consumed_once_without_resetting_changes(self):
        self.assertEqual(self.app.run(), 0)
        config = self.config({"hostname": "new-a7s"})
        self.assertEqual(self.app.run(), 0)
        self.assertFalse(config.exists())
        self.assertEqual((self.root / "etc/hostname").read_text(), "new-a7s\n")
        self.assertIn("127.0.1.1\tnew-a7s\n", (self.root / "etc/hosts").read_text())
        self.assertEqual(self.runner.calls[-1], (["/usr/bin/hostname", "new-a7s"], None))
        (self.root / "etc/hostname").write_text("later-user-change\n")
        self.assertEqual(self.app.run(), 0)
        self.assertEqual((self.root / "etc/hostname").read_text(), "later-user-change\n")
        self.assertTrue(self.app.status()["provisioned"])
        self.assertEqual(len(self.runner.calls), 2)

    def test_public_keys_preserve_existing_authorized_keys_and_merge_duplicates(self):
        ssh = self.root / "home/debian/.ssh"
        ssh.mkdir(parents=True)
        existing = "# existing operator key\nrestrict " + PUBLIC_KEY + "\n"
        (ssh / "authorized_keys").write_text(existing)
        additional_blob = base64.b64encode(
            struct.pack(">I", 11) + b"ssh-ed25519" + struct.pack(">I", 32) + b"B" * 32
        ).decode("ascii")
        additional = "ssh-ed25519 " + additional_blob + " second-key"
        config = self.config({"debian": {"authorized_keys": [PUBLIC_KEY, additional, additional]}})
        self.assertEqual(self.app.run(), 0)
        self.assertFalse(config.exists())
        self.assertEqual((ssh / "authorized_keys").read_text(), existing + additional + "\n")
        self.assertEqual(ssh.stat().st_mode & 0o777, 0o700)
        self.assertEqual((ssh / "authorized_keys").stat().st_mode & 0o777, 0o600)
        self.assertEqual((ssh / "authorized_keys").stat().st_uid, USER_UID)
        self.assertEqual((self.root / "etc/hostname").read_text(), "original-host\n")

    def test_key_in_comment_does_not_prevent_adding_real_key_and_home_mode_is_preserved(self):
        home = self.root / "home/debian"
        ssh = home / ".ssh"
        ssh.mkdir(parents=True)
        home.chmod(0o700)
        existing = "# do not treat this comment as an installed key: " + PUBLIC_KEY + "\n"
        (ssh / "authorized_keys").write_text(existing)
        self.config({"debian": {"authorized_keys": [PUBLIC_KEY]}})
        self.assertEqual(self.app.run(), 0)
        self.assertEqual((ssh / "authorized_keys").read_text(), existing + PUBLIC_KEY + "\n")
        self.assertEqual(home.stat().st_mode & 0o777, 0o700)

    def test_crypt_password_is_given_only_on_stdin_not_logged_or_recorded(self):
        config = self.config({"debian": {"password_hash": PASSWORD_HASH}})
        self.assertEqual(self.app.run(), 0)
        self.assertFalse(config.exists())
        self.assertEqual(self.runner.calls[-1], (
            ["/usr/sbin/chpasswd", "--encrypted"], "debian:" + PASSWORD_HASH + "\n",
        ))
        state = (self.root / "var/lib/a7s-firstboot/state.json").read_text()
        self.assertNotIn(PASSWORD_HASH, state + "\n".join(self.messages))
        self.assertNotIn(PASSWORD_HASH, repr(self.app.status()))
        self.assertFalse((self.root / "home").exists())

    def test_wifi_quotes_slashes_and_newlines_cannot_inject_config(self):
        ssid = 'office"\\\nnetwork'
        password = 'quoted"\\passphrase'
        config = self.config({"wifi": {"ssid": ssid, "passphrase": password}},
                             path="extlinux/a7s-firstboot.json")
        self.assertEqual(self.app.run(), 0)
        wifi = self.root / "etc/wpa_supplicant/wpa_supplicant-wlan0.conf"
        content = wifi.read_text()
        self.assertFalse(config.exists())
        self.assertIn("    ssid=6f6666696365225c0a6e6574776f726b\n", content)
        self.assertRegex(content, r"\n    psk=[0-9a-f]{64}\n")
        self.assertNotIn(password, content)
        self.assertNotIn(ssid, content)
        self.assertEqual(wifi.stat().st_mode & 0o777, 0o600)
        self.assertEqual(wifi.stat().st_uid, os.getuid())
        self.assertNotIn(password, "\n".join(self.messages))
        self.assertNotIn(password, (self.root / "var/lib/a7s-firstboot/state.json").read_text())

    def test_invalid_schema_or_credentials_do_not_apply_even_valid_hostname(self):
        bad_values = [
            {"hostname": "bad/name"}, {"hostname": "-bad"}, {"version": True, "hostname": "safe"},
            {"hostname": "safe", "unexpected": "hidden-value"},
            {"hostname": "safe", "wifi": {"ssid": "home", "passphrase": "short"}},
            {"hostname": "safe", "wifi": {"ssid": "x" * 33, "psk": "a" * 64}},
            {"hostname": "safe", "wifi": {"ssid": "home", "psk": "not-a-psk"}},
            {"hostname": "safe", "wifi": {"ssid": "home", "psk": "a" * 64, "passphrase": "eight888"}},
            {"hostname": "safe", "debian": {"password_hash": "plaintext-is-not-a-hash"}},
            {"hostname": "safe", "debian": {"password_hash": "$6$not-complete"}},
            {"hostname": "safe", "debian": {"authorized_keys": ["ssh-ed25519 !!!"]}},
            {"hostname": "safe", "debian": {"authorized_keys": [PUBLIC_KEY + "\ncommand=bad"]}},
            {"hostname": "safe", "debian": {"authorized_keys": []}},
        ]
        for values in bad_values:
            with self.subTest(fields=list(values)):
                config = self.config(values)
                self.assertEqual(self.app.run(), 1)
                self.assertTrue(config.exists())
                self.assertFalse(self.app.status()["provisioned"])
                self.assertEqual((self.root / "etc/hostname").read_text(), "original-host\n")
                self.assertEqual(self.runner.calls, [])
        config = self.config({"hostname": "safe"})
        config.write_text('{"version":1,"hostname":"first","hostname":"second"}')
        self.assertEqual(self.app.run(), 1)
        self.assertEqual(self.runner.calls, [])

    def test_expansion_failure_has_no_done_marker_and_is_retryable(self):
        config = self.config({"hostname": "retry-host"})
        self.runner.failures = [True]
        self.assertEqual(self.app.run(), 1)
        self.assertTrue(config.exists())
        self.assertEqual(self.app.status(), {"version": 1, "expanded": False, "provisioned": False})
        self.assertEqual((self.root / "etc/hostname").read_text(), "original-host\n")
        self.assertEqual(self.app.run(), 0)
        self.assertFalse(config.exists())
        self.assertTrue(self.app.status()["provisioned"])
        self.assertEqual(sum(call[0] == ["/usr/local/bin/a7s-expand-rootfs"]
                             for call in self.runner.calls), 2)

    def test_password_failure_keeps_config_and_retry_does_not_repeat_expansion(self):
        config = self.config({"debian": {"password_hash": PASSWORD_HASH}})
        self.runner.failures = [False, True]
        self.assertEqual(self.app.run(), 1)
        self.assertTrue(config.exists())
        self.assertEqual(self.app.status(), {"version": 1, "expanded": True, "provisioned": False})
        self.assertEqual(self.app.run(), 0)
        self.assertFalse(config.exists())
        self.assertEqual(sum(call[0] == ["/usr/local/bin/a7s-expand-rootfs"]
                             for call in self.runner.calls), 1)

    def test_private_config_permissions_and_owner_are_enforced(self):
        for mode in (0o644, 0o640, 0o660, 0o600 | stat.S_ISUID):
            with self.subTest(mode=oct(mode)):
                config = self.config({"hostname": "safe-host"}, mode=mode)
                self.assertEqual(self.app.run(), 1)
                self.assertTrue(config.exists())
                self.assertEqual(self.runner.calls, [])
        self.config({"hostname": "safe-host"})
        wrong_owner = firstboot.FirstBoot(root=self.root, runner=self.runner,
                                          trusted_uid=os.getuid() + 1, emit=self.messages.append)
        self.assertEqual(wrong_owner.run(), 1)
        self.assertEqual(self.runner.calls, [])

    def test_ambiguous_configs_are_not_silently_selected(self):
        one = self.config({"hostname": "first"})
        two = self.config({"hostname": "second"}, path="extlinux/a7s-firstboot.json")
        self.assertEqual(self.app.run(), 1)
        self.assertTrue(one.exists() and two.exists())
        self.assertEqual(self.runner.calls, [])

    def test_symlink_destination_cannot_modify_outside_root(self):
        with tempfile.TemporaryDirectory(prefix="a7s-outside-root-") as outside:
            destination = Path(outside) / "hostname"
            destination.write_text("outside-sentinel\n")
            hostname = self.root / "etc/hostname"
            hostname.unlink()
            hostname.symlink_to(destination)
            config = self.config({"hostname": "safe-host"})
            self.assertEqual(self.app.run(), 1)
            self.assertEqual(destination.read_text(), "outside-sentinel\n")
            self.assertTrue(config.exists())
            self.assertFalse(self.app.status()["provisioned"])

    def test_symlink_config_and_parent_are_rejected(self):
        with tempfile.TemporaryDirectory(prefix="a7s-outside-config-") as outside:
            source = Path(outside) / "firstboot.json"
            source.write_text('{"version":1,"hostname":"safe-host"}')
            source.chmod(0o600)
            a7s = self.root / "etc/a7s"
            a7s.mkdir()
            (a7s / "firstboot.json").symlink_to(source)
            self.assertEqual(self.app.run(), 1)
            (a7s / "firstboot.json").unlink()
            a7s.rmdir()
            a7s.symlink_to(outside)
            self.assertEqual(self.app.run(), 1)
            self.assertTrue(source.exists())
            self.assertEqual(self.runner.calls, [])

    def test_status_without_state_is_read_only_and_default_runner_refuses_alt_root(self):
        self.assertFalse(self.app.status()["expanded"])
        self.assertFalse((self.root / "var").exists())
        with self.assertRaises(firstboot.FirstBootError):
            firstboot.FirstBoot(root=self.root)

    def test_known_wpa_vector_and_direct_psk(self):
        self.config({"wifi": {"ssid": "IEEE", "passphrase": "password"}})
        self.assertEqual(self.app.run(), 0)
        content = (self.root / "etc/wpa_supplicant/wpa_supplicant-wlan0.conf").read_text()
        self.assertIn("psk=f42c6fc52df0ebef9ebb4b90b38a5f902e83fe1b135a70e23aed762e9710a12e", content)

    def test_direct_wifi_psk_is_accepted_without_logging_it(self):
        psk = "AB" * 32
        self.config({"wifi": {"ssid": "test-network", "psk": psk}})
        self.assertEqual(self.app.run(), 0)
        content = (self.root / "etc/wpa_supplicant/wpa_supplicant-wlan0.conf").read_text()
        self.assertIn("psk=" + psk.lower() + "\n", content)
        self.assertNotIn(psk, "\n".join(self.messages))

    @unittest.skipIf(os.geteuid() == 0, "uses directory permissions to simulate failed deletion")
    def test_cleanup_failure_is_retryable_without_reapplying_profile(self):
        config = self.config({"hostname": "provisioned-once"})
        config.parent.chmod(0o500)
        self.addCleanup(config.parent.chmod, 0o700)
        self.assertEqual(self.app.run(), 1)
        self.assertFalse(self.app.status()["provisioned"])
        self.assertTrue(config.exists())
        commands_before_retry = list(self.runner.calls)
        (self.root / "etc/hostname").write_text("after-apply-user-change\n")
        config.parent.chmod(0o700)
        self.assertEqual(self.app.run(), 0)
        self.assertFalse(config.exists())
        self.assertEqual(self.runner.calls, commands_before_retry)
        self.assertEqual((self.root / "etc/hostname").read_text(), "after-apply-user-change\n")
        self.assertTrue(self.app.status()["provisioned"])

    def test_cli_status_on_alternate_root_is_read_only(self):
        result = subprocess.run(["python3", "-B", str(SCRIPT), "--root", str(self.root), "--status"],
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"version": 1, "expanded": False, "provisioned": False})
        self.assertFalse((self.root / "var").exists())
        result = subprocess.run(["python3", "-B", str(SCRIPT), "--root", str(self.root)],
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertFalse((self.root / "var").exists())

    def test_command_output_and_parse_errors_never_echo_secrets(self):
        secret = "PRIVATE-INPUT-SHOULD-NOT-BE-PRINTED"
        config = self.config({"hostname": "safe-host"})
        config.write_text('{"version":1,"hostname":"' + secret)
        output, error = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
            self.assertEqual(self.app.run(), 1)
        self.assertNotIn(secret, output.getvalue() + error.getvalue() + "\n".join(self.messages))
        config.write_text(json.dumps({"version": 1, "hostname": "safe-host"}))

        def noisy_failure(argv, *, input=None):
            return subprocess.CompletedProcess(argv, 1, secret, secret)

        app = firstboot.FirstBoot(root=self.root, runner=noisy_failure,
                                  trusted_uid=os.getuid(), emit=self.messages.append)
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
            self.assertEqual(app.run(), 1)
        self.assertNotIn(secret, output.getvalue() + error.getvalue() + "\n".join(self.messages))


if __name__ == "__main__":
    unittest.main(verbosity=2)
