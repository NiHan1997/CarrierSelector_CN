#!/usr/bin/env python3
"""Regenerate CarrierSelector-7.0.2 core SHA-256 manifest and provenance.

The historical 7.0.0 and 7.0.1 manifests/provenance files are read-only inputs
and are left untouched. The new provenance links the 7.0.2 manifest to the
7.0.1 parent and declares every changed build input.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CORE = ROOT / "engine" / "core"
sys.path.insert(0, str(CORE))
from release_info import APP_VERSION, MANIFEST_NAME, PROVENANCE_NAME  # noqa: E402

PARENT_MANIFEST = "CarrierSelector-7.0.2-SHA256.txt"
PARENT_PROVENANCE = "CarrierSelector-7.0.2-PROVENANCE.json"
PARENT_MANIFEST_SHA256 = "d5ec22319b388280fcbc6ae27d503b1ab1d2ef2e318db1845ce3555bd075d14e"
PARENT_PROVENANCE_SHA256 = "7d835d2faa2f3c1419088283b5339c0498a59d01e0cfb524c5da45a2291071d7"
SCOPE = (
    "CarrierSelector 7.1.1 patch based on the frozen 7.0.2 core snapshot: "
    "informative post-reboot progress and rollback diagnostics in wait_for_plan / "
    "execute_plan (BUG-1, preserving VERIFY_TIMEOUT = 90), strict exact=True default "
    "matching in wait_for_plan (BUG-3), updated release_info APP_VERSION = 7.1.1, "
    "and historical 7.0.0/7.0.1/7.0.2 manifests preserved unchanged. Apple signature, "
    "cache integrity, device identity, recovery and stock downgrade protection checks "
    "remain unchanged."
)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_parent_manifest(path: Path) -> dict[str, str]:
    rows = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        digest, relative = line.split("  ", 1)
        rows[relative] = digest
    return rows


def main() -> int:
    parent_path = CORE / PARENT_MANIFEST
    parent_provenance = CORE / PARENT_PROVENANCE
    if not parent_path.is_file() or not parent_provenance.is_file():
        raise SystemExit("7.0.2 parent manifest/provenance is missing")
    if sha256(parent_path) != PARENT_MANIFEST_SHA256:
        raise SystemExit("7.0.2 parent manifest does not match pinned 7.0.2 snapshot")
    if sha256(parent_provenance) != PARENT_PROVENANCE_SHA256:
        raise SystemExit("7.0.2 parent provenance does not match pinned 7.0.2 snapshot")
    parent_rows = read_parent_manifest(parent_path)
    provenance_path = CORE / PROVENANCE_NAME
    provenance = {
        "release": APP_VERSION,
        "parent": "CarrierSelector 7.0.2 (frozen 7.0.2 core snapshot)",
        "parent_manifest": PARENT_MANIFEST,
        "parent_manifest_sha256": sha256(parent_path),
        "parent_provenance": PARENT_PROVENANCE,
        "parent_provenance_sha256": sha256(parent_provenance),
        "scope": SCOPE,
        "changed_files": {PROVENANCE_NAME: {"parent_sha256": None, "release_sha256": None}},
        "self_hash": None,
        "historical": "RC3/RC4/RC5, 7.0.0, 7.0.1 and 7.0.2 manifests and provenance files are preserved unchanged.",
    }
    provenance_path.write_text(json.dumps(provenance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    spec = importlib.util.spec_from_file_location("verify_tree", CORE / ".github" / "scripts" / "verify_tree.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    paths = set(module.required_inputs())
    # Retain the extra audited root files that were present in the 7.0.1 manifest.
    for relative in parent_rows:
        if relative not in (MANIFEST_NAME, PROVENANCE_NAME) and (CORE / relative).is_file():
            paths.add(relative)
    paths.add(PROVENANCE_NAME)
    paths.discard(MANIFEST_NAME)
    rows = {relative: sha256(CORE / relative) for relative in sorted(paths)}

    changed = {PROVENANCE_NAME: {"parent_sha256": None, "release_sha256": None}}
    for relative in sorted(rows):
        if relative == PROVENANCE_NAME:
            continue
        if parent_rows.get(relative) == rows[relative]:
            continue
        changed[relative] = {
            "parent_sha256": parent_rows.get(relative),
            "release_sha256": rows[relative],
        }
    provenance["changed_files"] = changed
    provenance_path.write_text(json.dumps(provenance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    rows[PROVENANCE_NAME] = sha256(provenance_path)
    manifest_path = CORE / MANIFEST_NAME
    manifest_path.write_text(
        "".join(f"{digest}  {relative}\n" for relative, digest in sorted(rows.items())),
        encoding="utf-8",
    )
    print(f"Wrote {MANIFEST_NAME} ({len(rows)} inputs) and {PROVENANCE_NAME} ({len(changed)} changed)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
