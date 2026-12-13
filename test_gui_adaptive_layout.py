"""Adaptive geometry: work areas shrink while pinned controls stay visible."""
import _tkinter
import platform
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk
import unittest
from tkinter.font import nametofont
from gui_app import RoundedPanel, Window, applied_font_size
from gui_backend import Engine
from test_gui_backend import FakeCore

PAGES = ('RESET', 'Загрузка пакетов', 'Управление кешем', 'APN и MMS')
ALL_PAGES = ('Пакеты', 'RESET', 'Загрузка пакетов', 'Управление кешем',
             'APN и MMS', 'Журнал операций', 'Настройки', 'О программе')
FOOTER_PAGES = ('Пакеты', 'RESET', 'Загрузка пакетов', 'Управление кешем', 'APN и MMS')


def inside(widget, container):
    if not widget.winfo_ismapped() or widget.winfo_width() < 2 or widget.winfo_height() < 2:
        return False
    return (widget.winfo_rootx() >= container.winfo_rootx()
            and widget.winfo_rooty() >= container.winfo_rooty()
            and widget.winfo_rootx() + widget.winfo_width()
            <= container.winfo_rootx() + container.winfo_width()
            and widget.winfo_rooty() + widget.winfo_height()
            <= container.winfo_rooty() + container.winfo_height())


def widest_descendants(widget, limit=8):
    rows = []
    stack = [widget]
    while stack:
        parent = stack.pop()
        for child in parent.winfo_children():
            stack.append(child)
            try:
                request = child.winfo_reqwidth()
            except tk.TclError:
                continue
            text = ''
            try:
                text = str(child.cget('text'))[:24]
            except tk.TclError:
                pass
            rows.append((request, str(child), child.winfo_class(), text))
    return sorted(rows, reverse=True)[:limit]


