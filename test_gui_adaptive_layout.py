"""Adaptive geometry: work areas shrink while pinned controls stay visible."""
import _tkinter
import threading
import time
import tkinter as tk
import unittest
from tkinter.font import nametofont
from gui_app import Window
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

    def settle(self):
        # The application keeps self-rescheduling timers (activity animation,
        # worker drain). On a slow X server an unbounded update() can keep
        # dispatching newly due callbacks without returning, so drain a
        # bounded number of ready events instead.
        for _ in range(400):
            if not self.root.tk.dooneevent(_tkinter.IDLE_EVENTS | _tkinter.DONT_WAIT):
                break
        for _ in range(25):
            if not self.root.tk.dooneevent(_tkinter.ALL_EVENTS | _tkinter.DONT_WAIT):
                break
        time.sleep(0.02)
        for _ in range(100):
            if not self.root.tk.dooneevent(_tkinter.IDLE_EVENTS | _tkinter.DONT_WAIT):
                break

    def use_font(self, size):
        # The saved default font is not fixed, so geometry thresholds must
        # pin the scale they were measured at.
        self.app.font_size.set(size)
        self.app.configure_style()
        self.settle()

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
            self.assertLessEqual(frame.winfo_height(), 90, page)
            self.assertTrue(inside(self.action_widget(page), self.root), page)
            self.assertGreater(self.app.host_canvas.winfo_height(), 300, page)

    def test_package_plan_is_one_compact_panel(self):
        self.app.show_page('Пакеты')
        self.settle()
        self.assertLessEqual(self.app.package_footer.winfo_height(), 150)
        for widget in (*self.app.plan_boxes.values(), self.app.bind_button, *self.app.footer_buttons):
            self.assertTrue(inside(widget, self.root), str(widget))
        self.assertGreaterEqual(self.app.host_canvas.winfo_height(), 520)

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

    def test_only_the_active_page_packs_its_action_bar(self):
        for active in PAGES:
            self.app.show_page(active)
            self.settle()
            for page, frame in self.app.page_footer_frames.items():
                self.assertEqual(bool(frame.winfo_ismapped()), page == active, (active, page))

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

    def test_journal_page_uses_the_free_space(self):
        self.app.show_page('Журнал операций')
        self.settle()
        self.assertGreaterEqual(self.app.log_text.winfo_height(),
                                self.app.host_canvas.winfo_height() - 120)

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
        for size in ('1024x640', '1220x700'):
            self.root.geometry(size)
            self.settle()
            for page in FOOTER_PAGES:
                self.app.show_page(page)
                self.settle()
                footer = (self.app.package_footer if page == 'Пакеты'
                          else self.app.page_footer_frames[page])
                self.assertTrue(footer.winfo_ismapped(), (size, page))
                gap = footer.winfo_rooty() - (self.app.body.winfo_rooty()
                                              + self.app.body.winfo_height())
                self.assertGreaterEqual(gap, 7, (size, page, gap))
                self.assertLessEqual(footer.winfo_rooty() + footer.winfo_height(),
                                     self.app.main.winfo_rooty()
                                     + self.app.main.winfo_height() + 1, (size, page))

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
                             or button.winfo_rootx() + button.winfo_width() <= tip.winfo_rootx())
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
        self.assertEqual(int(slot_frame.grid_info()['row']), 1)
        self.app.show_page('Загрузка пакетов')
        self.settle()
        columns = [int(card.grid_info()['column']) for card in self.app.count_cards]
        rows = [int(card.grid_info()['row']) for card in self.app.count_cards]
        self.assertEqual(columns[:2], [0, 1])
        self.assertEqual(rows[:2], [0, 0])
        self.assertGreater(rows[2], 0)
        canvas_right = self.app.host_canvas.winfo_rootx() + self.app.host_canvas.winfo_width()
        for card in self.app.count_cards:
            self.assertGreaterEqual(card.winfo_rootx(), self.app.host_canvas.winfo_rootx())
            self.assertLessEqual(card.winfo_rootx() + card.winfo_width(), canvas_right + 1,
                                 str(card))
        self.root.geometry('1220x700')
        self.settle()
        self.app.show_page('Пакеты')
        self.settle()
        self.assertEqual(int(slot_frame.grid_info()['row']), 0)
        self.app.show_page('Загрузка пакетов')
        self.settle()
        self.assertTrue(all(int(card.grid_info()['row']) == 0
                            for card in self.app.count_cards))

    def test_journal_tools_reflow_without_clipping(self):
        self.use_font(11)
        self.root.minsize(600, 500)
        self.root.geometry('1000x640')
        self.settle()
        self.app.show_page('Журнал операций')
        self.settle()
        # Narrow viewports put the folder button (and, on the wider Linux
        # fonts, the copy button) on their own rows.
        self.assertGreater(int(self.app.log_folder_button.grid_info()['row']), 0)
        self.assertTrue(inside(self.app.log_folder_button, self.app.host_canvas))
        self.root.geometry('1440x900')
        self.settle()
        self.assertEqual(int(self.app.log_folder_button.grid_info()['row']), 0)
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
            self.assertFalse(self.app.host_hscroll.winfo_ismapped(), page)
            self.assertLessEqual(self.app.page_host.winfo_reqwidth(),
                                 self.app.host_canvas.winfo_width() + 1, page)

    def test_default_font_pages_fit_the_startup_window(self):
        # The stored default font is 13, not the 11 used for the screenshot
        # matrix; the startup window must not need a page scrollbar.
        self.use_font(13)
        width, height = self.root.minsize()
        self.root.geometry(f'{width}x{height}')
        self.settle()
        for page in ALL_PAGES:
            self.app.show_page(page)
            self.settle()
            self.assertFalse(self.app.host_hscroll.winfo_ismapped(), page)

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
            footer = self.app.page_footer_frames['Загрузка пакетов']
            # Three reflow rows are needed when the platform font makes
            # the controls wider than the footer at 16 pt.
            self.assertLessEqual(footer.winfo_height(), 160)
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
        def settle():
            for _ in range(400):
                if not root.tk.dooneevent(_tkinter.IDLE_EVENTS | _tkinter.DONT_WAIT):
                    break
            for _ in range(25):
                if not root.tk.dooneevent(_tkinter.ALL_EVENTS | _tkinter.DONT_WAIT):
                    break
            time.sleep(0.02)
        width, height = root.minsize()
        root.geometry(f'{width}x{height}')
        settle()
        app.show_page('APN и MMS')
        settle()
        buttons = getattr(app, 'apn_operator_buttons', {})
        self.assertTrue(buttons, 'structured APN fixture produced no operator buttons')
        self.assertEqual({int(b.grid_info()['column']) for b in buttons.values()}, {0})
        for button in buttons.values():
            self.assertTrue(inside(button, app.host_canvas), str(button))
        self.assertFalse(app.host_hscroll.winfo_ismapped())

    def test_cache_table_hides_its_scrollbar_when_columns_fit(self):
        self.use_font(11)
        self.root.geometry('1440x900')
        self.settle()
        self.app.show_page('Управление кешем')
        self.settle()
        tree = self.app.cache_tree
        columns = ('model', 'board', 'ios', 'build', 'disk', 'total', 'status')
        heading = nametofont('CSHeadingFont')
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
        self.assertFalse(self.app.host_hscroll.winfo_ismapped())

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
        self.settle()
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
        self.settle()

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
            self.root.event_generate('<Escape>')
            self.settle()
            self.assertEqual(answers, [False], action)
            self.assertIsNone(self.app.confirm_frame, action)

        for action in ('Привязать пакеты', 'Обновить привязки', 'Откатить обновление',
                       'Сброс привязок', 'Удалить комплект кеша', 'Очистить кэш пакетов'):
            check(action)

    def test_large_fonts_keep_controls_visible(self):
        self.use_font(16)
        width, height = self.root.minsize()
        self.assertGreaterEqual(width, 1100)
        self.assertGreaterEqual(height, 800)
        self.root.geometry(f'{width}x{height}')
        self.settle()
        for page in FOOTER_PAGES:
            self.app.show_page(page)
            self.settle()
            footer = (self.app.package_footer if page == 'Пакеты'
                      else self.app.page_footer_frames[page])
            self.assertTrue(footer.winfo_ismapped(), page)
            self.assertLessEqual(footer.winfo_height(), 170, page)
            self.assertTrue(inside(footer, self.root), page)
        for page in ALL_PAGES:
            self.app.show_page(page)
            self.settle()
            self.assertFalse(self.app.host_hscroll.winfo_ismapped(), page)


if __name__ == '__main__':
    unittest.main()
