#!/usr/bin/env python3
"""Create or update the DRAFT release and verify the uploaded bytes.

Publication is never automated. This script refuses to touch a published
release, proves that the remote tag still points at the tested commit,
uploads the verified assets, downloads them again and compares every byte.
Owner approval remains a manual action in the GitHub interface.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ARTIFACT_NAMES, CHECKSUMS_NAME, VERSION  # noqa: E402


def fail(message: str) -> None:
    print(f"draft_release: {message}", file=sys.stderr)
    raise SystemExit(1)


def gh(*arguments: str, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(["gh", *arguments], capture_output=True, text=True)
    if check and result.returncode != 0:
        fail(f"gh {' '.join(arguments)} failed: {result.stderr.strip()[:300]}")
    return result


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dist", required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--notes", required=True)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--verify-dir", required=True)
    args = parser.parse_args(argv[1:])

    tag = args.tag
    if tag != f"v{VERSION}":
        fail(f"tag {tag} does not match {VERSION}")
    dist = Path(args.dist).resolve()
    notes = Path(args.notes).resolve()
    verify = Path(args.verify_dir).resolve()
    if verify.exists():
        fail(f"verification directory already exists: {verify}")
    if not notes.is_file():
        fail(f"release notes are missing: {notes}")

    checksums = dist / CHECKSUMS_NAME
    if not checksums.is_file():
        fail(f"missing {CHECKSUMS_NAME}")
    for line in checksums.read_text(encoding="utf-8").splitlines():
        digest, name = line.split("  ", 1)
        if sha256(dist / name) != digest:
            fail(f"local checksum mismatch: {name}")
    assets = sorted(path.name for path in dist.iterdir()
                    if path.is_file() and path.name != CHECKSUMS_NAME)
    expected_names = sorted(ARTIFACT_NAMES.values())
    if assets != expected_names:
        fail(f"expected {expected_names}, found {assets}")

    os.environ["GH_REPO"] = args.repo
    tag_commit = gh("api", f"repos/{args.repo}/commits/{tag}", "--jq", ".sha").stdout.strip()
    if tag_commit != args.sha:
        fail(f"remote tag points at {tag_commit}, tested commit is {args.sha}")

    def find_release() -> tuple[str, bool] | None:
        # The listing endpoint includes drafts; /releases/tags/{tag} does not,
        # so a fresh draft would be invisible there.
        output = gh("api", "--paginate", f"repos/{args.repo}/releases",
                    "--jq", f'.[] | select(.tag_name == "{tag}") | [.id,.draft]|@tsv').stdout
        rows = [line.split("\t") for line in output.splitlines() if line.strip()]
        if not rows:
            return None
        if len(rows) > 1:
            fail(f"multiple releases use {tag}")
        return rows[0][0], rows[0][1] == "true"

    state = find_release()
    if state is not None:
        release_id, draft_flag = state
        if not draft_flag:
            fail("refusing to change a published release")
    else:
        gh("release", "create", tag, "--repo", args.repo, "--verify-tag", "--draft",
           "--title", f"CarrierSelector {VERSION}", "--notes-file", str(notes))
        state = find_release()
        if state is None:
            fail("the draft release is not visible in the release listing")
        release_id, draft_flag = state
        if not draft_flag:
            fail("the created release is not a draft")

    current = gh("api", f"repos/{args.repo}/releases/{release_id}",
                 "--jq", ".draft").stdout.strip()
    if current != "true":
        fail(f"release {release_id} is not a draft")

    upload = [str(dist / name) for name in assets] + [str(checksums)]
    gh("release", "upload", tag, *upload, "--repo", args.repo, "--clobber")

    after = gh("api", f"repos/{args.repo}/releases/{release_id}",
               "--jq", '.draft').stdout.strip()
    if after != "true":
        fail("release was published while assets were being uploaded")

    verify.mkdir(parents=True)
    gh("release", "download", tag, "--repo", args.repo, "--dir", str(verify))
    expected = sorted(path.name for path in dist.iterdir() if path.is_file())
    actual = sorted(path.name for path in verify.iterdir() if path.is_file())
    if expected != actual:
        fail(f"draft has unexpected assets: {actual}")
    for name in expected:
        if (dist / name).read_bytes() != (verify / name).read_bytes():
            fail(f"uploaded bytes differ: {name}")
    for line in (verify / CHECKSUMS_NAME).read_text(encoding="utf-8").splitlines():
        digest, name = line.split("  ", 1)
        if sha256(verify / name) != digest:
            fail(f"downloaded checksum mismatch: {name}")
    is_draft = gh("api", f"repos/{args.repo}/releases/{release_id}",
                  "--jq", ".draft").stdout.strip()
    if is_draft != "true":
        fail("release is not a draft")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write("Draft assets uploaded and verified; publication remains manual.\n")
    print(json.dumps({"tag": tag, "sha": args.sha, "draft": True,
                      "assets": expected}, indent=2))
    print("draft_release: OK (draft only, publication is manual)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
