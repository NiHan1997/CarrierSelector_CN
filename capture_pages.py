"""Capture every RC4 page in both themes under Xvfb."""
from __future__ import annotations

import os
import re
import subprocess
import time
from pathlib import Path

from virtual_iphone_bench import VirtualIPhoneBench

OUT = Path(os.environ.get("SHOT_DIR", "/out"))
OUT.mkdir(parents=True, exist_ok=True)


def slug(text: str) -> str:
    table = {"Пакеты": "packages", "Текущие профили": "profiles", "RESET": "reset",
             "Загрузка пакетов": "download", "Управление кешем": "cache",
             "APN и MMS": "apn", "Журнал операций": "journal", "Настройки": "settings",
             "О программе": "about"}
    return table.get(text, re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-"))


def shot(name: str) -> None:
    time.sleep(0.25)
    subprocess.run(["import", "-display", ":99", "-window", "root",
                    "-crop", "1600x980+0+0", str(OUT / name)], check=True)
    print("captured", name, flush=True)


with VirtualIPhoneBench(dual_sim=True, visible=True) as bench:
    app, root = bench.app, bench.root_window
    root.geometry("1600x980+0+0")
    # A real (virtual) install fills the download cache so the cache page can
    # be inspected with data instead of an empty table.
    print("install", bench.install_first_profile(), flush=True)
    app.set_view(bench.engine.refresh())
    root.update()
    for theme in ("dark", "light"):
        # A manual choice, not just a palette variable: with theme_mode left at
        # "system" the RC5 probe would restore the OS palette on the next drain.
        app.theme_mode = theme
        app.theme_choice.set(app.theme_labels[theme])
        app.theme.set(theme)
        app.configure_style()
        root.update()
        for page in app.pages:
            app.show_page(page)
            if page == "Управление кешем":
                bench.pump(5.0, lambda: not app.busy)
            root.update()
            shot(f"{theme}-{slug(page)}.png")
        app.show_page("Пакеты")
        app.filter_slot.set("SIM 2")
        root.update()
        rows = app.tree.get_children()
        if rows:
            app.tree.selection_set(rows[0])
            app.show_row_note()
            root.update()
            shot(f"{theme}-packages-sim2-full-note.png")
        app.filter_slot.set("SIM 1")
        root.update()
        rows = app.tree.get_children()
        if rows:
            app.tree.selection_set(rows[0])
            app.show_row_note()
            root.update()
            shot(f"{theme}-packages-sim1-full-note.png")
    # A real confirmation dialog with an independent package per SIM.
    app.theme.set("dark"); app.configure_style(); app.show_page("Пакеты"); root.update()
    first = app.choice_maps.get("kOne", {})
    second = app.choice_maps.get("kTwo", {})
    if first:
        app.plan_vars["kOne"].set(next(iter(first)))
    if second:
        labels = list(second)
        app.plan_vars["kTwo"].set(labels[1] if len(labels) > 1 else labels[0])
    root.update()
    answers = []
    app.confirm_dialog("INSTALL", "Проверьте план установки.", __import__("threading").Event(), answers)
    root.update()
    shot("dark-install-confirmation.png")
    app.pending_confirm(False)
    root.update()
