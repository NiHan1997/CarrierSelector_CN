#!/usr/bin/env python3
"""Build, extract and compare deterministic manifests of a ZIP artifact.

The manifest records everything a user would observe after unpacking: the
member set, each member's type, size, SHA-256 and permission bits. Two ZIP
files with identical manifests deliver identical distributions even when
their compression differs. Reading every member also verifies its CRC.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import sys
import zipfile
from pathlib import Path

SCHEMA = 1
COMPRESSION = {
    zipfile.ZIP_STORED: "stored",
    zipfile.ZIP_DEFLATED: "deflated",
    zipfile.ZIP_BZIP2: "bzip2",
    zipfile.ZIP_LZMA: "lzma",
}
REQUIRED_LINUX_CHECKS = (
    "artifact checksum",
    "zip member paths",
    "single top-level folder",
    "constant application folder",
    "no development materials",
    "no local paths or secrets in text files",
    "user README",
    "executable",
    "ELF architecture",
    "dependency closure",
    "GLIBC baseline 2.35",
    "bundled Tcl/Tk libraries",
    "Tk links libXft",
    "Tk links libfontconfig",
    "packaged font report runs",
    "packaged font system",
    "packaged scalable families",
    "packaged 11 pt bold",
    "packaged long-string measurement",
    "packaged Tcl libraries loaded from the bundle",
    "frozen self-test",
    "GUI capture pass",
)


def fail(message: str) -> None:
    print(f"zip_manifest: {message}", file=sys.stderr)
    raise SystemExit(1)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def member_mode(info: zipfile.ZipInfo) -> int:
    mode = (info.external_attr >> 16) & 0xFFFF
    kind = stat.S_IFMT(mode)
    if kind not in (0, stat.S_IFREG):
        fail(f"member is not a regular file: {info.filename!r} (mode {mode:o})")
    if mode & 0o7000:
        fail(f"unexpected special permission bits: {info.filename!r} (mode {mode:o})")
    permissions = mode & 0o777
    if not permissions & 0o400:
        fail(f"member is not owner-readable: {info.filename!r} (mode {mode:o})")
    return permissions


def safe_member_name(name: str) -> Path:
    path = Path(name)
    if (not name or "\\" in name or name.startswith("/")
            or path.as_posix() != name or ".." in path.parts
            or name.endswith("/")):
        fail(f"unsafe member path: {name!r}")
    return path


def read_members(archive: zipfile.ZipFile) -> list[dict]:
    rows = []
    seen: set[str] = set()
    for info in archive.infolist():
        safe_member_name(info.filename)
        if info.is_dir():
            fail(f"directory member: {info.filename!r}")
        if info.filename in seen:
            fail(f"duplicate member: {info.filename!r}")
        seen.add(info.filename)
        if info.flag_bits & 0x1:
            fail(f"encrypted member: {info.filename!r}")
        if info.compress_type not in COMPRESSION:
            fail(f"unsupported compression {info.compress_type}: {info.filename!r}")
        try:
            data = archive.read(info)
        except (zipfile.BadZipFile, RuntimeError) as error:
            fail(f"cannot verify {info.filename!r}: {error}")
        if len(data) != info.file_size:
            fail(f"size mismatch for {info.filename!r}: {len(data)} != {info.file_size}")
        mode = member_mode(info)
        rows.append({
            "path": info.filename,
            "type": "file",
            "size": len(data),
            "sha256": sha256_bytes(data),
            "mode": f"{mode:04o}",
            "compress_type": info.compress_type,
            "compression": COMPRESSION[info.compress_type],
            "compressed_size": info.compress_size,
        })
    if not rows:
        fail("empty archive")
    rows.sort(key=lambda row: row["path"])
    return rows


def compression_counts(rows: list[dict]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["compression"]] = counts.get(row["compression"], 0) + 1
    return counts


def build_manifest(zip_path: Path, expect_compression: str | None) -> dict:
    if not zip_path.is_file():
        fail(f"missing archive: {zip_path}")
    try:
        with zipfile.ZipFile(zip_path) as archive:
            rows = read_members(archive)
    except zipfile.BadZipFile as error:
        fail(f"not a readable ZIP: {zip_path}: {error}")
    counts = compression_counts(rows)
    if expect_compression is not None:
        unexpected = {name: count for name, count in counts.items()
                      if name != expect_compression}
        if unexpected:
            fail(f"expected every member to be {expect_compression}, found {unexpected}")
    return {
        "schema": SCHEMA,
        "zip": {"name": zip_path.name, "size": zip_path.stat().st_size,
                "sha256": sha256_file(zip_path)},
        "members": rows,
        "summary": {"members": len(rows), "compression": counts},
    }


def extract_archive(zip_path: Path, destination: Path) -> dict:
    if destination.exists() and any(destination.iterdir()):
        fail(f"destination is not empty: {destination}")
    manifest = build_manifest(zip_path, None)
    destination.mkdir(parents=True, exist_ok=True)
    root = destination.resolve()
    with zipfile.ZipFile(zip_path) as archive:
        for row in manifest["members"]:
            target = destination / row["path"]
            if not target.resolve().is_relative_to(root):
                fail(f"member escapes the destination: {row['path']!r}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(row["path"]))
            os.chmod(target, int(row["mode"], 8))
    return manifest


def compare_manifests(old: dict, new: dict) -> dict:
    if old.get("schema") != SCHEMA or new.get("schema") != SCHEMA:
        fail("manifest schema mismatch")
    if old["zip"]["name"] != new["zip"]["name"]:
        fail(f"artifact names differ: {old['zip']['name']!r} vs {new['zip']['name']!r}")
    differences = []
    old_paths = [row["path"] for row in old["members"]]
    new_paths = [row["path"] for row in new["members"]]
    if old_paths != new_paths:
        missing = sorted(set(old_paths) - set(new_paths))
        extra = sorted(set(new_paths) - set(old_paths))
        differences.append({"path": "*", "field": "member set",
                            "old": missing, "new": extra})
    old_by_path = {row["path"]: row for row in old["members"]}
    new_by_path = {row["path"]: row for row in new["members"]}
    for path in sorted(set(old_by_path) & set(new_by_path)):
        for field in ("type", "size", "sha256", "mode"):
            if old_by_path[path][field] != new_by_path[path][field]:
                differences.append({"path": path, "field": field,
                                    "old": old_by_path[path][field],
                                    "new": new_by_path[path][field]})
    return {
        "schema": SCHEMA,
        "identical": not differences,
        "members": len(old_paths),
        "fields": ["path", "type", "size", "sha256", "mode"],
        "old": {"name": old["zip"]["name"], "size": old["zip"]["size"],
                "sha256": old["zip"]["sha256"],
                "compression": old["summary"]["compression"]},
        "new": {"name": new["zip"]["name"], "size": new["zip"]["size"],
                "sha256": new["zip"]["sha256"],
                "compression": new["summary"]["compression"]},
        "differences": differences,
    }


def check_side_binding(side: dict, name: str, size: int, digest: str, label: str) -> None:
    for field, actual in (("name", name), ("size", size), ("sha256", digest)):
        if side.get(field) != actual:
            fail(f"comparison {label} {field} does not match the archive: "
                 f"{side.get(field)!r} != {actual!r}")


def build_receipt(args) -> dict:
    comparison = json.loads(Path(args.comparison).read_text(encoding="utf-8"))
    acceptance = json.loads(Path(args.acceptance).read_text(encoding="utf-8"))
    published = Path(args.published)
    repacked = Path(args.repacked)
    published_size = published.stat().st_size
    published_sha = sha256_file(published)
    repacked_size = repacked.stat().st_size
    repacked_sha = sha256_file(repacked)
    if (published_size != args.expected_size
            or published_sha != args.expected_sha256):
        fail(f"published artifact differs from the pinned source: {published_size} bytes, {published_sha}")
    if comparison.get("schema") != SCHEMA:
        fail("comparison schema mismatch")
    if comparison.get("identical") is not True:
        fail("manifests differ; see the comparison output")
    check_side_binding(comparison.get("old", {}), published.name, published_size,
                       published_sha, "source")
    check_side_binding(comparison.get("new", {}), repacked.name, repacked_size,
                       repacked_sha, "repacked")
    if acceptance.get("label") != "Linux-x64":
        fail(f"acceptance label is {acceptance.get('label')!r}, expected 'Linux-x64'")
    for field, actual in (("artifact", repacked.name), ("size", repacked_size),
                          ("sha256", repacked_sha)):
        if acceptance.get(field) != actual:
            fail(f"acceptance {field} does not match the repacked archive: "
                 f"{acceptance.get(field)!r} != {actual!r}")
    checks = acceptance.get("checks")
    if not isinstance(checks, list) or not checks:
        fail("acceptance evidence has no checks")
    by_name: dict[str, str] = {}
    failures = []
    for row in checks:
        name = row.get("check")
        if not isinstance(name, str) or not name:
            fail("acceptance row without a check name")
        if name in by_name:
            fail(f"duplicate acceptance check: {name}")
        by_name[name] = row.get("status")
        if row.get("status") != "PASS":
            failures.append(name)
    if failures:
        fail(f"acceptance failed: {', '.join(failures[:5])}")
    missing = [name for name in REQUIRED_LINUX_CHECKS if by_name.get(name) != "PASS"]
    if missing:
        fail(f"acceptance evidence is missing required checks: {', '.join(missing[:5])}")
    return {
        "schema": SCHEMA,
        "verdict": "PASS",
        "run": {
            "repository": os.environ.get("GITHUB_REPOSITORY", ""),
            "commit": os.environ.get("GITHUB_SHA", ""),
            "workflow": os.environ.get("GITHUB_WORKFLOW_REF", ""),
            "run_id": os.environ.get("GITHUB_RUN_ID", ""),
            "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT", ""),
            "run_url": (f"{os.environ.get('GITHUB_SERVER_URL', '')}"
                        f"/{os.environ.get('GITHUB_REPOSITORY', '')}"
                        f"/actions/runs/{os.environ.get('GITHUB_RUN_ID', '')}"),
            "runner": f"{os.environ.get('RUNNER_OS', '')} {os.environ.get('RUNNER_ARCH', '')}",
        },
        "source": {
            "tag": args.tag,
            "asset_id": args.asset_id,
            "name": published.name,
            "size": published_size,
            "sha256": published_sha,
        },
        "repacked": {
            "name": repacked.name,
            "size": repacked_size,
            "sha256": repacked_sha,
            "ratio_percent": round(repacked_size * 100 / published_size, 3),
            "manifest_members": comparison.get("members"),
            "compression": comparison.get("new", {}).get("compression", {}),
        },
        "comparison": {"file": Path(args.comparison).name,
                       "identical": comparison.get("identical"),
                       "differences": comparison.get("differences", [])},
        "acceptance": {"file": Path(args.acceptance).name,
                       "artifact": acceptance.get("artifact"),
                       "size": acceptance.get("size"),
                       "sha256": acceptance.get("sha256"),
                       "checks": len(checks),
                       "failed": failures,
                       "required": list(REQUIRED_LINUX_CHECKS)},
    }


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)

    manifest = commands.add_parser("manifest")
    manifest.add_argument("--zip", required=True)
    manifest.add_argument("--out", required=True)
    manifest.add_argument("--expect-compression", choices=sorted(set(COMPRESSION.values())))

    extract = commands.add_parser("extract")
    extract.add_argument("--zip", required=True)
    extract.add_argument("--dest", required=True)

    compare = commands.add_parser("compare")
    compare.add_argument("--old", required=True)
    compare.add_argument("--new", required=True)
    compare.add_argument("--out", required=True)

    receipt = commands.add_parser("receipt")
    receipt.add_argument("--published", required=True)
    receipt.add_argument("--repacked", required=True)
    receipt.add_argument("--comparison", required=True)
    receipt.add_argument("--acceptance", required=True)
    receipt.add_argument("--tag", required=True)
    receipt.add_argument("--asset-id", required=True)
    receipt.add_argument("--expected-size", required=True, type=int)
    receipt.add_argument("--expected-sha256", required=True)
    receipt.add_argument("--out", required=True)

    args = parser.parse_args(argv[1:])
    if args.command == "manifest":
        payload = build_manifest(Path(args.zip), args.expect_compression)
        write_json(Path(args.out), payload)
        print(json.dumps({"zip": payload["zip"], "summary": payload["summary"]}))
    elif args.command == "extract":
        payload = extract_archive(Path(args.zip), Path(args.dest))
        print(f"zip_manifest: extracted {len(payload['members'])} members into {args.dest}")
    elif args.command == "compare":
        old = json.loads(Path(args.old).read_text(encoding="utf-8"))
        new = json.loads(Path(args.new).read_text(encoding="utf-8"))
        payload = compare_manifests(old, new)
        write_json(Path(args.out), payload)
        if not payload["identical"]:
            fail(f"manifests differ: {payload['differences'][:5]}")
        print(f"zip_manifest: identical ({payload['members']} members)")
    else:
        payload = build_receipt(args)
        write_json(Path(args.out), payload)
        print(f"zip_manifest: receipt PASS ({payload['source']['size']} -> "
              f"{payload['repacked']['size']} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
