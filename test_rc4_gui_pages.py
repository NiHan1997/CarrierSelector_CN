"""Exercise every RC4 GUI page and its main commands with a recording core."""
from __future__ import annotations

import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

import gui_app
from gui_backend import Engine, OperationOutcome
from test_gui_backend import FakeCore


class RichCore(FakeCore):
    def __init__(self):
        super().__init__()
        self.calls = []
        self.log_file = self.root / "log.txt"
        self.log_file.write_text("journal line\n")

    def device_models(self):
        return [("iPhone16,1", "D83AP")]

    def firmware_list(self, device):
        return [{"device": device, "version": "27.2.1", "build": "24B156",
                 "urls": ["https://updates.cdn-apple.com/x.ipsw"]}]

    def validate_target(self, target):
        self.calls.append(("validate", target["product"], target["build"]))

    def cached_target_summary(self, target):
        self.calls.append(("cache_check", target["build"]))
        return {"total": 2, "cached": 1, "missing": 1, "errors": 0}

    def download(self, target, canceled, progress):
        self.calls.append(("download", target["build"]))
        progress(1, 2, 1, 0)
        return {"done": 2, "total": 2, "ok": 2, "failed": 0, "canceled": False,
                "cache_summary": {"total": 2, "cached": 2, "missing": 0, "errors": 0},
                "target": dict(target)}

    def cache_inventory(self):
        self.calls.append(("inventory",))
        return [{"product": "iPhone16,1", "hardware": "D83AP", "ios": "27.2.1",
                 "build": "24B156", "count": 1, "total": 2, "note": "проверен"}]

    def delete_cache_set(self, target):
        self.calls.append(("delete_cache", target["build"]))
        return OperationOutcome("verified", "удалён")

    def clear_cache(self):
        self.calls.append(("clear_cache",))
        return OperationOutcome("verified", "очищен")

    def log_path(self):
        return self.log_file

    def log_dir(self):
        return self.log_file.parent

    def log(self, *args, **kwargs):
        self.calls.append(("log", kwargs.get("message", "")))

    def transcript(self):
        return ""

    def last_read_usb_id(self):
        return "test-device"


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


