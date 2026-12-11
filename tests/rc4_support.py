"""Helpers for running the ported v6.5.2 scenarios against the 7.0 core.

The 7.0 write path requires a package manifest with both ``target`` and
``prepared_from`` and a device snapshot with top-level identity fields.  These
helpers build those records from the same line the old scenarios already use,
so the scenarios keep testing their original subject instead of the new gate.
"""
from __future__ import annotations

import functools
import unittest
from pathlib import Path

import carrier_app

FULL_CATALOG = Path(__file__).resolve().parents[1] / "embedded_catalog" / "full-v64"


def requires_full_catalog(method):
    """Skip only when the external 6.5 test catalog is not available."""
    @functools.wraps(method)
    def wrapper(*args, **kwargs):
        if not FULL_CATALOG.is_dir():
            raise unittest.SkipTest("full 6.5 catalog is not part of the frozen lean tree")
        return method(*args, **kwargs)
    return wrapper

IDENTITY = ("product", "hardware", "version", "build")


def target(line: dict[str, object]) -> dict[str, str]:
    return {key: str(line[key]) for key in IDENTITY if line.get(key)}


def manifest(line: dict[str, object], **extra: object) -> dict[str, object]:
    record: dict[str, object] = {
        "selector_sha256": carrier_app.selector_digest(line),
        "target": target(line),
        "prepared_from": target(line),
    }
    record.update(extra)
    return record


def overview(*lines: dict[str, object], udid: str = "FAKE-UDID-0001",
             **identity: object) -> dict[str, object]:
    first = lines[0] if lines else {}
    record: dict[str, object] = {"udid": udid, "lines": list(lines)}
    for key in IDENTITY:
        record[key] = identity.get(key, first.get(key, ""))
    return record
