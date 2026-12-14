"""Release evidence must come from the exact tested commit.

These checks pin the selection rules that stop a tag from using a stale or
foreign run, and that stop the release from silently dropping a platform.
"""
from __future__ import annotations

import http.server
import json
import sys
import tempfile
import threading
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


class ResponsivenessEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def evidence(self, label: str, payload: dict) -> dict[str, Path]:
        folder = Path(tempfile.mkdtemp(dir=self.temp.name))
        (folder / "responsiveness.json").write_text(
            json.dumps(payload), encoding="utf-8")
        return {label: folder}

    def payload(self, policy: str = "required", stall: float = 10.0,
                latency: float = 0.0) -> dict:
        pages = release_gate.responsiveness.ORDINARY + release_gate.responsiveness.HEAVY
        stats = {"median": latency, "p95": latency, "max": latency}
        report = {
            "tabs": {page: dict(stats) for page in pages},
            "transitions": {f"{source}→{target}": dict(stats)
                            for source in pages for target in pages if source != target},
            "post_invalidation": {page: latency for page in pages},
            "click": dict(stats),
            "feedback_proxy": dict(stats),
            "dialogs": dict(stats),
            "update_controls": dict(stats),
            "heartbeat_stall_max": stall,
        }
        return {"mode": "ci", "budget_policy": policy, "report": report}

    def test_required_platform_passes_with_a_measured_stall(self):
        status = release_gate.verify_responsiveness(
            self.evidence("Linux-x64", self.payload()))
        self.assertEqual(status["Linux-x64"]["budget_policy"], "required")

    def test_required_platform_blocks_on_overruns_or_missing_heartbeat(self):
        for payload in (self.payload(stall=1600.0), self.payload(stall=-1.0)):
            with self.subTest(payload=payload["report"]["heartbeat_stall_max"]):
                with self.assertRaises(SystemExit):
                    release_gate.verify_responsiveness(
                        self.evidence("Linux-x64", payload))

    def test_intel_allows_latency_overruns_but_not_heartbeat(self):
        status = release_gate.verify_responsiveness(
            self.evidence("macOS-Intel", self.payload(
                policy="informational", stall=1689.2, latency=800.0)))
        self.assertEqual(status["macOS-Intel"]["budget_policy"], "informational")
        self.assertFalse(status["macOS-Intel"]["performance_passed"])
        with self.assertRaises(SystemExit):
            release_gate.verify_responsiveness(
                self.evidence("macOS-Intel", self.payload(
                    policy="informational", stall=3900.1)))

    def test_missing_heartbeat_is_fatal_even_for_intel(self):
        with self.assertRaises(SystemExit):
            release_gate.verify_responsiveness(
                self.evidence("macOS-Intel", self.payload(
                    policy="informational", stall=-1.0)))

    def test_platforms_must_declare_their_policy(self):
        with self.assertRaises(SystemExit):
            release_gate.verify_responsiveness(
                self.evidence("Linux-x64", self.payload(
                    policy="informational", latency=10000.0)))
        with self.assertRaises(SystemExit):
            release_gate.verify_responsiveness(
                self.evidence("macOS-Intel", self.payload(policy="required")))


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def test_measurement_fingerprint_ignores_the_evaluator(self):
        source = (ROOT / ".github" / "scripts" / "measure_responsiveness.py").read_text()
        baseline = release_gate.measurement_fingerprint(source)
        evaluator_changed = source.replace("def evaluate(", "def evaluate_renamed(")
        self.assertEqual(baseline, release_gate.measurement_fingerprint(evaluator_changed))
        measurement_changed = source.replace("HEARTBEAT_INTERVAL_MS = 50",
                                             "HEARTBEAT_INTERVAL_MS = 60")
        self.assertNotEqual(baseline,
                            release_gate.measurement_fingerprint(measurement_changed))
        settle_changed = source.replace("def settle(root) -> None:",
                                        "def settle(root, extra=None) -> None:")
        self.assertNotEqual(baseline,
                            release_gate.measurement_fingerprint(settle_changed))

    def test_an_incomplete_plan_is_rejected(self):
        plan = Path(self.temp.name) / "plan.json"
        plan.write_text(json.dumps({"schema_version": 1}), encoding="utf-8")
        with self.assertRaises(SystemExit):
            release_gate.load_plan(plan)


class DownloadRedirectTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def serve(self, handler):
        server = http.server.HTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        return server

    def test_the_api_token_is_not_forwarded_to_the_blob_host(self):
        class Blob(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                authorized = bool(self.headers.get("Authorization"))
                self.send_response(401 if authorized else 200)
                self.end_headers()
                if not authorized:
                    self.wfile.write(b"payload")

            def log_message(self, *args):
                pass

        blob = self.serve(Blob)
        blob_url = f"http://127.0.0.1:{blob.server_port}/blob"

        class Redirect(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(302)
                self.send_header("Location", blob_url)
                self.end_headers()

            def log_message(self, *args):
                pass

        redirect = self.serve(Redirect)
        target = Path(self.temp.name) / "artifact.zip"
        release_gate.download(release_gate.Client("token"),
                              f"http://127.0.0.1:{redirect.server_port}/zip", target)
        self.assertEqual(target.read_bytes(), b"payload")

    def test_client_get_parses_api_json(self):
        class Api(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = b'{"id": 1458920400}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        api = self.serve(Api)
        client = release_gate.Client("token")
        self.assertEqual(client.get(f"http://127.0.0.1:{api.server_port}/repo")["id"],
                         1458920400)


if __name__ == "__main__":
    unittest.main()
