"""Release evidence must come from the exact tested commit.

These checks pin the selection rules that stop a tag from using a stale or
foreign run, and that stop the release from silently dropping a platform.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / ".github" / "scripts"))

import release_gate  # noqa: E402


def run(name, sha, branch, conclusion="success", event="push", created="2026-12-12T10:00:00Z"):
    return {"name": name, "head_sha": sha, "head_branch": branch,
            "status": "completed", "conclusion": conclusion, "event": event,
            "created_at": created, "id": hash((name, sha, branch, created)),
            "html_url": f"https://example.invalid/{sha}"}


class SelectionTests(unittest.TestCase):
    def test_selects_the_latest_success_for_the_exact_commit_and_branch(self):
        runs = [
            run("CarrierSelector CI", "aaa", "release/7.0.0", created="2026-12-12T09:00:00Z"),
            run("CarrierSelector CI", "aaa", "release/7.0.0", created="2026-12-12T11:00:00Z"),
            run("CarrierSelector CI", "aaa", "release/7.0.0", created="2026-12-12T12:00:00Z",
                event="workflow_dispatch"),
        ]
        chosen = release_gate.select_run(runs, "CarrierSelector CI", "aaa")
        self.assertEqual(chosen["created_at"], "2026-12-12T12:00:00Z")

    def test_branch_name_does_not_change_the_release_identity(self):
        # Future releases may use release/7.1.0 or a maintenance branch; the
        # exact commit is the only accepted identity.
        runs = [run("CarrierSelector CI", "aaa", "release/7.1.0")]
        chosen = release_gate.select_run(runs, "CarrierSelector CI", "aaa")
        self.assertEqual(chosen["head_sha"], "aaa")

    def test_rejects_failed_foreign_stale_or_untested_runs(self):
        runs = [
            run("CarrierSelector CI", "aaa", "release/7.0.0", conclusion="failure"),
            run("CarrierSelector CI", "bbb", "release/7.0.0"),
            run("CarrierSelector stress", "aaa", "release/7.0.0"),
            run("CarrierSelector CI", "aaa", "release/7.0.0", event="pull_request"),
        ]
        with self.assertRaises(SystemExit):
            release_gate.select_run(runs, "CarrierSelector CI", "aaa")

    def test_every_platform_job_and_artifact_is_required(self):
        self.assertEqual(len(release_gate.LABELS), 4)
        for label in release_gate.LABELS:
            self.assertIn(f"Build and accept {label}", release_gate.CI_JOBS)
            self.assertIn(f"Responsiveness ({label} watchdog)", release_gate.CI_JOBS)
            self.assertIn(f"Stress {label}", release_gate.STRESS_JOBS)
            self.assertIn(f"CarrierSelector-{label}", release_gate.CI_ARTIFACTS)
            self.assertIn(f"evidence-{label}", release_gate.CI_ARTIFACTS)
            self.assertIn(f"stress-{label}", release_gate.STRESS_ARTIFACTS)
        self.assertIn("CarrierSelector-source", release_gate.CI_ARTIFACTS)
        self.assertIn("coverage-linux", release_gate.CI_ARTIFACTS)
        self.assertEqual(set(release_gate.RESPONSIVENESS.values()),
                         {"responsiveness-macos", "responsiveness-macos-intel",
                          "responsiveness-windows", "responsiveness-linux"})


class StressEvidenceTests(unittest.TestCase):
    def evidence(self, rows: list[dict]) -> dict[str, Path]:
        folder = Path(tempfile.mkdtemp(dir=self.temp.name))
        (folder / "stress.json").write_text(json.dumps(rows[0]), encoding="utf-8")
        return {"Linux-x64": folder}

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def test_healthy_report_passes(self):
        release_gate.verify_stress(self.evidence([{
            "healthy": True, "bgerrors": 0, "extra_bgerrors": 0, "callback_errors": 0}]))

    def test_unhealthy_or_erroring_report_blocks_the_release(self):
        for rows in ([{"healthy": False, "bgerrors": 0, "extra_bgerrors": 0, "callback_errors": 0}],
                     [{"healthy": True, "bgerrors": 1, "extra_bgerrors": 0, "callback_errors": 0}],
                     [{"healthy": True, "bgerrors": 0, "extra_bgerrors": 1, "callback_errors": 0}],
                     [{"healthy": True, "bgerrors": 0, "extra_bgerrors": 0, "callback_errors": 1}]):
            with self.subTest(report=rows[0]):
                with self.assertRaises(SystemExit):
                    release_gate.verify_stress(self.evidence(rows))


if __name__ == "__main__":
    unittest.main()
