import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import build_native
from release_info import (APP_VERSION, GUI_VERSION_LABEL, WINDOW_TITLE,
                          MANIFEST_NAME, PROVENANCE_NAME, archive_name)


class ReleaseIdentityTests(unittest.TestCase):
    def test_final_release_identity(self):
        self.assertEqual(APP_VERSION, "7.0.0")
        self.assertEqual(GUI_VERSION_LABEL, "7.0.0")
        self.assertEqual(WINDOW_TITLE, "CarrierSelector 7.0.0")
        self.assertEqual(MANIFEST_NAME, "CarrierSelector-7.0.0-SHA256.txt")
        self.assertEqual(PROVENANCE_NAME, "CarrierSelector-7.0.0-PROVENANCE.json")
        self.assertEqual(archive_name("Darwin", "arm64"),
                         "CarrierSelector-7.0.0-Darwin-arm64.zip")

    def test_old_manifest_does_not_authorize_the_final_release(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "RC5-SHA256.txt").write_text("old manifest")
            with patch.object(build_native, "ROOT", root):
                with self.assertRaisesRegex(RuntimeError, "7.0.0 source manifest missing"):
                    build_native.verify_candidate_sources()

    def test_gui_labels_and_title(self):
        from virtual_iphone_bench import VirtualIPhoneBench
        with VirtualIPhoneBench() as bench:
            def texts(widget):
                for child in widget.winfo_children():
                    if child.winfo_class() == "TLabel":
                        yield str(child.cget("text"))
                    yield from texts(child)
            self.assertEqual(bench.root_window.title(), WINDOW_TITLE)
            labels = list(texts(bench.root_window))
            # The owner removed the version caption under the logo; the
            # version stays in the window title, About and release metadata.
            self.assertNotIn(GUI_VERSION_LABEL, labels)
            self.assertIn(WINDOW_TITLE, labels)
            # No candidate/RC designation may remain in the user interface.
            self.assertFalse(any("GUI RC" in label or "RC5" in label for label in labels))
            self.assertNotIn("GUI RC", bench.root_window.title())


class MacRuntimeGateTests(unittest.TestCase):
    def test_exact_native_versions(self):
        from release_info import verify_macos_tk
        from unittest.mock import Mock
        for versions, accepted in [(('9.0.5','9.0.5','aqua'),True),
                                   (('9.0.4','9.0.5','aqua'),False),
                                   (('9.0.5','9.0.4','aqua'),False),
                                   (('9.0.5','9.0.5','x11'),False)]:
            root=Mock(); root.tk.call.side_effect=versions
            if accepted: self.assertEqual(verify_macos_tk(root),versions)
            else:
                with self.assertRaises(RuntimeError): verify_macos_tk(root)

    def test_frozen_environment_cannot_inherit_source_overrides(self):
        self.assertEqual(build_native.clean_frozen_env({
            'PATH':'ok','HOME':'ok','DYLD_LIBRARY_PATH':'old',
            'DYLD_INSERT_LIBRARIES':'old','TCL_LIBRARY':'old',
            'TK_LIBRARY':'old','TCLLIBPATH':'old','PYTHONPATH':'old',
            'PYTHONHOME':'old'}),{'PATH':'ok','HOME':'ok'})
