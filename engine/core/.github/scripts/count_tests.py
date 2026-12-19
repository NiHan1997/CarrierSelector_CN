#!/usr/bin/env python3
"""Count the tests the loader actually discovers, without running them.

The skip policy must not hard-code a test count: every release may add tests.
This script loads both frozen suites in the same environment as the build and
writes the expected counts, which skip_report.py compares with the executed
totals.
"""
from __future__ import annotations

import argparse
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def count(suite: unittest.TestSuite) -> int:
    total = 0
    pending = [suite]
    while pending:
        item = pending.pop()
        if isinstance(item, unittest.TestSuite):
            pending.extend(item)
        else:
            total += 1
    return total


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv[1:])
    counts = {}
    for name, directory in (("root", "."), ("tests", "tests")):
        start = ROOT / directory
        sys.path.insert(0, str(start))
        suite = unittest.TestLoader().discover(str(start), top_level_dir=str(start))
        counts[name] = count(suite)
    Path(args.out).write_text(json.dumps(counts, indent=2) + "\n", encoding="utf-8")
    print(f"count_tests: root={counts['root']} tests={counts['tests']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
