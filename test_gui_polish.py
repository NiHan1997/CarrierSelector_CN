import sys
import tempfile
import threading
import time
import unittest
import tkinter as tk
from tkinter import ttk
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from gui_app import Window
from gui_backend import Engine,identity
from gui_polish import confirmation_text
from prepare_fronts import candidate
from test_gui_backend import FakeCore,P1

class PolishTests(unittest.TestCase):
    def setUp(self):
        self.core=FakeCore();self.addCleanup(self.core.tmp.cleanup);self.e=Engine(self.core)
        self.root=tk.Tk();self.root.geometry('1000x680');self.app=Window(self.root,self.e,autoload=False);self.app.set_view(self.e.refresh());self.root.update_idletasks()
    def tearDown(self):self.root.destroy()
    def test_confirmation_buttons_visible_and_cancel(self):
        done=threading.Event();answer=[]
        self.app.confirm_dialog('Для установки введите INSTALL:','План\n'*100,done,answer)
        self.root.update()
        self.assertFalse(any(isinstance(w,tk.Toplevel) for w in self.root.winfo_children()))
        def walk(w):
            yield w
            for c in w.winfo_children():yield from walk(c)
        buttons=[w for w in walk(self.app.confirm_frame) if w.winfo_class()=='TButton']
        self.assertTrue(all(w.winfo_ismapped() and w.winfo_height()>1 for w in buttons))
        self.app.show_page('Настройки');self.assertEqual(self.app.current_page,'Пакеты')
        next(w for w in buttons if w['text']=='Отмена').invoke()
        self.assertEqual(answer,[False]);self.assertTrue(done.is_set());self.assertIsNone(self.app.confirm_frame)
    def test_confirmation_yes_and_sequential_gates(self):
        for word in ('FOREIGN','INSTALL','RESET','RESTORE','RETRY','CLEAR'):
            done=threading.Event();answer=[]
            self.app.confirm_dialog(word,'План',done,answer)
            self.assertFalse(done.is_set());self.app.pending_confirm(True)
            self.assertEqual(answer,[True]);self.assertTrue(done.is_set())
    def test_confirmation_summary_retains_warnings(self):
        from gui_polish import confirmation_summary
        raw='Пакет A: проверяю локальный кеш...\nПакет готов: A (23 байт, 0.1 с)\nSIM 1 → A\nВНИМАНИЕ: риск\nSIM 1: обратный пакет B подготовлен.'
        result=confirmation_summary(raw,self.app.view)
        self.assertNotIn('байт',result);self.assertIn('MTS_ru 73.0 → A',result);self.assertIn('ВНИМАНИЕ: риск',result);self.assertIn('обратный пакет B',result)
    def test_close_cancels_pending_confirmation(self):
        done=threading.Event();answer=[]
        self.app.confirm_dialog('INSTALL','План',done,answer);self.app.close()
        self.assertEqual(answer,[False]);self.assertTrue(done.is_set())
    def test_scrollbar_hides_when_not_needed(self):
        from tkinter import ttk
        f=ttk.Frame(self.root);f.pack();sb=ttk.Scrollbar(f);sb.grid(row=0,column=0)
        # Mapping is deferred one event-loop turn to avoid a Tk 8.6 X11
        # show/hide feedback loop inside the scroll command.
        def scroll(first,last):
            self.app.auto_scroll(sb,first,last);self.root.update()
        scroll('0','1');self.assertEqual(sb.winfo_manager(),'')
        scroll('0','0.5');self.assertEqual(sb.winfo_manager(),'grid')
        # Boundary: content that stays hidden must keep the scrollbar visible.
        for last in ('0.999','0.9995','0.999999'):
            scroll('0',last)
            self.assertEqual(sb.winfo_manager(),'grid',last)
        scroll('0','1');self.assertEqual(sb.winfo_manager(),'')
        scroll('0.0001','1');self.assertEqual(sb.winfo_manager(),'grid')
    def test_usb_disconnect_clears(self):
        self.app.usb_ids=('device',);self.app.on_usb(self.app.usb_epoch,(),False);self.assertIsNone(self.app.view)
    def test_usb_reconnect_refresh(self):
        self.app.usb_ids=();self.app.clear_view()
        with patch.object(self.app,'refresh') as refresh:self.app.on_usb(self.app.usb_epoch,('a',),False);refresh.assert_called_once()
    def test_usb_during_write_ignored(self):
        self.app.busy=True
        with patch.object(self.app,'refresh') as refresh:self.app.on_usb(self.app.usb_epoch,('a',),False);refresh.assert_not_called()
    def test_catalog_failure_preserves_device(self):
        with patch.object(self.e,'_profiles',side_effect=RuntimeError('offline')):v=self.e.refresh()
        self.assertEqual(v['device']['product'],'iPhone16,1');self.assertFalse(v['catalog_ready']);self.assertIsNone(self.e.snapshot);self.app.set_view(v)
        self.assertEqual(str(self.app.actions['RESET'][1]['kOne']['state']),'disabled');self.assertEqual(str(self.app.bind_button['state']),'disabled')
    def test_theme_change_keeps_rounded_layout(self):
        self.app.theme.set('light');self.app.configure_style();self.assertIn('CS.light.button',str(self.app.style.layout('TButton')))
        self.app.theme.set('dark');self.app.configure_style();self.assertIn('CS.dark.button',str(self.app.style.layout('TButton')))
    def test_all_button_styles_have_text_layer(self):
        def names(layout):
            for name,options in layout:
                yield name
                yield from names(options.get('children',[]))
        for theme in ('light','dark'):
            self.app.theme.set(theme);self.app.configure_style()
            for name in ('TButton','Primary.TButton','Nav.TButton','Active.Nav.TButton'):
                self.assertIn('Button.label',list(names(self.app.style.layout(name))),name)
    @unittest.skipIf(sys.platform == "darwin", "Aqua applies Tk scaling and window decorations; exact pixel geometry is verified on the built app")
    def test_minimum_window_keeps_navigation_and_install_plan_visible(self):
        w,h=self.root.minsize();self.root.geometry(f'{w}x{h}');self.root.update()
        widgets=list(self.app.nav.values())+list(self.app.plan_boxes.values())+[self.app.bind_button]
        for widget in widgets:
            self.assertTrue(widget.winfo_ismapped(),str(widget))
            self.assertGreater(widget.winfo_height(),1,str(widget))
            self.assertGreater(widget.winfo_width(),1,str(widget))
            self.assertLessEqual(widget.winfo_rooty()+widget.winfo_height(),self.root.winfo_rooty()+self.root.winfo_height(),str(widget))
            self.assertLessEqual(widget.winfo_rootx()+widget.winfo_width(),self.root.winfo_rootx()+self.root.winfo_width(),str(widget))
    def test_reset_card_selection_and_guard(self):
        opts,checks,button=self.app.actions['RESET']
        opts['kOne'].set(False)
        self.app.toggle_reset_card('kOne')
        self.assertTrue(opts['kOne'].get())
        self.assertEqual(self.app.reset_cards['kOne']._outline_key,'blue')
        self.app.toggle_reset_card('kOne')
        self.assertFalse(opts['kOne'].get())
        self.assertIsNone(self.app.reset_cards['kOne']._outline_key)
        self.app.busy=True;self.app.update_controls()
        self.app.toggle_reset_card('kOne')
        self.assertFalse(opts['kOne'].get());self.assertTrue(checks['kOne'].instate(['disabled']))
    def test_checkbox_layout_has_indicator_and_label_both_themes(self):
        for theme in ('light','dark'):
            self.app.theme.set(theme);self.app.configure_style()
            for st in ('TCheckbutton','Reset.TCheckbutton'):
                layout=str(self.app.style.layout(st))
                self.assertIn(f'CS.{theme}.check.indicator',layout)
                self.assertIn('Checkbutton.label',layout)
    def test_nested_frames_flat_reset_cards_distinct(self):
        from tkinter import ttk
        self.app.theme.set('dark'); self.app.configure_style()
        for page in self.app.pages.values():
            def walk(parent):
                for child in parent.winfo_children():
                    if isinstance(child,ttk.Frame):
                        if isinstance(parent,ttk.Frame) and parent.cget('style') in ('Panel.TFrame','Flat.Panel.TFrame'):
                            self.assertNotEqual(child.cget('style'),'Panel.TFrame',str(child))
                    walk(child)
            walk(page)
        self.app.show_page('RESET'); self.root.update()
        for card in self.app.reset_cards.values():
            card.canvas.update_idletasks()
            self.root.update_idletasks()
            images=[it for it in card.canvas.find_withtag('rounded') if card.canvas.type(it)=='image']
            self.assertEqual(len(images),1,str(card))
            self.assertEqual(card._radius,12)

    def test_confirmation_prompt(self):
        a,b=confirmation_text('Для одной установки введите INSTALL:');self.assertEqual(a,'Привязать пакеты');self.assertNotIn('INSTALL',b)
    def test_candidate_portrait(self):
        im=Image.new('RGBA',(400,200),'black');front=candidate(im);self.assertEqual(front.size,(180,320));self.assertLess(front.getbbox()[2]-front.getbbox()[0],180)

    def test_only_standard_reset_in_navigation(self):
        self.assertIn('RESET',self.app.nav)
        self.assertEqual(self.app.nav['RESET']['text'],'Сброс привязок')
        self.assertNotIn('Восстановление',self.app.pages)
        self.assertEqual(set(self.app.actions),{'RESET'})
        self.app.actions['RESET'][0]['kOne'].set(True)
        with patch.object(self.app,'start') as start, patch.object(self.e,'reset',return_value=0) as reset, patch.object(self.e,'restore') as restore:
            self.app.run_action('RESET');start.assert_called_once()
            start.call_args.args[1]();reset.assert_called_once_with(['kOne']);restore.assert_not_called()
    def test_write_confirmation_returns_to_existing_page(self):
        self.app.busy=True;self.app.mode='write';done=threading.Event();answer=[]
        self.app.confirm_dialog('RESET','Предупреждение',done,answer)
        self.app.pending_confirm(False)
        self.assertEqual(answer,[False]);self.assertEqual(self.app.current_page,'Пакеты')
        self.root.update_idletasks();self.assertTrue(self.app.pages['Пакеты'].winfo_ismapped())

    def test_operation_progress_and_guard(self):
        import time
        release=threading.Event()
        self.app.start('Проверка',lambda:release.wait(2),mode='write')
        try:
            self.root.update_idletasks()
            self.assertEqual(self.app.operation_state,'running')
            self.assertEqual(str(self.app.nav['RESET']['state']),'disabled')
            self.app.show_page('Настройки');self.assertEqual(self.app.current_page,'Пакеты')
        finally:
            release.set()
            deadline=time.monotonic()+3
            while self.app.busy and time.monotonic()<deadline:
                self.root.update();time.sleep(.01)
        self.assertFalse(self.app.busy);self.assertNotEqual(self.app.operation_state,'running')

