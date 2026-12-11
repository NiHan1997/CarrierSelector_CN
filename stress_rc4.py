"""Controlled RC4 GUI stress run with a reproducible random seed.

Not part of normal test discovery.  Run under Xvfb:
    python stress_rc4.py [--seed N] [--scale F]
"""
from __future__ import annotations

import argparse
import json
import random
import threading
import time
import tkinter as tk
import tracemalloc
from pathlib import Path

import gui_app
from test_gui_backend import FakeCore


def after_tokens(root):
    try:
        return len(root.tk.splitlist(root.tk.call("after", "info")))
    except tk.TclError:
        return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=20261209)
    parser.add_argument("--scale", type=float, default=1.0)
    args = parser.parse_args()
    scale = max(0.05, args.scale)
    counts = {
        "tabs": int(10000 * scale),
        "resize": int(1000 * scale),
        "themes": int(500 * scale),
        "confirm": int(1000 * scale),
        "usb": int(1000 * scale),
        "sim": int(500 * scale),
        "windows": int(1000 * scale),
        "random": int(10000 * scale),
    }
    core = FakeCore()
    core.native_profile = lambda *args, **kwargs: None
    core.native_firmware_version = lambda *args, **kwargs: "73.0"
    root = tk.Tk()
    callback_errors = []
    root.report_callback_exception = lambda *args: callback_errors.append(args)
    tracemalloc.start()
    memory_start = tracemalloc.get_traced_memory()[0]
    started = time.monotonic()
    report = {"seed": args.seed, "scale": scale, "counts": counts}

    app = gui_app.Window(root, gui_app.Engine(core), autoload=False)
    app.set_view(app.engine.refresh())
    root.update()
    pages = list(app.pages)
    for index in range(counts["tabs"]):
        target = pages[index % len(pages)]
        app.nav[target].invoke()
        root.update_idletasks()
        if app.current_page != target:
            callback_errors.append(("navigation", target))
    report["tabs_done"] = counts["tabs"]

    for index in range(counts["resize"]):
        root.geometry(f"{1200 + index % 401}x{780 + index % 201}")
        root.update_idletasks()
    report["resize_done"] = counts["resize"]

    for index in range(counts["themes"]):
        app.theme.set(("dark", "light")[index % 2])
        app.configure_style()
        root.update_idletasks()
    report["themes_done"] = counts["themes"]

    for _ in range(counts["confirm"]):
        answers = []
        app.confirm_inline("Удалить комплект кеша", "Проверка", "План", answers.append)
        root.update()
        def descendants(widget):
            for child in widget.winfo_children():
                yield child
                yield from descendants(child)
        cancel = next(w for w in descendants(app.confirm_frame)
                      if w.winfo_class() == "TButton" and w.cget("text") == "Отмена")
        cancel.invoke()
        root.update_idletasks()
        if answers != [False]:
            callback_errors.append(("confirm", answers))
    report["confirm_done"] = counts["confirm"]

    for index in range(counts["usb"]):
        app.on_usb(app.usb_epoch, None if index % 2 else [{"serial": "x"}], False)
        root.update_idletasks()
    report["usb_done"] = counts["usb"]

    for index in range(counts["sim"]):
        app.filter_slot.set(("SIM 1", "SIM 2")[index % 2])
        app.filter_mode.set(("Все", "Рекомендации", "Загруженные")[index % 3])
        root.update_idletasks()
        if app.filter_slot.get() not in ("SIM 1", "SIM 2"):
            callback_errors.append(("sim", index))
    report["sim_filter_cycles"] = counts["sim"]

    for _ in range(counts["windows"]):
        extra = tk.Tk()
        other = gui_app.Window(extra, gui_app.Engine(core), autoload=False)
        extra.update_idletasks()
        extra.destroy()
    report["windows_done"] = counts["windows"]

    rng = random.Random(args.seed)
    actions = [
        lambda: app.show_page(rng.choice(pages)),
        lambda: root.geometry(f"{rng.randint(1200, 1700)}x{rng.randint(800, 1000)}"),
        lambda: app.theme.set(rng.choice(("dark", "light"))),
        lambda: app.filter_slot.set(rng.choice(("SIM 1", "SIM 2"))),
        lambda: app.filter_mode.set(rng.choice(("Все", "Рекомендации", "Загруженные"))),
        lambda: app.set_operation_state(rng.choice(("success", "error", "running")), "test"),
    ]
    for _ in range(counts["random"]):
        rng.choice(actions)()
        root.update_idletasks()
    report["random_done"] = counts["random"]

    root.update()
    report["after_tokens"] = after_tokens(root)
    report["live_threads"] = sorted(t.name for t in threading.enumerate()
                                    if t.name in ("carrier-worker", "usb-monitor"))
    current, peak = tracemalloc.get_traced_memory()
    report["callback_errors"] = len(callback_errors)
    report["memory_growth_mb"] = round((current - memory_start) / 1048576, 1)
    report["python_memory_mb"] = round(current / 1048576, 1)
    report["peak_memory_mb"] = round(peak / 1048576, 1)
    report["seconds"] = round(time.monotonic() - started, 1)
    report["busy"] = app.busy
    report["operation_state"] = app.operation_state
    report["status"] = app.status.get()
    root.destroy()
    tracemalloc.stop()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    healthy = (not report["live_threads"] and not report["busy"]
               and not callback_errors and report["after_tokens"] <= 2
               and report["memory_growth_mb"] < 200)
    report["healthy"] = healthy
    return 0 if healthy else 1


if __name__ == "__main__":
    raise SystemExit(main())
