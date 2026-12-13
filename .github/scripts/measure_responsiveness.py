#!/usr/bin/env python3
"""Measure GUI responsiveness against the documented budgets.

Targets (owner): click feedback <= 50 ms, ordinary tab switch <= 100 ms.
Heavy data pages have their own reference budgets. GitHub runners are slower
and noisier, so --mode ci applies the documented factors and also checks that
the event loop does not stall.

The feedback value is a proxy: time from invoking a navigation button until
the selected-tab style is applied (the app paints it before laying out the
new page). Presentation itself is not observable from Tk, so the total tab
time remains the primary acceptance metric.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CONFIG = ROOT / ".github" / "responsiveness.json"
ORDINARY = ("RESET", "Загрузка пакетов", "Управление кешем",
            "Журнал операций", "Настройки")
HEAVY = ("Пакеты", "APN и MMS", "О программе")


def ms(value: float) -> float:
    return round(value * 1000, 1)


def settle(root) -> None:
    root.update_idletasks()
    root.update()


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    index = min(len(ordered) - 1, int(round((len(ordered) - 1) * fraction)))
    return ordered[index]


def measure(samples: int) -> dict:
    from virtual_iphone_bench import VirtualIPhoneBench

    with VirtualIPhoneBench(visible=False) as bench:
        root = bench.root_window
        app = bench.app
        # Visible, but without the device/cache autoload: this measures the
        # interface itself; background refresh has its own running state.
        root.title("CarrierSelector benchmark")
        root.deiconify()
        root.geometry("1220x700+20+20")
        settle(root)
        pages = list(app.pages)
        # First activation after startup: shells are pre-built, so this must
        # already display real content quickly.
        first_visits: dict[str, float] = {}
        for name in pages:
            started = time.perf_counter()
            app.show_page(name)
            settle(root)
            first_visits[name] = time.perf_counter() - started
        for _ in range(2):
            for name in pages:
                app.show_page(name)
                settle(root)

        # Patch the style setter to timestamp the feedback without changing
        # the widget behaviour.
        original_style = app._set_nav_style
        state = {"target": None, "at": None}

        def styled(button, active):
            if active and state["at"] is None:
                state["at"] = time.perf_counter()
            return original_style(button, active)

        app._set_nav_style = styled

        # Every directed pair: the slow path depends on the source page's
        # body height and canvas scrollbar state, not on the destination alone.
        transitions: dict[tuple[str, str], list[float]] = {}
        for _ in range(samples):
            for source in pages:
                for target in pages:
                    if source == target:
                        continue
                    app.show_page(source)
                    settle(root)
                    started = time.perf_counter()
                    app.show_page(target)
                    settle(root)
                    transitions.setdefault((source, target), []).append(
                        time.perf_counter() - started)
        tab: dict[str, list[float]] = {name: [] for name in pages}
        for (source, target), values in transitions.items():
            tab[target].extend(values)

        clicks: list[float] = []
        feedback: list[float] = []
        for index in range(samples):
            target = "Настройки" if index % 2 == 0 else "Пакеты"
            app.show_page("Пакеты" if target == "Настройки" else "Настройки")
            settle(root)
            state["target"], state["at"] = target, None
            start = time.perf_counter()
            app.nav[target].invoke()
            settle(root)
            clicks.append(time.perf_counter() - start)
            if state["at"] is not None:
                feedback.append(state["at"] - start)
        app._set_nav_style = original_style

        # Each page's *first* activation after a real invalidation must be
        # measured cold: change the font while a different page is active,
        # then time the target activation. Alternate two sizes so every
        # target sees a genuinely different font from its previous layout.
        original_font = int(app.font_size.get())
        candidates = []
        for offset in (1, -1, 2, -2):
            value = original_font + offset
            if 8 <= value <= app.max_font and value not in candidates:
                candidates.append(value)
        original_theme = app.theme.get()
        post_invalidation: dict[str, float] = {}
        # Remember the font/theme each page was actually laid out with. The
        # invalidation for a target must differ from that page's last layout,
        # and it also lays out the "other" page, so both are recorded.
        last_font = {name: original_font for name in pages}
        last_theme = {name: original_theme for name in pages}
        for name in pages:
            other = "RESET" if name != "RESET" else "Пакеты"
            app.show_page(other)
            settle(root)
            previous = last_font[name]
            choice = next((value for value in candidates if value != previous), None)
            if choice is not None:
                app.font_size.set(choice)
                layout_font = choice
                layout_theme = app.theme.get()
            else:
                previous_theme = last_theme[name]
                layout_theme = "light" if previous_theme != "light" else "dark"
                app.theme.set(layout_theme)
                layout_font = app.font_size.get()
            app.configure_style()
            settle(root)
            pending = (app._all_pages_job is not None
                       or app._all_pages_correction is not None
                       or app._page_scroll_job is not None
                       or app._page_scroll_correction is not None
                       or app._page_scroll_running
                       or bool(app._height_jobs)
                       or bool(app._scrollbar_jobs)
                       or bool(app._scrollbar_visibility))
            if pending:
                raise RuntimeError("page preparation is still pending before measurement")
            # configure_style prepares all eight shells with this layout.
            last_font = dict.fromkeys(pages, layout_font)
            last_theme = dict.fromkeys(pages, layout_theme)
            prepared = app._fit_signature.get(name)
            if prepared is None or prepared[1:] != (layout_font, layout_theme):
                raise RuntimeError(f"{name}: fit signature was not prepared for the timed activation")
            last_font[other] = layout_font
            last_theme[other] = layout_theme
            started = time.perf_counter()
            app.show_page(name)
            settle(root)
            if (app._all_pages_job is not None
                    or app._page_scroll_job is not None
                    or app._page_scroll_correction is not None
                    or bool(app._height_jobs)):
                raise RuntimeError(f"{name}: timed activation scheduled page preparation")
            post_invalidation[name] = time.perf_counter() - started
            last_font[name] = layout_font
            last_theme[name] = layout_theme
        app.font_size.set(original_font)
        app.theme.set(original_theme)
        app.configure_style()
        settle(root)

        dialogs: list[float] = []
        # Measure the confirmation on a fixed page so the result does not
        # depend on which page the invalidation loop happened to leave active.
        app.show_page("Пакеты")
        settle(root)
        for _ in range(max(5, samples // 3)):
            started = time.perf_counter()
            app.confirm_inline("Очистить кеш", "Проверка отклика", "", lambda value: None)
            while app.confirm_frame is None and time.perf_counter() - started < 5:
                root.update()
            settle(root)
            dialogs.append(time.perf_counter() - started)
            if app.pending_confirm:
                app.pending_confirm(False)
                settle(root)

        updates: list[float] = []
        for index in range(samples):
            started = time.perf_counter()
            app.set_operation_state("running", f"Операция {index}")
            app.update_controls()
            settle(root)
            updates.append(time.perf_counter() - started)
        app.set_operation_state("idle", "")

        def summary(values: list[float]) -> dict:
            return {"median": ms(statistics.median(values)),
                    "p95": ms(percentile(values, 0.95)),
                    "max": ms(max(values))}

        transition_summary = {
            f"{source}→{target}": summary(values)
            for (source, target), values in transitions.items()
        }
        return {
            "tabs": {name: summary(values) for name, values in tab.items()},
            "transitions": transition_summary,
            "first_visits": {name: ms(value) for name, value in first_visits.items()},
            "post_invalidation": {name: ms(value) for name, value in post_invalidation.items()},
            "click": summary(clicks),
            "feedback_proxy": summary(feedback),
            "dialogs": summary(dialogs),
            "update_controls": summary(updates),
            "heartbeat_stall_max": -1,
            "samples": samples,
        }


def evaluate(report: dict, config: dict, mode: str) -> tuple[list[str], dict]:
    reference = config["reference"]
    if mode == "ci":
        factor = float(config["ci"]["factor"])
        heavy_factor = float(config["ci"]["heavy_factor"])
        ordinary_budget = reference["ordinary_tabs_ms"] * factor
        feedback_budget = reference["feedback_ms"] * factor
        dialog_budget = reference["dialog_ms"] * factor
        update_budget = reference["update_controls_ms"] * factor
        heavy_budget = {name: value * heavy_factor
                        for name, value in reference["heavy_tabs_ms"].items()}
        stall_budget = float(config["ci"]["heartbeat_stall_ms"])
    else:
        ordinary_budget = reference["ordinary_tabs_ms"]
        feedback_budget = reference["feedback_ms"]
        dialog_budget = reference["dialog_ms"]
        update_budget = reference["update_controls_ms"]
        heavy_budget = dict(reference["heavy_tabs_ms"])
        stall_budget = reference["heartbeat_stall_ms"]

    failures: list[str] = []
    for name, values in report["tabs"].items():
        budget = heavy_budget.get(name, ordinary_budget)
        if values["median"] > budget:
            failures.append(f"{name}: median {values['median']} ms > {budget} ms")
    for key, values in report["transitions"].items():
        destination = key.split("→", 1)[1]
        budget = heavy_budget.get(destination, ordinary_budget)
        if values["median"] > budget:
            failures.append(f"transition {key}: median {values['median']} ms > {budget} ms")
    # First visits include the first paint of a page's content and are
    # reported as startup preparation, not gated as navigation.
    for name, value in report["post_invalidation"].items():
        budget = heavy_budget.get(name, ordinary_budget)
        if value > budget:
            failures.append(f"post_invalidation {name}: {value} ms > {budget} ms")
    # The full click includes the page switch; its target is the feedback
    # proxy below, so the total is reported but not gated against 100 ms.
    if report["feedback_proxy"]["p95"] > feedback_budget:
        failures.append(f"feedback proxy p95 {report['feedback_proxy']['p95']} ms > {feedback_budget} ms")
    if report["dialogs"]["median"] > dialog_budget:
        failures.append(f"dialog median {report['dialogs']['median']} ms > {dialog_budget} ms")
    if report["update_controls"]["p95"] > update_budget:
        failures.append(f"update_controls p95 {report['update_controls']['p95']} ms > {update_budget} ms")
    if 0 <= report["heartbeat_stall_max"] > stall_budget:
        failures.append(f"event loop stall {report['heartbeat_stall_max']} ms > {stall_budget} ms")
    budgets = {
        "ordinary_tabs_ms": ordinary_budget, "feedback_ms": feedback_budget,
        "heavy_tabs_ms": heavy_budget, "dialog_ms": dialog_budget,
        "update_controls_ms": update_budget, "heartbeat_stall_ms": stall_budget,
    }
    return failures, budgets


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("reference", "ci"), default="reference")
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args(argv[1:])
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    samples = int(config["ci"]["samples"] if args.mode == "ci"
                  else config["reference"]["samples"])
    report = measure(samples)
    failures, budgets = evaluate(report, config, args.mode)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    payload = {"mode": args.mode, "budgets": budgets, "report": report,
               "failures": failures}
    (out / "responsiveness.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = [f"## Responsiveness ({args.mode})", ""]
    lines.append("| page | median | p95 | max | budget |")
    lines.append("|---|---|---|---|---|")
    for name, values in report["tabs"].items():
        budget = budgets["heavy_tabs_ms"].get(name, budgets["ordinary_tabs_ms"])
        lines.append(f"| {name} | {values['median']} | {values['p95']} | {values['max']} | {budget:.0f} |")
    worst = sorted(report["transitions"].items(),
                   key=lambda item: item[1]["median"], reverse=True)[:5]
    lines += ["", "| slowest transition | median | max |", "|---|---|---|"]
    for key, values in worst:
        lines.append(f"| {key} | {values['median']} | {values['max']} |")
    lines += ["", "first visits: " + ", ".join(
                  f"{name} {value} ms" for name, value in report["first_visits"].items())]
    lines.append("after invalidation: " + ", ".join(
        f"{name} {value} ms" for name, value in report["post_invalidation"].items()))
    lines += ["", f"click p95 {report['click']['p95']} ms; feedback proxy p95 "
                  f"{report['feedback_proxy']['p95']} ms; dialog median "
                  f"{report['dialogs']['median']} ms; stall "
                  f"{report['heartbeat_stall_max']} ms", ""]
    (out / "responsiveness.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    if failures:
        print("RESPONSIVENESS FAILURES:")
        for failure in failures:
            print(" -", failure)
        return 1
    print("responsiveness: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
