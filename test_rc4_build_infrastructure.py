"""Build/provenance infrastructure that is not exercised by the legacy suite."""
from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import build_native
import release_info
from release_info import MANIFEST_NAME, PROVENANCE_NAME
from tools.find_update_pair import search


class ReleaseIdentityTests(unittest.TestCase):
    def test_macos_tk_gate_accepts_only_the_verified_runtime(self):
        def root_for(values):
            return SimpleNamespace(tk=SimpleNamespace(call=lambda *args: values[args[0]]))
        good = root_for({"info": "9.0.5", "package": "9.0.5", "tk": "aqua"})
        self.assertEqual(release_info.verify_macos_tk(good), ("9.0.5", "9.0.5", "aqua"))
        bad = root_for({"info": "9.0.4", "package": "9.0.4", "tk": "x11"})
        with self.assertRaisesRegex(RuntimeError, "9.0.5 Aqua"):
            release_info.verify_macos_tk(bad)

    def test_clean_frozen_env_removes_toolchain_variables(self):
        env = {"PATH": "/bin", "TCL_LIBRARY": "/x", "TK_LIBRARY": "/x",
               "PYTHONPATH": "/x", "PYTHONHOME": "/x", "TCLLIBPATH": "/x",
               "DYLD_LIBRARY_PATH": "/x", "KEEP": "yes"}
        cleaned = build_native.clean_frozen_env(env)
        self.assertEqual(cleaned, {"PATH": "/bin", "KEEP": "yes"})


class FrozenArtworkTests(unittest.TestCase):
    def test_verifies_every_front_image_against_its_source(self):
        import device_art
        from PIL import Image
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "assets" / "devices").mkdir(parents=True)
            (root / "assets" / "device-fronts").mkdir(parents=True)
            filename = "iPhone16_1.png"
            source = root / "assets" / "devices" / filename
            front = root / "assets" / "device-fronts" / filename
            Image.new("RGB", (2, 2), "red").save(source, "PNG")
            Image.new("RGB", (2, 2), "blue").save(front, "PNG")
            manifest = {product: {
                "model": model,
                "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                "sha256": hashlib.sha256(front.read_bytes()).hexdigest(),
            } for product, model in {"iPhone16,1": "iPhone 16"}.items()}
            (root / "assets" / "device-fronts" / "manifest.json").write_text(json.dumps(manifest))
            with mock.patch.object(build_native, "ROOT", root), \
                    mock.patch.object(device_art, "MODELS", {"iPhone16,1": "iPhone 16"}):
                build_native.verify_frozen_artwork()
                (front).write_bytes(b"changed")
                with self.assertRaisesRegex(RuntimeError, "mismatch"):
                    build_native.verify_frozen_artwork()


class SourceGateTests(unittest.TestCase):
    def test_manifest_must_cover_every_required_input(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "gui_app.py").write_text("pass\n")
            (root / "requirements-build.txt").write_text("")
            for name in ("SOURCE-SHA256.txt", "SOURCE-SHA256-ORIGINAL.txt",
                         "RC3-SHA256.txt", "RC4-PROVENANCE.json", "RC4-SHA256.txt", "RC5-SHA256.txt", "RC5-PROVENANCE.json", PROVENANCE_NAME,
                         "ORIGINAL-LICENSE", "ORIGINAL-THIRD_PARTY_NOTICES.md",
                         "BUILD-macOS.command"):
                (root / name).write_text("")
            for directory in ("carrier_cdn", "tools", "legacy_fixtures", "assets", "embedded_catalog", "tests"):
                (root / directory).mkdir()
            (root / "embedded_catalog" / "catalog.json").write_text('{"format": 1}')
            rows = []
            for path in root.rglob("*"):
                if path.is_file():
                    rows.append(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.relative_to(root).as_posix()}")
            (root / MANIFEST_NAME).write_text("\n".join(rows) + "\n")
            with mock.patch.object(build_native, "ROOT", root):
                build_native.verify_candidate_sources()
                (root / "gui_app.py").write_text("changed\n")
                with self.assertRaisesRegex(RuntimeError, "differs"):
                    build_native.verify_candidate_sources()

    def test_missing_catalog_stops_the_build(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "gui_app.py").write_text("pass\n")
            for name in ("SOURCE-SHA256.txt", "SOURCE-SHA256-ORIGINAL.txt",
                         "RC3-SHA256.txt", "RC4-PROVENANCE.json", "RC4-SHA256.txt", "RC5-SHA256.txt", "RC5-PROVENANCE.json", PROVENANCE_NAME,
                         "ORIGINAL-LICENSE", "ORIGINAL-THIRD_PARTY_NOTICES.md",
                         "BUILD-macOS.command", "requirements-build.txt"):
                (root / name).write_text("")
            for directory in ("carrier_cdn", "tools", "legacy_fixtures", "assets", "embedded_catalog", "tests"):
                (root / directory).mkdir()
            rows = [f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.relative_to(root).as_posix()}"
                    for path in root.rglob("*") if path.is_file()]
            (root / MANIFEST_NAME).write_text("\n".join(rows) + "\n")
            with mock.patch.object(build_native, "ROOT", root):
                with self.assertRaisesRegex(RuntimeError, "catalog is missing"):
                    build_native.verify_candidate_sources()


