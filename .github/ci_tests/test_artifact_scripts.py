"""Unit checks of packaging, acceptance helpers and the skip policy."""
from __future__ import annotations

import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / ".github" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import accept_artifact  # noqa: E402
import package_artifact  # noqa: E402
from common import ARTIFACT_NAMES, PLATFORMS, VERSION  # noqa: E402


class ArtifactNamingTests(unittest.TestCase):
    def test_names_are_versioned_and_flat(self):
        self.assertEqual(len(ARTIFACT_NAMES), 4)
        for label, name in ARTIFACT_NAMES.items():
            self.assertIn(VERSION, name)
            self.assertIn(label, name)
            self.assertNotIn("/", name)
            kind, extension, _ = PLATFORMS[label]
            self.assertTrue(name.endswith(extension))


class PackagingGuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_development_materials_and_appledouble_are_rejected(self):
        (self.root / "ok.txt").write_text("ok")
        for name in ("test_release.py", "._resource", "stress_final.py"):
            path = self.root / name
            path.write_text("x")
            with self.subTest(name=name):
                with self.assertRaises(SystemExit):
                    package_artifact.scan_tree(self.root)
            path.unlink()

    def test_pe_and_elf_machine_detection(self):
        pe = self.root / "fake.exe"
        header = bytearray(0x80)
        header[:2] = b"MZ"
        struct.pack_into("<I", header, 0x3C, 0x40)
        header[0x40:0x44] = b"PE\0\0"
        struct.pack_into("<H", header, 0x44, 0x8664)
        pe.write_bytes(bytes(header))
        self.assertEqual(accept_artifact.pe_machine(pe), 0x8664)
        elf = self.root / "fake"
        elf_header = bytearray(64)
        elf_header[:4] = b"\x7fELF"
        elf_header[4] = 2
        struct.pack_into("<H", elf_header, 18, 0x3E)
        elf.write_bytes(bytes(elf_header))
        self.assertEqual(accept_artifact.elf_machine(elf), 0x3E)


class AcceptanceScanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_text_scan_finds_local_paths_and_tokens(self):
        (self.root / "README.txt").write_text("built in /Users/someone/tree")
        (self.root / "config.json").write_text('{"token": "ghp_secret"}')
        report = accept_artifact.Report("Linux-x64")
        accept_artifact.scan_texts(self.root, report)
        statuses = [row["status"] for row in report.rows]
        self.assertEqual(statuses, ["FAIL"])

    def test_clean_tree_has_no_findings(self):
        (self.root / "README.txt").write_text("CarrierSelector 7.0.0")
        report = accept_artifact.Report("Linux-x64")
        accept_artifact.scan_texts(self.root, report)
        self.assertEqual(report.rows[0]["status"], "PASS")


class ExtractJsonTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)

    def run_extract(self, text: str) -> subprocess.CompletedProcess:
        log = self.base / "stress.raw.log"
        log.write_text(text, encoding="utf-8")
        return subprocess.run(
            [sys.executable, str(SCRIPTS / "extract_json.py"),
             "--log", str(log), "--out", str(self.base / "stress.json")],
            capture_output=True, text=True)

    def test_wrapper_diagnostics_are_separated_from_json(self):
        payload = ('{"healthy": true, "seconds": 1, "windows_done": 4000, '
                   '"bgerrors": 0, "extra_bgerrors": 0, "callback_errors": 0}')
        result = self.run_extract("TCL_LIBRARY=/x\nRuntime: ('9.0.5',)\n" + payload + "\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('"healthy": true', (self.base / "stress.json").read_text())

    def test_truncated_or_missing_json_fails(self):
        self.assertNotEqual(self.run_extract("diagnostics only\n").returncode, 0)
        self.assertNotEqual(self.run_extract('\n{\n "healthy": ').returncode, 0)


class PackagingLayoutTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)

    def fake_dist(self, executable: str) -> Path:
        dist = self.base / "dist"
        folder = dist / "CarrierSelector"
        (folder / "_internal").mkdir(parents=True)
        exe = folder / executable
        exe.write_bytes(b"binary")
        exe.chmod(0o755)
        (folder / "_internal" / "libtcl9.0.so").write_bytes(b"lib")
        return dist

    def test_linux_zip_keeps_constant_folder_and_executable_bit(self):
        import zipfile
        dist = self.fake_dist("CarrierSelector")
        out = self.base / "out"
        out.mkdir()
        (self.base / "work").mkdir()
        final = package_artifact.package_linux(dist, out, self.base / "work", "Linux-x64")
        with zipfile.ZipFile(final) as archive:
            names = set(archive.namelist())
            info = archive.getinfo("CarrierSelector/CarrierSelector")
        self.assertIn("CarrierSelector/README.txt", names)
        self.assertIn("CarrierSelector/_internal/libtcl9.0.so", names)
        self.assertFalse(any("7.0.0" in name for name in names))
        self.assertTrue((info.external_attr >> 16) & 0o111)

    def test_windows_zip_uses_the_same_constant_folder(self):
        import zipfile
        dist = self.fake_dist("CarrierSelector.exe")
        out = self.base / "out"
        out.mkdir()
        (self.base / "work").mkdir()
        final = package_artifact.package_windows(dist, out, self.base / "work", "Windows-x64")
        with zipfile.ZipFile(final) as archive:
            names = set(archive.namelist())
        self.assertIn("CarrierSelector/CarrierSelector.exe", names)
        self.assertIn("CarrierSelector/README.txt", names)
        self.assertFalse(any("7.0.0" in name for name in names))

    def test_dmg_branding_assets_survive_a_clean_checkout(self):
        assets = ROOT / ".github" / "dmg"
        self.assertTrue((assets / ".DS_Store").is_file())
        self.assertTrue((assets / ".background.tiff").is_file())
        ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("!.github/dmg/.DS_Store", ignore)

    def test_macos_bundle_name_is_constant(self):
        self.assertEqual(package_artifact.DMG_APP, "CarrierSelector.app")


