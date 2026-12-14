"""Static contracts of the GitHub Actions infrastructure.

These tests run before any dependency is installed and fail on the mistakes
that would otherwise be discovered only by a red run: duplicated work, a
publication step, a missing gate, an unpinned artifact upload or a workflow
that silently tolerates failures.
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
LABELS = {"macOS-Apple-Silicon", "macOS-Intel", "Windows-x64", "Linux-x64"}


def load(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


class WorkflowPolicyTests(unittest.TestCase):
    def all_texts(self) -> dict[str, str]:
        return {path.name: path.read_text(encoding="utf-8")
                for path in WORKFLOWS.glob("*.yml")}

    def test_no_workflow_tolerates_failures_or_publishes(self):
        for name, text in self.all_texts().items():
            with self.subTest(workflow=name):
                self.assertNotIn("continue-on-error", text)
                self.assertNotIn("--draft=false", text)
                self.assertNotIn("release edit", text)
                self.assertNotIn("gh release upload", text)
                self.assertNotIn("pull_request_target", text)

    def test_every_workflow_declares_read_permissions_and_no_secrets(self):
        for name in ("ci.yml", "stress.yml", "release.yml", "retry.yml"):
            data = load(name)
            with self.subTest(workflow=name):
                self.assertIn("permissions", data)
                self.assertIn("contents", data["permissions"])
                text = (WORKFLOWS / name).read_text(encoding="utf-8")
                self.assertNotIn("secrets.", text)

    def test_ci_build_matrix_covers_all_four_platforms_and_runtimes(self):
        build = load("ci.yml")["jobs"]["build"]
        rows = build["strategy"]["matrix"]["include"]
        self.assertEqual({row["label"] for row in rows}, LABELS)
        self.assertEqual({row["runtime"] for row in rows},
                         {"macos-arm64", "macos-x86_64", "windows-x64", "linux-x64"})
        self.assertEqual({row["os"] for row in rows},
                         {"macos-15", "macos-15-intel", "windows-2022", "ubuntu-22.04"})

    def test_build_job_builds_packages_accepts_and_uploads(self):
        build = load("ci.yml")["jobs"]["build"]
        text = "\n".join(str(step) for step in build["steps"])
        ci_text = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
        for marker in ("./.github/actions/runtime", "BUILD-macOS.command",
                       "build_native.py", "verify_versions.py", "skip_report.py",
                       "package_artifact.py", "accept_artifact.py",
                       ".github/scripts/verify_tree.py"):
            with self.subTest(marker=marker):
                self.assertIn(marker, ci_text)
        uploads = [step for step in build["steps"]
                   if "upload-artifact@" in str(step.get("uses", ""))]
        self.assertGreaterEqual(len(uploads), 2)
        user_upload = uploads[0]["with"]
        self.assertEqual(user_upload["if-no-files-found"], "error")
        # Evidence must be uploaded even when a step failed.
        self.assertEqual(uploads[1].get("if"), "always()")

    def test_policy_job_runs_tree_checks_and_actionlint(self):
        text = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
        for marker in ("verify_tree.py", "discover -s .github/ci_tests",
                       "actionlint", ".github/workflows/*.yml"):
            self.assertIn(marker, text)
        actionlint_step = text.split("Install actionlint", 1)[1]
        self.assertIn("sha256sum -c", actionlint_step)
        self.assertIn("-config-file .github/actionlint.yaml", text)
        self.assertTrue((ROOT / ".github" / "actionlint.yaml").is_file())

    def test_source_archive_job_verifies_after_clean_unpack(self):
        text = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
        self.assertIn("make_source_archive.py", text)
        self.assertIn("CarrierSelector-source", text)

    def test_stress_is_mandatory_and_has_a_positive_control(self):
        data = load("stress.yml")
        text = (WORKFLOWS / "stress.yml").read_text(encoding="utf-8")
        self.assertIn("--inject-errors", text)
        self.assertIn("--scale 1.0", text)
        self.assertIn("--scale 0.02", text)
        rows = data["jobs"]["stress"]["strategy"]["matrix"]["include"]
        self.assertEqual({row["label"] for row in rows}, LABELS)
        self.assertGreaterEqual(data["jobs"]["stress"]["timeout-minutes"], 120)
        # A release branch push must run the full stress on its commit; a tag
        # then reuses that evidence instead of triggering another build.
        triggers = data.get("on", data.get(True))  # PyYAML 1.1 parses "on" as True
        self.assertEqual(triggers["push"]["branches"], ["release/**"])

    def test_release_reuses_the_verified_commit_and_only_creates_a_draft(self):
        data = load("release.yml")
        draft = data["jobs"]["draft"]
        self.assertNotIn("needs", draft)
        self.assertIn("ref_type == 'tag'", draft["if"])
        self.assertEqual(draft["permissions"]["contents"], "write")
        self.assertEqual(draft["permissions"]["actions"], "read")
        self.assertEqual(draft["environment"]["name"], "release-draft")
        text = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")
        self.assertIn("release_gate.py", text)
        self.assertIn("prepare_release.py", text)
        self.assertIn("draft_release.py", text)
        self.assertNotIn("gh release", text)
        # A tag must not rebuild or retest what the release branch already
        # verified: the draft only reuses runs of the same commit.
        self.assertNotIn("workflow_call", text)
        self.assertNotIn(".github/workflows/ci.yml", text)
        self.assertNotIn(".github/workflows/stress.yml", text)
        self.assertNotIn("build_native.py", text)

    def test_retry_requires_capacity_proof_and_attempt_cap(self):
        data = load("retry.yml")
        text = (WORKFLOWS / "retry.yml").read_text(encoding="utf-8")
        condition = data["jobs"]["retry"]["if"]
        self.assertIn("run_attempt < 3", condition)
        self.assertIn("head_repository.full_name == github.repository", condition)
        self.assertIn("not acquired by runner of type hosted", text.lower())
        self.assertIn("classify_retry.py", text)
        self.assertIn("gh run rerun", text)

    def test_third_party_actions_are_pinned_to_commits(self):
        import re
        for path in WORKFLOWS.glob("*.yml"):
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            for job in data.get("jobs", {}).values():
                if not isinstance(job, dict):
                    continue
                for step in job.get("steps", []):
                    uses = str(step.get("uses", ""))
                    if uses.startswith("./") or not uses:
                        continue
                    with self.subTest(workflow=path.name, uses=uses):
                        self.assertRegex(uses, r"@[0-9a-f]{40}(\s|$)")
        text = (ROOT / ".github" / "actions" / "runtime" / "action.yml").read_text()
        for match in re.findall(r"uses: (actions/[^\s]+)", text):
            self.assertRegex(match, r"@[0-9a-f]{40}")

    def test_frozen_bytes_survive_a_windows_checkout(self):
        attributes = (ROOT / ".gitattributes").read_text(encoding="utf-8")
        self.assertIn("* -text", attributes)
        for name in ("ci.yml", "stress.yml"):
            text = (WORKFLOWS / name).read_text(encoding="utf-8")
            self.assertIn("core.autocrlf false", text)

    def test_responsiveness_gates_are_wired(self):
        data = load("ci.yml")
        self.assertIn("responsiveness", data["jobs"])
        rows = data["jobs"]["responsiveness"]["strategy"]["matrix"]["include"]
        self.assertEqual({row["label"] for row in rows}, LABELS)
        self.assertEqual({row["artifact"] for row in rows},
                         {"responsiveness-macos", "responsiveness-macos-intel",
                          "responsiveness-windows", "responsiveness-linux"})
        text = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
        self.assertIn(".github/scripts/measure_responsiveness.py", text)
        self.assertIn("--mode ci", text)
        # Both x86_64 desktop platforms are measured, not only Linux/ARM.
        self.assertIn("macos-x86_64", text)
        self.assertIn("windows-x64", text)
        config = json.loads((ROOT / ".github" / "responsiveness.json").read_text())
        reference = config["reference"]
        self.assertEqual(reference["feedback_ms"], 50)
        self.assertEqual(reference["ordinary_tabs_ms"], 250)
        self.assertEqual(reference["post_invalidation_ms"], 300)
        self.assertEqual(set(reference["heavy_tabs_ms"]), {"Пакеты", "APN и MMS", "О программе"})
        self.assertEqual(set(reference["heavy_tabs_ms"].values()), {250})
        self.assertIn("drift", config)
        self.assertGreater(config["ci"]["factor"], 1)
        script = (ROOT / ".github" / "scripts" / "measure_responsiveness.py").read_text()
        self.assertIn("for source in pages:", script)
        self.assertIn("for target in pages:", script)
        self.assertIn("first_visits", script)
        self.assertIn("post_invalidation", script)
        self.assertIn('app.theme.set("light" if app.theme.get() != "light" else "dark")', script)
        self.assertIn('"page preparation is still pending before measurement"', script)
        self.assertNotIn("font_size", script)

    def test_local_composite_action_paths_exist(self):
        for path in WORKFLOWS.glob("*.yml"):
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            jobs = data.get("jobs", {})
            for job in jobs.values():
                for step in job.get("steps", []) if isinstance(job, dict) else []:
                    uses = str(step.get("uses", ""))
                    if uses.startswith("./"):
                        target = ROOT / uses[2:]
                        self.assertTrue(target.exists(), f"{path.name}: {uses}")
            for job in jobs.values():
                if isinstance(job, dict) and str(job.get("uses", "")).startswith("./"):
                    target = ROOT / job["uses"][2:]
                    self.assertTrue(target.exists(), f"{path.name}: {job['uses']}")


if __name__ == "__main__":
    unittest.main()



class RuntimeActionLinuxTests(unittest.TestCase):
    def setUp(self):
        self.action = yaml.safe_load(
            (ROOT / ".github" / "actions" / "runtime" / "action.yml").read_text(encoding="utf-8"))
        self.steps = self.action["runs"]["steps"]
        self.texts = ["\n".join(str(step) for step in [step]) for step in self.steps]
        self.blob = "\n".join(str(step) for step in self.steps)
        self.runtime = json.loads((ROOT / ".github" / "runtime.json").read_text(encoding="utf-8"))

    def test_linux_build_is_pinned_and_fed_by_verified_sources(self):
        linux = self.runtime["tcltk"]["linux"]
        self.assertEqual(linux["version"], "9.0.4")
        self.assertRegex(linux["image"], r"@sha256:[0-9a-f]{64}$")
        for name in ("tcl", "tk"):
            self.assertRegex(linux[name]["sha256"], r"^[0-9a-f]{64}$")
            self.assertTrue(linux[name]["url"].endswith(linux[name]["file"]))
        download = next(step for step in self.steps
                        if step.get("name") == "Download and verify Tcl/Tk 9.0.4 sources (Linux)")
        self.assertIn("sha256sum", str(download))
        build = next(step for step in self.steps
                     if step.get("name") == "Build Xft Tcl/Tk 9.0.4 in the pinned container (Linux)")
        self.assertIn("tools/build_tcltk904_linux.sh", str(build))
        self.assertIn('data["tcltk"]["linux"]["image"]', str(build))
        self.assertIn("hashFiles('.github/runtime.json', 'tools/build_tcltk904_linux.sh')",
                      self.blob)

    def test_linux_replaces_libraries_only_after_the_negative_control(self):
        install = next(step for step in self.steps
                       if step.get("name") == "Install the Xft Tcl/Tk libraries into the pinned runtime (Linux)")
        text = install["run"]
        negative = text.index("--expect x11")
        first_copy = text.index("libtcl9.0.so \"$LIBDIR/libtcl9.0.so\"")
        second_copy = text.index("libtcl9tk9.0.so \"$LIBDIR/libtcl9tk9.0.so\"")
        positive = text.index("--expect xft")
        self.assertLess(negative, first_copy)
        self.assertLess(first_copy, second_copy)
        self.assertLess(second_copy, positive)
        self.assertIn("GITHUB_ENV", text)
        self.assertIn("TCL_LIBRARY", text)
        self.assertIn("TK_LIBRARY", text)
        verify = next(step for step in self.steps
                      if step.get("name") == "Verify the Xft Tcl/Tk 9.0.4 build (Linux)")
        self.assertIn("verify_tcltk904_linux.py", verify["run"])

    def test_linux_font_smoke_is_hard_failure(self):
        self.assertIn("verify_tk_fonts.py", self.blob)
        self.assertNotIn("continue-on-error", self.blob)
        self.assertNotIn("|| true", self.blob.split("verify_tk_fonts.py", 1)[1][:200])
