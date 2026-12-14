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
import math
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


HEARTBEAT_INTERVAL_MS = 50


class Heartbeat:
    """Measure the longest main-thread block while the event loop runs."""

    def __init__(self, root, interval_ms: int = HEARTBEAT_INTERVAL_MS,
                 clock=time.perf_counter) -> None:
        self.root = root
        self.interval_ms = interval_ms
        self.clock = clock
        self.running = False
        self.job = None
        self.last = 0.0
        self.max_gap = 0.0
        self.ticks = 0

    def _tick(self) -> None:
        now = self.clock()
        if self.last:
            self.max_gap = max(self.max_gap, now - self.last)
        self.last = now
        self.ticks += 1
        if self.running:
            self.job = self.root.after(self.interval_ms, self._tick)

    def start(self) -> None:
        self.last = self.clock()
        self.max_gap = 0.0
        self.ticks = 0
        self.running = True
        self.job = self.root.after(self.interval_ms, self._tick)

    def stop(self) -> None:
        if self.running and self.ticks:
            now = self.clock()
            self.max_gap = max(self.max_gap, now - self.last)
            self.last = now
        self.running = False
        if self.job is not None:
            try:
                self.root.after_cancel(self.job)
            except Exception:
                pass
            self.job = None

    def dispatch(self) -> None:
        # Tk invokes _tick from the event loop; tests call it directly.
        self._tick()

    def stall_ms(self) -> float:
        if not self.ticks:
            return -1.0
        return ms(max(0.0, self.max_gap - self.interval_ms / 1000.0))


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

        # First visits are startup preparation and stay outside the heartbeat.
        heartbeat = Heartbeat(root)
        heartbeat.start()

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
        # measured cold: switch the theme while a different page is active,
        # then time the target activation. Hidden shells are not prepared in
        # advance; configure_style marks them dirty.
        original_theme = app.theme.get()
        post_invalidation: dict[str, float] = {}
        for name in pages:
            other = "RESET" if name != "RESET" else "Пакеты"
            app.show_page(other)
            settle(root)
            app.theme.set("light" if app.theme.get() != "light" else "dark")
            app.configure_style()
            settle(root)
            pending = (app._all_pages_job is not None
                       or app._all_pages_correction is not None
                       or app._page_scroll_job is not None
                       or app._page_scroll_correction is not None
                       or app._page_scroll_running
                       or bool(app._height_jobs)
                       or bool(app._scrollbar_jobs)
                       or bool(app._scrollbar_visibility)
                       or app._panel_job is not None
                       or bool(app._panel_dirty))
            if pending:
                raise RuntimeError("page preparation is still pending before measurement")
            if name in app._fit_signature:
                raise RuntimeError(f"{name}: target fit signature survived the invalidation")
            started = time.perf_counter()
            app.show_page(name)
            settle(root)
            if (app._all_pages_job is not None
                    or app._page_scroll_job is not None
                    or app._page_scroll_correction is not None
                    or bool(app._height_jobs)
                    or app._panel_job is not None
                    or bool(app._panel_dirty)):
                raise RuntimeError(f"{name}: timed activation scheduled page preparation")
            post_invalidation[name] = time.perf_counter() - started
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
        heartbeat.stop()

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
            "heartbeat_stall_max": heartbeat.stall_ms(),
            "samples": samples,
        }


def _numeric(value) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value))


def _latency(value) -> bool:
    return _numeric(value) and value >= 0


def _statistics(values) -> bool:
    return (isinstance(values, dict)
            and all(_latency(values.get(key)) for key in ("median", "p95", "max")))


def validate_report(report) -> list[str]:
    """Reject missing, incomplete, negative or non-finite measurements."""
    if not isinstance(report, dict):
        return ["report is not an object"]
    pages = tuple(ORDINARY) + tuple(HEAVY)
    expected_tabs = set(pages)
    expected_transitions = {f"{source}→{target}" for source in pages
                            for target in pages if source != target}
    errors: list[str] = []
    for key in ("tabs", "transitions", "post_invalidation", "click",
                "feedback_proxy", "dialogs", "update_controls"):
        if key not in report:
            errors.append(f"missing {key}")
    tabs = report.get("tabs")
    if isinstance(tabs, dict):
        if set(tabs) != expected_tabs:
            errors.append(f"unexpected tab set: {sorted(tabs)}")
        for name, values in tabs.items():
            if not _statistics(values):
                errors.append(f"invalid tab statistics for {name}")
    else:
        errors.append("tabs are not an object")
    transitions = report.get("transitions")
    if isinstance(transitions, dict):
        if set(transitions) != expected_transitions:
            errors.append(f"unexpected transition set ({len(transitions)} entries)")
        for key, values in transitions.items():
            if not _statistics(values):
                errors.append(f"invalid transition statistics for {key}")
    else:
        errors.append("transitions are not an object")
    post = report.get("post_invalidation")
    if isinstance(post, dict):
        if set(post) != expected_tabs:
            errors.append(f"unexpected post_invalidation set: {sorted(post)}")
        for name, value in post.items():
            if not _latency(value):
                errors.append(f"invalid post_invalidation value for {name}")
    else:
        errors.append("post_invalidation is not an object")
    for key in ("click", "feedback_proxy", "dialogs", "update_controls"):
        values = report.get(key)
        if not isinstance(values, dict):
            errors.append(f"{key} is not an object")
        elif not _statistics(values):
            errors.append(f"invalid {key} statistics")
    stall = report.get("heartbeat_stall_max")
    if not _numeric(stall) or stall < -1:
        errors.append("heartbeat stall is missing or not finite")
    return errors


