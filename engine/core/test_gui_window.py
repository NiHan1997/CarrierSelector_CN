import tkinter as tk
import unittest
from gui_backend import Engine
from gui_app import Window,UNCHANGED
from test_gui_backend import FakeCore,P1,P2

class WindowTests(unittest.TestCase):
    def setUp(self):
        self.core=FakeCore();self.addCleanup(self.core.tmp.cleanup);self.engine=Engine(self.core);self.root=tk.Tk();self.root.withdraw();self.app=Window(self.root,self.engine,autoload=False);self.app.set_view(self.engine.refresh());self.root.update_idletasks()
    def tearDown(self):self.root.destroy()
    def test_default_no_install(self):
        self.assertEqual(self.app.selected_choices(),{});self.assertEqual(str(self.app.bind_button['state']),'disabled')
    def test_independent_selection(self):
        a=self.app;a.plan_vars['kOne'].set('Telia_dk 68.0');a.plan_vars['kTwo'].set('Vodafone_tr 73.0');self.assertEqual(len(a.selected_choices()),2);a.plan_vars['kOne'].set(UNCHANGED);self.assertEqual(set(a.selected_choices()),{'kTwo'})
    def test_filter_and_assign(self):
        a=self.app;a.filter_mode.set('Все пакеты');a.query.set('vodafone');self.assertEqual(len(a.tree.get_children()),1);a.filter_slot.set('SIM 2');a.tree.selection_set(a.tree.get_children()[0]);a.assign_current();self.assertEqual(a.plan_vars['kTwo'].get(),'Vodafone_tr 73.0');self.assertEqual(a.plan_vars['kOne'].get(),UNCHANGED)
    def test_forbidden_features_absent(self):
        self.assertNotIn('Проверка встроенных пакетов',self.app.nav);self.assertEqual(tuple(self.app.tree['columns']),('name','region','identifier','version','cache'));self.assertEqual(tuple(self.app.tree['displaycolumns']),('identifier','region','version'));self.assertNotIn('Текущие профили',self.app.nav)
    def test_stale_selection_clears(self):
        a=self.app;a.plan_vars['kOne'].set('Telia_dk 68.0');a.actions['RESET'][0]['kOne'].set(True);a.clear_view();self.assertEqual(a.selected_choices(),{});self.assertFalse(a.actions['RESET'][0]['kOne'].get())
    def test_firmware_choice_from_current(self):
        a=self.app;a.use_current_device();self.assertEqual(a.model_var.get(),'iPhone16,1');self.assertEqual(a.board_var.get(),'D83AP');self.assertEqual(a.firmware_var.get(),'27.2.1 (24B156)')
    def test_all_pages(self):
        for name in self.app.nav:self.app.show_page(name);self.root.update_idletasks();self.assertEqual(self.app.current_page,name)
    def test_stop_timers_after_window_destroy_is_a_noop(self):
        # Window._destroy_with_cleanup releases the widget graph on purpose;
        # a late teardown call must not raise AttributeError for the root.
        self.root.destroy()
        self.app.stop_timers(type('Event',(),{'widget':self.root})())
        self.assertTrue(self.app._closing)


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