class OperationStateTests(unittest.TestCase):
    def setUp(self):
        self.core=FakeCore();self.addCleanup(self.core.tmp.cleanup)
        self.root=tk.Tk();self.root.withdraw();self.app=Window(self.root,Engine(self.core),autoload=False);self.app.set_view(Engine(self.core).refresh())
    def tearDown(self):self.root.destroy()
    def test_state_colors_use_existing_status_label(self):
        for state in ('waiting','running','success','error','cancelled'):
            self.app.set_operation_state(state,state)
            self.assertEqual(str(self.app.status_label.cget('style')),f'Operation.{state}.TLabel')
            self.assertIn(state,self.app.status.get())
    def test_confirmation_is_amber_and_buttons_remain(self):
        done=threading.Event();answer=[]
        self.app.confirm_dialog('INSTALL','План',done,answer)
        self.assertEqual(str(self.app.status_label.cget('style')),'Operation.waiting.TLabel')
        self.assertEqual(str(self.app.confirm_title.cget('style')),'Operation.waiting.Title.TLabel')
        self.assertIsNotNone(self.app.pending_confirm);self.assertIsNotNone(self.app.confirm_frame)
        self.app.pending_confirm(False);self.assertEqual(self.app.operation_state,'cancelled')
    def test_device_change_invalidates_confirmation(self):
        done=threading.Event();answer=[];self.app.usb_ids=('a',)
        self.app.confirm_dialog('INSTALL','План',done,answer)
        self.app.on_usb(self.app.usb_epoch,('b',),False)
        self.assertIsNone(self.app.pending_confirm);self.assertEqual(answer,[False])
        self.assertEqual(self.app.operation_state,'cancelled')
    def test_confirmation_details_show_device_sim_and_change(self):
        self.app.plan_vars['kOne'].set(next(iter(self.app.choice_maps['kOne'])))
        done=threading.Event();answer=[]
        self.app.confirm_dialog('INSTALL','План',done,answer)
        def all_labels(w):
            yield w
            for c in w.winfo_children():yield from all_labels(c)
        texts=[w.cget('text') for w in all_labels(self.app.confirm_frame) if w.winfo_class()=='TLabel']
        joined=chr(10).join(str(x) for x in texts)
        self.assertIn('iPhone16,1',joined);self.assertIn('27.2.1',joined);self.assertIn('SIM 1',joined);self.assertIn('Telia_dk',joined)
        self.app.pending_confirm(False)
        self.app.actions['RESET'][0]['kOne'].set(True)
        done=threading.Event();answer=[];self.app.confirm_dialog('RESET','План',done,answer)
        texts=[w.cget('text') for w in all_labels(self.app.confirm_frame) if w.winfo_class()=='TLabel']
        joined=chr(10).join(str(x) for x in texts)
        self.assertIn('SIM 1',joined);self.assertIn('MTS_ru',joined);self.assertIn('Не определён',joined)
        self.assertIn('SIM 2',joined);self.assertIn('Без изменений',joined)
        self.app.pending_confirm(False)
    def test_status_contrast_both_themes(self):
        def luminance(value):
            value=value.lstrip('#');parts=[int(value[i:i+2],16)/255 for i in (0,2,4)]
            parts=[x/12.92 if x<=.04045 else ((x+.055)/1.055)**2.4 for x in parts]
            return .2126*parts[0]+.7152*parts[1]+.0722*parts[2]
        def ratio(a,b):
            x,y=sorted((luminance(a),luminance(b)),reverse=True);return (x+.05)/(y+.05)
        for theme in ('dark','light'):
            self.app.theme.set(theme);self.app.configure_style()
            for state in ('waiting','running','success','error','cancelled'):
                fg=self.app.style.lookup(f'Operation.{state}.TLabel','foreground')
                bg=self.app.palette['panel']
                self.assertGreaterEqual(ratio(fg,bg),4.5,(theme,state,fg,bg))
    def test_read_does_not_replace_previous_global_status(self):
        self.app.set_operation_state('success','Готово · Привязка пакетов')
        self.app.start('Чтение устройства',lambda:'ok')
        deadline=__import__('time').monotonic()+3
        while self.app.busy and __import__('time').monotonic()<deadline:self.root.update()
        self.assertEqual(self.app.operation_state,'success');self.assertIn('Готово',self.app.status.get())
    def test_status_persists_across_navigation(self):
        self.app.set_operation_state('success','Готово · Привязка пакетов')
        self.app.show_page('Настройки')
        self.assertEqual(self.app.operation_state,'success')
        self.assertIn('Готово',self.app.status.get())
    def test_download_error_reason_is_visible(self):
        self.app.last_error_text='Ошибка Telia_dk: подпись не совпала'
        self.app.download_result({'canceled':False,'failed':1,'ok':0,'total':1,'cache_summary':None})
        self.assertEqual(self.app.operation_state,'error')
        self.assertIn('подпись не совпала',self.app.status.get())
    def test_running_disables_navigation_and_actions(self):
        release=threading.Event();self.app.start('Привязка пакетов',lambda:release.wait(2),mode='write')
        try:
            self.app.update_controls()
            self.assertTrue(all(str(b['state'])=='disabled' for b in self.app.nav.values()))
            self.assertEqual(str(self.app.bind_button['state']),'disabled')
        finally:
            release.set()
            deadline=__import__('time').monotonic()+3
            while self.app.busy and __import__('time').monotonic()<deadline:self.root.update()
    def test_stage_updates_while_running(self):
        release=threading.Event();self.app.start('Привязка пакетов',lambda:release.wait(2),mode='write')
        try:
            self.app.emit('Пакет Telia: проверка подписи'+chr(10))
            self.app.drain()
            self.assertIn('Пакет Telia',self.app.status.get())
        finally:
            release.set()
            deadline=__import__('time').monotonic()+3
            while self.app.busy and __import__('time').monotonic()<deadline:self.root.update()
    def test_cache_check_errors_are_not_green(self):
        target={'product':'iPhone16,1','hardware':'D83AP','build':'24B156','version':'27.2.1'}
        with patch.object(self.app,'selected_target',return_value=target),patch.object(self.app,'start') as start:
            self.app.check_target_cache();callback=start.call_args.args[2]
            callback({'total':5,'cached':0,'missing':4,'errors':1})
            self.assertEqual(self.app.operation_state,'error')
            callback(None);self.assertEqual(self.app.operation_state,'error')
    def test_confirmation_panel_is_compact(self):
        done=threading.Event();answer=[]
        self.app.confirm_dialog('INSTALL','План',done,answer);self.root.update_idletasks()
        self.assertLess(self.app.confirm_frame.winfo_height(),700)
        texts=[]
        def walk(w):
            if w.winfo_class()=='Text':texts.append(w)
            for c in w.winfo_children():walk(c)
        walk(self.app.confirm_frame)
        self.assertTrue(texts and all(int(w.cget('height'))<=8 for w in texts))
        self.app.pending_confirm(False)
    def test_poll_invalidates_pending_confirmation(self):
        answer=[];self.app.busy=True;self.app.usb_ids=('old',)
        self.app.pending_confirm=lambda value:answer.append(value)
        with patch('gui_app.read_usb_ids',return_value=('new',)):
            self.app.poll_usb()
            deadline=__import__('time').monotonic()+3
            while not answer and __import__('time').monotonic()<deadline:
                self.root.update_idletasks();self.root.update()
        self.assertEqual(answer,[False]);self.assertEqual(self.app.operation_state,'cancelled')

    def test_cache_confirmation_starts_operation_before_autoload(self):
        self.app.autoload=True;self.app.current_page='Управление кешем';calls=[]
        def fake_start(label,*args,**kwargs):
            calls.append(label);self.app.busy=True
        self.app.start=fake_start
        def reply(ok):
            if ok:self.app.start('Удаление комплекта кеша')
        self.app.confirm_inline('Удалить комплект кеша','Проверка','iPhone16,1',reply)
        self.app.pending_confirm(True)
        self.assertEqual(calls,['Удаление комплекта кеша'])
        self.app.busy=False
    def test_download_confirmation_survives_no_phone(self):
        done=threading.Event();answer=[]
        self.app.confirm_dialog('DOWNLOAD','План',done,answer)
        self.app.on_usb(self.app.usb_epoch,(),False)
        self.assertIsNotNone(self.app.pending_confirm);self.assertEqual(answer,[])
        self.app.pending_confirm(False)
    def test_later_read_error_keeps_previous_operation_result(self):
        self.app.set_operation_state('success','Готово · Привязка пакетов')
        self.app.events.put(('done',('Чтение устройства',None,None,'iPhone заблокирован',False)))
        self.app.drain()
        self.assertEqual(self.app.operation_state,'success')
        self.assertIn('Готово',self.app.status.get())
        self.assertEqual(str(self.app.status_label.cget('style')),'Operation.success.TLabel')

    def test_no_phone_keeps_final_global_status(self):
        self.app.set_operation_state('success','Готово · Привязка пакетов')
        self.app.usb_ids=()
        self.app.on_usb(self.app.usb_epoch,(),False)
        self.assertIn('Готово',self.app.status.get());self.assertEqual(self.app.operation_state,'success')
    def test_code_two_reason_is_specific(self):
        from gui_backend import operation_outcome
        result=operation_outcome('INSTALL',2,['SIM 1: пакет не отправлен — соединение потеряно.'])
        self.assertEqual(result.status,'failed');self.assertIn('соединение потеряно',result.message)

    def test_success_invalidates_stale_profiles_and_refresh_shows_new(self):
        from types import SimpleNamespace
        self.app.operation_mode='write';self.app.busy=True
        self.app.sim_labels['kOne'].configure(text='OLD PROFILE')
        self.app.events.put(('done',('Привязка пакетов',None,SimpleNamespace(status='verified',message='ok'),None,True)))
        self.app.drain()
        self.assertIsNone(self.app.view)
        self.assertNotIn('OLD PROFILE',self.app.sim_labels['kOne'].cget('text'))
        self.core.o['lines'][0]['bundle_identifier']='com.apple.Telia_dk';self.core.o['lines'][0]['bundle_version']='68.0'
        self.core.o['lines'][1]['bundle_identifier']='com.apple.Vodafone_tr';self.core.o['lines'][1]['bundle_version']='73.0'
        self.app.set_view(self.app.engine.refresh())
        self.assertIn('Telia_dk',self.app.sim_labels['kOne'].cget('text'))
        self.assertIn('Vodafone_tr',self.app.sim_labels['kTwo'].cget('text'))

    def test_binding_update_plan_blocks_without_confirmation(self):
        self.app.show_binding_update_plan({'updates': [], 'blockers': ['APN regression'],
                                           'no_update': []})
        self.assertIsNone(self.app.pending_confirm)
        self.assertEqual(self.app.operation_state, 'error')
        self.assertIn('заблокировано', self.app.status.get())
        self.assertNotIn('APN regression', self.app.status.get())
        self.assertIn('APN regression', self.app.result_message.get())

    def test_binding_update_plan_requires_explicit_confirmation(self):
        update = {'slot': 'kOne',
                  'line': {'bundle_identifier': 'com.apple.Telia_dk', 'bundle_version': '68.0'},
                  'profile': {'identifier': 'com.apple.Telia_dk', 'version': '73.0',
                              'label': 'Telia_dk 73.0'},
                  'changes': ['apns: APN changed']}
        self.app.show_binding_update_plan({'updates': [update], 'blockers': [], 'no_update': []})
        self.assertIsNotNone(self.app.pending_confirm)
        self.assertTrue(self.app.confirm_requires_device)
        self.assertIsNotNone(self.app.confirm_frame)
        self.app.pending_confirm(False)
        self.assertEqual(self.app.operation_state, 'cancelled')

    def test_confirmation_buttons_have_operation_colors(self):
        def buttons(root):
            for w in root.winfo_children():
                if w.winfo_class()=='TButton':yield w
                yield from buttons(w)
        done=threading.Event();answer=[];self.app.confirm_dialog('INSTALL','План',done,answer)
        self.assertEqual(next(w.cget('style') for w in buttons(self.app.confirm_frame) if w.cget('text')=='Привязать пакеты'),'Primary.TButton')
        self.app.pending_confirm(False)
        done=threading.Event();answer=[];self.app.confirm_dialog('RESET','План',done,answer)
        self.assertEqual(next(w.cget('style') for w in buttons(self.app.confirm_frame) if w.cget('text')=='Сбросить привязки'),'Danger.TButton')
        self.app.pending_confirm(False)

    def test_duplicate_start_is_blocked(self):
        release=threading.Event()
        self.app.start('Операция',lambda:release.wait(2),mode='read')
        self.app.start('Вторая',lambda:None,mode='read')
        self.assertEqual(self.app.operation_label,'Операция')
        self.assertEqual(self.app.mode,'read')
        release.set()

