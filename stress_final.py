"""Final 7.0.0 GUI stress run: lifecycle, redraw, journal bursts, metrics.

Not part of normal test discovery. Under Xvfb use:
    python stress_final.py [--scale F]
"""
from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
import threading
import time
import tkinter as tk

import gui_app
from test_gui_backend import FakeCore

PAGES = ('Пакеты', 'RESET', 'Загрузка пакетов', 'Управление кешем',
         'APN и MMS', 'Журнал операций', 'Настройки', 'О программе')


def after_tokens(root):
    try:
        return len(root.tk.splitlist(root.tk.call('after', 'info')))
    except tk.TclError:
        return -1


def tcl_images(root):
    try:
        return len(root.tk.splitlist(root.tk.call('image', 'names')))
    except tk.TclError:
        return -1


def fd_count():
    if sys.platform == 'win32':
        try:
            import ctypes
            from ctypes import wintypes
            kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            kernel32.GetProcessHandleCount.argtypes = (wintypes.HANDLE,
                                                       ctypes.POINTER(wintypes.DWORD))
            kernel32.GetProcessHandleCount.restype = wintypes.BOOL
            count = wintypes.DWORD()
            if kernel32.GetProcessHandleCount(kernel32.GetCurrentProcess(),
                                              ctypes.byref(count)):
                return int(count.value)
        except (OSError, AttributeError):
            pass
        return -1
    for path in ('/dev/fd', '/proc/self/fd'):
        try:
            return len(os.listdir(path))
        except OSError:
            continue
    return -1


def rss_mb():
    try:
        if sys.platform == 'darwin':
            out = subprocess.run(['ps', '-o', 'rss=', '-p', str(os.getpid())],
                                 capture_output=True, text=True, timeout=5).stdout.strip()
            return round(int(out.split()[0]) / 1024, 1) if out else -1
        if sys.platform == 'win32':
            import ctypes
            from ctypes import wintypes

            class ProcessMemoryCounters(ctypes.Structure):
                _fields_ = [
                    ('cb', wintypes.DWORD),
                    ('PageFaultCount', wintypes.DWORD),
                    ('PeakWorkingSetSize', ctypes.c_size_t),
                    ('WorkingSetSize', ctypes.c_size_t),
                    ('QuotaPeakPagedPoolUsage', ctypes.c_size_t),
                    ('QuotaPagedPoolUsage', ctypes.c_size_t),
                    ('QuotaPeakNonPagedPoolUsage', ctypes.c_size_t),
                    ('QuotaNonPagedPoolUsage', ctypes.c_size_t),
                    ('PagefileUsage', ctypes.c_size_t),
                    ('PeakPagefileUsage', ctypes.c_size_t),
                ]

            kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
            psapi = ctypes.WinDLL('psapi', use_last_error=True)
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            psapi.GetProcessMemoryInfo.argtypes = (
                wintypes.HANDLE, ctypes.POINTER(ProcessMemoryCounters), wintypes.DWORD)
            psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
            counters = ProcessMemoryCounters()
            counters.cb = ctypes.sizeof(counters)
            if psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(),
                                          ctypes.byref(counters), counters.cb):
                return round(counters.WorkingSetSize / 1048576, 1)
            return -1
        with open('/proc/self/statm') as fh:
            pages = int(fh.read().split()[1])
        return round(pages * os.sysconf('SC_PAGE_SIZE') / 1048576, 1)
    except (OSError, ValueError, IndexError, subprocess.SubprocessError, AttributeError):
        return -1