def stall_budget_for(config: dict, mode: str, platform: str | None) -> float:
    if mode == "ci":
        override = config["ci"].get("platform_overrides", {}).get(platform or "", {})
        return float(override.get("heartbeat_stall_ms",
                                  config["ci"]["heartbeat_stall_ms"]))
    return float(config["reference"]["heartbeat_stall_ms"])


def evaluate(report: dict, config: dict, mode: str,
             platform: str | None = None) -> tuple[list[str], dict]:
    validation = validate_report(report)
    if validation:
        return [f"invalid report: {error}" for error in validation], {}
    reference = config["reference"]
    if mode == "ci":
        factor = float(config["ci"]["factor"])
        heavy_factor = float(config["ci"]["heavy_factor"])
        ordinary_budget = reference["ordinary_tabs_ms"] * factor
        feedback_budget = reference["feedback_ms"] * factor
        dialog_budget = reference["dialog_ms"] * factor
        update_budget = reference["update_controls_ms"] * factor
        post_budget = reference["post_invalidation_ms"] * factor
        heavy_budget = {name: value * heavy_factor
                        for name, value in reference["heavy_tabs_ms"].items()}
        stall_budget = stall_budget_for(config, mode, platform)
    else:
        ordinary_budget = reference["ordinary_tabs_ms"]
        feedback_budget = reference["feedback_ms"]
        dialog_budget = reference["dialog_ms"]
        update_budget = reference["update_controls_ms"]
        post_budget = reference["post_invalidation_ms"]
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
        if value > post_budget:
            failures.append(f"post_invalidation {name}: {value} ms > {post_budget} ms")
    # The full click includes the page switch; its target is the feedback
    # proxy below, so the total is reported but not gated against 100 ms.
    if report["feedback_proxy"]["p95"] > feedback_budget:
        failures.append(f"feedback proxy p95 {report['feedback_proxy']['p95']} ms > {feedback_budget} ms")
    if report["dialogs"]["median"] > dialog_budget:
        failures.append(f"dialog median {report['dialogs']['median']} ms > {dialog_budget} ms")
    if report["update_controls"]["p95"] > update_budget:
        failures.append(f"update_controls p95 {report['update_controls']['p95']} ms > {update_budget} ms")
    stall = report["heartbeat_stall_max"]
    if stall < 0:
        failures.append("event loop stall was not measured")
    elif stall > stall_budget:
        failures.append(f"event loop stall {stall} ms > {stall_budget} ms")
    budgets = {
        "ordinary_tabs_ms": ordinary_budget, "feedback_ms": feedback_budget,
        "heavy_tabs_ms": heavy_budget, "post_invalidation_ms": post_budget,
        "dialog_ms": dialog_budget, "update_controls_ms": update_budget,
        "heartbeat_stall_ms": stall_budget,
    }
    return failures, budgets


UNMEASURED_STALL = "event loop stall was not measured"


def fatal_failure(failure: str) -> bool:
    """Measurement and heartbeat failures block every budget policy."""
    return failure.startswith("invalid report:") or failure.startswith("event loop stall")


def policy_exit_code(failures: list[str], policy: str) -> int:
    """Measurement and heartbeat failures are fatal; latency follows policy."""
    if any(fatal_failure(failure) for failure in failures):
        return 1
    if failures and policy == "required":
        return 1
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("reference", "ci"), default="reference")
    parser.add_argument("--budget-policy", choices=("required", "informational"),
                        default="required")
    parser.add_argument("--platform-label", default="")
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args(argv[1:])
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    samples = int(config["ci"]["samples"] if args.mode == "ci"
                  else config["reference"]["samples"])
    report = measure(samples)
    failures, budgets = evaluate(report, config, args.mode,
                                 args.platform_label or None)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    payload = {"mode": args.mode, "budget_policy": args.budget_policy,
               "platform": args.platform_label or None,
               "performance_passed": not failures, "budgets": budgets,
               "report": report, "failures": failures}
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
        code = policy_exit_code(failures, args.budget_policy)
        if code == 0:
            print("responsiveness: INFORMATIONAL (budget overruns recorded)")
        return code
    print("responsiveness: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