class AcceptanceFailFastTests(unittest.TestCase):
    def test_bad_checksum_stops_before_extraction(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            artifact = base / ARTIFACT_NAMES["Windows-x64"]
            artifact.write_bytes(b"not a zip")
            (base / (artifact.name + ".sha256")).write_text("0" * 64 + "  " + artifact.name + "\n")
            work = base / "work"
            report = base / "report.json"
            result = subprocess.run(
                [sys.executable, str(SCRIPTS / "accept_artifact.py"),
                 "--artifact", str(artifact), "--label", "Windows-x64",
                 "--work", str(work), "--captures", str(base / "caps"),
                 "--report", str(report)], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertTrue(report.is_file())
            self.assertFalse((work / "zip").exists(), "extraction ran after a checksum failure")


class LinuxRuntimeAcceptanceTests(unittest.TestCase):
    def test_linux_acceptance_inspects_the_packaged_font_system(self):
        text = (SCRIPTS / "accept_artifact.py").read_text(encoding="utf-8")
        for marker in ("--font-report", "glibc_baseline(folder, report)",
                       "linux_tk_fonts(folder, executable, report)",
                       "GLIBC baseline 2.17", "packaged Tcl libraries loaded from the bundle"):
            with self.subTest(marker=marker):
                self.assertIn(marker, text)

    def _fake_elf(self, folder: Path) -> Path:
        binary = folder / "libfake.so"
        binary.write_bytes(b"\x7fELF" + b"\x00" * 60)
        return binary

    def test_glibc_baseline_rejects_a_failed_inspection(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self._fake_elf(folder)
            report = accept_artifact.Report("Linux-x64")
            original = accept_artifact.subprocess.run
            accept_artifact.subprocess.run = lambda *a, **k: subprocess.CompletedProcess(
                a[0], 1, "", "objdump: cannot read")
            try:
                accept_artifact.glibc_baseline(folder, report)
            finally:
                accept_artifact.subprocess.run = original
            self.assertTrue(report.failed)

    def test_glibc_baseline_rejects_symbols_above_the_baseline(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self._fake_elf(folder)
            report = accept_artifact.Report("Linux-x64")
            original = accept_artifact.subprocess.run
            accept_artifact.subprocess.run = lambda *a, **k: subprocess.CompletedProcess(
                a[0], 0, "GLIBC_2.17\nGLIBC_2.28\n", "")
            try:
                accept_artifact.glibc_baseline(folder, report)
            finally:
                accept_artifact.subprocess.run = original
            self.assertTrue(report.failed)

    def test_glibc_baseline_accepts_symbols_within_the_baseline(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self._fake_elf(folder)
            report = accept_artifact.Report("Linux-x64")
            original = accept_artifact.subprocess.run
            accept_artifact.subprocess.run = lambda *a, **k: subprocess.CompletedProcess(
                a[0], 0, "GLIBC_2.2.5\nGLIBC_2.14\n", "")
            try:
                accept_artifact.glibc_baseline(folder, report)
            finally:
                accept_artifact.subprocess.run = original
            self.assertFalse(report.failed)

    def test_runtime_action_carries_the_linux_xft_rebuild(self):
        text = (ROOT / ".github" / "actions" / "runtime" / "action.yml").read_text(encoding="utf-8")
        for marker in ("build_tcltk904_linux.sh", "verify_tcltk904_linux.py",
                       "verify_tk_fonts.py --expect x11", "verify_tk_fonts.py --expect xft"):
            with self.subTest(marker=marker):
                self.assertIn(marker, text)


class SkipPolicyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)

    def run_report(self, text: str, counts: dict | None = None) -> subprocess.CompletedProcess:
        log = self.base / "build.log"
        log.write_text(text, encoding="utf-8")
        counts_file = self.base / "counts.json"
        counts_file.write_text(__import__("json").dumps(counts or {"root": 482, "tests": 406}))
        return subprocess.run(
            [sys.executable, str(SCRIPTS / "skip_report.py"), "--log", str(log),
             "--counts", str(counts_file),
             "--platform", "Linux-x64", "--out", str(self.base / "out")],
            capture_output=True, text=True)

    def test_allowed_skips_and_total_pass(self):
        text = ("Ran 482 tests in 100s\n... skipped 'Aqua applies Tk scaling and window decorations'\n"
                "Ran 406 tests in 50s\n... skipped 'full 6.5 catalog is not part of the frozen lean tree'\n")
        result = self.run_report(text)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("888", result.stdout)

    def test_unknown_reason_or_wrong_total_fails(self):
        unknown = ("Ran 482 tests in 1s\n... skipped 'mystery condition'\n"
                   "Ran 406 tests in 1s\n")
        self.assertNotEqual(self.run_report(unknown).returncode, 0)
        short = "Ran 881 tests in 1s\n"
        self.assertNotEqual(self.run_report(short).returncode, 0)
        self.assertNotEqual(self.run_report(
            "Ran 482 tests in 1s\nRan 406 tests in 1s\n",
            counts={"root": 500, "tests": 406}).returncode, 0)
        missing = "no unittest summary here\n"
        self.assertNotEqual(self.run_report(missing).returncode, 0)


if __name__ == "__main__":
    unittest.main()