class GuiPageTests(unittest.TestCase):
    def setUp(self):
        self.core = RichCore()
        self.addCleanup(self.core.tmp.cleanup)
        from unittest.mock import patch
        for name,value in (('winfo_screenwidth',1920),('winfo_screenheight',1200)):
            patcher=patch.object(tk.Tk,name,return_value=value)
            patcher.start();self.addCleanup(patcher.stop)
        self.root = tk.Tk()
        self.addCleanup(self._destroy)
        self.errors = []
        self.root.report_callback_exception = lambda *args: self.errors.append(args)
        self.app = gui_app.Window(self.root, Engine(self.core), autoload=False)
        self.app.set_view(self.app.engine.refresh())
        self.root.update()

    def _destroy(self):
        try:
            if self.root.winfo_exists():
                self.root.destroy()
        except tk.TclError:
            pass

    def pump(self, seconds=3):
        deadline = time.monotonic() + seconds
        while self.app.busy and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.01)
        self.assertFalse(self.app.busy, self.app.operation_state)

    def test_every_page_builds_and_navigates(self):
        for name in self.app.pages:
            self.app.show_page(name)
            self.root.update()
            self.assertEqual(self.app.current_page, name)
        self.assertEqual(self.errors, [])

    def test_download_page_selects_firmware_checks_cache_and_downloads(self):
        self.app.show_page("Загрузка пакетов"); self.root.update()
        self.app.use_current_device(); self.pump()
        self.app.model_var.set("iPhone16,1")
        key = "27.2.1 (24B156)"
        self.app.firmware_map = {key: {"device": "iPhone16,1", "version": "27.2.1", "build": "24B156"}}
        self.app.firmware_combo.configure(values=[key]); self.app.firmware_var.set(key)
        checked = []
        with mock.patch.object(self.app.engine, "cached_target_summary",
                               side_effect=lambda target: checked.append(target["build"]) or
                               {"total": 1, "cached": 1, "missing": 0, "errors": 0}):
            self.app.check_target_cache(); self.pump()
        self.assertEqual(checked, ["24B156"])
        downloaded = []
        result = {"done": 2, "total": 2, "ok": 2, "failed": 0, "canceled": False,
                  "cache_summary": {"total": 2, "cached": 2, "missing": 0, "errors": 0},
                  "target": {"product": "iPhone16,1", "hardware": "D83AP",
                             "version": "27.2.1", "build": "24B156"}}
        with mock.patch.object(self.app.engine, "download",
                               side_effect=lambda target, canceled, progress:
                               downloaded.append(target["build"]) or result):
            self.app.download(); self.root.update()
            self.assertIsNotNone(self.app.pending_confirm)
            self.app.pending_confirm(True); self.pump()
        self.assertEqual(downloaded, ["24B156"])
        self.assertIn("проверено", self.app.progress_text.get())
        self.app.cancel_download()

    def test_cache_inventory_delete_and_clear(self):
        self.app.show_page("Управление кешем"); self.root.update()
        import gui_polish
        row = {"product": "iPhone16,1", "hardware": "D83AP", "ios": "27.2.1",
               "build": "24B156", "count": 1, "total": 2, "note": "проверен"}
        with mock.patch.object(gui_polish, "cache_inventory", return_value=[row]):
            self.app.refresh_cache_inventory(); self.pump()
        self.assertEqual(len(self.app.cache_rows), 1)
        iid = next(iter(self.app.cache_rows))
        self.app.cache_tree.selection_set(iid); self.root.update()
        deleted = []
        with mock.patch.object(self.app.engine, "delete_cache_set",
                               side_effect=lambda target: deleted.append(target) or OperationOutcome("verified", "удалён")):
            self.app.delete_selected_cache(); self.root.update()
            self.assertIsNotNone(self.app.pending_confirm)
            self.app.pending_confirm(True); self.pump()
        self.assertEqual(deleted[0]["build"], "24B156")
        cleared = []
        with mock.patch.object(self.app.engine, "clear_cache",
                               side_effect=lambda: cleared.append(True) or OperationOutcome("verified", "очищен")):
            self.app.clear_cache(); self.root.update()
            self.app.pending_confirm(True); self.pump()
        self.assertTrue(cleared)

    def test_settings_roundtrip_and_log_reading(self):
        self.app.show_page("Настройки"); self.root.update()
        self.app.theme_choice.set("Светлая"); self.app.font_size.set(13)
        # macOS stores settings in the real user plist; a test must not write it.
        with mock.patch("gui_polish.prefs_path", side_effect=lambda legacy: legacy):
            self.app.save_settings()
        self.assertEqual(self.app.theme.get(), "light")
        self.assertEqual(self.app.font_size.get(), 13)
        self.app.show_page("Журнал операций"); self.root.update()
        self.app.read_log(); self.pump()
        self.assertIn("journal line", self.app.log_text.get("1.0","end"))
        self.assertNotIn("journal line", self.app.live_log.get("1.0","end"))
        with mock.patch.object(gui_app, "open_folder") as opened:
            button = next(w for w in descendants(self.app.pages["Журнал операций"])
                          if w.winfo_class() == "TButton" and "Открыть папку" in str(w.cget("text")))
            button.invoke(); opened.assert_called_once()

    def test_about_help_and_reset_controls(self):
        self.app.show_page("О программе"); self.root.update()
        def descendants(widget):
            for child in widget.winfo_children():
                yield child
                yield from descendants(child)
        self.assertTrue(any(w.winfo_class() == "TLabel" for w in descendants(self.app.pages["О программе"])))
        self.app.show_page("APN и MMS"); self.root.update()
        self.app.show_page("RESET"); self.root.update()
        self.assertTrue(self.app.actions["RESET"][2].instate(["disabled"]))
        self.app.show_page("Пакеты"); self.root.update()
        self.app.nav["RESET"].invoke(); self.root.update()
        self.assertEqual(self.app.current_page, "RESET")

    def test_update_and_rollback_plan_rendering(self):
        self.app.show_page("Пакеты"); self.root.update()
        self.app.show_binding_update_plan({"updates": [], "blockers": [], "no_update": ["уже актуально"]})
        self.app.show_rollback_plan({"updates": [], "blockers": ["нет recovery"]})
        self.root.update()
        self.assertIn("нет recovery", "".join(self.app.log))

    def test_device_refresh_replaces_profile_page(self):
        self.assertNotIn("Текущие профили",self.app.nav)
        self.app.show_page("Пакеты");self.root.update()
        self.app.status_refresh.invoke();self.pump()
        self.assertIn("73.0",self.app.sim_labels["kOne"].cget("text"))
        self.assertIn("Чтение данных iPhone и SIM",self.app.live_log.get("1.0","end"))



_PREFS = None


def setUpModule():
    """Never read or write the developer's real preferences in tests."""
    global _PREFS
    from test_gui_backend import isolate_preferences
    _PREFS = isolate_preferences()
    _PREFS.start()


def tearDownModule():
    _PREFS.stop()


if __name__ == "__main__":
    unittest.main()