def cpu_seconds():
    usage = os.times()
    return round(usage.user + usage.system, 1)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--scale', type=float, default=1.0)
    parser.add_argument('--seed', type=int, default=20261211)
    parser.add_argument('--inject-errors', action='store_true',
                        help='positive control: inject one Tcl bgerror and one Python callback error')
    args = parser.parse_args()
    scale = max(0.02, args.scale)
    counts = {
        'windows': int(4000 * scale),
        'tabs': int(1200 * scale),
        'resize': int(600 * scale),
        'themes_fonts': int(300 * scale),
        'journal': int(200 * scale),
        'confirm': int(300 * scale),
        'device': int(300 * scale),
        'activity': int(500 * scale),
    }
    started = time.monotonic()
    cpu_start = cpu_seconds()
    rss_start = rss_mb()
    report = {'counts': counts, 'scale': scale}

    core = FakeCore()
    core.native_profile = lambda *a, **k: None
    core.native_firmware_version = lambda *a, **k: '73.0'
    root = tk.Tk()
    callback_errors = []
    root.report_callback_exception = lambda *a: callback_errors.append(repr(a))
    # The body must be a plain Tcl script word: braces passed through
    # tkinter.call would become part of the body and make it invalid.
    root.tk.call('set', '::cs_bgerrors', 0)
    root.tk.call('proc', 'bgerror', 'msg',
                 'incr ::cs_bgerrors; puts stderr "BGERROR: $msg"')
    app = gui_app.Window(root, gui_app.Engine(core), autoload=False)
    app.set_view(app.engine.refresh())
    root.update()
    images_start = tcl_images(root)
    fd_start = fd_count()
    panels_start = len(app.rounded_panels)
    images_peak = images_start

    # 1. GUI creation/destruction, including a pending rounded redraw that is
    #    destroyed before the idle callback can run.
    # The window is destroyed with redraw callbacks still queued: this is the
    # deferred-redraw defect under test. Pumping idle here would run the paint
    # first and hide both the defect and its cost.
    extra_bgerrors = 0
    for index in range(counts['windows']):
        extra = tk.Tk()
        extra.report_callback_exception = lambda *a: callback_errors.append(repr(a))
        # Each Tk root owns an independent Tcl interpreter, so the bgerror
        # handler must be installed per interpreter and read before destroy.
        extra.tk.call('set', '::cs_bgerrors', 0)
        extra.tk.call('proc', 'bgerror', 'msg',
                      'incr ::cs_bgerrors; puts stderr "BGERROR: $msg"')
        other = gui_app.Window(extra, gui_app.Engine(core), autoload=False)
        other.show_page(PAGES[index % len(PAGES)])
        extra.geometry(f'{1024 + index % 60}x{640 + index % 40}')
        if args.inject_errors and index == 0:
            # Leave a callback pending across destroy: dispatching the
            # teardown reports it through the extra root's bgerror channel.
            other.root.after_idle(lambda: None)
        extra.destroy()
        # Destroy deletes pending Tcl commands; dispatching that cleanup may
        # raise a background error in the destroyed interpreter. The main
        # root's update dispatches it; updating the destroyed interpreter
        # itself can block on some X servers.
        root.update()
        try:
            extra_bgerrors += int(extra.tk.call('set', '::cs_bgerrors'))
        except tk.TclError:
            pass
        del extra
        if index % 200 == 0:
            root.update()
            images_peak = max(images_peak, tcl_images(root))
    report['windows_done'] = counts['windows']
    root.update()
    report['images_after_windows'] = tcl_images(root)

    # 2. Page switching.
    for index in range(counts['tabs']):
        target = PAGES[index % len(PAGES)]
        app.nav[target].invoke()
        root.update_idletasks()
        if app.current_page != target:
            callback_errors.append(('navigation', target))
    report['tabs_done'] = counts['tabs']

    # 3. Live resize storms.
    for index in range(counts['resize']):
        root.geometry(f'{1024 + index % 400}x{640 + index % 260}')
        root.update_idletasks()
        if index % 100 == 0:
            root.update()
            images_peak = max(images_peak, tcl_images(root))
    report['resize_done'] = counts['resize']

    # 4. Theme and font-size changes, including rounded-panel repaint.
    for index in range(counts['themes_fonts']):
        app.theme.set('dark' if index % 2 else 'light')
        app.font_size.set(8 + index % 11)
        app.configure_style()
        root.update_idletasks()
        if index % 50 == 0:
            root.update()
            images_peak = max(images_peak, tcl_images(root))
    app.font_size.set(11)
    app.configure_style()
    root.update()
    report['themes_fonts_done'] = counts['themes_fonts']
    report['panels_after_fonts'] = len(app.rounded_panels)

    # 5. Journal bursts: the display keeps the newest 2000 entries.
    app.show_page('Журнал операций')
    root.update()
    live = app.live_log
    for index in range(counts['journal']):
        for burst in range(25):
            app.log.append(app.timestamp(f'стресс {index}-{burst} · ' + 'строка журнала ' * 3))
        app.log = app.log[-2000:]
        app.update_log()
        if index % 40 == 0:
            root.update()
    root.update()
    report['journal_done'] = counts['journal']
    report['log_entries'] = len(app.log)
    report['live_entries'] = len(getattr(app, '_live_entries', []))
    report['page_entries'] = len(getattr(app, '_log_text_entries', []))

    # 6. Confirmation dialogs.
    app.show_page('Управление кешем')
    for _ in range(counts['confirm']):
        answers = []
        app.confirm_inline('Удалить комплект кеша', 'Проверка', 'План', answers.append)

        def descendants(widget):
            for child in widget.winfo_children():
                yield child
                yield from descendants(child)
        cancel = next(w for w in descendants(app.confirm_frame)
                      if w.winfo_class() == 'TButton' and w.cget('text') == 'Отмена')
        cancel.invoke()
        root.update_idletasks()
        if answers != [False]:
            callback_errors.append(('confirm', answers))
    report['confirm_done'] = counts['confirm']

    # 7. Device presence events and view refreshes.
    for index in range(counts['device']):
        app.on_usb(app.usb_epoch, None if index % 2 else [{'serial': 'x'}], False)
        if index % 10 == 0:
            app.set_view(app.engine.refresh())
        root.update_idletasks()
    report['device_done'] = counts['device']

    # 8. Activity states.
    for index in range(counts['activity']):
        app.set_operation_state(('success', 'error', 'running', '')[index % 4], 'stress')
        root.update_idletasks()
    app.set_operation_state('', '')
    report['activity_done'] = counts['activity']

    # 9. Random interleaving while the reader is away from the end.
    rng = random.Random(args.seed)
    for _ in range(int(1000 * scale)):
        rng.choice((
            lambda: app.show_page(rng.choice(PAGES)),
            lambda: root.geometry(f'{rng.randint(1024, 1700)}x{rng.randint(640, 1000)}'),
            lambda: app.theme.set(rng.choice(('dark', 'light'))),
            lambda: app.filter_slot.set(rng.choice(('SIM 1', 'SIM 2'))),
            lambda: app.set_operation_state(rng.choice(('success', 'error', 'running')), 'test'),
            lambda: app.log.append(app.timestamp('случайная запись стресса')),
        ))()
        root.update_idletasks()

    if args.inject_errors:
        # Positive control: prove the harness notices both error channels.
        try:root.tk.call('after', 'idle', 'error injected-bgerror')
        except tk.TclError:pass
        root.after_idle(lambda: (_ for _ in ()).throw(RuntimeError('injected callback error')))
        for _ in range(50):
            root.update_idletasks()
            root.update()
    root.update()
    report['images_start'] = images_start
    report['images_peak'] = images_peak
    report['images_end'] = tcl_images(root)
    report['panels_start'] = panels_start
    report['panels_end'] = len(app.rounded_panels)
    report['after_tokens'] = after_tokens(root)
    report['bgerrors'] = (int(root.tk.call('set', '::cs_bgerrors'))
                          if root.tk.call('info', 'exists', '::cs_bgerrors') else 0)
    report['extra_bgerrors'] = extra_bgerrors
    report['callback_errors'] = len(callback_errors)
    report['threads'] = sorted(t.name for t in threading.enumerate()
                               if t.name in ('carrier-worker', 'usb-monitor'))
    report['all_threads'] = threading.active_count()
    report['fd_start'] = fd_start
    report['fd_end'] = fd_count()
    report['rss_start_mb'] = rss_start
    report['rss_end_mb'] = rss_mb()
    report['cpu_seconds'] = round(cpu_seconds() - cpu_start, 1)
    report['seconds'] = round(time.monotonic() - started, 1)
    report['busy'] = app.busy
    report['status'] = app.status.get()
    report['live_log_follow'] = bool(getattr(live, '_cs_follow', True))
    root.destroy()
    report['callback_errors_details'] = callback_errors[:5]
    measured = (report['fd_start'] >= 0 and report['fd_end'] >= 0
                and report['rss_start_mb'] >= 0 and report['rss_end_mb'] >= 0)
    report['metrics_ok'] = measured
    if args.inject_errors:
        report['healthy'] = (measured and report['bgerrors'] >= 1
                             and extra_bgerrors >= 1
                             and len(callback_errors) >= 1)
    else:
            report['healthy'] = (measured
                             and not callback_errors and report['bgerrors'] == 0
                             and extra_bgerrors == 0
                             and not report['threads'] and not report['busy']
                             and report['after_tokens'] <= 2
                             and report['fd_end'] - report['fd_start'] <= 12
                             # Tcl/Tk keeps a bounded image cache per unique
                             # theme/font/scale; it plateaus instead of growing.
                             and report['images_end'] - images_start <= 80)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report['healthy'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
