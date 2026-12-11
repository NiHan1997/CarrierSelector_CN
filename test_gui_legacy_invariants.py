"""User-visible invariants ported from the v6.5.2 GUI suite to the RC4 tkinter UI."""
from __future__ import annotations

import threading
import time
import tkinter as tk
import unittest
from unittest import mock

import carrier_app
import gui_app
from test_gui_backend import FakeCore


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


class LegacyGuiInvariantTests(unittest.TestCase):
    def setUp(self):
        self.core = FakeCore()
        self.core.APN_HELP_RU = carrier_app.APN_HELP_RU
        self.addCleanup(self.core.tmp.cleanup)
        self.root = tk.Tk()
        self.addCleanup(self._destroy_root)
        self.app = gui_app.Window(self.root, gui_app.Engine(self.core), autoload=False)
        self.app.set_view(self.app.engine.refresh())
        self.root.update()

    def _destroy_root(self):
        try:
            if self.root.winfo_exists():
                self.root.destroy()
        except tk.TclError:
            pass

    def wait_idle(self, seconds=3):
        deadline = time.monotonic() + seconds
        while self.app.busy and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.01)
        self.assertFalse(self.app.busy)

    def test_close_is_blocked_while_a_write_worker_runs(self):
        release = threading.Event()
        self.app.start("Привязка пакетов", lambda: release.wait(3), mode="write")
        try:
            self.app.close()
            self.assertTrue(self.root.winfo_exists())
            self.assertTrue(self.app.busy)
            self.assertTrue(self.app.bind_button.instate(["disabled"]))
        finally:
            release.set()
            self.wait_idle()

    def test_navigation_is_allowed_during_a_background_read(self):
        release = threading.Event()
        self.app.start("Чтение устройства", lambda: release.wait(3), mode="read")
        try:
            self.app.show_page("Настройки")
            self.assertEqual(self.app.current_page, "Настройки")
        finally:
            release.set()
            self.wait_idle()

    def test_drain_recovers_after_a_render_failure(self):
        self.app.start("Привязка пакетов", lambda: 0, mode="write")
        real = self.app._drain_events
        calls = {"n": 0}
        def drain_once():
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("render")
            return real()
        with mock.patch.object(self.app, "_drain_events", side_effect=drain_once):
            self.app.drain()
            self.assertTrue(self.app.busy, "a render failure must not release the worker")
            self.app.drain()
        self.wait_idle()

    def test_apn_help_shows_every_operator_section_completely(self):
        self.app.show_page("APN и MMS")
        self.root.update()
        texts = [w for w in descendants(self.app.pages["APN и MMS"]) if w.winfo_class() == "Text"]
        self.assertEqual(len(texts), 1)
        text = texts[0]
        # The approved layout shows one operator section at a time; the old
        # single-document invariant is replaced by "every section arrives
        # complete, nothing is truncated".
        blocks = {}
        for block in carrier_app.APN_HELP_RU.strip().split("\n\n"):
            lines = block.splitlines()
            if len(lines) > 1 and lines[1].startswith("  Сотовые данные"):
                blocks[lines[0].removeprefix("Беларусь — ")] = block
        self.assertTrue(blocks)
        countries = getattr(self.app, "apn_country_buttons", {})
        self.assertTrue(countries)
        seen = 0
        for country, button in countries.items():
            button.invoke(); self.root.update()
            operators = dict(getattr(self.app, "apn_operator_buttons", {}))
            self.assertTrue(operators, country)
            for name, operator_button in operators.items():
                operator_button.invoke(); self.root.update()
                rendered = text.get("1.0", "end-1c")
                self.assertIn(blocks[name], rendered, (country, name))
                seen += 1
        self.assertEqual(seen, len(blocks))

    def test_font_bounds_keep_the_main_controls_visible(self):
        for size in (8, 9, 11, self.app.max_font):
            self.app.font_size.set(size)
            self.app.configure_style()
            self.root.update()
            self.assertTrue(self.app.bind_button.winfo_ismapped(), size)
            if size <= 11:
                self.assertLessEqual(self.app.bind_button.winfo_rootx() + self.app.bind_button.winfo_width(),
                                     self.root.winfo_rootx() + self.root.winfo_width())
            else:
                # At the largest font the page is wider than the window; the
                # host canvas must expose the button through its own scrollbar.
                self.assertTrue(self.app.host_hscroll.winfo_manager() or
                                self.app.bind_button.winfo_rootx() + self.app.bind_button.winfo_width()
                                <= self.root.winfo_rootx() + self.root.winfo_width())
            self.assertTrue(self.app.download_button.winfo_exists(), size)
            self.assertTrue(all(button.winfo_ismapped() for button in self.app.nav.values()), size)

    def test_theme_switch_keeps_window_geometry(self):
        before = (self.root.winfo_width(), self.root.winfo_height())
        for theme in ("light", "dark"):
            self.app.theme.set(theme)
            self.app.configure_style()
            self.root.update()
            self.assertEqual((self.root.winfo_width(), self.root.winfo_height()), before)

    def test_repeated_windows_leave_no_timers_or_workers(self):
        before = self.root.tk.splitlist(self.root.tk.call("after", "info"))
        for _ in range(20):
            root = tk.Tk()
            app = gui_app.Window(root, gui_app.Engine(self.core), autoload=False)
            root.update()
            root.destroy()
        self.assertFalse(any(t.name in ("carrier-worker", "usb-monitor") and t.is_alive()
                             for t in threading.enumerate()))
        after = self.root.tk.splitlist(self.root.tk.call("after", "info"))
        self.assertLessEqual(len(after), len(before), (before, after))

    def test_note_wrapping_preserves_text_and_marks_overflow(self):
        short = "имя от сети, SMS по Wi-Fi"
        self.assertEqual(self.app._wrap_note(short), short)
        long = "очень длинное примечание " * 30
        wrapped = self.app._wrap_note(long)
        self.assertEqual(len(wrapped.splitlines()), 3)
        self.assertTrue(wrapped.endswith("…"))
        self.assertTrue(wrapped.startswith("очень длинное"))



    def test_apn_help_keeps_reading_position_when_font_changes(self):
        self.app.show_page("APN и MMS"); self.root.update()
        text = next(w for w in descendants(self.app.pages["APN и MMS"]) if w.winfo_class() == "Text")
        text.yview_moveto(0.5); self.root.update()
        before = text.yview()[0]
        self.app.font_size.set(min(self.app.max_font, 14))
        self.app.configure_style(); self.root.update()
        self.assertAlmostEqual(text.yview()[0], before, delta=0.05)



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
