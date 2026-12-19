#!/usr/bin/env python3
"""Extract the stress JSON report from a log that also contains diagnostics.

The macOS wrapper prints library paths and the runtime identity before the
harness runs. Redirecting that whole output into stress.json would corrupt the
report, so the JSON document is located explicitly and validated.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REQUIRED = {"healthy", "windows_done", "bgerrors", "extra_bgerrors", "callback_errors"}


def fail(message: str) -> None:
    print(f"extract_json: {message}", file=sys.stderr)
    raise SystemExit(1)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--log", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv[1:])
    text = Path(args.log).read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    start = -1
    for index in range(len(lines) - 1, -1, -1):
        if lines[index].lstrip().startswith("{"):
            start = index
            break
    if start < 0:
        fail("no JSON object found in the log")
    candidate = "\n".join(lines[start:]).strip()
    try:
        report = json.loads(candidate)
    except json.JSONDecodeError as exc:
        fail(f"no complete JSON object in the log: {exc}")
    missing = REQUIRED - set(report)
    if missing:
        fail(f"stress report lacks {sorted(missing)}")
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                              encoding="utf-8")
    print(f"extract_json: OK ({report.get('seconds')} s, healthy={report.get('healthy')})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
