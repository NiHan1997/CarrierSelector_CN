"""Exercise the release scripts without GitHub.

Hashing, copying and comparisons are real; only `gh` is a fixture. The tests
prove that a partial or duplicated upload cannot form a release, that a
published release is never touched and that the draft creation is the only
allowed write.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / ".github" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from common import ARTIFACT_NAMES, CHECKSUMS_NAME, VERSION  # noqa: E402

FAKE_GH = '''#!/usr/bin/env python3
import json, os, pathlib, shutil, sys
args = sys.argv[1:]
log = pathlib.Path(os.environ["GH_LOG"])
with log.open("a", encoding="utf-8") as handle:
    handle.write(json.dumps(args) + "\\n")
if args[:1] == ["api"]:
    path = next((item for item in args if item.startswith("repos/")), "")
    if "/commits/" in path:
        print(os.environ.get("REPO_SHA", ""))
    elif "/releases/tags/" in path:
        raise SystemExit("draft lookup must not use /releases/tags/")
    elif path.endswith("/releases"):
        state = os.environ.get("RELEASE_STATE", "")
        created = pathlib.Path(os.environ["GH_CREATED"]).exists()
        if state == "false":
            print("42\tfalse")
        elif state == "true" or created:
            print("42\ttrue")
    elif "/releases/" in path:
        print("true")
    else:
        raise SystemExit("unexpected api path: " + path)
elif args[:2] == ["release", "create"]:
    if "--draft" not in args:
        raise SystemExit("draft flag missing")
    pathlib.Path(os.environ["GH_CREATED"]).write_text("1")
elif args[:2] == ["release", "upload"]:
    pass
elif args[:2] == ["release", "download"]:
    target = pathlib.Path(args[args.index("--dir") + 1])
    target.mkdir(parents=True, exist_ok=True)
    for name in pathlib.Path(os.environ["DIST_DIR"]).iterdir():
        if name.is_file():
            shutil.copy2(name, target / name.name)
elif args[:2] == ["release", "view"]:
    print("true")
else:
    raise SystemExit("unexpected gh call: " + " ".join(args))
'''


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ReleaseScriptTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.artifacts = self.base / "download"
        self.artifacts.mkdir()
        for name in ARTIFACT_NAMES.values():
            folder = self.artifacts / name.replace(".", "-")
            folder.mkdir()
            (folder / name).write_bytes(b"payload:" + name.encode())
        self.notes = self.base / "notes.md"
        self.notes.write_text("notes", encoding="utf-8")

    def python(self, *arguments: str, env: dict | None = None) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, *arguments], capture_output=True,
                              text=True, env=env)

    def prepare(self, *extra: str) -> tuple[subprocess.CompletedProcess, Path]:
        out = self.base / "dist"
        result = self.python(str(SCRIPTS / "prepare_release.py"),
                             "--artifacts", str(self.artifacts),
                             "--out", str(out), "--tag", f"v{VERSION}", *extra)
        return result, out

    def test_five_assets_and_a_real_checksum_manifest(self):
        result, out = self.prepare()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        lines = (out / CHECKSUMS_NAME).read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 4)
        for line in lines:
            digest, name = line.split("  ", 1)
            self.assertEqual(sha256(out / name), digest)
            self.assertNotIn("/", name)

    def test_missing_or_duplicated_assets_are_refused(self):
        target = next(self.artifacts.rglob(ARTIFACT_NAMES["Linux-x64"]))
        target.unlink()
        result, out = self.prepare()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(out.exists())
        self.artifacts = self.base / "again"
        self.artifacts.mkdir()
        for name in ARTIFACT_NAMES.values():
            for index in ("a", "b"):
                folder = self.artifacts / index / name
                folder.parent.mkdir(parents=True, exist_ok=True)
                folder.write_bytes(b"x")
        result, out = self.prepare()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("duplicate", result.stderr)

    def test_tag_must_match_the_version(self):
        result, _ = self.prepare()
        out = self.base / "dist-tag"
        result = self.python(str(SCRIPTS / "prepare_release.py"),
                             "--artifacts", str(self.artifacts),
                             "--out", str(out), "--tag", "v0.0.0")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not match", result.stderr)

    def fake_gh(self) -> tuple[dict, Path]:
        binary = self.base / "bin"
        binary.mkdir(exist_ok=True)
        fake = binary / "gh"
        fake.write_text(FAKE_GH)
        fake.chmod(0o755)
        log = self.base / "gh.log"
        env = dict(os.environ, PATH=str(binary) + os.pathsep + os.environ["PATH"],
                   GH_LOG=str(log), REPO_SHA=os.environ.get("TEST_SHA", "a" * 40),
                   GH_CREATED=str(self.base / "created"), DIST_DIR=str(self.base / "dist"))
        return env, log

    def test_draft_only_creation_uploads_and_verifies_every_byte(self):
        self.assertEqual(self.prepare()[0].returncode, 0)
        env, log = self.fake_gh()
        env["GH_TOKEN"] = "fixture"
        result = self.python(str(SCRIPTS / "draft_release.py"),
                             "--dist", str(self.base / "dist"),
                             "--tag", f"v{VERSION}", "--sha", "a" * 40,
                             "--notes", str(self.notes), "--repo", "example/repo",
                             "--verify-dir", str(self.base / "verify"), env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        create = [call for call in calls if call[:2] == ["release", "create"]]
        self.assertEqual(len(create), 1)
        self.assertIn("--draft", create[0])
        self.assertTrue(any(call[:2] == ["release", "upload"] for call in calls))
        self.assertTrue(any(call[:2] == ["release", "download"] for call in calls))

    def test_published_release_and_wrong_tag_are_refused(self):
        self.assertEqual(self.prepare()[0].returncode, 0)
        env, _ = self.fake_gh()
        env["RELEASE_STATE"] = "false"
        result = self.python(str(SCRIPTS / "draft_release.py"),
                             "--dist", str(self.base / "dist"),
                             "--tag", f"v{VERSION}", "--sha", "a" * 40,
                             "--notes", str(self.notes), "--repo", "example/repo",
                             "--verify-dir", str(self.base / "verify"), env=env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("published", result.stderr)
        env2, _ = self.fake_gh()
        env2["REPO_SHA"] = "b" * 40
        result = self.python(str(SCRIPTS / "draft_release.py"),
                             "--dist", str(self.base / "dist"),
                             "--tag", f"v{VERSION}", "--sha", "a" * 40,
                             "--notes", str(self.notes), "--repo", "example/repo",
                             "--verify-dir", str(self.base / "verify2"), env=env2)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("remote tag", result.stderr)


if __name__ == "__main__":
    unittest.main()