class UpdatePairSearchTests(unittest.TestCase):
    def test_missing_cache_or_metadata_is_read_only(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(search(root / "cache", root / "catalog"), [])
            self.assertFalse((root / "cache").exists())

    def test_invalid_metadata_and_symlinked_roots_are_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cache = root / "cache"; cache.mkdir()
            catalog = root / "catalog"; (catalog / "metadata").mkdir(parents=True)
            (catalog / "indexes").mkdir()
            (catalog / "metadata" / "ios-index.json").write_text("{}")
            with self.assertRaisesRegex(RuntimeError, "Invalid firmware metadata"):
                search(cache, catalog)
            link = root / "link"
            try:
                link.symlink_to(cache)
            except OSError:
                self.skipTest("symlinks unavailable")
            with self.assertRaisesRegex(RuntimeError, "symlinked"):
                search(link, catalog)



class MacosFloorTests(unittest.TestCase):
    def fake(self, stdout, returncode=0):
        return mock.Mock(returncode=returncode, stdout=stdout, stderr="err")

    def test_macho_magic_and_version_parsing(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            binary = root / "bin"
            binary.write_bytes(b"\xcf\xfa\xed\xfebinary")
            text = root / "text"
            text.write_bytes(b"plain")
            self.assertTrue(build_native.is_macho(binary))
            self.assertFalse(build_native.is_macho(text))
            output = ("cmd LC_BUILD_VERSION\n    minos 27.2 sdk 27.2\n"
                      "cmd LC_BUILD_VERSION\n    minos 11.0 sdk 15.0\n"
                      "cmd LC_VERSION_MIN_MACOSX\n    version 10.15 sdk 10.15\n")
            def run(args, **kwargs):
                if args[0] == "otool":
                    return self.fake(output)
                return self.fake("Non-fat file: bin is architecture: arm64")
            with mock.patch.object(build_native.subprocess, "run", side_effect=run):
                self.assertEqual(build_native.macho_versions(binary),
                                 [(10, 15, 0), (11, 0, 0), (27, 2, 0)])
            failed = self.fake("", returncode=1)
            with mock.patch.object(build_native.subprocess, "run", return_value=failed):
                with self.assertRaisesRegex(RuntimeError, "cannot inspect"):
                    build_native.macho_versions(binary)
            def lipo_fail(args, **kwargs):
                if args[0] == "otool":
                    return self.fake("cmd LC_BUILD_VERSION\n    minos 11.0\n")
                return self.fake("", returncode=1, )
            with mock.patch.object(build_native.subprocess, "run", side_effect=lipo_fail):
                with self.assertRaisesRegex(RuntimeError, "cannot determine architectures"):
                    build_native.macho_versions(binary)

    def test_floor_rejects_nested_newer_and_unverified_macho(self):
        with tempfile.TemporaryDirectory() as temp:
            bundle = Path(temp) / "CarrierSelector.app"
            nested = bundle / "Contents" / "Frameworks" / "Deep" / "lib.dylib"
            nested.parent.mkdir(parents=True)
            nested.write_bytes(b"\xcf\xfa\xed\xfebinary")
            with mock.patch.object(build_native, "is_macho", return_value=True), \
                    mock.patch.object(build_native, "macho_versions", return_value=[(27, 2, 0)]):
                with self.assertRaisesRegex(RuntimeError, "floor exceeded"):
                    build_native.verify_macos_floor(bundle)
                with mock.patch.object(build_native, "macho_versions", return_value=[]):
                    with self.assertRaisesRegex(RuntimeError, "unverified"):
                        build_native.verify_macos_floor(bundle)



    def test_fat_binary_requires_a_version_for_every_architecture(self):
        with tempfile.TemporaryDirectory() as temp:
            binary = Path(temp) / "fat"
            binary.write_bytes(b"\xca\xfe\xba\xbe")
            calls = []
            def run(args, **kwargs):
                calls.append(args)
                if args[0] == "otool":
                    return self.fake("cmd LC_BUILD_VERSION\n    minos 11.0 sdk 15.0\n")
                return self.fake("Architectures in the fat file: fat are: x86_64 arm64")
            with mock.patch.object(build_native.subprocess, "run", side_effect=run):
                with self.assertRaisesRegex(RuntimeError, "not every architecture"):
                    build_native.macho_versions(binary)
            self.assertIn("otool", calls[0][0])

    def test_fat_magic_is_recognized_and_unreadable_is_unverified(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fat = root / "fat"
            fat.write_bytes(b"\xca\xfe\xba\xbe")
            self.assertTrue(build_native.is_macho(fat))
            missing = root / "missing"
            with self.assertRaises(OSError):
                build_native.is_macho(missing)


if __name__ == "__main__":
    unittest.main()
