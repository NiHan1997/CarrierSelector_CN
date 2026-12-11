"""Functional tkinter counterparts of the console-screen invariants flagged by Codex.

The old ANSI screen tested its own cell model.  These tests keep the
user-visible invariant (content, wrapping, scroll position, Unicode, focus,
themes, keyboard) on the real ttk.Text/Treeview widgets.
"""
from __future__ import annotations

import tkinter as tk
import sys
import unittest
from unittest import mock

import gui_app
from test_gui_backend import FakeCore


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


class TextInvariantTests(unittest.TestCase):
    def setUp(self):
        self.core = FakeCore()
        self.core.APN_HELP_RU = "Справка\n" + "\n".join(f"строка {i}" for i in range(200))
        self.addCleanup(self.core.tmp.cleanup)
        self.root = tk.Tk()
        self.addCleanup(self._destroy)
        self.app = gui_app.Window(self.root, gui_app.Engine(self.core), autoload=False)
        self.app.set_view(self.app.engine.refresh())
        self.app.show_page("APN и MMS")
        self.root.update()
        self.text = next(w for w in descendants(self.app.pages["APN и MMS"])
                         if w.winfo_class() == "Text")

    def _destroy(self):
        try:
            if self.root.winfo_exists():
                self.root.destroy()
        except tk.TclError:
            pass

    def test_resize_preserves_every_character_and_reading_position(self):
        self.text.yview_moveto(0.5); self.root.update()
        before_text = self.text.get("1.0", "end-1c")
        before_view = self.text.yview()[0]
        for size in ("1200x800", "900x700", "1600x1000"):
            self.root.geometry(size); self.root.update()
            self.assertEqual(self.text.get("1.0", "end-1c"), before_text)
            self.assertAlmostEqual(self.text.yview()[0], before_view, delta=0.1)

    def test_combining_and_wide_characters_round_trip(self):
        self.text.configure(state="normal")
        sample = "й 漢字 🙂"
        self.text.insert("1.0", sample)
        self.assertEqual(self.text.get("1.0", f"1.0+{len(sample)}c"), sample)
        self.text.delete("1.0", "1.3")
        self.assertIn("漢字", self.text.get("1.0", "end-1c"))

    def test_font_zoom_keeps_the_same_content_and_reading_fraction(self):
        self.text.yview_moveto(0.4); self.root.update()
        content = self.text.get("1.0", "end-1c")
        fraction = self.text.yview()[0]
        for size in (8, 11, 16, self.app.max_font):
            self.app.font_size.set(size)
            self.app.configure_style(); self.root.update()
            self.assertEqual(self.text.get("1.0", "end-1c"), content)
            self.assertAlmostEqual(self.text.yview()[0], fraction, delta=0.15)

    def test_theme_switch_applies_the_palette_to_text_widgets(self):
        for theme in ("light", "dark"):
            self.app.theme.set(theme); self.app.configure_style(); self.root.update()
            self.assertEqual(str(self.text.cget("bg")), self.app.palette["field"])
            self.assertEqual(str(self.text.cget("fg")), self.app.palette["fg"])


class FocusAndKeyboardTests(unittest.TestCase):
    def setUp(self):
        self.core = FakeCore(); self.addCleanup(self.core.tmp.cleanup)
        self.root = tk.Tk(); self.addCleanup(self._destroy)
        self.app = gui_app.Window(self.root, gui_app.Engine(self.core), autoload=False)
        self.app.set_view(self.app.engine.refresh()); self.root.update()

    def _destroy(self):
        try:
            if self.root.winfo_exists(): self.root.destroy()
        except tk.TclError: pass

    @unittest.skipIf(sys.platform == "darwin", "Aqua does not give focus to off-screen test windows; focus is verified on the launched app")
    def test_cancel_button_receives_focus_and_escape_cancels(self):
        answers = []
        self.app.confirm_inline("Удалить комплект кеша", "Проверка", "План", answers.append)
        self.root.update()
        cancel = next(w for w in descendants(self.app.confirm_frame)
                      if w.winfo_class() == "TButton" and w.cget("text") == "Отмена")
        self.assertEqual(self.root.focus_get(), cancel)
        self.root.event_generate("<Escape>"); self.root.update()
        self.assertEqual(answers, [False])
        self.assertIsNone(self.app.pending_confirm)

    @unittest.skipIf(sys.platform == "darwin", "Aqua does not route keyboard focus to off-screen test windows; keyboard navigation is verified on the launched app")
    def test_keyboard_activation_of_navigation(self):
        button = self.app.nav["Настройки"]
        button.focus_set(); self.root.update()
        button.event_generate("<space>"); self.root.update()
        self.assertEqual(self.app.current_page, "Настройки")

    def test_close_is_idempotent(self):
        self.app.close(); self.root.update()
        self.root.destroy()
        self.app.close()  # must not raise after the root is gone

    def test_github_button_opens_the_project_page(self):
        with mock.patch.object(gui_app.webbrowser, "open") as opened:
            for button in descendants(self.app.pages[self.app.current_page]):
                if button.winfo_class() == "TButton" and "GitHub" in str(button.cget("text")):
                    button.invoke()
                    break
            else:
                # The GitHub button lives in the sidebar, not the page.
                for widget in descendants(self.root):
                    if widget.winfo_class() == "TButton" and "GitHub" in str(widget.cget("text")):
                        widget.invoke(); break
        opened.assert_called_once_with(gui_app.GITHUB)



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
