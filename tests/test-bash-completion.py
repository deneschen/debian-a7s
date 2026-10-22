#!/usr/bin/env python3
"""Exercise only the actual image-builder bashrc block in temporary roots."""

from pathlib import Path
import subprocess
import tempfile
import unittest


CONFIGURE = Path(__file__).resolve().parents[1] / "configure-rootfs.sh"
TITLE = "# enable bash completion in interactive shells\n"
ACTIVE = """if ! shopt -oq posix; then
  if [ -f /usr/share/bash-completion/bash_completion ]; then
    . /usr/share/bash-completion/bash_completion
  elif [ -f /etc/bash_completion ]; then
    . /etc/bash_completion
  fi
fi
"""
BEFORE = "# before completion: retain this comment\n"
AFTER = "\n# after completion: retain this comment\n:\n"
ORIGINAL = BEFORE + TITLE + """#if ! shopt -oq posix; then
#  if [ -f /usr/share/bash-completion/bash_completion ]; then
#    . /usr/share/bash-completion/bash_completion
#  elif [ -f /etc/bash_completion ]; then
#    . /etc/bash_completion
#  fi
#fi
""" + AFTER
DAMAGED = BEFORE + "enable bash completion in interactive shells\n" + ACTIVE + AFTER
ENABLED = BEFORE + TITLE + ACTIVE + AFTER


def completion_block():
    source = CONFIGURE.read_text()
    start = source.index('if [ -f "$R/etc/bash.bashrc" ]')
    end = source.index("\n# resolv + machine-id", start)
    return source[start:end]


class BashCompletionTest(unittest.TestCase):
    def test_debian_damaged_and_enabled_fragments_are_safe_and_idempotent(self):
        for label, fixture in (("debian", ORIGINAL), ("damaged", DAMAGED),
                               ("enabled", ENABLED)):
            with self.subTest(fixture=label), tempfile.TemporaryDirectory(
                    prefix="a7s-bash-completion-test-") as temporary:
                root = Path(temporary) / "root with spaces"
                bashrc = root / "etc/bash.bashrc"
                bashrc.parent.mkdir(parents=True)
                bashrc.write_text(fixture)
                previous = None
                for run in range(2):
                    configured = subprocess.run(
                        ["bash", "--noprofile", "--norc", "-eu", "-c",
                         'R="$1"\n' + completion_block(), "configure-test", str(root)],
                        capture_output=True, text=True)
                    self.assertEqual(configured.returncode, 0, configured.stderr)
                    # Posix mode skips completion loading, but still executes the
                    # exact broken `enable ...` title if the builder exposes it.
                    login = subprocess.run(
                        ["bash", "--noprofile", "--norc", "-o", "posix", "-c",
                         '. "$1"', "login-test", str(bashrc)],
                        capture_output=True, text=True)
                    self.assertNotIn("not a shell builtin", login.stderr)
                    self.assertEqual(login.returncode, 0, login.stderr)
                    self.assertEqual(login.stderr, "")
                    result = bashrc.read_text()
                    self.assertTrue(result.startswith(BEFORE + TITLE))
                    self.assertTrue(result.endswith(AFTER))
                    self.assertIn("\nif ! shopt -oq posix; then\n", result)
                    self.assertIn("\nfi\n", result)
                    if run:
                        self.assertEqual(result, previous)
                    previous = result


if __name__ == "__main__":
    unittest.main(verbosity=2)
