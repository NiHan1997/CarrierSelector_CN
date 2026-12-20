#!/usr/bin/env python3
"""Build the publishable source archive and verify it after a clean unpack.

The archive has the required root CarrierSelector-7.0.0/ and contains the
frozen build inputs. Build output, local environments, logs and internal work
files are excluded. Python's tarfile does not synthesize AppleDouble files, and
the result is unpacked into an empty directory and checked against the frozen
manifest and provenance before the artifact is accepted.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tarfile
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import SOURCE_NAME, VERSION  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
PREFIX = SOURCE_NAME.removesuffix("-source.tar.gz")
EXCLUDED_DIRS = {".git", ".runtime", "build-output", "dist", "out", "work",
                 "logs", "__pycache__", ".venv"}
EXCLUDED_NAMES = {".DS_Store"}
EXCLUDED_SUFFIXES = {".pyc", ".log"}


def fail(message: str) -> None:
    print(f"make_source_archive: {message}", file=sys.stderr)
    raise SystemExit(1)


def allowed(relative: Path) -> bool:
    # Branding layout must survive a clean checkout and a source unpack.
    if relative.as_posix() == '.github/dmg/.DS_Store':
        return True
    if any(part in EXCLUDED_DIRS for part in relative.parts):
        return False
    name = relative.name
    if name in EXCLUDED_NAMES or name.startswith("._"):
        return False
    if relative.suffix in EXCLUDED_SUFFIXES:
        return False
    if name.startswith("phone-state-") and name.endswith(".json"):
        return False
    return True


def build(out: Path) -> None:
    if out.exists():
        out.unlink()
    with tarfile.open(out, "w:gz", format=tarfile.PAX_FORMAT) as archive:
        for path in sorted(ROOT.rglob("*")):
            relative = path.relative_to(ROOT)
            if not allowed(relative):
                continue
            if path.is_symlink():
                fail(f"unexpected symlink in sources: {relative}")
            if not path.is_file():
                continue
            archive.add(path, arcname=f"{PREFIX}/{relative.as_posix()}", recursive=False)


def verify(archive_path: Path) -> None:
    with tarfile.open(archive_path, "r:gz") as archive:
        members = archive.getmembers()
        names = [member.name for member in members]
        if any(name.split("/")[-1].startswith("._") for name in names):
            fail("AppleDouble member in the source archive")
        if any(not (name == PREFIX or name.startswith(PREFIX + "/")) for name in names):
            fail("member outside the required root")
        if any(name.startswith("/") or ".." in Path(name).parts for name in names):
            fail("unsafe member path")
        with tempfile.TemporaryDirectory(prefix="cs-source-check-") as temp:
            archive.extractall(temp)
            root = Path(temp) / PREFIX
            manifest = root / f"CarrierSelector-{VERSION}-SHA256.txt"
            rows = 0
            for line in manifest.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                digest, relative = line.split(maxsplit=1)
                target = root / relative
                if not target.is_file():
                    fail(f"archive misses a frozen input: {relative}")
                if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
                    fail(f"archive input differs: {relative}")
                rows += 1
            provenance = json.loads((root / f"CarrierSelector-{VERSION}-PROVENANCE.json")
                                    .read_text(encoding="utf-8"))
            for relative, row in provenance["changed_files"].items():
                expected = row.get("release_sha256")
                if expected is None:
                    continue
                if hashlib.sha256((root / relative).read_bytes()).hexdigest() != expected:
                    fail(f"provenance hash mismatch after unpack: {relative}")
            if any(path.name.startswith("._") for path in root.rglob("*")):
                fail("AppleDouble file appeared after a clean unpack")
            if not (root / ".github" / "dmg" / ".DS_Store").is_file():
                fail("DMG branding .DS_Store missing after clean unpack")
    print(f"make_source_archive: OK ({rows} inputs verified after clean unpack)")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--out")
    group.add_argument("--out-dir")
    args = parser.parse_args(argv[1:])
    if args.out_dir:
        Path(args.out_dir).mkdir(parents=True, exist_ok=True)
        out = (Path(args.out_dir) / SOURCE_NAME).resolve()
    else:
        out = Path(args.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    build(out)
    if out.name != SOURCE_NAME:
        fail(f"archive name must be {SOURCE_NAME}")
    verify(out)
    print(json.dumps({"archive": str(out), "size": out.stat().st_size,
                      "sha256": hashlib.sha256(out.read_bytes()).hexdigest()}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