class AdaptiveLayoutTests(unittest.TestCase):
    def setUp(self):
        self.core = FakeCore()
        self.addCleanup(self.core.tmp.cleanup)
        self.root = tk.Tk()
        self.root.geometry('1200x780+60+60')
        self.errors = []
        self.root.report_callback_exception = lambda *a: self.errors.append(repr(a))
        self.app = Window(self.root, Engine(self.core), autoload=False)
        self.app.set_view(self.app.engine.refresh())
        self.root.update()
        self.addCleanup(self.root.destroy)
        self.addCleanup(lambda: self.assertEqual(self.errors, []))

    def _font_change_limit(self):
        # Intel/Aqua needs a larger watchdog for the global font relayout;
        # every stability and pending-work check stays in force.
        if not (sys.platform=='darwin' and platform.machine()=='x86_64'):
            return 5.0
        try:
            if str(self.root.tk.call('tk','windowingsystem'))!='aqua':
                return 5.0
        except tk.TclError:
            return 5.0
        return 9.0

    def settle(self,font_change=False):
        # Let Tk apply geometry and run the one-shot layout controller
        # (apply plus at most one correction), then require a quiet, stable
        # view; a timeout reports the outstanding job and last geometry.
        limit=self._font_change_limit() if font_change else 5.0
        deadline=time.monotonic()+limit
        last=None
        stable=0
        history=[]
        while time.monotonic()<deadline:
            self.root.update_idletasks()
            self.root.update()
            self.root.update_idletasks()
            canvas=self.app.host_canvas
            host=self.app.page_host
            item=self.app.page_host_window
            region=tuple(map(float,canvas.tk.splitlist(canvas.cget('scrollregion') or '0 0 0 0')))
            signature=(canvas.winfo_width(),host.winfo_reqwidth(),
                       host.winfo_height(),float(canvas.itemcget(item,'height')),
                       region,canvas.xview(),
                       self.app.host_hscroll.winfo_ismapped())
            quiet=(all(getattr(self.app,name) is None for name in (
                       '_page_scroll_job','_page_scroll_correction',
                       '_all_pages_job','_all_pages_correction'))
                   and not self.app._page_scroll_running
                   and not self.app._height_jobs
                   and not self.app._scrollbar_jobs
                   and not self.app._scrollbar_visibility
                   and self.app._panel_job is None
                   and not self.app._panel_dirty)
            history.append((quiet,signature))
            del history[:-6]
            stable=stable+1 if quiet and signature==last else 0
            last=signature
            if stable>=2:
                if time.monotonic()<=deadline:return
                break
            time.sleep(0.005)
        app=self.app;page=app.current_page
        height_pages=[name for name,canvas in app.page_canvases.items()
                      if canvas in app._height_jobs]
        pending=(f'page_job={app._page_scroll_job} '
                 f'page_correction={app._page_scroll_correction} '
                 f'all_jobs={app._all_pages_job}/'
                 f'{app._all_pages_correction} '
                 f'running={app._page_scroll_running} '
                 f'height_jobs={height_pages} '
                 f'height_retries={len(app._height_retries)} '
                 f'scrollbar_jobs={len(app._scrollbar_jobs)} '
                 f'scrollbar_visibility={len(app._scrollbar_visibility)} '
                 f'panel_job={app._panel_job} '
                 f'panel_dirty={len(app._panel_dirty)} '
                 f'dirty={sorted(app._layout_dirty)} '
                 f'epoch={app._layout_epoch.get(page)} '
                 f'applied={app._layout_applied.get(page)} '
                 f'fit={app._fit_signature.get(page)}')
        self.fail(f'layout did not settle: {pending} '
                  f'history={history} last={last}')

    def _descendants(self, widget):
        for child in widget.winfo_children():
            yield child
            yield from self._descendants(child)

    def use_font(self, size):
        # Geometry thresholds are measured at a pinned scale, independent of
        # the default 11 pt used for a fresh installation.
        self.app.font_size.set(size)
        self.app.configure_style()
        self.settle(font_change=True)

    def action_widget(self, page):
        app = self.app
        if page == 'RESET':
            return app.actions['RESET'][2]
        if page == 'Загрузка пакетов':
            return app.download_button
        if page == 'Управление кешем':
            return app.delete_cache_button
        if page == 'APN и MMS':
            return next(button for button in app.page_footer_frames[page].winfo_children()[0].winfo_children()
                        if button.winfo_class() == 'TButton')
        raise AssertionError(page)

    def test_pinned_controls_stay_visible_at_minimum_height(self):
        self.root.geometry('1200x780')
        for page in PAGES:
            self.app.show_page(page)
            self.settle()
            frame = self.app.page_footer_frames[page]
            self.assertTrue(frame.winfo_ismapped(), page)
            children=[(c.winfo_class(),c.winfo_reqheight(),c.winfo_height())
                      for c in frame.winfo_children()]
            self.assertLessEqual(frame.winfo_height(), 90,
                                 (page,self.app.host_canvas.winfo_width(),
                                  frame.winfo_reqheight(),children,
                                  (self.root.winfo_width(),self.root.winfo_height(),
                                   self.root.winfo_screenwidth(),self.root.winfo_screenheight(),
                                   self.root.tk.call('tk','scaling')),
                                  [(c.winfo_class(),c.winfo_reqheight(),c.winfo_height(),
                                    c.winfo_reqwidth(),c.winfo_width(),
                                    c.grid_info().get('row'),c.grid_info().get('column'),
                                    c.grid_info().get('pady'))
                                   for panel in frame.winfo_children()
                                   if panel.winfo_class() == 'TFrame'
                                   for c in panel.winfo_children()]))
            self.assertTrue(inside(self.action_widget(page), self.root), page)
            self.assertGreater(self.app.host_canvas.winfo_height(), 300, page)

    def test_package_plan_is_one_compact_panel(self):
        self.use_font(13)
        self.app.show_page('Пакеты')
        self.settle()
        self.assertLessEqual(self.app.package_footer.winfo_height(), 150)
        for widget in (*self.app.plan_boxes.values(), self.app.bind_button, *self.app.footer_buttons):
            self.assertTrue(inside(widget, self.root), str(widget))
        # The plan panel must leave usable scrollable space; the exact value
        # depends on the platform font and the available screen height.
        self.assertGreaterEqual(self.app.host_canvas.winfo_height(), 300)

    def test_work_area_shrinks_before_controls_disappear(self):
        wide = {}
        self.root.geometry('1200x780')
        for page in PAGES:
            self.app.show_page(page)
            self.settle()
            wide[page] = self.app.host_canvas.winfo_height()
        # Diagnostic size below the application minimum: the pinned bar must
        # survive while only the scrollable work area gets smaller.
        self.root.minsize(600, 500)
        self.root.geometry('1000x640')
        for page in PAGES:
            self.app.show_page(page)
            self.settle()
            self.assertTrue(inside(self.action_widget(page), self.root), page)
            self.assertLess(self.app.host_canvas.winfo_height(), wide[page], page)

    def test_only_active_footer_is_hit_testable(self):
        # Every footer wrapper stays mapped; stacking alone decides which one
        # is visible. Only the active shell and shared column may receive a
        # pointer anywhere in the footer strip.
        for active in ALL_PAGES:
            self.app.show_page(active)
            self.settle()
            deck = self.app.deck
            x0 = deck.winfo_rootx()
            y0 = deck.winfo_rooty()
            width = deck.winfo_width()
            height = deck.winfo_height()
            footer = self.app._footer_for(active)
            points = []
            if footer is not None:
                top = footer.winfo_rooty()
                for x in (x0 + 20, x0 + width // 2, x0 + width - 20):
                    points.append(('footer', x, top + footer.winfo_height() // 2))
                    points.append(('gap', x, top - 4))
            else:
                for x in (x0 + 20, x0 + width // 2, x0 + width - 20):
                    points.append(('bottom', x, y0 + height - 30))
            for label, x, y in points:
                hit = self.root.winfo_containing(x, y)
                self.assertIsNotNone(hit, (active, label, x, y))
                self.assertIs(self.app._shell_of(hit), self.app.shells[active],
                              (active, label, str(hit)))
            if footer is not None:
                body = self.app.page_bodies[active]
                self.assertEqual(footer.winfo_rooty()
                                 - (body.winfo_rooty() + body.winfo_height()), 8, active)
                canvas = self.app.page_canvases[active]
                width = max(1, canvas.winfo_width(), self.app.page_hosts[active].winfo_reqwidth())
                height = max(1, canvas.winfo_height(), self.app.page_hosts[active].winfo_reqheight())
                self.assertEqual(tuple(map(float, canvas.tk.splitlist(canvas.cget('scrollregion')))),
                                 (0.0, 0.0, float(width), float(height)), active)

    def test_device_journal_column_keeps_constant_geometry_across_all_transitions(self):
        self.use_font(11)
        self.root.geometry('1220x700')
        self.settle()
        self.app.show_page('Пакеты')
        self.settle()
        self.root.update()
        work = self.app.work
        geometry = None
        panels = [child for child in self.app.left_column.winfo_children()
                  if isinstance(child, RoundedPanel)]
        self.assertGreaterEqual(len(panels), 2)
        panel = panels[-1]
        for source in ALL_PAGES:
            for target in ALL_PAGES:
                if source == target:
                    continue
                self.app.show_page(source)
                self.settle()
                self.app.show_page(target)
                self.settle()
                # Compare inside the work area: the window manager may move
                # the window on a smaller desktop, which is not a layout drift.
                current = (panel.winfo_width(), panel.winfo_height(),
                           panel.winfo_rootx() - work.winfo_rootx(),
                           panel.winfo_rooty() - work.winfo_rooty())
                if geometry is None:
                    geometry = current
                self.assertEqual(current, geometry, (source, target, current, geometry,
                                 self.app.work.winfo_height(), self.root.winfo_height(),
                                 self.app.device_card.winfo_height()))
        work = self.app.work
        work = self.app.work
        self.assertEqual(panel.winfo_rooty() + panel.winfo_height(),
                         work.winfo_rooty() + work.winfo_height())

    def test_dynamic_apn_buttons_respect_the_focus_gate(self):
        fixture = ("Ростелеком Мобайл — RT\n  Сотовые данные: internet.rt.ru\n  MMS: mms.rt.ru\n\n"
                   "Беларусь — МТС\n  Сотовые данные: internet.mts.by\n  MMS: mms.mts.by\n")
        core = FakeCore()
        core.APN_HELP_RU = fixture
        root = tk.Tk()
        self.addCleanup(root.destroy)
        app = Window(root, Engine(core), autoload=False)
        app.set_view(app.engine.refresh())
        root.update()
        old_buttons = list(app.apn_operator_buttons.values())
        self.assertTrue(old_buttons)
        choose = app.apn_country_buttons.get('Беларусь')
        self.assertIsNotNone(choose)
        choose.invoke()
        root.update()
        operators = list(app.apn_operator_buttons.values())
        self.assertTrue(operators)
        for button in old_buttons:
            self.assertFalse(bool(button.winfo_exists()))
            self.assertNotIn(button, app._takefocus_originals)
        app.show_page('APN и MMS')
        root.update()
        self.assertTrue(app._takefocus_allowed(operators[0]._w))
        app.show_page('Настройки')
        root.update()
        for button in operators:
            self.assertEqual(app._takefocus_allowed(button._w), 0)

    def test_focus_gate_rejects_inactive_footer_controls(self):
        self.app.show_page('APN и MMS')
        self.settle()
        active = self.app.apn_copy_button
        inactive = self.app.download_button
        self.assertTrue(active.winfo_viewable())
        self.assertTrue(self.app._takefocus_allowed(active._w))
        self.assertEqual(self.app._takefocus_allowed(inactive._w), 0)
        self.assertTrue(self.app._takefocus_allowed(self.app.status_refresh._w))

    @unittest.skipIf(sys.platform in ('darwin', 'win32'),
                     'window system does not expose keyboard focus to off-screen test windows')
    def test_focus_leaves_an_outgoing_footer_for_navigation(self):
        self.app.show_page('RESET')
        self.settle()
        button = self.app.actions['RESET'][2]
        button.focus_set()
        self.root.update()
        self.assertEqual(self.root.focus_get(), button)
        self.app.show_page('Настройки')
        self.settle()
        self.assertEqual(self.root.focus_get(), self.app.nav['Настройки'])

    def test_confirmation_hides_and_restores_the_footer_panel(self):
        self.app.show_page('Управление кешем')
        self.settle()
        footer = self.app._footer_for('Управление кешем')
        body = self.app.page_bodies['Управление кешем']
        before = body.winfo_height()
        replies = []
        self.app.confirm_inline('Удалить комплект кеша', 'Проверка', 'План', replies.append)
        self.settle()
        self.assertIsNotNone(self.app.confirm_overlay)
        self.assertFalse(bool(footer.winfo_manager()))
        self.assertGreater(body.winfo_height(), before)
        x = footer.winfo_rootx() + footer.winfo_width() // 2
        y = footer.winfo_rooty() + footer.winfo_height() // 2
        hit = self.root.winfo_containing(x, y)
        self.assertFalse(hit is not None and self.app._inside_widget(hit, footer))
        finish = self.app.pending_confirm
        finish(False)
        finish(False)
        self.settle()
        self.assertEqual(replies, [False])
        self.assertIsNone(self.app.pending_confirm)
        self.assertTrue(bool(footer.winfo_manager()))
        self.assertEqual(footer.winfo_rooty() - (body.winfo_rooty() + body.winfo_height()), 8)
        self.assertEqual(body.winfo_height(), before)

    def test_progress_display_follows_the_window_interpreter(self):
        self.app.show_page('Загрузка пакетов')
        self.settle()
        self.app.progress_text.set('Проверка отображения прогресса')
        self.settle()
        self.assertIn('Проверка', str(self.app.progress_label.cget('text')))

    def test_progress_text_change_grows_the_footer_panel(self):
        self.app.show_page('Загрузка пакетов')
        self.settle()
        footer = self.app._footer_for('Загрузка пакетов')
        body = self.app.page_bodies['Загрузка пакетов']
        before = footer.winfo_height()
        self.app.progress_text.set('Очень длинный текст состояния загрузки ' * 12)
        self.settle()
        self.root.update_idletasks()
        self.assertGreater(footer.winfo_height(), before)
        self.assertLessEqual(footer.winfo_height(), 220, footer.winfo_geometry())
        self.assertEqual(footer.winfo_rooty() - (body.winfo_rooty() + body.winfo_height()), 8,
                         (footer.winfo_geometry(), body.winfo_geometry(),
                          self.app.deck.winfo_geometry()))
        grown = footer.winfo_height()
        # The page is inactive here; its panel must still follow its content so
        # the next activation shows the full text.
        self.app.show_page('Настройки')
        self.settle()
        self.app.progress_text.set('Ещё более длинный текст состояния ' * 16)
        self.settle()
        self.root.update_idletasks()
        self.assertGreaterEqual(footer.winfo_height(), grown)
        self.assertLessEqual(footer.winfo_height(), 220, footer.winfo_geometry())
        self.assertEqual(footer.winfo_rooty() - (body.winfo_rooty() + body.winfo_height()), 8,
                         (footer.winfo_geometry(), body.winfo_geometry(),
                          self.app.deck.winfo_geometry()))

    def test_focus_reveal_scrolls_in_both_directions_after_scrolling(self):
        import types
        class FakeCanvas:
            def __init__(self, first, last):
                self.first = first; self.last = last; self.moved = []
            def yview(self):
                return (self.first, self.last)
            def yview_moveto(self, value):
                span = self.last - self.first
                self.moved.append(value)
                self.first = max(0.0, min(1.0, value))
                self.last = min(1.0, self.first + span)
            def winfo_height(self):
                return 400
            def winfo_exists(self):
                return True
        class FakeHost:
            def __init__(self):
                self.master = None
            def winfo_rooty(self):
                return 100
            def winfo_height(self):
                return 1000
            def winfo_reqheight(self):
                return 1000
            def winfo_exists(self):
                return True
        def interval(first, last):
            height = 1000
            return first * height, last * height
        def check(widget_interval, canvas, want_full):
            top, bottom = widget_interval
            visible_top, visible_bottom = interval(canvas.first,
                                                   canvas.first + (canvas.last - canvas.first))
            if want_full:
                self.assertGreaterEqual(top, visible_top)
                self.assertLessEqual(bottom, visible_bottom)
        original_shell_of = self.app._shell_of
        original_hosts = self.app.page_hosts
        original_canvases = self.app.page_canvases
        try:
            host = FakeHost()
            widget = types.SimpleNamespace(master=host, winfo_rooty=lambda: 700,
                                           winfo_height=lambda: 30, winfo_exists=lambda: True)
            canvas = FakeCanvas(0.0, 0.4)
            self.app._shell_of = lambda w: self.app._active_shell
            self.app.page_hosts = {'Test': host}
            self.app.page_canvases = {'Test': canvas}
            self.app._on_focus_reveal(types.SimpleNamespace(widget=widget))
            self.assertTrue(canvas.moved)
            check((600, 630), canvas, True)
            canvas = FakeCanvas(0.6, 1.0)
            self.app.page_canvases = {'Test': canvas}
            widget = types.SimpleNamespace(master=host, winfo_rooty=lambda: 200,
                                           winfo_height=lambda: 30, winfo_exists=lambda: True)
            self.app._on_focus_reveal(types.SimpleNamespace(widget=widget))
            self.assertTrue(canvas.moved)
            check((100, 130), canvas, True)
        finally:
            self.app._shell_of = original_shell_of
            self.app.page_hosts = original_hosts
            self.app.page_canvases = original_canvases

    def test_activity_stripe_is_removed(self):
        self.assertFalse(hasattr(self.app, 'activity_track'))
        self.assertFalse(hasattr(self.app, 'activity_segment'))

    def test_cache_refresh_does_not_reset_an_active_operation(self):
        a = self.app
        a.busy = True
        a.mode = 'check'
        a.autoload = True
        try:
            a.set_operation_state('running', 'Активная операция')
            a.show_page('Управление кешем')
            self.settle()
            self.assertEqual(a.operation_state, 'running')
            self.assertIn('Активная операция', a.status.get())
            self.assertTrue(getattr(a, 'cache_inventory_pending', False))
            a._refresh_cache_after_switch()
            self.settle()
            self.assertEqual(a.operation_state, 'running')
            self.assertIn('Активная операция', a.status.get())
            self.assertTrue(getattr(a, 'cache_inventory_pending', False))
        finally:
            a.busy = False
            a.mode = ''
            a.autoload = False
            a.cache_inventory_pending = False

    def test_secondary_controls_stay_inside_at_limited_width(self):
        groups = (
            ('Управление кешем', (self.app.delete_cache_button, self.app.clear_cache_button)),
            ('APN и MMS', (self.app.apn_copy_button,)),
            ('Загрузка пакетов', (self.app.cancel_button, self.app.download_button)),
        )
        self.root.minsize(600, 500)
        self.root.geometry('1000x640')
        for page, widgets in groups:
            self.app.show_page(page)
            self.settle()
            for widget in widgets:
                self.assertTrue(inside(widget, self.root), str(widget))

    def test_progress_bar_does_not_displace_controls(self):
        self.root.minsize(600, 500)
        self.root.geometry('1000x640')
        self.app.show_page('Загрузка пакетов')
        self.settle()
        slot=self.app.progress_slot
        self.assertTrue(slot.winfo_ismapped())
        self.assertGreaterEqual(slot.winfo_rootx(),self.root.winfo_rootx())
        self.assertLessEqual(slot.winfo_rootx()+slot.winfo_width(),
                             self.root.winfo_rootx()+self.root.winfo_width())
        release = threading.Event()
        self.app.start('Загрузка пакетов', lambda: release.wait(3), mode='download')
        try:
            deadline = time.monotonic() + 3
            while not self.app.progress.winfo_ismapped() and time.monotonic() < deadline:
                self.settle()
            self.assertTrue(self.app.progress.winfo_ismapped())
            self.assertTrue(inside(self.app.progress, self.root))
            self.assertTrue(inside(self.app.cancel_button, self.root))
            self.assertTrue(inside(self.app.download_button, self.root))
        finally:
            release.set()
            deadline = time.monotonic() + 3
            while self.app.busy and time.monotonic() < deadline:
                self.settle()
        self.assertFalse(self.app.progress.winfo_ismapped())

    def test_offscreen_host_width_retry_is_bounded(self):
        # Tk 8.6 may leave an off-screen window item at its old allocated
        # width. The finishing pass must stop retrying and still record the
        # layout instead of rescheduling forever inside the event loop.
        self.app.show_page('Журнал операций')
        self.settle()
        page=self.app.current_page
        host=self.app.page_host
        host.winfo_width=lambda:1
        self.app._height_retries.clear()
        self.app._layout_applied.pop(page,None)
        self.app._apply_canvas_scroll(self.app.host_canvas,host,
                                      self.app.page_host_window)
        deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            # One event per iteration keeps a regressed retry chain from
            # blocking the deadline check inside root.update().
            self.root.tk.dooneevent(_tkinter.ALL_EVENTS|_tkinter.DONT_WAIT)
            if self.app._layout_applied.get(page) and not self.app._height_jobs:
                break
        self.assertIn(page,self.app._layout_applied)
        self.assertFalse(self.app._height_jobs)
        self.assertFalse(self.app._height_retries)

    def test_journal_page_uses_the_free_space(self):
        self.app.show_page('Журнал операций')
        self.settle()
        # The journal fills the page below its tools; the tools height is
        # font-dependent, so allow the wider platform fonts their space.
        tools=self.app.log_folder_button.master
        state=(self.app.log_text.winfo_height(),
               self.app.host_canvas.winfo_height()-160,
               tools.winfo_height(),tools.winfo_reqheight(),
               [(str(b.cget('text')),b.winfo_reqwidth(),b.winfo_reqheight(),
                 b.grid_info().get('row'),b.grid_info().get('columnspan'))
                for b in tools.grid_slaves()])
        self.assertGreaterEqual(self.app.log_text.winfo_height(),
                                self.app.host_canvas.winfo_height() - 160,state)

    def sidebar_texts(self):
        def walk(widget):
            yield widget
            for child in widget.winfo_children():
                yield from walk(child)
        texts = []
        for widget in walk(self.app.sidebar):
            try:
                texts.append(str(widget.cget('text')))
            except tk.TclError:
                continue
        return texts

    def test_sidebar_keeps_the_version_out_of_the_brand_block(self):
        texts = self.sidebar_texts()
        self.assertIn('CarrierSelector', texts)
        self.assertFalse([text for text in texts if '7.0.0' in text], texts)
        self.assertIn('GitHub ↗', texts)

    def test_navigation_buttons_share_one_geometry(self):
        for size in ('1024x640', '1220x700'):
            self.root.geometry(size)
            self.settle()
            geometry = {(button.winfo_width(), button.winfo_height())
                        for button in self.app.nav.values()}
            self.assertEqual(len(geometry), 1, (size, geometry))
            width, height = next(iter(geometry))
            self.assertGreater(width, 60)
            self.assertGreater(height, 20)

    def test_mouse_click_releases_the_keyboard_focus_ring(self):
        # The native focus ring must not linger after a mouse-driven page
        # switch; the blue active fill alone marks the current page.
        self.root.focus_force()
        self.root.update()
        button = self.app.nav['Настройки']
        button.focus_set()
        self.settle()
        if self.root.focus_get() is not button:
            self.skipTest('window system does not expose keyboard focus')
        button.event_generate('<Button-1>')
        self.settle()
        self.assertIsNot(self.root.focus_get(), button)

    def test_pinned_action_cards_keep_a_background_gap(self):
        fonts = sorted({11, self.app.max_font})
        for theme in ('light', 'dark'):
            for font in fonts:
                self.app.theme.set(theme)
                self.use_font(font)
                for size in ('1024x640', '1220x700'):
                    self.root.geometry(size)
                    self.settle()
                    heights = {}
                    for page in FOOTER_PAGES:
                        self.app.show_page(page)
                        self.settle()
                        footer = self.app._footer_for(page)
                        body = self.app.page_bodies[page]
                        self.assertTrue(footer.winfo_ismapped(), (theme, font, size, page))
                        self.assertEqual(footer.winfo_rooty()
                                         - (body.winfo_rooty() + body.winfo_height()), 8,
                                         (theme, font, size, page))
                        self.assertEqual(footer.winfo_rooty() + footer.winfo_height(),
                                         self.app.deck.winfo_rooty() + self.app.deck.winfo_height(),
                                         (theme, font, size, page))
                        # The bottom panel lives only in the right work area.
                        self.assertGreaterEqual(footer.winfo_rootx(),
                                                self.app.deck.winfo_rootx(),
                                                (theme, font, size, page))
                        heights[page] = footer.winfo_height()
                    self.assertGreater(heights['Пакеты'], heights['RESET'], (theme, font, size))
                    if font == 11:
                        # The package body is shorter by exactly the difference
                        # between its bottom panel and another page's panel.
                        package_body = self.app.page_bodies['Пакеты'].winfo_height()
                        ordinary_body = self.app.page_bodies['RESET'].winfo_height()
                        self.assertEqual(package_body, ordinary_body
                                         - (heights['Пакеты'] - heights['RESET']), (theme, size))
                    for page in ALL_PAGES:
                        if page in FOOTER_PAGES:
                            continue
                        self.app.show_page(page)
                        self.settle()
                        self.assertIsNone(self.app._footer_for(page), page)
                        self.assertEqual(self.app.page_bodies[page].winfo_height(),
                                         self.app.deck.winfo_height(), (theme, font, size, page))

    def test_primary_actions_sit_at_the_right_edge(self):
        for size in ('1024x640', '1220x700'):
            self.root.geometry(size)
            self.settle()
            cases = (('Пакеты', self.app.bind_button),
                     ('RESET', self.app.actions['RESET'][2]),
                     ('Загрузка пакетов', self.app.download_button),
                     ('Управление кешем', self.app.clear_cache_button),
                     ('APN и MMS', self.app.apn_copy_button))
            for page, button in cases:
                self.app.show_page(page)
                self.settle()
                host = (self.app.package_footer if page == 'Пакеты'
                        else self.app.page_footer_frames[page])
                offset = (host.winfo_rootx() + host.winfo_width()
                          - button.winfo_rootx() - button.winfo_width())
                self.assertGreaterEqual(offset, 0, (size, page, offset))
                self.assertLessEqual(offset, 18, (size, page, offset))

    def test_settings_apply_button_is_right_aligned(self):
        self.app.show_page('Настройки')
        self.settle()
        button = None
        for widget in self.app.pages['Настройки'].winfo_children():
            for child in widget.winfo_children():
                if child.winfo_class() == 'TButton' and child.cget('text') == 'Применить и сохранить':
                    button = child
        self.assertIsNotNone(button)
        page_right = (self.app.host_canvas.winfo_rootx()
                      + self.app.host_canvas.winfo_width())
        offset = page_right - button.winfo_rootx() - button.winfo_width()
        self.assertGreaterEqual(offset, 0)
        self.assertLessEqual(offset, 18)

    def test_cache_footer_hint_is_not_clipped(self):
        for size in ('1024x640', '1220x700'):
            self.root.geometry(size)
            self.settle()
            self.app.show_page('Управление кешем')
            self.settle()
            tip = self.app._cache_tip
            self.assertTrue(tip.winfo_ismapped(), size)
            text = str(tip.cget('text'))
            wrap = int(float(tip.cget('wraplength') or 0))
            need = nametofont('TkDefaultFont').measure(text)
            if wrap > 0:
                need = min(need, wrap)
            self.assertGreaterEqual(tip.winfo_width() + 1, need, (size, tip.winfo_width(), need))
            for button in (self.app.delete_cache_button, self.app.clear_cache_button):
                separated = (tip.winfo_rootx() + tip.winfo_width() <= button.winfo_rootx()
                             or button.winfo_rootx() + button.winfo_width() <= tip.winfo_rootx()
                             or tip.winfo_rooty() + tip.winfo_height() <= button.winfo_rooty()
                             or button.winfo_rooty() + button.winfo_height() <= tip.winfo_rooty())
                self.assertTrue(separated, (size, str(button)))

    def test_cache_table_uses_its_own_scrollbar_before_clipping(self):
        self.root.geometry('1024x640')
        self.settle()
        self.app.show_page('Управление кешем')
        self.settle()
        tree = self.app.cache_tree
        first, last = tree.xview()
        if last - first < 0.999:
            self.assertTrue(self.app.cache_hscroll.winfo_ismapped())
            tree.xview_moveto(1.0)
            self.settle()
            self.assertAlmostEqual(tree.xview()[1], 1.0, places=2)
            tree.xview_moveto(0.0)
        self.assertFalse(self.app.host_hscroll.winfo_ismapped())

    def test_filter_panel_and_stat_cards_reflow(self):
        self.use_font(11)
        self.root.minsize(600, 500)
        self.root.geometry('1000x640')
        self.settle()
        self.app.show_page('Пакеты')
        self.settle()
        slot_frame = self.app.slot_buttons['SIM 1'].master
        # How many rows the narrow viewport needs depends on the platform
        # font; no control may leave the page in either case.
        canvas_right = self.app.host_canvas.winfo_rootx() + self.app.host_canvas.winfo_width()
        for widget in (*self.app.plan_boxes.values(), self.app.bind_button):
            self.assertTrue(inside(widget, self.app.deck), str(widget))
        self.app.show_page('Загрузка пакетов')
        self.settle()
        for card in self.app.count_cards:
            self.assertTrue(card.winfo_ismapped(), str(card))
            self.assertGreaterEqual(card.winfo_rootx(), self.app.host_canvas.winfo_rootx())
            self.assertLessEqual(card.winfo_rootx() + card.winfo_width(), canvas_right + 1,
                                 str(card))
        self.root.geometry('1220x700')
        self.settle()
        self.app.show_page('Пакеты')
        self.settle()
        # The exact row depends on the platform font; the gate is that the
        # controls stay inside the viewport and the page never scrolls.
        for widget in (*self.app.plan_boxes.values(), self.app.bind_button):
            self.assertTrue(inside(widget, self.app.deck), str(widget))
        self.app.show_page('Загрузка пакетов')
        self.settle()
        right = self.app.host_canvas.winfo_rootx() + self.app.host_canvas.winfo_width()
        for card in self.app.count_cards:
            self.assertTrue(card.winfo_ismapped(), str(card))
            self.assertLessEqual(card.winfo_rootx() + card.winfo_width(), right + 1, str(card))
        self.assertFalse(self.app.host_hscroll.winfo_ismapped())

    def test_journal_tools_reflow_without_clipping(self):
        self.use_font(11)
        self.root.minsize(600, 500)
        self.root.geometry('1000x640')
        self.settle()
        self.app.show_page('Журнал операций')
        self.settle()
        # Whether the tools fit one row depends on the platform font; the
        # requirement is that no control is clipped or pushed outside.
        for button in (self.app.log_folder_button,
                       *self.app.log_folder_button.master.grid_slaves()):
            self.assertTrue(inside(button, self.app.host_canvas), str(button))
        self.assertFalse(self.app.host_hscroll.winfo_ismapped())
        self.root.geometry('1440x900')
        self.settle()
        for button in (self.app.log_folder_button,
                       *self.app.log_folder_button.master.grid_slaves()):
            self.assertTrue(inside(button, self.app.host_canvas), str(button))

    def test_pages_fit_the_minimum_width_without_page_scroll(self):
        self.use_font(11)
        self.root.minsize(600, 500)
        self.root.geometry('1024x640')
        self.settle()
        for page in ALL_PAGES:
            self.app.show_page(page)
            self.settle()
            canvas=self.app.host_canvas
            if self.app.host_hscroll.winfo_ismapped():
                self.fail((page,canvas.winfo_width(),self.app.page_host.winfo_reqwidth(),
                           canvas.cget('scrollregion'),canvas.xview(),
                           widest_descendants(self.app.page_host)))
        self.app.font_size.set(18)
        self.app.configure_style()
        self.settle(font_change=True)
        width,height=self.root.minsize()
        self.root.geometry(f'{width}x{height}')
        self.settle()
        self.app.show_page('Настройки')
        self.settle()
        self.assertFalse(self.app.host_hscroll.winfo_ismapped(), 'Настройки 18 pt')
        for widget in self._descendants(self.app.pages['Настройки']):
            if widget.winfo_ismapped():
                self.assertTrue(inside(widget, self.app.host_canvas),
                                (str(widget), widget.winfo_class(),
                                 widget.winfo_rootx(), widget.winfo_rooty(),
                                 widget.winfo_width(), widget.winfo_height(),
                                 self.app.host_canvas.winfo_rootx(),
                                 self.app.host_canvas.winfo_rooty(),
                                 self.app.host_canvas.winfo_width(),
                                 self.app.host_canvas.winfo_height(),
                                 widest_descendants(self.app.page_host),
                                 [(b.winfo_reqwidth(),b.grid_info().get('row'),
                                   b.grid_info().get('columnspan'))
                                  for b in getattr(self.app,'theme_buttons',{}).values()]))
            self.assertLessEqual(self.app.page_host.winfo_reqwidth(),
                                 self.app.host_canvas.winfo_width() + 1, page)

    def test_default_font_pages_fit_the_startup_window(self):
        # A fresh installation starts at 11 pt and every one of the eight
        # pages must be reachable without a page scrollbar at the minimum
        # window size.
        self.assertEqual(self.app.font_size.get(), 11)
        width, height = self.root.minsize()
        self.root.geometry(f'{width}x{height}')
        self.settle()
        for page in ALL_PAGES:
            self.app.show_page(page)
            self.settle()
            self.assertEqual(self.app.current_page, page)
            self.assertIs(self.app._active_shell, self.app.shells[page], page)
            canvas=self.app.host_canvas
            if self.app.host_hscroll.winfo_ismapped():
                self.fail((page,canvas.winfo_width(),self.app.page_host.winfo_reqwidth(),
                           canvas.cget('scrollregion'),canvas.xview(),
                           widest_descendants(self.app.page_host)))

    def test_download_status_wraps_instead_of_clipping(self):
        self.use_font(16)
        width, height = self.root.minsize()
        self.root.geometry(f'{width}x{height}')
        self.settle()
        self.app.show_page('Загрузка пакетов')
        self.settle()
        release = threading.Event()
        self.app.start('Загрузка пакетов', lambda: release.wait(5), mode='download')
        try:
            deadline = time.monotonic() + 3
            while not self.app.progress.winfo_ismapped() and time.monotonic() < deadline:
                self.settle()
            self.app.cancel_download()
            self.settle()
            label = self.app.progress_label
            text = str(self.app.progress_text.get())
            wrap = int(float(label.cget('wraplength') or 0))
            self.assertGreater(wrap, 0)
            need = min(nametofont('TkDefaultFont').measure(text), wrap)
            self.assertGreaterEqual(label.winfo_width() + 1, need)
            self.assertGreaterEqual(label.winfo_height() + 1, label.winfo_reqheight())
            footer = self.app.page_footer_frames['Загрузка пакетов']
            # Three reflow rows are needed when the platform font makes
            # the controls wider than the footer at 16 pt.
            self.assertLessEqual(footer.winfo_height(), 220)
            for widget in (self.app.cancel_button, self.app.download_button):
                self.assertTrue(inside(widget, self.root), (str(widget), widget.winfo_rootx(),
                                widget.winfo_rooty(), widget.winfo_width(), widget.winfo_height(),
                                self.root.winfo_width(), self.root.winfo_height()))
        finally:
            release.set()
            deadline = time.monotonic() + 3
            while self.app.busy and time.monotonic() < deadline:
                self.settle()

    def test_apn_operator_grid_reflows_at_large_fonts(self):
        fixture = (
            "Ростелеком Мобайл — RT\n  Сотовые данные: internet.rt.ru\n  MMS: mms.rt.ru\n\n"
            "Газпромбанк Мобайл Премиум — GPB\n  Сотовые данные: internet.gpb.ru\n  MMS: mms.gpb.ru\n\n"
            "Беларусь — МТС\n  Сотовые данные: internet.mts.by\n  MMS: mms.mts.by\n"
        )
        core = FakeCore()
        core.APN_HELP_RU = fixture
        root = tk.Tk()
        self.addCleanup(root.destroy)
        app = Window(root, Engine(core), autoload=False)
        app.set_view(app.engine.refresh())
        app.font_size.set(18)
        app.configure_style()
        def settle(font_change=False):
            # The extended limit applies only to font changes; an ordinary
            # page switch keeps the five-second limit.
            limit=(9.0 if (font_change and sys.platform=='darwin'
                            and platform.machine()=='x86_64'
                            and str(root.tk.call('tk','windowingsystem'))=='aqua')
                   else 5.0)
            deadline=time.monotonic()+limit
            while time.monotonic()<deadline:
                for _ in range(400):
                    if not root.tk.dooneevent(_tkinter.IDLE_EVENTS | _tkinter.DONT_WAIT):
                        break
                for _ in range(25):
                    if not root.tk.dooneevent(_tkinter.ALL_EVENTS | _tkinter.DONT_WAIT):
                        break
                pending=(app._page_scroll_job is not None
                         or app._page_scroll_correction is not None
                         or app._page_scroll_running
                         or bool(app._height_jobs)
                         or bool(app._scrollbar_jobs)
                         or app._panel_job is not None
                         or bool(app._panel_dirty))
                if not pending:return
                time.sleep(0.005)
            self.fail('APN layout did not settle')
        width, height = root.minsize()
        root.geometry(f'{width}x{height}')
        root.update();settle(font_change=True)
        app.show_page('APN и MMS')
        root.update();settle()
        buttons = getattr(app, 'apn_operator_buttons', {})
        self.assertTrue(buttons, 'structured APN fixture produced no operator buttons')
        # One or two operator buttons per row is a font-dependent choice; the
        # page may scroll vertically, but no button may overflow horizontally.
        left=app.host_canvas.winfo_rootx(); right=left+app.host_canvas.winfo_width()
        for button in buttons.values():
            self.assertTrue(button.winfo_ismapped(), str(button))
            self.assertGreaterEqual(button.winfo_rootx(), left, str(button))
            self.assertLessEqual(button.winfo_rootx()+button.winfo_width(), right+1,
                                 (str(button),
                                  app._fit_signature.get('APN и MMS'),
                                  app._layout_applied.get('APN и MMS'),
                                  app.host_canvas.itemcget(app.page_host_window,'width'),
                                  app.page_host.winfo_reqwidth()))
        self.assertFalse(app.host_hscroll.winfo_ismapped())

    def test_apn_measurements_follow_the_applied_font(self):
        # A font picked in Settings is applied only by "Применить и
        # сохранить"; measurements cached under the pending number would be
        # reused after the real font arrives.
        font = nametofont('TkDefaultFont', root=self.root)
        original = font.actual('size')
        try:
            font.configure(size=11)
            self.assertEqual(applied_font_size(font, 18), 11)
            font.configure(size=18)
            self.assertEqual(applied_font_size(font, 8), 18)
        finally:
            font.configure(size=original)

    def test_status_fit_idle_callback_is_cancelled_on_stop(self):
        self.app.status.set('Длинный статус для проверки отложенного выравнивания')
        self.assertIsNotNone(getattr(self.app, '_status_fit_job', None))
        self.app.stop_timers()
        self.assertIsNone(getattr(self.app, '_status_fit_job', None))

    def test_search_layout_never_overlaps_grid_cells(self):
        # The first fit runs before the page has a width and can choose
        # stack3; Tk keeps an omitted grid option, so a later mode must not
        # leave a columnspan that overlaps the neighbouring control. The
        # final mode depends on the host width, so assert the invariant, not
        # one particular row/column pair.
        self.settle()
        widgets = list(self._descendants(self.app.pages['Пакеты']))
        entries = [widget for widget in widgets
                   if isinstance(widget, ttk.Entry)
                   and str(widget.cget('textvariable')) == str(self.app.query)]
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        siblings = entry.master.winfo_children()
        buttons = [widget for widget in siblings
                   if isinstance(widget, ttk.Button)
                   and str(widget.cget('text')) == 'Очистить']
        labels = [widget for widget in siblings
                  if isinstance(widget, ttk.Label)
                  and 'Поиск пакетов' in str(widget.cget('text'))]
        self.assertEqual(len(buttons), 1)
        self.assertEqual(len(labels), 1)
        cells = {}
        for name, widget in (('label', labels[0]), ('entry', entry),
                             ('clear', buttons[0])):
            info = widget.grid_info()
            row = int(info['row'])
            column = int(info['column'])
            span = int(info.get('columnspan', 1))
            occupied = {(row, column + offset) for offset in range(span)}
            for other, other_cells in cells.items():
                self.assertFalse(
                    occupied & other_cells,
                    f'{name} {sorted(occupied)} overlaps {other} '
                    f'{sorted(other_cells)}')
            cells[name] = occupied

    def test_cache_table_hides_its_scrollbar_when_columns_fit(self):
        self.use_font(11)
        self.root.geometry('1440x900')
        self.settle()
        self.app.show_page('Управление кешем')
        self.settle()
        tree = self.app.cache_tree
        columns = ('model', 'board', 'ios', 'build', 'disk', 'total', 'status')
        heading = self.app._heading_font_owner
        need = sum(min(380, max(70, heading.measure(str(tree.heading(c, 'text'))) + 26))
                   for c in columns)
        first, last = tree.xview()
        if need <= tree.winfo_width() - 20:
            self.assertGreaterEqual(last - first, 0.999)
            self.assertFalse(self.app.cache_hscroll.winfo_ismapped())
        else:
            # Wider platform fonts make full headings genuinely not fit; the
            # table must then expose its own scrollbar instead of hiding data.
            self.assertTrue(self.app.cache_hscroll.winfo_ismapped())
            tree.xview_moveto(1.0)
            self.settle()
            self.assertGreaterEqual(tree.xview()[1], 0.99)
            tree.xview_moveto(0.0)

    def test_catalog_table_scroll_matches_need(self):
        self.use_font(18)
        width, height = self.root.minsize()
        self.root.geometry(f'{width}x{height}')
        self.settle()
        self.app.show_page('Пакеты')
        self.settle()
        tree = self.app.tree
        columns = ('identifier', 'region', 'version')
        for column in columns:
            self.assertTrue(str(tree.heading(column, 'text')).strip())
        self.assertTrue(tree.get_children())
        for iid in tree.get_children():
            values = tree.item(iid, 'values')
            self.assertEqual(len(values), 5)
            for index in (1, 2, 3):  # region, identifier, version are displayed
                self.assertTrue(str(values[index]).strip())
        hs = [w for w in self.app.catalog_viewport.winfo_children()
              if w.winfo_class() == 'TScrollbar' and str(w.cget('orient')) == 'horizontal']
        self.assertEqual(len(hs), 1)
        total = sum(int(tree.column(c, 'width')) for c in columns) + int(tree.column('#0', 'width'))
        first, last = tree.xview()
        if total <= tree.winfo_width():
            self.assertEqual((first, last), (0.0, 1.0))
            self.assertFalse(hs[0].winfo_ismapped(), 'scrollbar shown although columns fit')
        else:
            self.assertTrue(hs[0].winfo_ismapped(), 'columns overflow without a scrollbar')
            tree.xview_moveto(1.0)
            self.settle()
            self.assertGreaterEqual(tree.xview()[1], 0.99)
            tree.xview_moveto(0.0)
        width = self.app.host_canvas.winfo_width()
        wide = [(str(w), w.winfo_reqwidth()) for w in self._descendants(self.app.page_host)
                if w.winfo_reqwidth() > width + 1]
        self.assertFalse(self.app.host_hscroll.winfo_ismapped(),
                         (width, self.app.page_host.winfo_reqwidth(), wide[:8]))

    def test_journal_keeps_reading_line_across_font_change(self):
        self.app.show_page('Журнал операций')
        self.settle()
        for index in range(80):
            self.app.log.append(self.app.timestamp(
                f'запись {index} · ' + ('длинная строка ' * (1 + index % 4))))
        self.app.update_log()
        self.settle()
        widgets = [self.app.log_text, self.app.live_log]
        for page in widgets:
            page._cs_follow = False
            page._cs_scrolling = False
        self.app.log_text.yview_moveto(0.5)
        self.app.live_log.yview_moveto(0.5)
        self.settle()
        before = {}
        for page in widgets:
            before[page] = page.index('@0,0')
        self.app.font_size.set(18)
        self.app.configure_style()
        self.settle(font_change=True)
        for page in widgets:
            # Re-wrapping may move the display line boundary by a character,
            # so verify the saved character is actually rendered on screen:
            # inside the viewport and not above it.
            first = page.index('@0,0')
            anchor = before[page]
            self.assertTrue(page.compare(first, '<=', anchor), str(page))
            self.assertIsNotNone(page.bbox(anchor), (str(page), first, anchor))
        self.app.font_size.set(11)
        self.app.configure_style()
        self.settle(font_change=True)

    def test_confirmation_dialogs_keep_cancel_reachable_at_large_font(self):
        self.use_font(18)
        width, height = self.root.minsize()
        self.root.geometry(f'{width}x{height}')
        self.settle()

        def walk(widget):
            yield widget
            for child in widget.winfo_children():
                yield from walk(child)

        def check(action):
            answers = []
            self.app.confirm_inline(action, 'Подтвердите действие. ' + 'длинное предупреждение ' * 20,
                                    'SIM 1: подробности проверки\n' * 6, answers.append)
            self.settle()
            frame = self.app.confirm_frame
            self.assertIsNotNone(frame, action)
            buttons = [w for w in walk(frame) if w.winfo_class() == 'TButton']
            cancel = next((b for b in buttons if str(b.cget('text')) == 'Отмена'), None)
            confirm = next((b for b in buttons if str(b.cget('text')) == action), None)
            self.assertIsNotNone(cancel, action)
            self.assertIsNotNone(confirm, action)
            for button in (cancel, confirm):
                self.assertTrue(button.winfo_ismapped(), (action, str(button)))
                self.assertTrue(inside(button, self.root), (action, str(button),
                                button.winfo_rootx(), button.winfo_rooty(),
                                button.winfo_width(), button.winfo_height(),
                                self.root.winfo_width(), self.root.winfo_height()))
            # Escape delivery depends on the window manager and is covered by
            # the focused-window test; invoking the visible button proves the
            # cancel control is reachable at this font size.
            cancel.invoke()
            self.settle()
            self.assertEqual(answers, [False], action)
            self.assertIsNone(self.app.confirm_frame, action)

        for action in ('Привязать пакеты', 'Обновить привязки', 'Откатить обновление',
                       'Сброс привязок', 'Удалить комплект кеша', 'Очистить кэш пакетов'):
            check(action)

    def test_large_fonts_keep_controls_visible(self):
        self.use_font(16)
        width, height = self.root.minsize()
        # The minimum is capped by the real screen; the visible-controls
        # checks below are the gate, not a macOS-specific pixel count.
        self.assertGreaterEqual(width, 900)
        self.assertGreaterEqual(height, min(700, self.root.winfo_screenheight() - 100))
        self.root.geometry(f'{width}x{height}')
        self.settle()
        for page in FOOTER_PAGES:
            self.app.show_page(page)
            self.settle()
            footer = (self.app.package_footer if page == 'Пакеты'
                      else self.app.page_footer_frames[page])
            self.assertTrue(footer.winfo_ismapped(), page)
            self.assertLessEqual(footer.winfo_height(), 220, page)
            self.assertTrue(inside(footer, self.root), page)
        for page in ALL_PAGES:
            self.app.show_page(page)
            self.settle()
            canvas=self.app.host_canvas
            if self.app.host_hscroll.winfo_ismapped():
                self.fail((page,canvas.winfo_width(),self.app.page_host.winfo_reqwidth(),
                           canvas.cget('scrollregion'),canvas.xview(),
                           widest_descendants(self.app.page_host)))
        self.app.font_size.set(18)
        self.app.configure_style()
        self.settle(font_change=True)
        width,height=self.root.minsize()
        self.root.geometry(f'{width}x{height}')
        self.settle()
        self.app.show_page('Настройки')
        self.settle()
        self.assertFalse(self.app.host_hscroll.winfo_ismapped(), 'Настройки 18 pt')
        for widget in self._descendants(self.app.pages['Настройки']):
            if widget.winfo_ismapped():
                self.assertTrue(inside(widget, self.app.host_canvas),
                                (str(widget), widget.winfo_class(),
                                 widget.winfo_rootx(), widget.winfo_rooty(),
                                 widget.winfo_width(), widget.winfo_height(),
                                 self.app.host_canvas.winfo_rootx(),
                                 self.app.host_canvas.winfo_rooty(),
                                 self.app.host_canvas.winfo_width(),
                                 self.app.host_canvas.winfo_height(),
                                 widest_descendants(self.app.page_host)))


if __name__ == '__main__':
    unittest.main()
