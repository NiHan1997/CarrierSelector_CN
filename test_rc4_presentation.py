"""RC4 presentation-only regressions; no USB or network."""
import sys
import threading
import time
import tkinter as tk
import unittest
from unittest.mock import Mock, patch
from gui_app import Window, RoundedPanel
from gui_backend import Engine, OperationOutcome
from test_gui_backend import FakeCore


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


class RC4PresentationTests(unittest.TestCase):
    def setUp(self):
        self.core=FakeCore();self.addCleanup(self.core.tmp.cleanup)
        self.root=tk.Tk();self.addCleanup(self.root.destroy)
        self.callback_errors=[]
        self.root.report_callback_exception=lambda *args:self.callback_errors.append(args)
        self.app=Window(self.root,Engine(self.core),autoload=False)
        self.app.set_view(self.app.engine.refresh());self.root.update()
        self.addCleanup(lambda:self.assertEqual(self.callback_errors,[]))

    def geometry(self):
        self.root.update()
        return tuple((w.winfo_x(),w.winfo_y(),w.winfo_width(),w.winfo_height())
                     for w in (self.app.status_bar,self.app.host,self.app.host_canvas))

    def test_install_status_uses_gui_language_and_fits(self):
        from tkinter.font import nametofont
        a=self.app
        for theme in ('dark','light'):
            a.theme.set(theme);a.configure_style();self.root.update()
            a.busy=True;a.mode='write';a.operation_label='Привязка пакетов'
            try:
                before=self.geometry()
                a.emit('  Отменить можно на следующем шаге: не вводите INSTALL.\n')
                a.drain();self.root.update()
                self.assertNotIn('INSTALL',a.status.get())
                self.assertIn('окне подтверждения',a.status.get())
                self.assertNotIn('INSTALL', ''.join(a.log))
                displayed=str(a.status_label.cget('text'))
                self.assertIn('окне подтверждения',displayed.replace('\n',' '))
                self.assertNotIn('…',displayed)
                self.assertLessEqual(len(displayed.splitlines()),2)
                font=nametofont('TkDefaultFont')
                self.assertTrue(all(font.measure(line)<=a.status_label.winfo_width()-4 for line in displayed.splitlines()))
                self.assertEqual(self.geometry(),before)
                a.emit('Очень длинное сообщение о проверке пакета '*30)
                a.drain();self.root.update()
                displayed=str(a.status_label.cget('text'))
                self.assertTrue(displayed.endswith('…'),
                                (len(displayed), displayed[-60:], a.status_label.winfo_width(),
                                 font.measure(displayed)))
                self.assertTrue(all(font.measure(line)<=a.status_label.winfo_width()-4 for line in displayed.splitlines()))
                self.assertIn('Очень длинное сообщение', ''.join(a.log))
                self.assertEqual(self.geometry(),before)
            finally:a.busy=False;a.mode=''

    def test_rollback_restart_messages_are_numbered_only_for_rollback(self):
        a=self.app
        cases=(('Пакеты сброса отправлены. Перезагружаю iPhone один раз...', 'Перезагрузка 1 из 2'),
               ('Пакеты отправлены. Перезагружаю iPhone один раз...', 'Перезагрузка 2 из 2'))
        self.core.log=Mock()
        for theme in ('dark','light'):
            a.theme.set(theme);a.configure_style();self.root.update()
            a.busy=True;a.mode='write';a.operation_label='Откат обновления'
            try:
                before=self.geometry()
                for raw,expected in cases:
                    with self.subTest(theme=theme,expected=expected):
                        with a.engine.callbacks(a.emit,a.ask):
                            self.core.print(raw)
                            self.assertEqual(a.engine.transcript,[raw+'\n'])
                        a.drain();self.root.update()
                        self.assertIn(expected,a.status.get())
                        self.assertIn(expected,str(a.status_label.cget('text')).replace('\n',' '))
                        self.assertIn(expected,a.log[-1])
                        self.assertIn(expected,self.core.log.call_args.kwargs['message'])
                        self.assertNotIn('один раз',a.status.get())
                        self.assertEqual(self.geometry(),before)
                for label in ('Сброс привязок','Привязка пакетов','Обновление привязок'):
                    a.operation_label=label
                    raw=cases[0 if label=='Сброс привязок' else 1][0]
                    a.emit(raw+'\n');a.drain();self.root.update()
                    self.assertIn(raw,a.status.get())
                    self.assertIn(raw,a.log[-1])
                    self.assertNotIn('из 2',a.status.get())
            finally:a.busy=False;a.mode='';a.operation_label=''

    def test_resumed_rollback_discloses_only_one_restart(self):
        a=self.app
        plan={'updates':[{'slot':'kOne','line':self.core.o['lines'][0],
                          'profile':{'label':'MTN_cy 73.0'},'resume_reset':'confirmed'}]}
        a.show_rollback_plan(plan);self.root.update()
        try:
            labels='\n'.join(str(w.cget('text')) for w in descendants(a.confirm_frame)
                             if w.winfo_class()=='TLabel')
            self.assertIn('без повторного RESET',labels)
            self.assertIn('одна перезагрузка',labels)
        finally:a.pending_confirm(False);self.root.update()
        a.busy=True;a.mode='write';a.operation_label='Продолжение отката'
        try:
            a.emit('Пакеты отправлены. Перезагружаю iPhone один раз...');a.drain();self.root.update()
            self.assertIn('Перезагрузка 1 из 1',a.status.get())
        finally:a.busy=False;a.mode='';a.operation_label=''

    def test_rollback_confirmation_explains_two_planned_restarts(self):
        a=self.app
        plan={'updates':[{'slot':slot,'line':line,'profile':{'label':'MTN_cy 73.0'}}
                         for slot,line in zip(('kOne','kTwo'),self.core.o['lines'])]}
        a.show_rollback_plan(plan);self.root.update()
        try:
            labels='\n'.join(str(w.cget('text')) for w in descendants(a.confirm_frame)
                             if w.winfo_class()=='TLabel')
            self.assertIn('две перезагрузки',labels)
            self._assert_confirmation_visible()
        finally:a.pending_confirm(False);self.root.update()

    def test_install_confirmation_warning_wraps_and_uses_ui_font(self):
        from tkinter.font import nametofont
        a=self.app
        warning='⚠ С MTS_ua 73.0 звонков по Wi-Fi на МТС не будет: шлюз принимает только шифры AES-128/SHA2-256/DH14 или AES-256/SHA1/DH14, а в этом профиле их нет. 5G и VoLTE это не касается. Для звонков по Wi-Fi подходят Vodafone_tr, Vodafone_ro и Telia_dk 62.0/68.0.'
        for theme in ('dark','light'):
            a.theme.set(theme);a.configure_style();self.root.update()
            answer=[]
            a.confirm_sim_cards('Привязать пакеты','Подтвердите установку.',[{
                'title':'SIM 1 · МТС','status':'Будет установлено','current':'Vodafone_tr 73.0',
                'proposed':'MTS_ua 73.0','compatibility':'выбранный пакет совместим с платой',
                'rollback':'обратный пакет MTS_ru 73.0 · Mobile TeleSystems подготовлен.',
                'reason':'точные настройки d83'}],answer.append,transcript=warning+'\nОтменить можно на следующем шаге: не вводите INSTALL.')
            self.root.update()
            try:
                widgets=list(descendants(a.confirm_frame))
                labels=[w for w in widgets if w.winfo_class()=='TLabel']
                warn=next((w for w in labels if str(w.cget('text'))==warning),None)
                self.assertIsNotNone(warn,'warning must be a wrapping, non-monospaced label')
                self.assertEqual(str(warn.cget('font')),'TkDefaultFont')
                self.assertGreater(warn.winfo_reqheight(),nametofont('TkDefaultFont').metrics('linespace'))
                self.assertGreaterEqual(warn.winfo_height(),warn.winfo_reqheight())
                self.assertLessEqual(warn.winfo_rootx()+warn.winfo_width(),a.confirm_frame.winfo_rootx()+a.confirm_frame.winfo_width())
                text='\n'.join(str(w.cget('text')) for w in labels)
                self.assertIn('Сейчас: Vodafone_tr 73.0\nПредлагается: MTS_ua 73.0',text)
                self.assertIn('Совместимость: выбранный пакет совместим с платой\nОткат:',text)
                self.assertNotIn('INSTALL',a.confirm_text.get('1.0','end'))
                self._assert_confirmation_visible()
            finally:a.pending_confirm(False);self.root.update()
            self.assertEqual(answer,[False])

    def test_explicit_update_and_rollback_checks_are_running_not_previous_success(self):
        a=self.app
        cases=(('update_bindings','update_binding_plan',{'updates':[],'no_update':['SIM 1: актуален']},'success'),
               ('rollback_bindings','rollback_binding_plan',{'updates':[],'blockers':[]},'cancelled'))
        for theme in ('dark','light'):
            a.theme.set(theme);a.configure_style()
            for action,method,result,final in cases:
                with self.subTest(theme=theme,action=action):
                    release=threading.Event()
                    def work():
                        a.emit('Проверка предыдущего стабильного релиза')
                        if not release.wait(5):raise RuntimeError('test worker timed out')
                        return result
                    a.set_operation_state('success','Предыдущая операция завершена')
                    with patch.object(a.engine,method,side_effect=work):
                        try:
                            getattr(a,action)()
                            self.assertTrue(a.busy)
                            self.assertEqual(a.operation_state,'running')
                            self.assertEqual(str(a.status_label.cget('style')),'Operation.running.TLabel')
                            deadline=time.monotonic()+3
                            while 'предыдущего стабильного' not in a.status.get() and time.monotonic()<deadline:
                                self.root.update();time.sleep(.01)
                            self.assertIn('предыдущего стабильного',a.status.get())
                            self.assertEqual(str(a.status_label.cget('style')),'Operation.running.TLabel')
                        finally:
                            release.set()
                            deadline=time.monotonic()+5
                            while a.busy and time.monotonic()<deadline:
                                self.root.update();time.sleep(.01)
                            self.assertFalse(a.busy)
                    self.assertEqual(a.operation_state,final)

    def test_status_callbacks_release_destroyed_windows(self):
        import gc
        import weakref
        refs=[]
        for _ in range(6):
            root=tk.Tk();app=Window(root,Engine(self.core),autoload=False)
            refs.append(weakref.ref(app))
            root.update_idletasks();app.set_operation_state('running','Привязка пакетов · проверка подписи')
            root.update_idletasks();root.destroy();del app,root
        gc.collect();gc.collect()
        self.assertEqual([ref() for ref in refs if ref() is not None],[])

    def test_one_status_and_stable_geometry_all_outcomes(self):
        a=self.app;before=self.geometry()
        self.assertFalse(hasattr(a,'result_panel'))
        for outcome in ('verified','failed','cancelled','unconfirmed','unchanged'):
            a.action_result(OperationOutcome(outcome,'Результат '+('длинный текст '*100)))
            self.assertEqual(self.geometry(),before)
            self.assertTrue(a.status_label.winfo_ismapped())
            self.assertIn('длинный текст',a.result_message.get())
        a.show_binding_update_plan({'blockers':['SIM 2: NetworkError: Metadata request failed'],'updates':[]})
        self.assertEqual(self.geometry(),before)
        self.assertNotIn('NetworkError',a.status.get());self.assertIn('метаданным',a.status.get())
        a.show_rollback_plan({'blockers':['Ошибка проверки recovery'],'updates':[]})
        self.assertEqual(self.geometry(),before)
        a.set_operation_state('running','Операция выполняется');self.assertEqual(self.geometry(),before)
        a.set_operation_state('success','Готово');self.assertEqual(self.geometry(),before)
        a.nav["Журнал операций"].invoke();self.root.update()
        self.assertEqual(a.current_page,'Журнал операций')
        self.assertIn('NetworkError: Metadata request failed',a.log_text.get('1.0','end'))

    def test_install_reset_confirmation_has_no_dummy_checkboxes(self):
        a=self.app
        a.plan_vars['kOne'].set(next(iter(a.choice_maps['kOne'])))
        a.actions['RESET'][0]['kOne'].set(True)
        for operation in ('INSTALL','RESET'):
            a.set_operation_state('running','Операция выполняется');done=threading.Event();answer=[]
            a.confirm_dialog(operation,'План',done,answer);self.root.update()
            self.assertFalse(any(w.winfo_class()=='TCheckbutton' for w in descendants(a.confirm_frame)))
            texts='\n'.join(str(w.cget('text')) for w in descendants(a.confirm_frame) if w.winfo_class()=='TLabel')
            self.assertNotIn('Требуется ваше подтверждение',texts)
            self.assertIn('Без изменений',texts)
            a.pending_confirm(False);self.assertEqual(answer,[False])
        self.assertIn('SIM 2',a.actions['RESET'][1]['kTwo'].cget('text'))

    def test_long_confirmation_preserves_buttons(self):
        a=self.app;done=threading.Event();answer=[]
        for slot in ('kOne','kTwo'):
            a.plan_vars[slot].set(next(iter(a.choice_maps[slot])))
        for row in a.view['rows']:
            row['notes']={'kOne':'Длинное предупреждение '*80,'kTwo':'Длинное предупреждение '*80}
        a.confirm_dialog('INSTALL','⚠ Обязательная проверка',done,answer);self.root.update()
        widgets=list(descendants(a.confirm_frame))
        for label in ('Отмена','Привязать пакеты'):
            button=next(w for w in widgets if w.winfo_class()=='TButton' and w.cget('text')==label)
            self.assertTrue(button.winfo_ismapped())
            self.assertLessEqual(button.winfo_rooty()+button.winfo_height(),a.confirm_frame.winfo_rooty()+a.confirm_frame.winfo_height())
        a.pending_confirm(False);self.assertEqual(answer,[False])

    def test_update_and_rollback_keep_only_actionable_selection(self):
        a=self.app;chosen=[]
        a.confirm_sim_cards('Обновить привязки','Выберите SIM',[
            {'title':'SIM 1','selectable':False,'status':'Без изменений'},
            {'title':'SIM 2','selectable':True,'update_index':7,'status':'Можно обновить независимо'}],
            lambda value:None,on_confirm=chosen.extend)
        self.root.update()
        self.assertFalse(any(w.winfo_class()=='TCheckbutton' for w in descendants(a.confirm_frame)))
        choices=[w for w in descendants(a.confirm_frame) if w.winfo_class()=='TButton' and w.cget('text') in ('SIM 1','SIM 2')]
        self.assertEqual([w.cget('text') for w in choices],['SIM 2'])
        self.assertEqual(choices[0].cget('style'),'Primary.TButton')
        a.pending_confirm(True);self.assertEqual(chosen,[7])

    def test_baseline_is_not_native_and_is_slot_specific(self):
        c=self.core
        c.native_profile=Mock(return_value=None)
        c.load_baseline=Mock(side_effect=lambda line: {'bundle_identifier':'com.apple.MTS_ru','bundle_version':'73.0'} if line['slot']=='kOne' else None)
        view=self.app.engine.refresh();self.app.set_view(view)
        one,two=view['lines']['kOne'],view['lines']['kTwo']
        self.assertIn('Не определён',one['native_profile'])
        self.assertEqual(one['baseline_profile'],'MTS_ru 73.0')
        self.assertNotIn('baseline_profile',two)
        self.assertIn('Сохранённый исходный профиль: MTS_ru 73.0',self.app.reset_labels['kOne'].cget('text'))
        self.assertNotIn('Сохранённый исходный профиль',self.app.reset_labels['kTwo'].cget('text'))
        c.native_profile.return_value={'identifier':'com.apple.MTS_ru'}
        c.native_firmware_version=Mock(return_value='74.0')
        self.assertEqual(self.app.engine.refresh()['lines']['kOne']['native_profile'],'MTS_ru 74.0 или новее')


    @unittest.skipIf(sys.platform == "darwin", "Aqua applies Tk scaling and window decorations; exact pixel geometry is verified on the built app")
    def test_wide_catalog_does_not_expand_page(self):
        a=self.app;w,h=self.root.minsize();self.root.geometry(f'{w}x{h}');self.root.update()
        a.tree.unbind('<Configure>')
        a.tree.column('identifier',width=5000,stretch=False);self.root.update()
        a._sync_page_scroll();self.root.update()
        self.assertLess(a.tree.xview()[1],1.0)
        for widget in (*a.plan_boxes.values(),a.bind_button):
            self.assertTrue(widget.winfo_ismapped())
            self.assertLessEqual(widget.winfo_rootx()+widget.winfo_width(),self.root.winfo_rootx()+self.root.winfo_width())

    def test_timer_cleanup_and_repeated_drain(self):
        a=self.app
        first=a.drain_timer
        a.drain();second=a.drain_timer
        a.drain();third=a.drain_timer
        pending=self.root.tk.splitlist(self.root.tk.call('after','info'))
        self.assertNotIn(first,pending);self.assertNotIn(second,pending)
        self.assertIn(third,pending)
        a.set_operation_state('running','Выполняется');a.set_operation_state('running','Выполняется')
        a.stop_timers()
        pending=self.root.tk.splitlist(self.root.tk.call('after','info'))
        self.assertNotIn(third,pending)
        self.assertIsNone(a.drain_timer);self.assertIsNone(a._page_scroll_job)
        self.assertFalse(any('Autoincrement' in str(self.root.tk.call('after','info',token)) for token in pending))
        a.drain();a.poll_usb();a._sync_page_scroll()
        self.assertIsNone(a.drain_timer);self.assertIsNone(a.usb_timer);self.assertIsNone(a._page_scroll_job)

    def _confirm_scrollbar(self):
        a=self.app
        card=a.confirm_frame
        return next((bar,canvas) for bar,canvas in a.scrollbar_targets.items()
                    if str(bar).startswith(str(card)+'.') and canvas.winfo_class()=='Canvas')

    def _assert_confirmation_visible(self, overflowing=None):
        a=self.app;self.root.update();card=a.confirm_frame
        self.assertIsInstance(card,RoundedPanel)
        self.assertEqual(int(card.cget('highlightthickness')),0)
        self.assertEqual(int(card.cget('borderwidth')),0)
        self.assertLessEqual(card.winfo_height(),a.host.winfo_height())
        self.assertLessEqual(card.winfo_width(),a.host.winfo_width())
        bar,canvas=self._confirm_scrollbar()
        box=canvas.bbox('all')
        actual=bool(box and box[3]-box[1]>canvas.winfo_height()+1)
        if overflowing is None:overflowing=actual
        self.assertEqual(bool(bar.winfo_ismapped()),overflowing)
        if overflowing:self.assertLess(canvas.yview()[1],1)
        else:
            self.assertEqual(canvas.yview(),(0.0,1.0))
            self.assertLess(card.winfo_height(),a.host.winfo_height())
        for w in descendants(card):
            if w.winfo_class()=='TButton' and w.cget('text') in ('Отмена', 'Привязать пакеты','Сбросить привязки','Обновить привязки','Откатить обновление','Удалить комплект кеша'):
                self.assertTrue(w.winfo_ismapped(),w.cget('text'))
                self.assertGreater(w.winfo_width(),1)
                self.assertLessEqual(w.winfo_rootx()+w.winfo_width(),card.winfo_rootx()+card.winfo_width())
                self.assertLessEqual(w.winfo_rooty()+w.winfo_height(),card.winfo_rooty()+card.winfo_height())
        return bar,canvas

    def test_short_confirmations_are_rounded_without_scroll_in_both_themes(self):
        a=self.app
        a.plan_vars['kOne'].set(next(iter(a.choice_maps['kOne'])))
        a.actions['RESET'][0]['kOne'].set(True)
        for theme in ('dark','light'):
            a.theme.set(theme);a.configure_style();self.root.update()
            for operation in ('INSTALL','RESET'):
                with self.subTest(theme=theme,operation=operation):
                    answer=[];done=threading.Event()
                    a.confirm_dialog(operation,'Краткий план',done,answer)
                    self._assert_confirmation_visible(False)
                    a.pending_confirm(False);self.assertEqual(answer,[False])
            for action in ('Обновить привязки','Откатить обновление'):
                with self.subTest(theme=theme,action=action):
                    answer=[]
                    a.confirm_sim_cards(action,'Выберите SIM',[{'title':'SIM 1','status':'Доступно','selectable':True,'update_index':1}],answer.append,on_confirm=lambda _:None)
                    self._assert_confirmation_visible(False)
                    a.pending_confirm(False);self.assertEqual(answer,[False])
            answer=[];a.confirm_inline('Удалить комплект кеша','Проверьте выбранное действие','Проверка',answer.append)
            self._assert_confirmation_visible(False);a.pending_confirm(False);self.assertEqual(answer,[False])

    def test_long_confirmation_scroll_is_real_and_footer_stays_visible(self):
        a=self.app
        for theme in ('dark','light'):
            a.theme.set(theme);a.configure_style();self.root.update()
            for width,height in (self.root.minsize(),(1600,1000)):
                self.root.geometry(f'{width}x{height}');self.root.update()
                a.confirm_sim_cards('Обновить привязки','Выберите SIM',[
                    {'title':'SIM 1','status':'Доступно','selectable':True,'update_index':1,'reason':'Предупреждение '*350}],lambda _:None,on_confirm=lambda _:None)
                bar,canvas=self._assert_confirmation_visible(True)
                before=canvas.yview();canvas.yview_scroll(1,'pages');self.root.update()
                self.assertGreater(canvas.yview()[0],before[0])
                a.pending_confirm(False);self.root.update()
                self.assertNotIn(canvas,a.scroll_controllers);self.assertNotIn(bar,a.scrollbar_targets)

    def test_repeated_confirmation_cleanup_has_no_stale_widgets(self):
        a=self.app;baseline=tuple(map(len,(a.rounded_panels,a.text_widgets,a.scroll_controllers,a.scrollbar_targets)))
        for i in range(20):
            answers=[]
            a.confirm_inline('Удалить комплект кеша','Проверка','План',answers.append)
            self.root.update();frame=a.confirm_frame
            a.pending_confirm(False);self.root.update()
            self.assertEqual(answers,[False]);self.assertFalse(frame.winfo_exists())
            self.assertEqual(tuple(map(len,(a.rounded_panels,a.text_widgets,a.scroll_controllers,a.scrollbar_targets))),baseline)
        a.theme.set('light');a.configure_style();self.root.update()

    def test_render_exception_does_not_unlock_active_worker(self):
        a=self.app;release=threading.Event();started=threading.Event();second=threading.Event()
        a.plan_vars['kOne'].set(next(iter(a.choice_maps['kOne'])))
        def work():
            started.set();release.wait(3);return 0
        a.start('Привязка пакетов',work,mode='write')
        try:
            self.assertTrue(started.wait(1))
            with patch.object(a,'_drain_events',side_effect=RuntimeError('test render failure')):a.drain()
            self.assertTrue(a.busy);self.assertEqual(a.mode,'write')
            self.assertTrue(a.bind_button.instate(['disabled']))
            self.assertTrue(all(w.instate(['disabled']) for w in a.nav.values()))
            a.start('Повторная операция',second.set,mode='write');self.assertFalse(second.is_set())
            a.close();self.assertTrue(self.root.winfo_exists());self.assertTrue(a.busy)
        finally:
            release.set();deadline=time.monotonic()+3
            while a.busy and time.monotonic()<deadline:self.root.update();time.sleep(.01)
        self.assertFalse(a.busy);self.assertTrue(a.bind_button.instate(['!disabled']))

    def test_download_progress_is_visible_only_during_download(self):
        a=self.app;a.show_page('Загрузка пакетов');self.root.update()
        self.assertFalse(a.progress.winfo_ismapped())
        before=self.geometry();release=threading.Event()
        a.start('Загрузка пакетов',lambda:release.wait(3),mode='download')
        try:
            self.root.update();self.assertTrue(a.progress.winfo_ismapped())
            # A longer platform font may reflow the footer by a line; the
            # status bar and the controls must stay in place.
            self.assertEqual(self.geometry()[0],before[0])
            for widget in (a.progress,a.cancel_button,a.download_button):
                self.assertTrue(widget.winfo_ismapped(),str(widget))
        finally:
            release.set();deadline=time.monotonic()+3
            while a.busy and time.monotonic()<deadline:self.root.update();time.sleep(.01)
        self.root.update();self.assertFalse(a.progress.winfo_ismapped())
        self.assertEqual(self.geometry()[0],before[0])

    def test_neutral_notice_does_not_inherit_success_color(self):
        a=self.app;a.set_operation_state('success','Готово');a.notice('Настройки','Проверка')
        self.assertEqual(a.status_label.cget('style'),'Muted.TLabel')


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
