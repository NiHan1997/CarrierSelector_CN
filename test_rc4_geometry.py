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

    @unittest.skipIf(sys.platform == "darwin", "Aqua applies Tk scaling and window decorations; exact pixel geometry is verified on the built app")
    def test_initial_window_uses_available_desktop_size(self):
        self.assertEqual((self.root.winfo_width(),self.root.winfo_height()),
                         (min(1380,self.app._avail_w),min(840,self.app._avail_h)))

    def test_default_dual_sim_and_recommendations_fit(self):
        if self.app._avail_w < 1380 or self.app._avail_h < 800:
            self.skipTest('work area below 1380x800; scroll fallback allowed')
        for theme in ('dark','light'):
            self.app.theme.set(theme); self.app.configure_style(); self.settle()
            for slot in ('SIM 1','SIM 2'):
                self.app.filter_slot.set(slot); self.settle()
                for iid in self.app.tree.get_children():
                    self.app.tree.selection_set(iid); self.app.show_row_note(); self.settle()
                    row=self.app.rowmap[iid]
                    self.assertEqual(self.app.row_note.cget('text'),row['label']+' · '+row['notes']['kOne' if slot=='SIM 1' else 'kTwo'])
                    self.assert_packages_fit()
        self.assertEqual(self.app.selected_choices(),{})

    @unittest.skipIf(sys.platform == "darwin", "Aqua applies Tk scaling and window decorations; exact pixel geometry is verified on the built app")
    def test_resize_back_from_larger_window_does_not_leave_overflow(self):
        if self.app._avail_w < 1600 or self.app._avail_h < 980:
            self.skipTest('desktop geometry requires 1600x980 work area')
        for size in ('1600x980','1500x920','1380x840'):
            self.root.geometry(size);self.settle()
            self.app.tree.selection_set(self.app.tree.get_children()[-1]);self.app.show_row_note()
            self.assert_packages_fit()

    def test_typical_dual_sim_confirmations_fit(self):
        if self.app._avail_w < 1380 or self.app._avail_h < 800:
            self.skipTest('work area below 1380x800; scroll fallback allowed')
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
                try:
                    bar,canvas=next((bar,canvas) for bar,canvas in a.scrollbar_targets.items() if str(bar).startswith(str(a.confirm_frame)+'.') and canvas.winfo_class()=='Canvas')
                    self.assertEqual(canvas.yview(),(0.0,1.0),operation)
                    self.assertFalse(bar.winfo_ismapped(),operation)
                finally:a.pending_confirm(False);self.settle()
                self.assertEqual(answers,[False])


    def test_catalog_headings_align_and_are_marked_by_bold_font(self):
        a=self.app
        for theme in ('dark','light'):
            # Hidden page shells are unmounted; reactivate the catalog before
            # checking its rule for this theme.
            a.show_page('Пакеты')
            a.theme.set(theme);a.configure_style();self.settle()
            for col in a.tree['displaycolumns']:
                self.assertEqual(str(a.tree.heading(col,'anchor')),'w',col)
                self.assertEqual(str(a.tree.column(col,'anchor')),'w',col)
            # The heading cannot use a different fill: its square corners
            # would show inside the rounded table container. It is marked by
            # the bold heading font only; the decorative rule was removed by
            # owner request.
            self.assertEqual(a.style.lookup('Catalog.Treeview.Heading','background'),
                             a.style.lookup('Catalog.Treeview','background'))
            self.assertEqual(str(a.style.lookup('Catalog.Treeview.Heading','font')),
                             str(a._heading_font_owner.name))
            self.assertEqual(a._heading_font_owner.actual('weight'),'bold')
            # The active page refreshes its rules on a deferred turn; force
            # that turn so the mapped state reflects the current theme.
            a._refresh_heading_rules()
            self.settle()
            rules=[rule for rule in getattr(a,'_heading_rules',())
                   if getattr(rule,'_cs_tree',None) is a.tree]
            self.assertTrue(rules)
            self.assertTrue(rules[0].winfo_ismapped())
            rule=rules[0]
            tree=a.tree
            rows=tree.get_children()
            self.assertTrue(rows)
            box=tree.bbox(rows[0])
            self.assertTrue(box)
            native=box[1]
            self.assertGreaterEqual(rule.winfo_rooty(),tree.winfo_rooty()+native-2)
            self.assertLessEqual(rule.winfo_rooty(),tree.winfo_rooty()+native+2,
                                 (rule.winfo_rooty(),tree.winfo_rooty(),native,box,
                                  a._heading_font_owner.metrics('linespace'),
                                  rule.place_info(),rule.winfo_y()))
            # The line is static: resizing the window must not move it.
            static_y=rule.winfo_rooty()-tree.winfo_rooty()
            self.root.geometry('1200x780')
            self.settle()
            self.assertEqual(rule.winfo_rooty()-tree.winfo_rooty(),static_y)
            self.root.geometry('1360x860')
            self.settle()
            self.assertEqual(rule.winfo_rooty()-tree.winfo_rooty(),static_y)
            self.assertEqual(a.style.lookup('Catalog.Treeview.Heading','foreground'),a.palette['fg'])

            # The cache table uses the same static rule and must measure its
            # own native heading boundary once rows exist. Hidden shells are
            # unmounted, so activate the cache page before reading its rule.
            a.show_page('Управление кешем')
            a._refresh_heading_rules()
            self.settle()
            cache_rules=[rule for rule in a._heading_rules
                         if getattr(rule,'_cs_tree',None) is a.cache_tree
                         and rule.winfo_ismapped()]
            self.assertTrue(cache_rules)
            cache_rule=cache_rules[0]
            cache_tree=a.cache_tree
            if not cache_tree.get_children():
                cache_tree.insert('','end',values=('Model','Board','27.2','21A','1','1','ok'))
            a._refresh_heading_rules()
            self.settle()
            cache_box=cache_tree.bbox(cache_tree.get_children()[0])
            self.assertTrue(cache_box)
            self.assertGreaterEqual(cache_rule.winfo_rooty(),
                                    cache_tree.winfo_rooty()+cache_box[1]-2)
            self.assertLessEqual(cache_rule.winfo_rooty(),
                                 cache_tree.winfo_rooty()+cache_box[1]+2)

    def test_catalog_columns_share_available_width(self):
        a=self.app
        if a._avail_w < 1380 or a._avail_h < 800:
            self.skipTest('compact work area; overflow fallback allowed')
        for width in (1380,min(1600,a._avail_w)):
            self.root.geometry(f'{width}x840');self.settle()
            widths=[a.tree.column(c,'width') for c in a.tree['displaycolumns']]
            self.assertLessEqual(widths[0],sum(widths)*0.55,widths)
            self.assertLessEqual(sum(widths)+a.tree.column('#0','width'),a.tree.winfo_width())
            self.assertLessEqual(a.tree.winfo_width()-sum(widths)-a.tree.column('#0','width'),6)
            self.assertEqual(a.tree.xview(),(0.0,1.0))
            self.assert_packages_fit()

    def test_recommendation_notes_are_displayed_once_in_full(self):
        a=self.app;self.settle()
        self.assertNotIn('notes',a.tree['columns'])
        self.assertNotIn('notes',a.tree['displaycolumns'])
        for iid,row in a.rowmap.items():
            a.tree.selection_set(iid);a.show_row_note();self.settle()
            self.assertEqual(a.row_note.cget('text'),row['label']+' · '+row['notes']['kOne'])
            self.assertGreaterEqual(a.row_note.winfo_height(),a.row_note.winfo_reqheight())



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
