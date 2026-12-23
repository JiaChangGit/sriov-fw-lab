"""The compiler pin: a package update of the same GCC release is accepted, another release is not."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from lab_common import ROOT, compiler_release, same_compiler

OLD = "gcc-14 (Ubuntu 14.3.0-14ubuntu1) 14.3.0\nCopyright (C) 2024 Free Software Foundation, Inc.\n"
NEW = OLD.replace("14ubuntu1)", "14ubuntu1.1)")
TARGET = "x86_64-linux-gnu\n"


class CompilerPin(unittest.TestCase):
    def test_a_package_update_of_the_same_release_is_accepted(self):
        self.assertNotEqual(OLD, NEW)
        self.assertTrue(same_compiler(OLD, NEW, TARGET, TARGET))

    def test_another_release_is_refused(self):
        self.assertFalse(same_compiler(OLD, NEW.replace("14.3.0\n", "14.4.0\n"), TARGET, TARGET))
        self.assertFalse(same_compiler(OLD, "gcc (Ubuntu 15.2.0-16ubuntu1) 15.2.0\n", TARGET, TARGET))

    def test_another_target_or_no_answer_is_refused(self):
        self.assertFalse(same_compiler(OLD, NEW, TARGET, "aarch64-linux-gnu\n"))
        self.assertFalse(same_compiler(OLD, "", TARGET, TARGET))
        self.assertFalse(same_compiler("", "", TARGET, TARGET))

    def test_the_lock_names_a_release(self):
        lock = json.loads((ROOT / "sources.lock.json").read_text())
        self.assertEqual(compiler_release(lock["kernel_toolchain"]["version"]), "14.3.0")
        self.assertRegex(compiler_release(lock["compiler_provenance"]["gcc_version"]), r"^\d+\.\d+\.\d+$")

    @unittest.skipUnless(shutil.which("gcc-14"), "gcc-14 is not installed")
    def test_the_compiler_installed_here_can_build_the_kernel(self):
        pin = json.loads((ROOT / "sources.lock.json").read_text())["kernel_toolchain"]
        said = [subprocess.run([pin["command"], option], capture_output=True, text=True).stdout for option in ("--version", "-dumpmachine")]
        self.assertTrue(same_compiler(pin["version"], said[0], pin["target"], said[1]), said[0])


if __name__ == "__main__":
    unittest.main()
