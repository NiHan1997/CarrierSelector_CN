"""Presentation regression tests using real Tk widgets and synthetic view data."""
import sys
import threading
import tkinter as tk
import unittest
from gui_app import Window, UNCHANGED
from gui_backend import Engine
from test_gui_backend import FakeCore, P1, P2

NOTES = (
    'конференции через МТС; надпись «Norlys», SMS в авиарежиме не работают, нет роуминга · Проверенная старая версия',
    'как 68.0, но надпись «TELIA» · Старая версия · точные настройки D83 · Wi-Fi-звонки на МТС',
    'имя от сети, SMS по Wi-Fi; конференции через Румынию, нет роуминга и USSD через IMS · Активен · точные настройки',
    'имя от сети, SMS по Wi-Fi, USSD через IMS, Wi-Fi-звонки и в роуминге; конференции через Турцию · точные настройки d83',
)

class PackageGeometryTests(unittest.TestCase):
    def setUp(self):
        self.core = FakeCore(); self.addCleanup(self.core.tmp.cleanup)
        self.core.profiles = [P1, dict(P1, version='62.0', path='telia62', label='Telia_dk 62.0'),
                              dict(P2, identifier='com.apple.Vodafone_ro', path='vodaro', label='Vodafone_ro 73.0'), P2]
        self.core.recommended_rows = lambda rows, line: list(zip(rows, NOTES))
        self.root = tk.Tk(); self.addCleanup(self.root.destroy)
        self.errors = []
        self.root.report_callback_exception = lambda *args: self.errors.append(args)
        self.app = Window(self.root, Engine(self.core), autoload=False)
        self.app.set_view(self.app.engine.refresh()); self.settle()
        self.addCleanup(lambda: self.assertEqual(self.errors, []))

    def settle(self):
        self.root.update(); self.app._sync_page_scroll(); self.root.update()

    def assert_inside(self, widget, viewport):
        self.assertTrue(widget.winfo_ismapped(), str(widget))
        self.assertGreater(widget.winfo_width(), 1)
        self.assertGreater(widget.winfo_height(), 1)
        self.assertGreaterEqual(widget.winfo_rootx(), viewport.winfo_rootx(), str(widget))
        self.assertGreaterEqual(widget.winfo_rooty(), viewport.winfo_rooty(), str(widget))
        self.assertLessEqual(widget.winfo_rootx()+widget.winfo_width(), viewport.winfo_rootx()+viewport.winfo_width(), str(widget))
        self.assertLessEqual(widget.winfo_rooty()+widget.winfo_height(), viewport.winfo_rooty()+viewport.winfo_height(), str(widget))

    def assert_packages_fit(self):
        a = self.app; self.settle()
        self.assertEqual(a.host_canvas.yview(), (0.0, 1.0), 'page vertical overflow')
        self.assertEqual(a.host_canvas.xview(), (0.0, 1.0), 'page horizontal overflow')
        self.assertEqual(a.device_canvas.yview(), (0.0, 1.0), 'device card clips identity')
        self.assertFalse(a.host_scroll.winfo_ismapped()); self.assertFalse(a.host_hscroll.winfo_ismapped())
        for w in (a.device_image,a.device_label):
            self.assert_inside(w,a.device_canvas)
        for w in (a.tree,a.table_summary,a.note_canvas,a.assign_button,*[label.master for label in a.sim_labels.values()]):
            self.assert_inside(w,a.host_canvas)
        for w in (*a.plan_boxes.values(),a.bind_button,*a.footer_buttons):
            self.assert_inside(w,a.root)
        self.assertGreaterEqual(a.row_note.winfo_height(),a.row_note.winfo_reqheight())
        self.assertEqual(len(a.tree.get_children()), 4)
        for iid in a.tree.get_children():
            a.tree.see(iid);self.settle();box=a.tree.bbox(iid); self.assertTrue(box, iid)
            self.assertLessEqual(box[1]+box[3],a.tree.winfo_height(),iid)
        self.assertEqual(a.tree.xview(),(0.0,1.0),'recommendation columns need horizontal scroll')

    def test_default_dual_sim_recommendations_are_shown(self):
        for theme in ('dark','light'):
            self.app.theme.set(theme); self.app.configure_style(); self.settle()
            for slot in ('SIM 1','SIM 2'):
                self.app.filter_slot.set(slot); self.settle()
                for iid in self.app.tree.get_children():
                    self.app.tree.selection_set(iid); self.app.show_row_note(); self.settle()
                    row=self.app.rowmap[iid]
                    self.assertEqual(self.app.row_note.cget('text'),row['label']+' · '+row['notes']['kOne' if slot=='SIM 1' else 'kTwo'])
        self.assertEqual(self.app.selected_choices(),{})

    def test_typical_dual_sim_confirmations_keep_cancel(self):
        a=self.app
        for theme in ('dark','light'):
            # The cache section below activates its page; return to the
            # catalog before checking its rule again on the next iteration.
            a.show_page('Пакеты')
            a.theme.set(theme);a.configure_style();self.settle()
            for slot in ('kOne','kTwo'):
                a.plan_vars[slot].set(list(a.choice_maps[slot])[-1]);a.actions['RESET'][0][slot].set(True)
            for operation in ('INSTALL','RESET'):
                answers=[];done=threading.Event()
                a.confirm_dialog(operation,'Проверьте выбранные изменения.',done,answers);self.settle()
                a.pending_confirm(False);self.settle()
                self.assertEqual(answers,[False])


    def test_recommendation_notes_are_displayed_once_in_full(self):
        a=self.app;self.settle()
        self.assertNotIn('notes',a.tree['columns'])
        self.assertNotIn('notes',a.tree['displaycolumns'])
        for iid,row in a.rowmap.items():
            a.tree.selection_set(iid);a.show_row_note();self.settle()
            self.assertEqual(a.row_note.cget('text'),row['label']+' · '+row['notes']['kOne'])



_PREFS = None


def setUpModule():
    """Never read or write the developer's real preferences in tests."""
    global _PREFS
    from test_gui_backend import isolate_preferences
    _PREFS = isolate_preferences()
    _PREFS.start()


def tearDownModule():
    _PREFS.stop()


if __name__=='__main__':unittest.main()
