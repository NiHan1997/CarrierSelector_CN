"""Approved 7.0 layout: real Tk widgets with offline, test-only device data."""
import ast
import gc
import time
import tkinter as tk
import unittest
import weakref
from pathlib import Path
from unittest.mock import patch
from gui_app import Window, UNCHANGED
from gui_backend import Engine
from test_gui_backend import FakeCore

class ApprovedLayoutTests(unittest.TestCase):
    def setUp(self):
        self.core=FakeCore(); self.addCleanup(self.core.tmp.cleanup)
        self.core.APN_HELP_RU=next(ast.literal_eval(n.value) for n in ast.parse(Path(__file__).with_name('carrier_app.py').read_text()).body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='APN_HELP_RU' for t in n.targets))
        self.core.recommended_rows=lambda rows,line: [(rows[0 if line['slot']=='kOne' else 1],'Пояснение '+line['slot']+' длинный текст '*20)]
        self.root=tk.Tk();self.errors=[]
        self.root.report_callback_exception=lambda *args:self.errors.append(args)
        self.app=Window(self.root,Engine(self.core),autoload=False)
        self.app.set_view(self.app.engine.refresh());self.root.update()
        self.addCleanup(self.root.destroy)
        self.addCleanup(lambda:self.assertEqual(self.errors,[]))

    def test_persistent_device_and_live_journal_all_eight_pages(self):
        a=self.app
        self.assertEqual(len(a.pages),8)
        self.assertNotIn('Текущие профили',a.nav)
        self.assertNotIn('Журнал', [str(w.cget('text')) for w in a.status_bar.winfo_children() if w.winfo_class()=='TButton'])
        for name in a.pages:
            a.show_page(name);self.root.update()
            self.assertTrue(a.live_log.winfo_ismapped(),name)
            self.assertTrue(a.device_label.winfo_ismapped(),name)
        self.assertIn('SIM 1',a.live_log.get('1.0','end'))

    def test_recommendations_and_plan_are_per_sim(self):
        a=self.app
        self.assertEqual(tuple(a.tree['displaycolumns']),('identifier','region','version'))
        for i,slot in enumerate(('kOne','kTwo'),1):
            a.slot_buttons[f'SIM {i}'].invoke();self.root.update()
            self.assertEqual(len(a.rowmap),1)
            item,row=next(iter(a.rowmap.items()));self.assertIn(slot,row['recommended'])
            self.assertTrue(a.tree.item(item,'image'))
            a.tree.selection_set(item);a.show_row_note();a.assign_current()
            self.assertIn('длинный текст',a.row_note.cget('text'))
            self.assertNotEqual(a.plan_vars[slot].get(),UNCHANGED)
            if i==1:self.assertEqual(a.plan_vars['kTwo'].get(),UNCHANGED)
        a.mode_buttons['Все пакеты'].invoke();self.root.update()
        self.assertEqual(len(a.rowmap),2)
        self.assertIn('kTwo',next(iter(a.rowmap.values()))['recommended'])
        self.assertEqual(sum(bool(a.tree.item(k,'image')) for k in a.rowmap),1)

    def test_one_sim_absent_disables_switch(self):
        a=self.app;self.core.o['lines']=self.core.o['lines'][1:]
        a.set_view(a.engine.refresh());self.root.update()
        self.assertEqual(a.filter_slot.get(),'SIM 2')
        self.assertTrue(a.slot_buttons['SIM 1'].instate(['disabled']))
        self.assertTrue(a.actions['RESET'][1]['kOne'].instate(['disabled']))

    def test_reset_selection_is_independent_and_no_default(self):
        a=self.app;a.show_page('RESET');self.root.update()
        opts,buttons,submit=a.actions['RESET']
        self.assertFalse(any(v.get() for v in opts.values()))
        self.assertTrue(submit.instate(['disabled']))
        for slot in opts:
            self.assertEqual(buttons[slot].winfo_class(),'TButton')
            buttons[slot].invoke();self.assertTrue(opts[slot].get())
            self.assertEqual(buttons[slot].cget('style'),'FieldPrimary.TButton')
        buttons['kOne'].invoke();self.assertFalse(opts['kOne'].get());self.assertTrue(opts['kTwo'].get())
        self.assertFalse(submit.instate(['disabled']))

    def test_activity_moves_pauses_for_confirmation_and_stops(self):
        a=self.app;a.busy=True;a.mode='write';a.operation_label='Откат обновления';a.set_operation_state('running','Подготовка')
        with patch('gui_app.time.monotonic',return_value=0.1):a._draw_activity()
        first=a.activity_track.coords(a.activity_segment)
        with patch('gui_app.time.monotonic',return_value=0.5):a._draw_activity()
        self.assertNotEqual(first,a.activity_track.coords(a.activity_segment))
        a.emit('Разблокируйте iPhone для продолжения восстановления; пакет ещё не отправлен.');a._drain_events();a._draw_activity()
        self.assertEqual(a.activity_track.itemcget(a.activity_segment,'fill'),a.state_color('waiting'))
        a.pending_confirm=lambda ok:None;a._draw_activity()
        self.assertEqual(a.activity_track.itemcget(a.activity_segment,'state'),'hidden')
        a.pending_confirm=None;a._draw_activity();self.assertEqual(a.activity_track.itemcget(a.activity_segment,'state'),'normal')
        a.busy=False;a.set_operation_state('error','Ошибка');self.assertEqual(a.activity_track.itemcget(a.activity_segment,'state'),'hidden')

    def test_theme_and_compact_main(self):
        a=self.app;self.root.geometry('1200x780')
        for theme in ('light','dark'):
            a.theme.set(theme);a.configure_style();self.root.update();self.root.update()
            self.assertEqual(a.host_canvas.xview(),(0.,1.))
            self.assertEqual(a.host_canvas.yview(),(0.,1.))
            self.assertTrue(a.bind_button.winfo_ismapped())
        a.show_page('Настройки');a.theme_buttons['Светлая'].invoke();self.assertEqual(a.theme_choice.get(),'Светлая')

    def test_real_apn_text_is_preserved(self):
        a=self.app;a.show_page('APN и MMS');self.root.update()
        self.assertTrue(a.apn_operator_buttons)
        a.apn_country_buttons['Беларусь'].invoke();self.root.update()
        self.assertTrue(a.apn_operator_buttons)
        first=next(iter(a.apn_operator_buttons));a.apn_operator_buttons[first].invoke()
        self.assertIn(first,a.apn_text.get('1.0','end'))

    def test_active_sim_outline_is_a_complete_rounded_border(self):
        a=self.app;a.filter_slot.set('SIM 1');a.render_rows();self.root.update()
        for slot,expected in (('kOne','blue'),('kTwo',None)):
            card=a.sim_cards[slot];c=card.canvas;c.update_idletasks()
            width,height=card.winfo_width(),card.winfo_height()
            self.assertTrue(width>2 and height>2)
            self.assertEqual(card._outline_key,expected,slot)
            bbox=c.bbox('rounded')
            self.assertEqual(bbox,(0,0,width,height),slot)
            images=[i for i in c.find_withtag('rounded') if c.type(i)=='image']
            self.assertEqual(len(images),1,slot)
            self.assertEqual(list(c.coords(images[0])),[0.0,0.0],slot)
        a.filter_slot.set('SIM 2');a.render_rows();self.root.update()
        self.assertIsNone(a.sim_cards['kOne']._outline_key)
        self.assertEqual(a.sim_cards['kTwo']._outline_key,'blue')

    def test_note_viewport_is_keyboard_scrollable(self):
        a=self.app
        a.row_note.configure(text='Длинное примечание к выбранному пакету. '*40);self.root.update()
        self.assertGreater(a.note_canvas.bbox('all')[3]-a.note_canvas.bbox('all')[1],a.note_canvas.winfo_height())
        a.note_canvas.yview_moveto(0);self.root.update()
        a.note_canvas.focus_force();self.root.update()
        a.note_canvas.event_generate('<Next>');self.root.update()
        self.assertGreater(a.note_canvas.yview()[0],0.0)
        a.note_canvas.event_generate('<End>');self.root.update()
        self.assertGreater(a.note_canvas.yview()[0],0.5)

    def test_pending_rounded_draw_is_cancelled_on_destroy(self):
        import tkinter as tk
        from gui_app import RoundedPanel
        for _ in range(5):
            root=tk.Tk();root.withdraw()
            root.tk.eval('proc bgerror {m} {lappend ::cs_test_bg $m}')
            caught=[];root.report_callback_exception=lambda *a:caught.append(repr(a))
            panel=RoundedPanel(root,self.app.palette)
            panel.pack();root.update_idletasks()
            panel._schedule_draw()
            panel.destroy();root.update();root.update_idletasks();root.update()
            errors=[]
            try:errors=list(root.tk.globalgetvar('::cs_test_bg'))
            except tk.TclError:pass
            self.assertEqual((errors,caught),([],[]))
            root.destroy()

    def test_window_destroy_leaves_no_tcl_callback_errors(self):
        import tkinter as tk
        for action in ('plain','confirm','resize'):
            root=tk.Tk();root.withdraw()
            root.tk.eval('proc bgerror {m} {lappend ::cs_test_bg2 $m}')
            caught=[];root.report_callback_exception=lambda *a:caught.append(repr(a))
            app=Window(root,Engine(self.core),autoload=False)
            if action=='confirm':
                app.confirm_inline('Удалить комплект кеша','Проверка','План',lambda ok:None)
                root.update()
            elif action=='resize':
                for size in ('1200x780','1600x1000'):
                    root.geometry(size);root.update_idletasks()
            root.update_idletasks();root.update();root.destroy()
            errors=[]
            try:errors=list(root.tk.globalgetvar('::cs_test_bg2'))
            except tk.TclError:pass
            self.assertEqual((errors,caught),([],[]),action)

    def test_cancelled_worker_read_releases_the_window(self):
        import asyncio
        import threading
        import tkinter as tk
        class CancelledCore(FakeCore):
            async def read_states(self):
                raise asyncio.CancelledError()
        core=CancelledCore();self.addCleanup(core.tmp.cleanup)
        root=tk.Tk();root.withdraw()
        root.tk.eval('proc bgerror {m} {lappend ::cs_test_cancel $m}')
        caught=[];root.report_callback_exception=lambda *a:caught.append(repr(a))
        app=Window(root,Engine(core),autoload=False)
        app.refresh()
        deadline=time.monotonic()+5
        while app.busy and time.monotonic()<deadline:
            root.update();time.sleep(0.005)
        self.assertFalse(app.busy)
        self.assertEqual(app.operation_state,'error')
        self.assertIn('отменена',str(app.status.get()))
        self.assertEqual([t for t in threading.enumerate() if t.name=='carrier-worker'],[])
        app.close()
        self.assertTrue(getattr(app,'_destroyed',False))
        errors=[]
        try:errors=list(root.tk.globalgetvar('::cs_test_cancel'))
        except tk.TclError:pass
        self.assertEqual((errors,caught),([],[]))

    def test_traces_released_after_blocking_and_apn_switch(self):
        # Exercise the paths that create Tcl variable traces and dynamically
        # create operator buttons before repeated teardown.
        refs=[]
        for _ in range(3):
            root=tk.Tk();a=Window(root,Engine(self.core),autoload=False)
            a.set_view(a.engine.refresh());a.show_page('APN и MMS');a.apn_country_buttons['Беларусь'].invoke()
            a.busy=True;a.update_controls();a.busy=False;a.update_controls()
            refs.append(weakref.ref(a));root.destroy();del a,root
        gc.collect();gc.collect();self.assertTrue(all(ref() is None for ref in refs))

_PREFS=None

def setUpModule():
    global _PREFS
    from test_gui_backend import isolate_preferences
    _PREFS=isolate_preferences();_PREFS.start()

def tearDownModule():
    _PREFS.stop()

if __name__=='__main__':unittest.main()