class OutcomeTests(unittest.TestCase):
    def test_code_zero_not_success_without_evidence(self):
        from gui_backend import operation_outcome
        self.assertEqual(operation_outcome('INSTALL',0,['Готово.']).status,'unconfirmed')
        self.assertEqual(operation_outcome('INSTALL',0,[]).status,'unconfirmed')
    def test_confirmed_install(self):
        from gui_backend import operation_outcome
        self.assertEqual(operation_outcome('INSTALL',0,['После перезагрузки подтверждены:\n','  SIM 1: Vodafone_ro 73.0\n','Готово.\n']).status,'verified')
    def test_cancel_and_no_change(self):
        from gui_backend import operation_outcome
        self.assertEqual(operation_outcome('INSTALL',0,['Отменено; телефон не изменён.']).status,'cancelled')
        self.assertEqual(operation_outcome('INSTALL',0,['Все выбранные профили уже активны; установка не требуется.']).status,'unchanged')
    def test_reset_requires_deletion_evidence(self):
        from gui_backend import operation_outcome
        evidence=['SIM 1: журнал iPhone сообщил об удалении привязки; на SIM сейчас MTS_ru 73.0.\n','Готово.']
        self.assertEqual(operation_outcome('RESET',0,evidence).status,'verified')
        self.assertEqual(operation_outcome('RESET',3,evidence).status,'unconfirmed')
        self.assertEqual(operation_outcome('RESET',0,['Готово.']).status,'unconfirmed')
    def test_partial_install_not_verified(self):
        from gui_backend import operation_outcome
        self.assertEqual(operation_outcome('INSTALL',3,['После перезагрузки подтверждены:\n','Готово.']).status,'unconfirmed')
    def test_native_profile_from_core(self):
        from unittest.mock import Mock
        from test_gui_backend import FakeCore
        c=FakeCore();self.addCleanup(c.tmp.cleanup)
        c.native_profile=Mock(return_value={'identifier':'com.apple.MTS_ru'})
        c.native_firmware_version=Mock(return_value='73.0')
        view=Engine(c).refresh()
        self.assertEqual(view['lines']['kOne']['native_profile'],'MTS_ru 73.0 или новее')
        c.native_firmware_version.assert_called()
    def test_result_banner_stays_on_main_page_after_refresh(self):
        from gui_backend import OperationOutcome
        c=FakeCore();self.addCleanup(c.tmp.cleanup);e=Engine(c)
        root=tk.Tk();self.addCleanup(root.destroy);app=Window(root,e,autoload=False);app.set_view(e.refresh())
        app.action_result(OperationOutcome('verified','Профиль подтверждён'))
        root.update_idletasks();self.assertEqual(app.current_page,'Пакеты')
        self.assertFalse(hasattr(app,'result_panel'));self.assertIn('Профиль подтверждён',app.status.get())
        app.clear_view();app.set_view(e.refresh());root.update_idletasks()
        self.assertEqual(app.result_message.get(),'Профиль подтверждён')
        self.assertFalse(hasattr(app,'result_panel'));self.assertIn('Профиль подтверждён',app.status.get())
        self.assertNotIn('name',app.tree['displaycolumns'])
        self.assertIn('Текущий профиль',app.reset_labels['kOne']['text'])
    def test_timestamp(self):
        self.assertRegex(Window.timestamp('Строка\n'),r'^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\] Строка\n$')

class BatchTests(unittest.TestCase):
    def setUp(self):
        from gui_backend import BatchBundleFetcher
        from unittest.mock import Mock
        self.target={'product':'iPhone16,1','build':'24B156','version':'27.2.1','hardware':'D83AP'}
        self.fetch=BatchBundleFetcher(self.target);self.addCleanup(self.fetch.close)
        self.kw=dict(device='iPhone16,1',build='24B156',version='27.2.1',hardware='d83',identifier='com.apple.A')
        self.remote=Mock();self.img=Mock();self.img.extract_bundle.side_effect=lambda name,dest:dest
        self.discovery=Mock();self.discovery.find.return_value={'urls':['https://updates.cdn-apple.com/test']}
    def fetch_one(self,bundle='A.bundle',**kw):
        from pathlib import Path
        import shutil
        result=self.fetch(bundle=bundle,**dict(self.kw,**kw))
        self.assertTrue(isinstance(result,Path));shutil.rmtree(result.parent)
    def test_same_image_reused(self):
        with patch('carrier_cdn.ipsw.Discovery',return_value=self.discovery),patch('carrier_cdn.ipsw._remote_and_manifest',return_value=(self.remote,{},None)) as reader,patch('carrier_cdn.ipsw.AEAImage',return_value=self.img) as image:
            self.fetch_one();self.fetch_one('B.bundle')
            reader.assert_called_once();image.assert_called_once();self.discovery.find.assert_called_once();self.assertEqual(self.img.extract_bundle.call_count,2)
        self.fetch.close();self.remote.close.assert_called_once();self.img._segment.cache_clear.assert_called_once()
    def test_wrong_board_and_offline_rejected_before_network(self):
        from carrier_cdn.errors import DynamicError
        with patch('carrier_cdn.ipsw.Discovery') as d:
            with self.assertRaises(DynamicError):self.fetch_one(hardware='d84')
            with self.assertRaises(DynamicError):self.fetch_one(offline=True)
            d.assert_not_called()
    def test_budget_reopens_without_increasing_limit(self):
        from unittest.mock import Mock
        from carrier_cdn.errors import DynamicError
        other=Mock();other.extract_bundle.side_effect=lambda name,dest:dest
        # Return the actual allocated destination for the first successful extraction.
        def extract(name,dest):
            if self.img.extract_bundle.call_count==1:return dest
            raise DynamicError('IPSW transfer budget exceeded')
        self.img.extract_bundle.side_effect=extract
        with patch('carrier_cdn.ipsw.Discovery',return_value=self.discovery),patch('carrier_cdn.ipsw._remote_and_manifest',return_value=(self.remote,{},None)) as reader,patch('carrier_cdn.ipsw.AEAImage',side_effect=[self.img,other]):
            self.fetch_one();self.fetch_one('B.bundle');self.assertEqual(reader.call_count,2)
    def test_integrity_failure_not_silently_retried(self):
        from carrier_cdn.errors import DynamicError
        with patch('carrier_cdn.ipsw.Discovery',return_value=self.discovery),patch('carrier_cdn.ipsw._remote_and_manifest',return_value=(self.remote,{},None)) as reader,patch('carrier_cdn.ipsw.AEAImage',return_value=self.img):
            self.fetch_one();self.img.extract_bundle.side_effect=DynamicError('AEA segment HMAC failed')
            with self.assertRaises(DynamicError):self.fetch_one('B.bundle')
            reader.assert_called_once();self.assertIsNone(self.fetch.image)
    def test_provider_fetcher_restored_after_exception(self):
        from gui_backend import batch_bundle_fetcher,BatchBundleFetcher
        from carrier_cdn.provider import DynamicProvider
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as td:
            p=DynamicProvider(index_root=Path(td)/'index',cache_root=Path(td)/'cache',offline=False)
            with self.assertRaises(RuntimeError):
                with batch_bundle_fetcher(p,self.target):
                    self.assertIsInstance(p.fetcher,BatchBundleFetcher);raise RuntimeError('test')
            self.assertIsNone(p.fetcher)
    def test_batch_materialize_keeps_real_signature_verification(self):
        import shutil, tempfile, json
        from pathlib import Path
        from carrier_cdn.provider import DynamicProvider
        from carrier_cdn.errors import DynamicError
        from gui_backend import batch_bundle_fetcher
        from test_rc2_regressions import idx, DEVICE, BUILD, NAME, ROOT
        with tempfile.TemporaryDirectory() as td:
            index_root=Path(td)/'indexes';index_root.mkdir()
            (index_root/f'{DEVICE}_{BUILD}_d83.json').write_text(json.dumps(idx()))
            p=DynamicProvider(index_root=index_root,cache_root=Path(td)/'cache',offline=False)
            row=p.profiles(self.target)[0]
            source=ROOT/'embedded_catalog/telia-d83'/NAME
            def extract(name,dest):
                shutil.copytree(source,dest);return dest
            self.img.extract_bundle.side_effect=extract
            with patch('carrier_cdn.ipsw.Discovery',return_value=self.discovery),patch('carrier_cdn.ipsw._remote_and_manifest',return_value=(self.remote,{},None)),patch('carrier_cdn.ipsw.AEAImage',return_value=self.img):
                with batch_bundle_fetcher(p,self.target):
                    result=p.materialize(row)
                    self.assertTrue(result.is_dir())
                    self.assertEqual(p.materialize(row),result)
                    self.img.extract_bundle.assert_called_once()
                    (result/'carrier.plist').write_bytes(b'tampered')
                    repaired=p.materialize(row)
                    self.assertTrue(repaired.is_dir())
                    self.assertEqual(self.img.extract_bundle.call_count,2)
            self.assertIsNone(p.fetcher)

