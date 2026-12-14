#!/usr/bin/env python3
"""Re-evaluate a stored responsiveness report under the current policy.

The stored report is never modified. The new document records the absolute
budget result, the drift from the pinned baselines, and the measurement and
evaluation SHAs that produced it.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import measure_responsiveness as responsiveness  # noqa: E402

METRIC_KEYS = (
    "tabs", "transitions", "post_invalidation", "click",
    "feedback_proxy", "dialogs", "update_controls",
)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def metrics(report: dict) -> dict[str, float]:
    values: dict[str, float] = {}
    for name, stats in report["tabs"].items():
        values[f"tabs:{name}"] = stats["median"]
    for key, stats in report["transitions"].items():
        values[f"transition:{key}"] = stats["median"]
    for name, value in report["post_invalidation"].items():
        values[f"post_invalidation:{name}"] = value
    values["click:median"] = report["click"]["median"]
    values["feedback:p95"] = report["feedback_proxy"]["p95"]
    values["dialogs:median"] = report["dialogs"]["median"]
    values["update_controls:p95"] = report["update_controls"]["p95"]
    values["heartbeat:max"] = report["heartbeat_stall_max"]
    return values


def drift_failures(report: dict, baselines: list[dict], fraction: float,
                   floor_ms: float) -> list[str]:
    values = metrics(report)
    limits: dict[str, float] = {}
    for baseline in baselines:
        for key, value in metrics(baseline).items():
            limits[key] = max(limits.get(key, float("-inf")), value)
    failures: list[str] = []
    for key, value in values.items():
        if key not in limits:
            failures.append(f"drift baseline is missing {key}")
            continue
        limit = limits[key] + max(fraction * limits[key], floor_ms)
        if value > limit:
            failures.append(f"drift {key}: {value} ms > {limit:.1f} ms")
    return failures


def load_report(path: Path) -> tuple[dict, int]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    report = payload.get("report", payload)
    return report, payload.get("mode", "ci")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", required=True)
    parser.add_argument("--config", default=str(responsiveness.CONFIG))
    parser.add_argument("--baseline", action="append", default=[])
    parser.add_argument("--mode", choices=("reference", "ci"), default=None)
    parser.add_argument("--budget-policy", choices=("required", "informational"),
                        default="required")
    parser.add_argument("--platform", default="")
    parser.add_argument("--measurement-sha", default="")
    parser.add_argument("--evaluation-sha", default="")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv[1:])

    report_path = Path(args.report)
    inputs = [report_path.resolve()] + [Path(path).resolve() for path in args.baseline]
    if Path(args.out).resolve() in inputs:
        print("reevaluate: refusing to overwrite an input report", file=sys.stderr)
        return 1
    report, stored_mode = load_report(report_path)
    mode = args.mode or stored_mode
    config = json.loads(Path(args.config).read_text(encoding="utf-8"))
    baselines = [load_report(Path(path))[0] for path in args.baseline]

    validation = responsiveness.validate_report(report)
    if not validation:
        for baseline in baselines:
            validation += responsiveness.validate_report(baseline)
    if validation:
        document = {
            "mode": mode,
            "platform": args.platform or None,
            "budget_policy": args.budget_policy,
            "measurement_sha": args.measurement_sha,
            "evaluation_sha": args.evaluation_sha,
            "report_sha256": sha256(report_path),
            "config_sha256": sha256(Path(args.config)),
            "validation_errors": validation,
            "performance_passed": False,
            "exit_code": 1,
        }
    else:
        absolute, budgets = responsiveness.evaluate(report, config, mode,
                                                    args.platform or None)
        drift_config = config["drift"][mode]
        drift = drift_failures(report, baselines, float(drift_config["fraction"]),
                               float(drift_config["floor_ms"])) if baselines else []
        failures = absolute + drift
        exit_code = responsiveness.policy_exit_code(failures, args.budget_policy)
        document = {
            "mode": mode,
            "platform": args.platform or None,
            "budget_policy": args.budget_policy,
            "measurement_sha": args.measurement_sha,
            "evaluation_sha": args.evaluation_sha,
            "report_sha256": sha256(report_path),
            "config_sha256": sha256(Path(args.config)),
            "baseline_sha256": [sha256(Path(path)) for path in args.baseline],
            "budgets": budgets,
            "absolute_failures": absolute,
            "drift_failures": drift,
            "fatal_failures": [item for item in failures
                               if responsiveness.fatal_failure(item)],
            "performance_passed": not failures,
            "exit_code": exit_code,
        }
    Path(args.out).write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n",
                              encoding="utf-8")
    print(json.dumps(document, ensure_ascii=False, indent=2))
    return int(document["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
