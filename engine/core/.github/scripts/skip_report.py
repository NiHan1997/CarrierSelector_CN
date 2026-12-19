#!/usr/bin/env python3
"""Collect every unittest skip with its reason and reject unexplained ones.

The build gate runs both suites (`-s .` and `-s tests`); their verbose output
is the only combined record of what was skipped and why. A new skip reason is
a change in test coverage, so it fails the build until the policy file is
updated deliberately. Expected counts come from count_tests.py, so adding
tests never needs a policy edit.

Usage: skip_report.py --log build.log --counts counts.json --platform LABEL --out reports
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
POLICY = ROOT / ".github" / "skip-policy.json"
RAN = re.compile(r"^Ran (\d+) tests? in ", re.MULTILINE)
SKIP = re.compile(r"\.\.\. skipped ['\"](.*)['\"]")


def fail(message: str) -> None:
    print(f"skip_report: {message}", file=sys.stderr)
    raise SystemExit(1)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--log", required=True)
    parser.add_argument("--counts", required=True)
    parser.add_argument("--platform", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv[1:])

    policy = json.loads(POLICY.read_text(encoding="utf-8"))
    text = Path(args.log).read_text(encoding="utf-8", errors="replace")
    totals = [int(value) for value in RAN.findall(text)]
    if not totals:
        fail("the log contains no 'Ran N tests' line; the suites did not run")
    counts = json.loads(Path(args.counts).read_text(encoding="utf-8"))
    expected_suites = [int(counts["root"]), int(counts["tests"])]
    if totals != expected_suites:
        fail(f"suite counts are {totals}, expected {expected_suites}")
    executed = sum(totals)

    reasons = [reason for reason in SKIP.findall(text)]
    allowed = policy["allowed_skip_reasons"]
    unknown = sorted({reason for reason in reasons
                      if not any(marker in reason for marker in allowed)})
    counted = Counter(reasons)
    report = {
        "platform": args.platform,
        "suites": len(totals),
        "executed": executed,
        "skipped": len(reasons),
        "reasons": dict(sorted(counted.items())),
        "unknown": unknown,
    }
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"skip-report-{args.platform}.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = [f"## Skips on {args.platform}", "",
             f"Executed: {executed}; skipped: {len(reasons)}", ""]
    lines += [f"- {count}x — {reason}" for reason, count in sorted(counted.items())]
    (out / f"skip-report-{args.platform}.md").write_text("\n".join(lines) + "\n",
                                                        encoding="utf-8")
    if unknown:
        fail("skip reasons outside the policy: " + "; ".join(unknown))
    print(f"skip_report: OK ({executed} tests, {len(reasons)} skips, all reasons allowed)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