class CacheInventoryTests(unittest.TestCase):
    def test_multiple_builds_and_models_offline(self):
        import tempfile,json
        from pathlib import Path
        from gui_polish import cache_inventory
        from test_rc2_regressions import idx, DEVICE, BUILD, NAME
        with tempfile.TemporaryDirectory() as td:
            base=Path(td);cache=base/'cache';indexes=base/'indexes';indexes.mkdir()
            for product,build,board in [(DEVICE,BUILD,'d83'),(DEVICE,'24C65','d83'),('iPhone17,2','24C65','d94')]:
                entry=cache/product/build/board/'68.0'/(NAME+'.entry');(entry/NAME).mkdir(parents=True);(entry/'metadata.json').write_text('{}')
            data=idx();(indexes/f'{DEVICE}_{BUILD}_d83.json').write_text(json.dumps(data))
            rows=cache_inventory(cache,indexes,[(DEVICE,'D83AP'),('iPhone17,2','D94AP')])
            self.assertEqual(len(rows),3);self.assertEqual(sum(r['count'] for r in rows),3)
            self.assertEqual(next(r for r in rows if r['build']==BUILD)['ios'],str(data['ios']))
            self.assertEqual(next(r for r in rows if r['product']=='iPhone17,2')['total'],None)
    def test_incomplete_and_symlink_not_counted(self):
        import tempfile
        from pathlib import Path
        from gui_polish import cache_inventory
        with tempfile.TemporaryDirectory() as td:
            base=Path(td);root=base/'cache';entry=root/'iPhone16,1'/'24C65'/'d83'/'73.0'/'A.bundle.entry';entry.mkdir(parents=True)
            (entry.parent/'B.bundle.entry').symlink_to(entry,target_is_directory=True)
            rows=cache_inventory(root,base/'indexes',[('iPhone16,1','D83AP')]);self.assertEqual(len(rows),1);self.assertEqual(rows[0]['count'],0);self.assertIn('неполных: 1',rows[0]['note'])
    def test_combobox_arrow_retains_native_popup(self):
        root=tk.Tk();self.addCleanup(root.destroy)
        core=FakeCore();self.addCleanup(core.tmp.cleanup);app=Window(root,Engine(core),autoload=False)
        from tkinter import ttk
        app.show_page('Загрузка пакетов');combo=app.model_combo;root.update()
        for theme in ('dark','light'):
            app.theme.set(theme);app.configure_style();root.update()
            hits=[(x,combo.identify(x,combo.winfo_height()//2)) for x in range(combo.winfo_width())]
            self.assertTrue(any(name.endswith('downarrow') for _,name in hits))
            self.assertLessEqual(sum(name.endswith('downarrow') for _,name in hits),28)
            if sys.platform!='win32':
                self.assertTrue(any(name.startswith('CS.') and name.endswith('downarrow') for _,name in hits))
            x=next(x for x,name in hits if name.endswith('downarrow'))
            if self._is_aqua(root):
                # Aqua posts a native menu; verify dispatch through the Tk
                # class handler without opening a blocking native menu.
                root.tk.call('rename','ttk::combobox::Post','ttk::combobox::CSOriginalPost')
                try:
                    root.tk.eval('proc ttk::combobox::Post {cb} {set ::cs_posted $cb}')
                    root.tk.call('set','::cs_posted','')
                    root.tk.call('ttk::combobox::Press','',str(combo),x,combo.winfo_height()//2)
                    self.assertEqual(str(root.tk.call('set','::cs_posted')),str(combo))
                finally:
                    root.tk.call('rename','ttk::combobox::Post','');root.tk.call('rename','ttk::combobox::CSOriginalPost','ttk::combobox::Post')
                continue
            root.deiconify();root.update()
            combo.focus_force();root.update()
            combo.event_generate('<ButtonPress-1>',x=x,y=combo.winfo_height()//2)
            combo.event_generate('<ButtonRelease-1>',x=x,y=combo.winfo_height()//2)
            pop=''
            for _ in range(20):
                root.update();time.sleep(0.01)
                pop=root.tk.call('ttk::combobox::PopdownWindow',str(combo))
                if int(root.tk.call('winfo','ismapped',pop)):break
            self.assertTrue(int(root.tk.call('winfo','ismapped',pop)),str(pop))
            root.tk.call('ttk::combobox::Unpost',str(combo));root.update()

    @staticmethod
    def _is_aqua(root):
        return root.tk.call('tk','windowingsystem')=='aqua'

    def test_root_symlink_rejected(self):
        import tempfile
        from pathlib import Path
        from gui_polish import cache_inventory
        with tempfile.TemporaryDirectory() as td:
            base=Path(td).resolve();real=base/'real';real.mkdir();alias=base/'cache';alias.symlink_to(real,target_is_directory=True)
            with self.assertRaises(OSError):cache_inventory(alias,base/'indexes',[])

class UsbReplacementTests(unittest.TestCase):
    setUp=PolishTests.setUp
    tearDown=PolishTests.tearDown
    def test_identity_mismatch_even_when_poll_unchanged(self):
        self.app.usb_ids=('new-device',)
        self.app.plan_vars['kOne'].set('Telia_dk 68.0')
        with patch.object(self.app,'refresh') as refresh:
            self.app.on_usb(self.app.usb_epoch,('new-device',),False)
            refresh.assert_called_once();self.assertIsNone(self.app.view)
            self.assertEqual(self.app.plan_vars['kOne'].get(),'Без изменений')
            self.assertTrue(self.app.bind_button.instate(['disabled']))
    def test_usb_error_invalidates_old_view(self):
        self.app.on_usb(self.app.usb_epoch,None,True)
        self.assertIsNone(self.app.view);self.assertTrue(self.app.needs_refresh)
    def test_stale_poll_does_not_replace_active_view(self):
        with patch.object(self.app,'refresh') as refresh:
            self.app.on_usb(self.app.usb_epoch-1,('new-device',),False)
            refresh.assert_not_called();self.assertIsNotNone(self.app.view)


class NoDeviceOperationTests(unittest.TestCase):
    def setUp(self):
        self.core=FakeCore();self.addCleanup(self.core.tmp.cleanup)
        self.root=tk.Tk();self.root.withdraw();self.app=Window(self.root,Engine(self.core),autoload=False);self.app.clear_view()
    def tearDown(self):self.root.destroy()
    def _target(self):
        app=self.app;app.model_var.set('iPhone16,1');app.board_var.set('D83AP')
        key='27.2.1 (24B156)';app.firmware_map={key:{'version':'27.2.1','build':'24B156','device':'iPhone16,1'}}
        app.firmware_combo.configure(values=[key]);app.firmware_var.set(key)
    def test_download_without_iphone(self):
        self._target()
        with patch.object(self.app,'start') as start:
            self.app.download();self.assertIsNotNone(self.app.pending_confirm);self.app.pending_confirm(True)
            start.assert_called_once();self.assertIn('Загрузка пакетов',start.call_args.args[0])
    def test_cache_clear_without_iphone(self):
        with patch.object(self.app,'start') as start:
            self.app.clear_cache();self.assertIsNotNone(self.app.pending_confirm);self.app.pending_confirm(True)
            start.assert_called_once();self.assertIn('Очистка кеша',start.call_args.args[0])
    def test_cache_page_explains_delete_and_clear_without_iphone(self):
        self.app.show_page('Управление кешем');self.app.render_cache_inventory([])
        self.assertIn('iPhone не подключён',self.app.cache_summary.cget('text'))
        self.assertEqual(self.app.cache_summary.cget('text'),'iPhone не подключён · кеш доступен независимо от устройства.')

class CacheDeletionTests(unittest.TestCase):
    def test_selected_set_only_and_cancel(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import Mock
        from carrier_cdn import integration
        from gui_polish import cache_set_path
        with tempfile.TemporaryDirectory() as td:
            base=Path(td);root=base/'cache';models=[('iPhone16,1','D83AP'),('iPhone17,2','D94AP')]
            target={'product':'iPhone16,1','hardware':'D83AP','build':'24C65'}
            chosen=cache_set_path(root,*target.values(),models);chosen.mkdir(parents=True);(chosen/'sample').write_text('test')
            other=root/'iPhone16,1'/'24B156'/'d83';other.mkdir(parents=True)
            third=root/'iPhone17,2'/'24C65'/'d94';third.mkdir(parents=True)
            baseline=base/'baselines';baseline.mkdir();(baseline/'original').write_text('keep')
            index=base/'indexes';index.mkdir();(index/'data').write_text('keep')
            core=FakeCore();self.addCleanup(core.tmp.cleanup);core.bundle_settings=Mock();e=Engine(core)
            with patch('carrier_cdn.paths.cdn_cache_root',return_value=root),patch.object(e,'device_models',return_value=models),patch.object(integration,'reset_provider') as reset:
                e.ask=lambda *a:False
                self.assertEqual(e.delete_cache_set(target).status,'cancelled');self.assertTrue(chosen.exists());reset.assert_not_called()
                e.ask=lambda *a:True
                self.assertEqual(e.delete_cache_set(target).status,'verified');self.assertFalse(chosen.exists());reset.assert_called_once()
                self.assertTrue(other.is_dir() and third.is_dir() and (baseline/'original').is_file() and (index/'data').is_file())
    def test_unsafe_board_build_and_symlink(self):
        import tempfile
        from pathlib import Path
        from gui_polish import cache_set_path
        with tempfile.TemporaryDirectory() as td:
            base=Path(td).resolve();root=base/'cache';models=[('iPhone16,1','D83AP')]
            root.mkdir();outside=base/'outside';outside.mkdir();(root/'iPhone16,1').symlink_to(outside,target_is_directory=True)
            for product,board,build in [('iPhone16,1','D83AP','24C65'),('iPhone16,1','D94AP','24C65'),('iPhone16,1','D83AP','../24C65')]:
                with self.assertRaises((ValueError,OSError)):cache_set_path(root,product,board,build,models)
            self.assertTrue(outside.is_dir())
    def test_selection_controls_and_target(self):
        root=tk.Tk();self.addCleanup(root.destroy);core=FakeCore();self.addCleanup(core.tmp.cleanup);app=Window(root,Engine(core),autoload=False)
        row=dict(product='iPhone16,1',hardware='D83AP',build='24C65',ios='27.3',count=681,total=681,note='Все записи на диске')
        app.render_cache_inventory([row]);self.assertTrue(app.delete_cache_button.instate(['disabled']))
        app.cache_tree.selection_set(app.cache_tree.get_children()[0]);app.update_controls();self.assertFalse(app.delete_cache_button.instate(['disabled']))
        with patch.object(app,'start') as start,patch.object(app.engine,'delete_cache_set') as delete:
            app.delete_selected_cache();self.assertIsNotNone(app.pending_confirm);app.pending_confirm(True);start.assert_called_once();start.call_args.args[1]();delete.assert_called_once_with(row)
        app.busy=True;app.update_controls();self.assertTrue(app.delete_cache_button.instate(['disabled']))
    def test_recheck_path_after_confirmation(self):
        import tempfile
        from pathlib import Path
        from gui_polish import cache_set_path
        with tempfile.TemporaryDirectory() as td:
            base=Path(td).resolve();root=base/'cache';models=[('iPhone16,1','D83AP')]
            target={'product':'iPhone16,1','hardware':'D83AP','build':'24C65'}
            chosen=cache_set_path(root,*target.values(),models);chosen.mkdir(parents=True)
            outside=base/'outside';outside.mkdir();(outside/'keep').write_text('safe')
            core=FakeCore();self.addCleanup(core.tmp.cleanup);e=Engine(core)
            def replace(*a):
                chosen.rmdir();chosen.symlink_to(outside,target_is_directory=True);return True
            e.ask=replace
            with patch('carrier_cdn.paths.cdn_cache_root',return_value=root),patch.object(e,'device_models',return_value=models):
                with self.assertRaises(OSError):e.delete_cache_set(target)
            self.assertTrue((outside/'keep').exists())
    def test_overridden_cache_rejected(self):
        import os
        core=FakeCore();self.addCleanup(core.tmp.cleanup);e=Engine(core)
        target={'product':'iPhone16,1','hardware':'D83AP','build':'24C65'}
        with patch.dict(os.environ,{'CARRIER_CDN_CACHE_ROOT':'/some/other/path'}):
            with self.assertRaises(core.BuildError):e.delete_cache_set(target)


class SettingsPolishTests(unittest.TestCase):
    def setUp(self):
        self.core=FakeCore();self.addCleanup(self.core.tmp.cleanup)
        self.pref_patch=patch('gui_polish.prefs_path',side_effect=lambda legacy:legacy)
        self.pref_patch.start();self.addCleanup(self.pref_patch.stop)
        # These checks exercise the settings UI at a supported desktop size;
        # the real screen size must not decide whether 14/18 pt are reachable.
        for name,value in (('winfo_screenwidth',1920),('winfo_screenheight',1200)):
            patcher=patch.object(tk.Tk,name,return_value=value)
            patcher.start();self.addCleanup(patcher.stop)
        self.root=tk.Tk();self.addCleanup(lambda:self.root.destroy())
        self.app=Window(self.root,Engine(self.core),autoload=False)
        self.app.show_page('Настройки');self.root.update()

    def test_spinbox_compact_arrows_and_native_increment(self):
        w=self.app.font_spin
        for theme in ('dark','light'):
            self.app.theme.set(theme);self.app.configure_style();self.root.update_idletasks()
            self.app.font_size.set(11);self.root.update_idletasks()
            for direction,event,expected in [('uparrow','<<Increment>>',12),('downarrow','<<Decrement>>',11)]:
                coords=[(x,y) for x in range(w.winfo_width()) for y in range(w.winfo_height()) if w.identify(x,y).endswith(direction)]
                self.assertTrue(coords);self.assertLessEqual(max(x for x,y in coords)-min(x for x,y in coords)+1,24)
                self.assertTrue(w.identify(*coords[len(coords)//2]).startswith('CS.'))
                w.event_generate(event);self.root.update();self.assertEqual(self.app.font_size.get(),expected)

    def test_settings_russian_labels_and_roundtrip(self):
        from gui_polish import read_settings
        self.assertEqual(tuple(self.app.theme_buttons),('Системная','Светлая','Тёмная'))
        self.assertEqual(self.app.theme_buttons['Системная'].cget('style'),'Primary.TButton')
        self.app.theme_choice.set('Светлая');self.app.font_size.set(14)
        self.app.save_settings();self.assertEqual(self.app.theme.get(),'light')
        self.assertEqual(read_settings(self.app.settings_path),
                         {'settings_schema':2,'theme':'light','font':14})
        self.root.destroy()
        self.root=tk.Tk()
        other=Window(self.root,Engine(self.core),autoload=False)
        self.assertEqual(other.theme_choice.get(),'Светлая');self.assertEqual(other.font_size.get(),14)

    def test_fresh_settings_migrate_once_to_the_system_theme(self):
        from gui_polish import read_settings
        # setUp already opened the app on a fresh state: the one-time
        # migration has written the marker and the system theme.
        self.assertEqual(self.app.theme_choice.get(),'Системная')
        self.assertEqual(read_settings(self.app.settings_path),
                         {'settings_schema':2,'theme':'system'})

    def test_rc5_saved_theme_does_not_override_system_on_first_final_launch(self):
        import json
        from gui_polish import read_settings
        path=self.app.settings_path
        path.write_text(json.dumps({'theme':'light','font':13,'custom':'keep'}),encoding='utf-8')
        self.root.destroy();self.root=tk.Tk()
        app=Window(self.root,Engine(self.core),autoload=False)
        self.assertEqual(app.theme_choice.get(),'Системная')
        self.assertEqual(app.font_size.get(),13)
        data=read_settings(path)
        self.assertEqual(data['theme'],'system')
        self.assertEqual(data['settings_schema'],2)
        self.assertEqual(data['custom'],'keep')  # unrelated values are preserved

    def test_manual_choice_survives_later_launches_after_migration(self):
        self.app.theme_choice.set('Светлая');self.app.save_settings()
        self.root.destroy();self.root=tk.Tk()
        other=Window(self.root,Engine(self.core),autoload=False)
        self.assertEqual(other.theme_choice.get(),'Светлая')
        self.assertEqual(other.theme_mode,'light')

    def test_legacy_json_with_null_value_still_migrates_to_plist(self):
        import json
        import plistlib
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as td:
            target=Path(td)/'com.carrierselector.app.plist'
            self.app.settings_path.write_text(
                json.dumps({'theme':'dark','font':13,'custom':None}),encoding='utf-8')
            with patch('gui_polish.prefs_path',return_value=target):
                self.root.destroy();self.root=tk.Tk()
                Window(self.root,Engine(self.core),autoload=False)
                data=plistlib.loads(target.read_bytes())
            self.assertEqual(data['theme'],'system')
            self.assertEqual(data['settings_schema'],2)
            self.assertEqual(data['font'],13)
            self.assertNotIn('custom',data)  # plistlib cannot store null

    def test_legacy_json_with_out_of_range_integer_still_migrates(self):
        import json
        import plistlib
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as td:
            target=Path(td)/'com.carrierselector.app.plist'
            self.app.settings_path.write_text(
                json.dumps({'theme':'dark','font':12,'legacy_counter':2**100}),encoding='utf-8')
            with patch('gui_polish.prefs_path',return_value=target):
                self.root.destroy();self.root=tk.Tk()
                Window(self.root,Engine(self.core),autoload=False)
                data=plistlib.loads(target.read_bytes())
            self.assertEqual(data['theme'],'system')
            self.assertEqual(data['font'],12)
            self.assertNotIn('legacy_counter',data)  # plist integers are 64-bit

    def test_non_finite_font_value_does_not_abort_startup(self):
        self.app.settings_path.write_text('{"theme":"dark","font":1e309}',encoding='utf-8')
        self.root.destroy();self.root=tk.Tk()
        app=Window(self.root,Engine(self.core),autoload=False)
        self.assertEqual(app.theme_choice.get(),'Системная')
        self.assertEqual(app.font_size.get(),11)

    def test_unreadable_settings_are_never_replaced(self):
        path=self.app.settings_path
        path.write_bytes(b'\xff\xfe\x00bad')
        before=path.read_bytes()
        self.app.show_page('Настройки');self.app.theme_choice.set('Светлая');self.app.save_settings()
        self.assertEqual(path.read_bytes(),before)

    def test_migrated_plist_with_dark_theme_is_honoured(self):
        import plistlib
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as td:
            target=Path(td)/'com.carrierselector.app.plist'
            target.write_bytes(plistlib.dumps({'theme':'dark','font':11,'settings_schema':2}))
            with patch('gui_polish.prefs_path',return_value=target):
                self.root.destroy();self.root=tk.Tk()
                app=Window(self.root,Engine(self.core),autoload=False)
                self.assertEqual(app.theme_choice.get(),'Тёмная')
                self.assertEqual(app.theme_mode,'dark')

    def test_macos_plist_legacy_theme_is_migrated_once(self):
        import plistlib
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as td:
            target=Path(td)/'com.carrierselector.app.plist'
            target.write_bytes(plistlib.dumps({'theme':'light','font':12}))
            with patch('gui_polish.prefs_path',return_value=target):
                self.root.destroy();self.root=tk.Tk()
                app=Window(self.root,Engine(self.core),autoload=False)
                self.assertEqual(app.theme_choice.get(),'Системная')
                data=plistlib.loads(target.read_bytes())
                self.assertEqual(data['theme'],'system')
                self.assertEqual(data['settings_schema'],2)
                self.assertEqual(data['font'],12)

    def test_font_preview_does_not_apply_until_saved(self):
        from tkinter.font import nametofont
        old=nametofont('TkDefaultFont',root=self.root).actual('size')
        self.app.font_size.set(18);self.root.update_idletasks()
        self.assertEqual(str(self.app.font_preview['font']),
                         str(self.app._preview_font_owner.name))
        self.assertEqual(self.app._preview_font_owner.actual('size'),18)
        self.assertEqual(nametofont('TkDefaultFont',root=self.root).actual('size'),old)


class NavigationStateTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from gui_backend import Engine
        from test_gui_backend import FakeCore
        self.root=tk.Tk();self.root.geometry('1000x680')
        self.app=Window(self.root,Engine(FakeCore()),autoload=False)
        self.root.update_idletasks()

    def tearDown(self):
        try:self.root.destroy()
        except Exception:pass

    def _assert_single_rounded_layer(self):
        for style in ('Nav.TButton','Active.Nav.TButton',
                      'Focus.Nav.TButton','Focus.Active.Nav.TButton'):
            layout=self.app.style.layout(style)
            self.assertTrue(layout,style)
            top=[name for name,_ in layout]
            self.assertTrue(top[0].startswith('CS.'), (style,top))
            self.assertNotIn('Button.border',top,style)
            self.assertNotIn('Button.focus',top,style)
        for button in self.app.nav.values():
            self.assertEqual(button.winfo_children(),[], 'nav child layer remains')

    def test_all_states_use_one_rounded_component(self):
        self._assert_single_rounded_layer()
        self.assertEqual(self.app.nav_corners,{})

    def test_hover_leave_does_not_leave_layers(self):
        button=self.app.nav['APN и MMS']
        for event in ('<Enter>','<Leave>','<ButtonPress>','<ButtonRelease>'):
            button.event_generate(event);self.root.update()
            self._assert_single_rounded_layer()
        button.state(['active']);self.root.update()
        button.state(['!active']);self.root.update()
        button.event_generate('<Leave>');self.root.update()
        self._assert_single_rounded_layer()

    def test_active_focus_theme_transition(self):
        button=self.app.nav['APN и MMS']
        self.app.show_page('APN и MMS');self.root.update()
        self.assertIn('Active.Nav.TButton',str(button.cget('style')))
        self.root.focus_force();button.focus_set();button.state(['focus'])
        self.app._on_nav_event(button);self.root.update()
        self.assertIn('Focus.Active.Nav.TButton',str(button.cget('style')))
        self._assert_single_rounded_layer()
        self.app.theme.set('light');self.app.configure_style();self.root.update()
        self.assertIn('Focus.Active.Nav.TButton',str(button.cget('style')))
        self._assert_single_rounded_layer()


class ScrollRoutingTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from tkinter import ttk
        from gui_backend import Engine
        from test_gui_backend import FakeCore
        self.root=tk.Tk();self.root.geometry('1000x680')
        self.app=Window(self.root,Engine(FakeCore()),autoload=False)
        self.app.set_view(self.app.engine.refresh());self.root.update_idletasks()

    def tearDown(self):
        try:self.root.destroy()
        except Exception:pass

    def test_page_wheel_and_keyboard_scroll(self):
        import tkinter as tk
        from tkinter import ttk
        tall=ttk.Frame(self.app.pages['Пакеты'],height=2200)
        tall.pack(fill='x')
        self.root.update_idletasks();self.app._sync_page_scroll();self.root.update_idletasks();self.root.update()
        before=self.app.host_canvas.yview()
        event=type('Event',(),{'widget':self.app.host_canvas,'num':5,'state':0,'delta':0})()
        self.assertEqual(self.app._on_scroll_event(event),'break');self.root.update()
        after=self.app.host_canvas.yview()
        self.assertNotEqual(before,after)
        self.app._key_scroll(2);self.root.update()
        self.assertNotEqual(after,self.app.host_canvas.yview())

    def test_wheel_reaches_live_journal(self):
        journal=self.app.live_log
        self.app.log.extend(self.app.timestamp(f'Событие {i}') for i in range(100));self.app.update_log();self.root.update()
        journal.yview_moveto(0);before=journal.yview()
        event=type('Event',(),{'widget':journal,'num':5,'state':0,'delta':0})()
        self.assertEqual(self.app._on_scroll_event(event),'break');self.root.update()
        self.assertNotEqual(before,journal.yview())

    def test_page_horizontal_scroll_reaches_host(self):
        from tkinter import ttk
        wide=ttk.Frame(self.app.pages['Пакеты'],width=4000,height=20)
        wide.pack(fill='x')
        self.root.update_idletasks();self.app._sync_page_scroll();self.root.update_idletasks();self.root.update()
        self.app.host_canvas.xview_moveto(0)
        before=self.app.host_canvas.xview()
        event=type('Event',(),{'widget':self.app.host_canvas,'num':7,'state':0,'delta':0})()
        self.assertEqual(self.app._on_scroll_event(event),'break')
        self.root.update()
        self.assertNotEqual(before,self.app.host_canvas.xview())

    def test_shift_wheel_routes_horizontal_table(self):
        tree=self.app.tree
        for index in range(20):
            tree.insert('', 'end', values=('x'*120, 'DK', '68.0', 'very long note ' * 20, 'Кеш'))
        self.root.update_idletasks()
        # Long cell text alone does not widen a Treeview column.
        tree.unbind('<Configure>')  # Fix test geometry independently of auto-fit.
        # Viewport fits may still be queued; keep them from restoring the
        # columns this test sizes explicitly.
        self.app.resize_columns = lambda *args, **kwargs: None
        tree.column('identifier',width=tree.winfo_width()+600,stretch=False)
        self.root.update()
        tree.xview_moveto(0)
        before=tree.xview()
        self.assertLess(before[1],1.0)
        event=type('Event',(),{'widget':tree,'num':7,'state':0,'delta':0})()
        self.assertEqual(self.app._on_scroll_event(event),'break')
        self.root.update()
        self.assertNotEqual(before,tree.xview())


    def test_canvas_precise_motion_and_reversal(self):
        c=self.app.device_canvas
        c.configure(scrollregion=(0,0,200,4000));c.yview_moveto(.25)
        ctl=self.app.scroll_controllers[c]
        start=c.yview()[0]
        for _ in range(5):self.assertTrue(self.app._scroll_pixels(ctl,'y',-3))
        self.assertAlmostEqual((c.yview()[0]-start)*4000,15,delta=2)
        for _ in range(5):self.assertTrue(self.app._scroll_pixels(ctl,'y',3))
        self.assertAlmostEqual((c.yview()[0]-start)*4000,0,delta=2)

    def test_table_horizontal_precise_magnitude(self):
        tree=self.app.tree
        tree.unbind('<Configure>')  # Fix test geometry independently of auto-fit.
        self.app.resize_columns = lambda *args, **kwargs: None
        tree.column('identifier',width=tree.winfo_width()+1000,stretch=False)
        self.root.update();tree.xview_moveto(0)
        ctl=self.app.scroll_controllers[tree]
        span=tree.column('#0','width')+sum(tree.column(c,'width') for c in tree['displaycolumns'])
        self.assertLess(tree.xview()[1],1)
        self.assertTrue(self.app._scroll_pixels(ctl,'x',-20))
        self.assertAlmostEqual(tree.xview()[0]*span,40,delta=2)
        self.assertTrue(self.app._scroll_pixels(ctl,'x',-5))
        self.assertAlmostEqual(tree.xview()[0]*span,50,delta=2)
        self.assertTrue(self.app._scroll_pixels(ctl,'x',25))
        self.assertAlmostEqual(tree.xview()[0]*span,0,delta=2)

    def test_table_vertical_accumulation_and_reversal(self):
        tree=self.app.tree
        for _ in range(100):tree.insert('', 'end',values=('x',)*6)
        self.root.update();tree.yview_moveto(0)
        ctl=self.app.scroll_controllers[tree]
        rowheight=int(self.app.style.lookup(tree.cget('style') or 'Treeview','rowheight'))
        before=tree.yview()
        self.assertTrue(self.app._scroll_pixels(ctl,'y',-2))
        self.assertEqual(tree.yview(),before)
        self.app._scroll_pixels(ctl,'y',-(rowheight-2))
        after=tree.yview();self.assertGreater(after[0],before[0])
        self.app._scroll_pixels(ctl,'y',-(rowheight-1))
        self.app._scroll_pixels(ctl,'y',1)
        self.assertEqual(tree.yview(),after)
        self.app._scroll_pixels(ctl,'y',rowheight-1)
        self.assertEqual(tree.yview(),before)

    def test_visible_mainloop_navigation_and_timer(self):
        self.root.deiconify();self.root.update()
        visited=[]
        def click():
            b=self.app.nav['Настройки']
            b.event_generate('<Enter>',x=10,y=10)
            b.event_generate('<ButtonPress-1>',x=10,y=10)
            b.event_generate('<ButtonRelease-1>',x=10,y=10)
        def finish():
            visited.append(self.app.current_page);self.root.quit()
        self.root.after(30,click)
        self.root.after(150,finish)
        self.root.mainloop()
        self.assertEqual(visited,['Настройки'])


class UpdateProgressTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from gui_backend import Engine
        from test_gui_backend import FakeCore
        self.root=tk.Tk();self.root.geometry('1000x680')
        self.app=Window(self.root,Engine(FakeCore()),autoload=False)
        self.root.update_idletasks()

    def tearDown(self):
        try:self.root.destroy()
        except Exception:pass

    def test_read_progress_updates_status(self):
        self.app.busy=True;self.app.mode='read';self.app.operation_label='Проверка'
        self.app.emit('Поиск старого пакета 1/4');self.app.drain();self.root.update()
        self.assertIn('Поиск старого пакета',self.app.status.get())

    def test_blocker_message_is_not_duplicated(self):
        plan={'blockers':['SIM 1: old package unavailable'],'updates':[],'no_update':[]}
        self.app.show_binding_update_plan(plan)
        self.root.update_idletasks()
        self.assertIn('заблокировано',self.app.status.get())
        self.assertNotIn('old package unavailable',self.app.status.get())
        self.assertIn('old package unavailable',self.app.result_message.get())

class PerSimUpdateTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from gui_backend import Engine
        from test_gui_backend import FakeCore
        self.root=tk.Tk();self.root.geometry('1000x680')
        self.app=Window(self.root,Engine(FakeCore()),autoload=False)

    def tearDown(self):
        try:self.root.destroy()
        except Exception:pass

    def test_other_sim_update_can_continue_with_one_skip(self):
        update={'slot':'kTwo','line':{'bundle_identifier':'com.apple.Vodafone_tr','bundle_version':'73.0'},
                'profile':{'identifier':'com.apple.Vodafone_tr','version':'74.0','label':'Vodafone_tr 74.0'},
                'changes':[],'current':'/tmp/old','candidate':'/tmp/new'}
        self.app.show_binding_update_plan({'updates':[update],'blockers':['SIM 1: regression'],
                                           'no_update':[]})
        self.root.update_idletasks()
        self.assertIsNotNone(self.app.pending_confirm)


class TouchpadScrollTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from gui_backend import Engine
        from test_gui_backend import FakeCore
        self.root=tk.Tk();self.root.geometry('1000x680')
        self.app=Window(self.root,Engine(FakeCore()),autoload=False)
        self.app.set_view(self.app.engine.refresh());self.root.update_idletasks()

    def tearDown(self):
        try:self.root.destroy()
        except Exception:pass

    @staticmethod
    def packed(dx=0,dy=0):
        return ((int(dx)&0xffff)<<16)|(int(dy)&0xffff)

    def test_page_touchpad_vertical_and_horizontal_events(self):
        import tkinter as tk
        from tkinter import ttk
        if float(tk.TkVersion)<9.0:self.skipTest('TouchpadScroll is Tk 9+')
        tall=ttk.Frame(self.app.pages['Пакеты'],height=2400);tall.pack(fill='x')
        wide=ttk.Frame(self.app.pages['Пакеты'],height=20,width=4000);wide.pack(fill='x')
        self.root.update_idletasks();self.app._sync_page_scroll();self.root.update()
        y0=self.app.host_canvas.yview()
        self.app.host_canvas.event_generate('<TouchpadScroll>',delta=self.packed(dy=-120));self.root.update()
        self.assertNotEqual(y0,self.app.host_canvas.yview())
        x0=self.app.host_canvas.xview()
        self.app.host_canvas.event_generate('<TouchpadScroll>',delta=self.packed(dx=-120));self.root.update()
        self.assertNotEqual(x0,self.app.host_canvas.xview())
        self.assertIsNotNone(self.app.host_scroll.get())

    def test_live_journal_touchpad_event(self):
        import tkinter as tk
        from tkinter import ttk
        if float(tk.TkVersion)<9.0:self.skipTest('TouchpadScroll is Tk 9+')
        journal=self.app.live_log
        self.app.log.extend(self.app.timestamp(f'Событие {i}') for i in range(100));self.app.update_log();self.root.update()
        journal.yview_moveto(0);before=journal.yview()
        journal.event_generate('<TouchpadScroll>',delta=self.packed(dy=-120));self.root.update()
        self.assertNotEqual(before,journal.yview())

class UpdateCardTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from gui_backend import Engine
        from test_gui_backend import FakeCore
        self.root=tk.Tk();self.root.geometry('1200x800')
        self.app=Window(self.root,Engine(FakeCore()),autoload=False)
        self.app.set_view(self.app.engine.refresh());self.root.update_idletasks()

    def tearDown(self):
        try:self.root.destroy()
        except Exception:pass

    def test_two_sim_cards_and_blocked_card_are_rendered(self):
        update={'slot':'kOne','line':{'bundle_identifier':'com.apple.MTN_cy','bundle_version':'73.0',
                                       'product':'iPhone16,1','hardware':'D83AP'},
                'profile':{'identifier':'com.apple.MTN_cy','version':'74.0','label':'MTN_cy 74.0',
                           'compatibility':'точные настройки'},
                'changes':['добавлено: X=1'],'current':'/tmp/old','candidate':'/tmp/new'}
        self.app.show_binding_update_plan({'updates':[update],
                                           'blockers':['SIM 2: старая копия неоднозначна'],
                                           'no_update':[], 'overview':{}})
        self.root.update_idletasks()
        self.assertIsNotNone(self.app.pending_confirm)
        self.assertIsNotNone(self.app.confirm_frame)
        labels=[]
        def walk(w):
            if w.winfo_class() in ('TLabel','TButton'):labels.append(str(w.cget('text')))
            for c in w.winfo_children():walk(c)
        walk(self.app.confirm_frame);joined='\n'.join(labels)
        self.assertIn('SIM 1',joined);self.assertIn('SIM 2',joined)
        self.assertIn('MTN_cy 74.0',joined)
        self.assertIn('Без изменений',joined)
        self.assertNotIn('kOne',joined);self.assertNotIn('kTwo',joined)
        self.app.pending_confirm(False)

class ConfirmationCancelTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from gui_backend import Engine
        from test_gui_backend import FakeCore
        self.root=tk.Tk();self.root.geometry('1200x800')
        self.app=Window(self.root,Engine(FakeCore()),autoload=False)
        self.app.set_view(self.app.engine.refresh());self.root.update_idletasks()

    def tearDown(self):
        try:self.root.destroy()
        except Exception:pass

    def test_update_card_cancel_destroys_overlay(self):
        update={'slot':'kOne','line':{'bundle_identifier':'com.apple.MTN_cy','bundle_version':'73.0'},
                'profile':{'identifier':'com.apple.MTN_cy','version':'74.0','label':'MTN_cy 74.0'},
                'changes':[],'current':'/tmp/old','candidate':'/tmp/new'}
        self.app.show_binding_update_plan({'updates':[update],'blockers':[],'no_update':[]})
        frame=self.app.confirm_frame
        self.assertIsNotNone(self.app.pending_confirm)
        self.app.pending_confirm(False);self.root.update()
        self.assertFalse(frame.winfo_exists())
        self.assertIsNone(self.app.pending_confirm)
        self.assertEqual(self.app.operation_state,'cancelled')

    def test_install_cards_cancel_destroys_overlay(self):
        item=next(iter(self.app.choice_maps['kOne']))
        self.app.plan_vars['kOne'].set(item)
        done=threading.Event();answer=[]
        self.app.confirm_dialog('INSTALL','План',done,answer)
        frame=self.app.confirm_frame
        self.app.pending_confirm(False);self.root.update()
        self.assertFalse(frame.winfo_exists())
        self.assertEqual(answer,[False])

class JournalFollowTests(unittest.TestCase):
    """The live journal and the journal page follow new entries by default."""
    def setUp(self):
        self.core=FakeCore();self.addCleanup(self.core.tmp.cleanup)
        self.root=tk.Tk();self.root.geometry('1200x780+60+60')
        self.errors=[];self.root.report_callback_exception=lambda *a:self.errors.append(repr(a))
        self.root.tk.eval('proc bgerror {m} {lappend ::cs_journal_bg $m}')
        self.app=Window(self.root,Engine(self.core),autoload=False)
        self.app.set_view(self.app.engine.refresh());self.root.update()

    def tearDown(self):
        try:self.root.destroy()
        except Exception:pass

    def pump(self):
        self.root.update();time.sleep(0.02);self.root.update()

    def add(self,start,stop):
        for i in range(start,stop):self.app.log.append(self.app.timestamp(f'Строка {i}'))
        self.app.update_log();self.pump()

    def assert_at_end(self,widget):
        self.assertGreaterEqual(widget.yview()[1],.999)

    def pause(self,widget):
        widget.yview_moveto(0.0);self.app._journal_check(widget);self.root.update()

    def test_live_journal_starts_at_the_newest_entry(self):
        self.add(0,200)
        self.assert_at_end(self.app.live_log)
        self.add(200,240)
        self.assert_at_end(self.app.live_log)

    def test_manual_scroll_pauses_and_returning_resumes(self):
        self.add(0,200)
        self.pause(self.app.live_log)
        pos=self.app.live_log.yview()[0]
        self.add(200,240)
        self.assertAlmostEqual(self.app.live_log.yview()[0],pos,places=3)
        self.assertFalse(self.app.live_log._cs_follow)
        self.app.live_log.yview_moveto(1.0);self.app._journal_check(self.app.live_log)
        self.add(240,280)
        self.assert_at_end(self.app.live_log)

    def test_live_journal_follow_callbacks_are_cancelled_on_destroy(self):
        self.add(0,300)
        self.app._journal_follow(self.app.live_log)
        self.root.destroy()
        errors=[]
        try:errors=list(self.root.tk.globalgetvar('::cs_journal_bg'))
        except tk.TclError:pass
        self.assertEqual((errors,self.errors),([],[]))

    def test_tab_switch_preserves_journal_position(self):
        self.add(0,200);self.pause(self.app.live_log)
        pos=self.app.live_log.yview()[0]
        self.app.show_page('Настройки');self.pump()
        self.app.show_page('Пакеты');self.pump()
        self.assertAlmostEqual(self.app.live_log.yview()[0],pos,places=3)
        self.app.show_page('Журнал операций');self.pump()
        self.assert_at_end(self.app.log_text)
        self.pause(self.app.log_text)
        jpos=self.app.log_text.yview()[0]
        self.app.show_page('Настройки');self.pump();self.app.show_page('Журнал операций');self.pump()
        self.assertAlmostEqual(self.app.log_text.yview()[0],jpos,places=3)

    def test_journal_page_anchor_survives_updates_while_away(self):
        self.add(0,400)
        self.app.show_page('Журнал операций');self.pump()
        self.pause_middle(self.app.log_text)
        line=self.visible_line(self.app.log_text)
        self.app.show_page('Настройки');self.pump()
        self.add(400,440)
        self.app.show_page('Журнал операций');self.pump()
        self.assertEqual(self.visible_line(self.app.log_text),line)
        self.assertFalse(self.app.log_text._cs_follow)

    def test_journal_page_follows_and_pauses(self):
        self.add(0,200)
        self.app.show_page('Журнал операций');self.pump()
        self.assert_at_end(self.app.log_text)
        self.pause(self.app.log_text)
        jpos=self.app.log_text.yview()[0]
        self.add(200,230)
        self.assertAlmostEqual(self.app.log_text.yview()[0],jpos,places=3)
        self.app.log_text.yview_moveto(1.0);self.app._journal_check(self.app.log_text)
        self.add(230,260)
        self.assert_at_end(self.app.log_text)

    def test_resize_keeps_the_latest_entry_visible(self):
        self.add(0,400)
        self.assert_at_end(self.app.live_log)
        for size in ('1000x700','1500x900','1200x780'):
            self.root.minsize(600,500);self.root.geometry(size);self.pump()
            self.assert_at_end(self.app.live_log)

    def visible_line(self,widget):
        index=widget.index('@0,0 display linestart')
        return widget.get(index,f'{index} display lineend')

    def visible_logical_line(self,widget):
        index=widget.index('@0,0 linestart')
        return widget.get(index,f'{index} lineend')

    def pause_middle(self,widget):
        widget.yview_moveto(0.5);self.app._journal_check(widget);self.root.update()

    def wheel_up(self,widget):
        if widget.tk.call('tk','windowingsystem')=='x11':
            widget.event_generate('<Button-4>',x=10,y=10,state=0)
        else:
            widget.event_generate('<MouseWheel>',x=10,y=10,delta=120,state=0)

    def test_paused_anchor_does_not_drift_when_entries_arrive(self):
        self.add(0,300);self.pause_middle(self.app.live_log)
        line=self.visible_line(self.app.live_log)
        self.add(300,340)
        self.assertEqual(self.visible_line(self.app.live_log),line)
        self.assertFalse(self.app.live_log._cs_follow)

    def test_paused_anchor_survives_head_trimming(self):
        self.add(0,2100);self.pause_middle(self.app.live_log)
        line=self.visible_line(self.app.live_log)
        self.add(2100,2160)
        self.assertEqual(self.visible_line(self.app.live_log),line)
        self.assertFalse(self.app.live_log._cs_follow)
        # The widget keeps only the trimmed 2000-entry window.
        self.assertLess(len(self.app.live_log.get('1.0','end-1c')),2000*40)

    def test_burst_appends_do_not_rebuild_the_whole_document(self):
        self.add(0,2000)
        calls=[]
        original=tk.Text.delete
        def counting(widget,*args):
            if args[:2]==('1.0','end'):calls.append(args)
            return original(widget,*args)
        with patch.object(tk.Text,'delete',counting):
            for i in range(2000,2050):
                self.app.log.append(self.app.timestamp(f'Строка {i}'));self.app.update_log()
        self.assertEqual(calls,[])
        expected=self.app._compact_log(self.app.log[-2000:])
        self.assertEqual(self.app.live_log.get('1.0','end-1c'),expected)

    def test_wrapped_continuation_anchor_is_preserved(self):
        long='Очень длинная запись журнала с переносом строки. '*12
        for i in range(80):self.app.log.append(self.app.timestamp(f'{i} {long}'))
        self.app.update_log();self.pump()
        log=self.app.live_log
        # Find a scroll position that lands inside a wrapped logical line;
        # where that happens depends on the platform font metrics.
        for fraction in (0.5,0.45,0.55,0.4,0.6,0.35,0.65,0.3,0.7):
            log.yview_moveto(fraction);self.app._journal_check(log);self.root.update()
            display=log.index('@0,0 display linestart')
            logical=log.index('@0,0 linestart')
            if display!=logical:break
        else:
            self.fail('no wrapped continuation visible at any tested position')
        line=self.visible_line(log)
        self.add(80,100)
        self.assertEqual(self.visible_line(log),line)

    def add_capped(self,start,stop):
        # The application keeps the session list at 2000 entries; emulate it
        # so the journal page actually rolls its window over.
        for i in range(start,stop):self.app.log.append(self.app.timestamp(f'Строка {i}'))
        self.app.log=self.app.log[-2000:]
        self.app.update_log();self.pump()

    def test_saved_journal_anchor_survives_session_trim(self):
        self.app.saved_log_text='\n'.join(f'Saved {i:04d}' for i in range(200))
        self.app.show_page('Журнал операций');self.pump()
        self.add_capped(0,2100)
        page=self.app.log_text
        page.yview_moveto(0.05);self.app._journal_check(page);self.root.update()
        line=self.visible_line(page)
        self.add_capped(2100,2150)
        self.assertEqual(self.visible_line(page),line)
        self.assertFalse(page._cs_follow)

    def test_full_rollover_clamps_to_the_deletion_point(self):
        self.add(0,200);self.pause_middle(self.app.live_log)
        fresh=[self.app.timestamp(f'Новая {i}') for i in range(200)]
        self.app.log=fresh
        self.app.update_log();self.pump()
        first=self.app._compact_log([fresh[0]]).strip()
        self.assertEqual(self.visible_logical_line(self.app.live_log),first)
        self.assertFalse(self.app.live_log._cs_follow)
        self.app.saved_log_text='\n'.join(f'Saved {i:04d}' for i in range(100))
        self.app.show_page('Журнал операций');self.pump()
        self.add_capped(0,2000)
        page=self.app.log_text
        page.yview('1500.0');self.app._journal_check(page);self.root.update()
        self.app.log=[self.app.timestamp(f'Другая {i}') for i in range(2000)]
        self.app.update_log();self.pump()
        prefix=self.app.saved_log_text+'\n\nТекущая сессия:\n'
        self.assertEqual(page.index('@0,0 display linestart'),
                         page.index(f'1.0 + {len(prefix)} chars display linestart'))

    def test_thumb_drag_pauses_following(self):
        self.add(0,300)
        log=self.app.live_log
        bar=next(widget for widget in log.master.winfo_children() if isinstance(widget,ttk.Scrollbar))
        self.root.update()
        first,last=log.yview();height=bar.winfo_height()
        x=bar.winfo_width()//2;y=int(((first+last)/2)*height)
        before=log.yview()
        bar.event_generate('<ButtonPress-1>',x=x,y=y);self.root.update()
        after_press=log.yview()
        bar.event_generate('<B1-Motion>',x=x,y=max(1,y-80));self.root.update()
        after_motion=log.yview()
        bar.event_generate('<ButtonRelease-1>',x=x,y=max(1,y-80));self.pump()
        self.assertEqual(after_press,before)
        self.assertNotEqual(after_motion,after_press)
        self.assertFalse(log._cs_follow)
        line=self.visible_line(log)
        self.add(300,320)
        self.assertEqual(self.visible_line(log),line)

    def test_queued_follow_cannot_override_manual_scroll(self):
        self.add(0,200)
        self.app._journal_follow(self.app.live_log)
        self.app.live_log.yview_moveto(0.0)
        self.app._journal_note_user(self.app.live_log)
        self.root.update();time.sleep(0.05);self.root.update()
        self.assertLess(self.app.live_log.yview()[1],.999)
        self.assertFalse(self.app.live_log._cs_follow)

    def test_keyboard_scroll_pauses_following(self):
        self.add(0,200)
        self.app.live_log.focus_force()
        self.app.live_log.event_generate('<Prior>');self.pump()
        self.assertLess(self.app.live_log.yview()[1],.999)
        self.assertFalse(self.app.live_log._cs_follow)

    def test_resize_preserves_paused_position(self):
        self.add(0,400);self.pause_middle(self.app.live_log)
        line=self.visible_line(self.app.live_log)
        self.root.minsize(600,500);self.root.geometry('1000x700');self.pump()
        self.assertEqual(self.visible_line(self.app.live_log),line)
        self.assertFalse(self.app.live_log._cs_follow)

    def test_wheel_event_pauses_following(self):
        self.add(0,300)
        before=self.app.live_log.yview()
        self.wheel_up(self.app.live_log);self.pump()
        self.assertNotEqual(self.app.live_log.yview(),before)
        self.assertLess(self.app.live_log.yview()[1],.999)
        self.assertFalse(self.app.live_log._cs_follow)

    def test_scrollbar_command_pauses_following(self):
        # The capsule thumb invokes the same yview command wrapper.
        self.add(0,300)
        self.app._journal_scroll(self.app.live_log,'moveto',0.5)
        self.pump()
        line=self.visible_line(self.app.live_log)
        self.assertFalse(self.app.live_log._cs_follow)
        self.add(300,320)
        self.assertEqual(self.visible_line(self.app.live_log),line)

    def test_touchpad_scroll_pauses_following(self):
        if float(tk.TkVersion)<9.0:self.skipTest('TouchpadScroll is Tk 9+')
        self.add(0,300)
        packed=lambda dx,dy:((int(dx)&0xffff)<<16)|(int(dy)&0xffff)
        before=self.app.live_log.yview()[0]
        self.app.live_log.event_generate('<TouchpadScroll>',delta=packed(0,120));self.pump()
        self.assertLess(self.app.live_log.yview()[0],before)
        self.assertFalse(self.app.live_log._cs_follow)
        line=self.visible_line(self.app.live_log)
        self.add(300,320)
        self.assertEqual(self.visible_line(self.app.live_log),line)

_PREFS = None


def setUpModule():
    """Never read or write the developer's real preferences in tests."""
    global _PREFS
    from test_gui_backend import isolate_preferences
    _PREFS = isolate_preferences()
    _PREFS.start()


def tearDownModule():
    _PREFS.stop()
