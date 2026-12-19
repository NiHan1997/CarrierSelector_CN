#!/usr/bin/env python3
"""Verify the frozen 7.0.2 source tree without third-party dependencies.

Checks performed:
  1. The version manifest covers every required build input and every listed
     digest matches the file bytes.
  2. The version provenance file links its audited parent, every release hash
     matches, and every file whose digest differs from the parent manifest is
     declared in changed_files (except the manifest and provenance file
     themselves, which cannot record their own digests).
  3. No AppleDouble (._*) files are present outside ignored build directories.
  4. The committed lean catalog is not excluded by .gitignore.
  5. The manifest covers every required build input; extra files such as
     .github/ are allowed and are not build inputs.

This mirrors build_native.verify_candidate_sources() but stays import-free so
it can run before any dependency is installed. The build itself re-runs the
authoritative gate inside build_native.py.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from release_info import APP_VERSION as VERSION, MANIFEST_NAME as MANIFEST, PROVENANCE_NAME as PROVENANCE  # noqa: E402

IGNORED_APPLEDOUBLE_ROOTS = {".git", "build-output", ".runtime", "out", "dist"}
EXPECTED_PARENT_MANIFEST = "CarrierSelector-7.0.2-SHA256.txt"
EXPECTED_PARENT_PROVENANCE = "CarrierSelector-7.0.2-PROVENANCE.json"
EXPECTED_PARENT_MANIFEST_SHA256 = "d5ec22319b388280fcbc6ae27d503b1ab1d2ef2e318db1845ce3555bd075d14e"
EXPECTED_PARENT_PROVENANCE_SHA256 = "7d835d2faa2f3c1419088283b5339c0498a59d01e0cfb524c5da45a2291071d7"

REQUIRED_FILES = {
    "BUILD-macOS.command", "requirements-build.txt", "SOURCE-SHA256.txt",
    "SOURCE-SHA256-ORIGINAL.txt", "RC3-SHA256.txt", "RC4-SHA256.txt",
    "RC5-SHA256.txt", "RC4-PROVENANCE.json", "RC5-PROVENANCE.json",
    PROVENANCE, "ORIGINAL-LICENSE", "ORIGINAL-THIRD_PARTY_NOTICES.md",
}
REQUIRED_DIRS = ("carrier_cdn", "tools", "legacy_fixtures", "assets",
                 "embedded_catalog", "tests")


def fail(message: str) -> None:
    print(f"verify_tree: {message}", file=sys.stderr)
    raise SystemExit(1)


def read_manifest(path: Path) -> dict[str, str]:
    rows: dict[str, str] = {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        parts = line.split(maxsplit=1)
        if len(parts) != 2 or not re.fullmatch(r"[0-9a-f]{64}", parts[0]):
            fail(f"invalid manifest row {number}")
        digest, relative = parts
        candidate = Path(relative)
        if (candidate.is_absolute() or candidate.as_posix() != relative
                or ".." in candidate.parts or relative in rows
                or relative == MANIFEST or "\\" in relative):
            fail(f"unsafe or duplicate manifest path: {relative}")
        target = ROOT / candidate
        if (any((ROOT / parent).is_symlink() for parent in (candidate, *candidate.parents))
                or not target.is_file() or not target.resolve().is_relative_to(ROOT)):
            fail(f"missing or unsafe source: {relative}")
        if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
            fail(f"source differs from the frozen manifest: {relative}")
        rows[relative] = digest
    if not rows:
        fail("empty manifest")
    return rows


def required_inputs() -> set[str]:
    required = set(REQUIRED_FILES)
    required.update(path.name for path in ROOT.glob("*.py"))
    for directory in REQUIRED_DIRS:
        base = ROOT / directory
        if not base.is_dir() or base.is_symlink():
            fail(f"missing or unsafe source directory: {directory}")
        for path in base.rglob("*"):
            if path.is_symlink():
                fail(f"unexpected symlink in build input: {path}")
            if not path.is_file():
                continue
            relative = path.relative_to(ROOT)
            if directory not in ("assets", "embedded_catalog") and "__pycache__" in relative.parts:
                continue
            required.add(relative.as_posix())
    if not (ROOT / "embedded_catalog" / "catalog.json").is_file():
        fail("frozen catalog is missing")
    return required


def read_parent_manifest(path: Path) -> dict[str, str]:
    rows: dict[str, str] = {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        parts = line.split("  ", 1)
        if len(parts) != 2 or not re.fullmatch(r"[0-9a-f]{64}", parts[0]):
            fail(f"invalid parent manifest row {number}")
        digest, relative = parts
        if not relative or relative in rows:
            fail(f"duplicate or empty parent manifest path: {relative}")
        rows[relative] = digest
    if not rows:
        fail("empty parent manifest")
    return rows


def check_provenance(rows: dict[str, str]) -> None:
    data = json.loads((ROOT / PROVENANCE).read_text(encoding="utf-8"))
    if data.get("release") != VERSION:
        fail(f"provenance release is {data.get('release')!r}, expected {VERSION}")
    if data.get("parent_manifest") != EXPECTED_PARENT_MANIFEST:
        fail(f"provenance parent_manifest is {data.get('parent_manifest')!r}, expected {EXPECTED_PARENT_MANIFEST}")
    if data.get("parent_provenance") != EXPECTED_PARENT_PROVENANCE:
        fail(f"provenance parent_provenance is {data.get('parent_provenance')!r}, expected {EXPECTED_PARENT_PROVENANCE}")
    parent_manifest = ROOT / str(data["parent_manifest"])
    parent_provenance = ROOT / str(data["parent_provenance"])
    parent_manifest_sha = hashlib.sha256(parent_manifest.read_bytes()).hexdigest()
    parent_provenance_sha = hashlib.sha256(parent_provenance.read_bytes()).hexdigest()
    if parent_manifest_sha != data["parent_manifest_sha256"]:
        fail("parent manifest digest does not match provenance")
    if parent_provenance_sha != data["parent_provenance_sha256"]:
        fail("parent provenance digest does not match provenance")
    if parent_manifest_sha != EXPECTED_PARENT_MANIFEST_SHA256:
        fail("parent manifest is not the expected 7.0.2 manifest")
    if parent_provenance_sha != EXPECTED_PARENT_PROVENANCE_SHA256:
        fail("parent provenance is not the expected 7.0.2 provenance")
    parent_rows = read_parent_manifest(parent_manifest)
    changed = data["changed_files"]
    for relative, row in changed.items():
        if relative == PROVENANCE:
            if row.get("release_sha256") is not None:
                fail("provenance must not record its own digest")
            continue
        target = ROOT / relative
        if not target.is_file():
            fail(f"provenance lists a missing file: {relative}")
        if hashlib.sha256(target.read_bytes()).hexdigest() != row["release_sha256"]:
            fail(f"provenance release hash mismatch: {relative}")
        if "parent_sha256" in row and row["parent_sha256"] != parent_rows.get(relative):
            fail(f"provenance parent hash mismatch: {relative}")
    for relative, digest in rows.items():
        if relative in (MANIFEST, PROVENANCE):
            continue
        if parent_rows.get(relative) == digest:
            continue
        row = changed.get(relative)
        if row is None:
            fail(f"changed file is not declared in provenance: {relative}")
        if row.get("release_sha256") != digest:
            fail(f"provenance release hash does not match manifest: {relative}")


def check_appledouble() -> None:
    import os
    for directory, dirs, files in os.walk(ROOT):
        current = Path(directory)
        if current == ROOT:
            dirs[:] = [name for name in dirs if name not in IGNORED_APPLEDOUBLE_ROOTS]
        for name in files:
            if name.startswith("._"):
                fail(f"AppleDouble file in the source tree: {current.relative_to(ROOT) / name}")


def check_gitignore() -> None:
    text = (ROOT / ".gitignore").read_text(encoding="utf-8")
    for line in text.splitlines():
        if line.strip() in ("/embedded_catalog/", "embedded_catalog/"):
            fail(".gitignore excludes the committed lean catalog")



def main() -> int:
    rows = read_manifest(ROOT / MANIFEST)
    required = required_inputs()
    missing = required - rows.keys()
    if missing:
        fail(f"unmanifested build inputs: {sorted(missing)[:8]}")
    check_provenance(rows)
    check_appledouble()
    check_gitignore()
    print(f"verify_tree: OK ({len(rows)} frozen inputs, provenance and tree hygiene)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
