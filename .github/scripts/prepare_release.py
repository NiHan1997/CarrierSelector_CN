#!/usr/bin/env python3
"""Assemble and verify the exact four user release assets.

Exactly one artifact per platform. Names, version and tag must agree; every
byte is hashed into SHA256SUMS.txt and verified again. The script refuses
partial or duplicated uploads: a missing artifact is an error, not a warning.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ARTIFACT_NAMES, CHECKSUMS_NAME, VERSION  # noqa: E402

def fail(message: str) -> None:
    print(f"prepare_release: {message}", file=sys.stderr)
    raise SystemExit(1)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def collect(source: Path) -> dict[str, Path]:
    expected = set(ARTIFACT_NAMES.values())
    found: dict[str, Path] = {}
    for path in source.rglob("*"):
        if not path.is_file():
            continue
        name = path.name
        if name not in expected:
            continue
        if name in found:
            fail(f"duplicate asset: {name}")
        found[name] = path
    missing = expected - set(found)
    if missing:
        fail(f"missing assets: {sorted(missing)}")
    return found


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--artifacts", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--version", default=VERSION)
    parser.add_argument("--tag", default="")
    args = parser.parse_args(argv[1:])

    if args.version != VERSION:
        fail(f"requested version {args.version} != {VERSION}")
    if args.tag and args.tag != f"v{VERSION}":
        fail(f"tag {args.tag} does not match asset version {VERSION}")

    source = Path(args.artifacts).resolve()
    assets = collect(source)

    out = Path(args.out).resolve()
    if out.exists():
        fail(f"destination already exists: {out}")
    out.mkdir(parents=True)

    rows = []
    for name in sorted(assets):
        target = assets[name]
        destination = out / name
        shutil.copy2(target, destination)
        rows.append(f"{sha256(destination)}  {name}")
    checksums = out / CHECKSUMS_NAME
    checksums.write_text("\n".join(rows) + "\n", encoding="utf-8")

    for line in checksums.read_text(encoding="utf-8").splitlines():
        digest, name = line.split("  ", 1)
        if sha256(out / name) != digest:
            fail(f"checksum verification failed: {name}")
    print(json.dumps({"version": VERSION, "tag": args.tag,
                      "assets": {name: (out / name).stat().st_size for name in sorted(assets)},
                      "sha256sums": str(checksums)}, indent=2))
    print(f"prepare_release: OK ({len(assets)} assets)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
