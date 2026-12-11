#!/usr/bin/env python3
"""Verify the extracted Python runtime identity.

Run this with the extracted interpreter after the archive SHA-256 was checked
by the runtime action. It proves the interpreter itself is 3.14.10 and lives
in the CI runtime directory; export CS_PYTHON for later steps.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / ".github" / "runtime.json"
EXPECTED = (3, 14, 10)


def fail(message: str) -> None:
    print(f"verify_runtime: {message}", file=sys.stderr)
    raise SystemExit(1)


def main() -> int:
    key = os.environ.get("CS_RUNTIME_KEY", "")
    data = json.loads(RUNTIME.read_text(encoding="utf-8"))
    platforms = data["python"]["platforms"]
    if key not in platforms:
        fail(f"unknown runtime key {key!r}")
    expected = platforms[key]
    actual_sha = os.environ.get("CS_PYTHON_ARCHIVE_SHA", "")
    if actual_sha != expected["sha256"]:
        fail(f"archive SHA {actual_sha!r} does not match the pinned {expected['sha256']}")
    if sys.version_info[:3] != EXPECTED:
        fail(f"Python is {sys.version_info[:3]}, expected {EXPECTED}")
    if not os.path.normcase(str(Path(sys.base_prefix).resolve())).startswith(
            os.path.normcase(str((ROOT / ".runtime").resolve()))):
        fail(f"interpreter is not the CI runtime: {sys.base_prefix}")
    env_file = os.environ.get("GITHUB_ENV")
    if env_file:
        with open(env_file, "a", encoding="utf-8") as handle:
            handle.write(f"CS_PYTHON={sys.executable}\n")
    print(f"verify_runtime: OK ({expected['file']}, {sys.version.split()[0]})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
