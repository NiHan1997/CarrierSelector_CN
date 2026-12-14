"""The runtime pins are the single source of truth and must stay coherent."""
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / ".github" / "runtime.json"
sys.path.insert(0, str(ROOT / ".github" / "scripts"))

import verify_versions  # noqa: E402


class RuntimePinTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(RUNTIME.read_text(encoding="utf-8"))

    def test_python_distribution_is_pinned_per_platform(self):
        python = self.data["python"]
        self.assertEqual(python["version"], "3.14.10")
        self.assertEqual(python["release"], "20261124")
        self.assertEqual(set(python["platforms"]),
                         {"macos-arm64", "macos-x86_64", "linux-x64", "windows-x64"})
        for key, entry in python["platforms"].items():
            with self.subTest(platform=key):
                self.assertRegex(entry["sha256"], r"^[0-9a-f]{64}$")
                self.assertIn(python["version"], entry["file"])
                self.assertIn(python["release"], entry["file"])
                self.assertGreater(entry["size"], 1_000_000)

    def test_tcltk_pins_match_the_build_script(self):
        script = (ROOT / "tools" / "build_tcltk905.sh").read_text(encoding="utf-8")
        tcltk = self.data["tcltk"]
        self.assertEqual(tcltk["version"], "9.0.5")
        for kind in ("tcl", "tk"):
            entry = tcltk["macos"][kind]
            self.assertIn(entry["sha256"], script)
            self.assertIn(entry["file"], script)
            self.assertTrue(entry["url"].startswith("https://prdownloads.sourceforge.net/tcl/"))
        self.assertIn('--disable-zipfs', script)

    def test_dependencies_and_verify_script_agree(self):
        requirements = (ROOT / "requirements-build.txt").read_text(encoding="utf-8")
        for name in ("pymobiledevice3==11.49.1", "cryptography==51.0.1",
                     "Pillow==13.0.0", "pyhpke==0.6.5",
                     "libfsapfs-python==20261030", "lzfse==0.4.2.post1"):
            with self.subTest(package=name):
                self.assertIn(name, requirements)
        self.assertEqual(self.data["pyinstaller"], "6.22.3")
        self.assertIn("PyInstaller>=6.16,<7", requirements)
        self.assertEqual(verify_versions.EXPECTED_PYTHON, (3, 14, 10))
        self.assertEqual(verify_versions.EXPECTED_TK_NON_MACOS,
                         {"win32": "9.0.5", "linux": "9.0.4"})

    def test_skip_policy_covers_the_frozen_suites(self):
        policy = json.loads((ROOT / ".github" / "skip-policy.json").read_text(encoding="utf-8"))
        self.assertNotIn("expected_tests_total", policy)
        self.assertNotIn("expected_suites", policy)
        self.assertTrue((ROOT / ".github" / "scripts" / "count_tests.py").is_file())
        self.assertTrue(policy["allowed_skip_reasons"])
        joined = " ".join(policy["allowed_skip_reasons"])
        for reason in ("Aqua applies Tk scaling", "full 6.5 catalog",
                       "TouchpadScroll is Tk 9+", "RC4 has no GitHub workflows"):
            self.assertIn(reason, joined)


if __name__ == "__main__":
    unittest.main()
