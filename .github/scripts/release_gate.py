#!/usr/bin/env python3
"""Reuse the verified CI and stress runs for the exact release commit.

A tag must not rebuild what the release branch already built and accepted:
the five user files come from the successful CI run for the same SHA, and the
stress evidence comes from the successful stress run for the same SHA. The
script fails unless every required job finished successfully and every
required artifact is present, so a skipped or cancelled check cannot pass as
evidence.
"""
from __future__ import annotations

import argparse
import ast
import base64
import hashlib
import io
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ARTIFACT_NAMES, SOURCE_NAME  # noqa: E402

API = "https://api.github.com"
CI_WORKFLOW = "CarrierSelector CI"
STRESS_WORKFLOW = "CarrierSelector stress"
LABELS = tuple(ARTIFACT_NAMES)
RESPONSIVENESS = {
    "macOS-Apple-Silicon": "responsiveness-macos",
    "macOS-Intel": "responsiveness-macos-intel",
    "Windows-x64": "responsiveness-windows",
    "Linux-x64": "responsiveness-linux",
}
CI_JOBS = (
    {"Source policy and CI self-tests", "Coverage (Linux)", "Source archive"}
    | {f"Build and accept {label}" for label in LABELS}
    | {f"Responsiveness ({label} watchdog)" for label in LABELS}
)
STRESS_JOBS = {f"Stress {label}" for label in LABELS}
CI_ARTIFACTS = (
    {f"CarrierSelector-{label}" for label in LABELS}
    | {"CarrierSelector-source"}
    | set(RESPONSIVENESS.values())
    | {f"evidence-{label}" for label in LABELS}
    | {"coverage-linux"}
)
STRESS_ARTIFACTS = {f"stress-{label}" for label in LABELS}
# The GitHub Intel runner is 2-4x slower than Apple Silicon; its budget
# overruns are recorded but do not gate the release.
INFORMATIONAL_RESPONSIVENESS = {"macOS-Intel"}


def fail(message: str) -> None:
    print(f"release_gate: {message}", file=sys.stderr)
    raise SystemExit(1)


class Client:
    def __init__(self, token: str):
        self.token = token

    def get(self, url: str) -> dict:
        request = Request(url, headers={
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "CarrierSelector-release-gate",
        })
        try:
            with urlopen(request, timeout=60) as response:  # noqa: S310 - fixed api.github.com
                return json.load(response)
        except HTTPError as error:
            fail(f"GitHub API {url} returned {error.code}")
        raise AssertionError("unreachable")

    def pages(self, url: str) -> list[dict]:
        rows: list[dict] = []
        page = 1
        while True:
            separator = "&" if "?" in url else "?"
            data = self.get(f"{url}{separator}per_page=100&page={page}")
            batch = data.get("workflow_runs", data.get("artifacts", data.get("jobs", [])))
            rows.extend(batch)
            if len(batch) < 100:
                return rows
            page += 1


def select_run(runs: list[dict], workflow: str, sha: str) -> dict:
    """Pick the newest successful run of the exact tested commit.

    The SHA is the release identity; the branch name is not, so the same
    infrastructure serves future release branches without edits.
    """
    candidates = [
        run for run in runs
        if run.get("name") == workflow
        and run.get("head_sha") == sha
        and run.get("status") == "completed"
        and run.get("conclusion") == "success"
        and run.get("event") in ("push", "workflow_dispatch")
    ]
    if not candidates:
        fail(f"no successful {workflow!r} run for {sha}")
    return max(candidates, key=lambda run: run.get("created_at", ""))


def check_jobs(client: Client, repo: str, run: dict, expected: set[str]) -> None:
    jobs = client.pages(f"{API}/repos/{repo}/actions/runs/{run['id']}/jobs")
    states = {job.get("name"): job.get("conclusion") for job in jobs}
    missing = expected - set(states)
    if missing:
        fail(f"{run['html_url']}: missing jobs {sorted(missing)}")
    failed = {name: states[name] for name in expected if states[name] != "success"}
    if failed:
        fail(f"{run['html_url']}: jobs not successful: {failed}")


class _StripAuthOnRedirect(HTTPRedirectHandler):
    """Never forward the API token to the artifact blob host."""

    def redirect_request(self, request, fp, code, msg, headers, newurl):
        new = super().redirect_request(request, fp, code, msg, headers, newurl)
        if new is None:
            return None
        if urlsplit(newurl).netloc != urlsplit(request.full_url).netloc:
            new.headers.pop("Authorization", None)
            new.unredirected_hdrs.pop("Authorization", None)
        return new


def download(client: Client, url: str, target: Path) -> None:
    request = Request(url, headers={
        "Authorization": f"Bearer {client.token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "CarrierSelector-release-gate",
    })
    try:
        with build_opener(_StripAuthOnRedirect()).open(  # noqa: S310 - value from api.github.com
                request, timeout=300) as response:
            data = response.read()
    except HTTPError as error:
        fail(f"artifact download returned {error.code}")
    target.write_bytes(data)


def extract(archive: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as bundle:
        for member in bundle.infolist():
            name = Path(member.filename)
            if name.is_absolute() or ".." in name.parts:
                fail(f"unsafe artifact path: {member.filename}")
        bundle.extractall(destination)


def artifact_map(client: Client, repo: str, run: dict, required: set[str],
                 work: Path, tag: str) -> dict[str, Path]:
    artifacts = client.pages(f"{API}/repos/{repo}/actions/runs/{run['id']}/artifacts")
    by_name = {item["name"]: item for item in artifacts if not item.get("expired")}
    missing = required - set(by_name)
    if missing:
        fail(f"{run['html_url']}: missing artifacts {sorted(missing)}")
    extracted: dict[str, Path] = {}
    for name in sorted(required):
        archive = work / f"{tag}-{name}.zip"
        target = work / f"{tag}-{name}"
        download(client, by_name[name]["archive_download_url"], archive)
        extract(archive, target)
        extracted[name] = target
    return extracted


def collect_assets(found: dict[str, Path], out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for label, artifact in found.items():
        expected = ARTIFACT_NAMES[label]
        rows = [path for path in artifact.rglob("*") if path.is_file() and path.name == expected]
        if len(rows) != 1:
            fail(f"artifact CarrierSelector-{label} does not contain exactly {expected}")
        (out / expected).write_bytes(rows[0].read_bytes())


def verify_responsiveness(evidence: dict[str, Path]) -> dict[str, dict]:
    statuses: dict[str, dict] = {}
    for label, folder in evidence.items():
        rows = [path for path in folder.rglob("responsiveness.json") if path.is_file()]
        if len(rows) != 1:
            fail(f"responsiveness artifact for {label} has no unique responsiveness.json")
        payload = json.loads(rows[0].read_text(encoding="utf-8"))
        if payload.get("mode") != "ci":
            fail(f"responsiveness for {label} is not a CI measurement")
        if payload.get("report", {}).get("heartbeat_stall_max", -1) < 0:
            fail(f"responsiveness for {label} did not measure the event-loop stall")
        policy = payload.get("budget_policy")
        if label in INFORMATIONAL_RESPONSIVENESS:
            if policy != "informational":
                fail(f"responsiveness for {label} must be informational")
        else:
            if policy != "required":
                fail(f"responsiveness for {label} must be required")
            if payload.get("failures"):
                fail(f"responsiveness for {label} has budget failures: "
                     f"{payload['failures'][:3]}")
            if not payload.get("performance_passed"):
                fail(f"responsiveness for {label} did not pass")
        statuses[label] = {
            "budget_policy": policy,
            "performance_passed": bool(payload.get("performance_passed")),
            "failures": len(payload.get("failures") or []),
        }
    return statuses


def verify_stress(evidence: dict[str, Path]) -> None:
    for label, folder in evidence.items():
        rows = [path for path in folder.rglob("stress.json") if path.is_file()]
        if len(rows) != 1:
            fail(f"stress artifact for {label} has no unique stress.json")
        report = json.loads(rows[0].read_text(encoding="utf-8"))
        if not report.get("healthy"):
            fail(f"stress for {label} is not healthy")
        for key in ("bgerrors", "extra_bgerrors", "callback_errors"):
            if report.get(key, 1) != 0:
                fail(f"stress for {label} reports {key}={report.get(key)}")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_plan(path: Path) -> dict:
    plan = json.loads(path.read_text(encoding="utf-8"))
    for key in ("schema_version", "release", "repository_id", "product_sha",
                "policy", "evaluator", "allowed_changed_paths", "product_runs",
                "responsiveness", "baselines"):
        if key not in plan:
            fail(f"plan is missing {key}")
    return plan


def measurement_fingerprint(source: str) -> str:
    """Hash the measurement functions and constants, not the evaluator."""
    tree = ast.parse(source)
    chunks: list[str] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in {
                "settle", "Heartbeat", "measure", "ms", "percentile"}:
            segment = ast.get_source_segment(source, node)
            if segment:
                chunks.append(segment)
        elif isinstance(node, ast.Assign):
            names = {target.id for target in node.targets
                     if isinstance(target, ast.Name)}
            if names & {"HEARTBEAT_INTERVAL_MS", "ORDINARY", "HEAVY"}:
                segment = ast.get_source_segment(source, node)
                if segment:
                    chunks.append(segment)
    if len(chunks) < 5:
        fail("measurement protocol fingerprint could not be built")
    return hashlib.sha256("\n".join(chunks).encode("utf-8")).hexdigest()


def remote_text(client: "Client", repo: str, path: str, ref: str) -> str:
    data = client.get(f"{API}/repos/{repo}/contents/{path}?ref={ref}")
    return base64.b64decode(data["content"]).decode("utf-8")


def download_artifact(client: "Client", repo: str, artifact_id: int,
                      expected_name: str, work: Path, tag: str) -> tuple[str, Path]:
    data = client.get(f"{API}/repos/{repo}/actions/artifacts/{artifact_id}")
    if data.get("name") != expected_name:
        fail(f"artifact {artifact_id} is {data.get('name')!r}, expected {expected_name!r}")
    if data.get("expired"):
        fail(f"artifact {artifact_id} {expected_name!r} is expired")
    archive = work / f"{tag}-{artifact_id}.zip"
    target = work / f"{tag}-{artifact_id}"
    download(client, data["archive_download_url"], archive)
    digest = sha256_file(archive)
    extract(archive, target)
    return digest, target


def attempt_window(jobs: list[dict]) -> tuple[str | None, str | None]:
    starts = [job["started_at"] for job in jobs if job.get("started_at")]
    ends = [job["completed_at"] for job in jobs if job.get("completed_at")]
    return (min(starts) if starts else None, max(ends) if ends else None)


def checked_download(client: "Client", repo: str, artifact_id: int, name: str,
                     work: Path, tag: str, run_id: int, head_sha: str,
                     window: tuple[str | None, str | None]) -> tuple[str, Path]:
    meta = client.get(f"{API}/repos/{repo}/actions/artifacts/{artifact_id}")
    producer = meta.get("workflow_run") or {}
    if producer.get("id") != run_id:
        fail(f"artifact {artifact_id} belongs to run {producer.get('id')}, not {run_id}")
    if head_sha and producer.get("head_sha") != head_sha:
        fail(f"artifact {artifact_id} was produced for {producer.get('head_sha')}, "
             f"not {head_sha}")
    created = meta.get("created_at")
    if created and window[0] and created < window[0]:
        fail(f"artifact {artifact_id} predates attempt {run_id}")
    if created and window[1] and created > window[1]:
        fail(f"artifact {artifact_id} postdates attempt {run_id}")
    return download_artifact(client, repo, artifact_id, name, work, tag)


def job_log_text(client: "Client", repo: str, job_id: int) -> str:
    url = f"{API}/repos/{repo}/actions/jobs/{job_id}/logs"
    request = Request(url, headers={
        "Authorization": f"Bearer {client.token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "CarrierSelector-release-gate",
    })
    try:
        with build_opener(_StripAuthOnRedirect()).open(  # noqa: S310 - fixed api.github.com
                request, timeout=300) as response:
            data = response.read()
    except HTTPError as error:
        fail(f"job log {job_id} returned {error.code}")
    if data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as bundle:
            return "\n".join(bundle.read(name).decode("utf-8", "replace")
                             for name in bundle.namelist())
    return data.decode("utf-8", "replace")


def verify_run_entry(client: "Client", repo: str, entry: dict) -> tuple[dict, list[dict]]:
    run = client.get(f"{API}/repos/{repo}/actions/runs/{entry['run_id']}")
    if run.get("head_sha") != entry["head_sha"]:
        fail(f"run {entry['run_id']} head SHA {run.get('head_sha')} != {entry['head_sha']}")
    if run.get("event") not in ("push", "workflow_dispatch"):
        fail(f"run {entry['run_id']} event {run.get('event')!r} is not push/dispatch")
    if entry.get("workflow_path") and run.get("path") != entry["workflow_path"]:
        fail(f"run {entry['run_id']} workflow {run.get('path')} != {entry['workflow_path']}")
    if entry["attempt"] > run.get("run_attempt", 0):
        fail(f"run {entry['run_id']} has no attempt {entry['attempt']}")
    jobs = client.pages(
        f"{API}/repos/{repo}/actions/runs/{entry['run_id']}/attempts/{entry['attempt']}/jobs")
    by_id = {job["id"]: job for job in jobs}
    permitted = {item["job_id"] for item in entry.get("permitted_failures", [])}
    for expected in entry["required_jobs"]:
        job = by_id.get(expected["id"])
        if job is None:
            fail(f"run {entry['run_id']} attempt {entry['attempt']} has no job {expected['id']}")
        if job["name"] != expected["name"]:
            fail(f"job {expected['id']} is {job['name']!r}, expected {expected['name']!r}")
        if job["conclusion"] != expected["conclusion"]:
            fail(f"job {job['name']} concluded {job['conclusion']}, "
                 f"expected {expected['conclusion']}")
    for job in jobs:
        if job["conclusion"] != "success" and job["id"] not in permitted:
            fail(f"run {entry['run_id']} job {job['name']} is {job['conclusion']} "
                 "and is not a permitted policy failure")
    expected_conclusion = entry.get("expected_conclusion")
    if expected_conclusion and run.get("conclusion") != expected_conclusion:
        fail(f"run {entry['run_id']} concluded {run.get('conclusion')}, "
             f"expected {expected_conclusion}")
    if run.get("conclusion") == "success" and permitted:
        fail(f"run {entry['run_id']} is successful but lists permitted failures")
    for item in entry.get("permitted_failures", []):
        if item.get("kind") != "latency_budget":
            fail(f"unsupported permitted failure kind {item.get('kind')!r}")
        job = by_id.get(item["job_id"])
        if job is None or job.get("conclusion") != "failure":
            fail(f"permitted failure {item['job_id']} is not a failed job in this attempt")
    return run, jobs


def verify_acceptance(evidence: Path, label: str, artifact: Path, plan_entry: dict) -> dict:
    rows = [path for path in evidence.rglob("acceptance.json") if path.is_file()]
    if len(rows) != 1:
        fail(f"evidence for {label} has no unique acceptance.json")
    report = json.loads(rows[0].read_text(encoding="utf-8"))
    checks = report.get("checks") or []
    if not checks:
        fail(f"acceptance for {label} has no checks")
    failed = [row for row in checks if row.get("status") != "PASS"]
    if failed:
        fail(f"acceptance for {label} has failed checks: {failed[:3]}")
    if report.get("size") != artifact.stat().st_size:
        fail(f"acceptance for {label} records size {report.get('size')}, "
             f"artifact is {artifact.stat().st_size}")
    if report.get("sha256") != plan_entry["sha256"]:
        fail(f"acceptance for {label} records SHA-256 {report.get('sha256')}, "
             f"plan has {plan_entry['sha256']}")
    if sha256_file(artifact) != plan_entry["sha256"]:
        fail(f"artifact for {label} does not match the planned SHA-256")
    return report


def reevaluate(report: Path, config: Path, baselines: list[Path], mode: str,
               policy: str, measurement_sha: str, evaluation_sha: str,
               out: Path) -> dict:
    command = [sys.executable, str(Path(__file__).with_name("reevaluate_responsiveness.py")),
               "--report", str(report), "--config", str(config),
               "--mode", mode, "--budget-policy", policy,
               "--measurement-sha", measurement_sha,
               "--evaluation-sha", evaluation_sha, "--out", str(out)]
    for baseline in baselines:
        command += ["--baseline", str(baseline)]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        fail(f"re-evaluation failed for {report.name}: {result.stdout[-500:]} {result.stderr[-500:]}")
    return json.loads(out.read_text(encoding="utf-8"))


def run_plan(client: "Client", repo: str, plan_path: Path, policy_sha: str,
             out: Path, evidence: Path, intel_report: Path | None,
             intel_run: dict | None) -> dict:
    plan = load_plan(plan_path)
    root = Path(__file__).resolve().parents[2]
    if client.get(f"{API}/repos/{repo}").get("id") != plan["repository_id"]:
        fail("repository id does not match the plan")
    policy_path = root / plan["policy"]["path"]
    evaluator_path = root / plan["evaluator"]["path"]
    if sha256_file(policy_path) != plan["policy"]["sha256"]:
        fail("responsiveness policy does not match the plan")
    if sha256_file(evaluator_path) != plan["evaluator"]["sha256"]:
        fail("re-evaluation script does not match the plan")

    compare = client.get(f"{API}/repos/{repo}/compare/{plan['product_sha']}...{policy_sha}")
    if compare.get("status") not in ("ahead", "identical"):
        fail(f"policy commit is not ahead of the product commit: {compare.get('status')}")
    changed = {item["filename"] for item in compare.get("files", [])}
    extra = sorted(changed - set(plan["allowed_changed_paths"]))
    if extra:
        fail(f"policy commit changes files outside the allowlist: {extra}")
    local_measure = (root / ".github/scripts/measure_responsiveness.py").read_text(encoding="utf-8")
    remote_measure = remote_text(client, repo, ".github/scripts/measure_responsiveness.py",
                                 plan["product_sha"])
    if measurement_fingerprint(local_measure) != measurement_fingerprint(remote_measure):
        fail("the measurement protocol changed between the product and policy commits")

    work = evidence / "downloads"
    work.mkdir(parents=True, exist_ok=True)
    runs: list[dict] = []
    windows: dict[str, tuple[str | None, str | None]] = {}
    entries: dict[str, dict] = {}
    for entry in plan["product_runs"]:
        run, jobs = verify_run_entry(client, repo, entry)
        windows[entry["role"]] = attempt_window(jobs)
        entries[entry["role"]] = entry
        runs.append({"run_id": run["id"], "attempt": entry["attempt"],
                     "conclusion": run.get("conclusion"), "html_url": run["html_url"],
                     "jobs": len(jobs)})

    ci_entry = entries["ci"]
    stress_entry = entries["stress"]
    ci_run_id = ci_entry["run_id"]
    stress_run_id = stress_entry["run_id"]
    product_sha = plan["product_sha"]
    collected: dict[str, Path] = {}
    for label, name in ARTIFACT_NAMES.items():
        label_name = f"CarrierSelector-{label}"
        item = ci_entry["artifacts"][label_name]
        _, folder = checked_download(client, repo, item["id"], label_name, work,
                                     f"ci-{label}", ci_run_id, product_sha, windows["ci"])
        rows = [path for path in folder.rglob("*") if path.is_file() and path.name == name]
        if len(rows) != 1:
            fail(f"artifact {label_name} does not contain exactly {name}")
        collected[label] = rows[0]
        evidence_item = ci_entry["artifacts"].get(f"evidence-{label}")
        if not evidence_item:
            fail(f"plan does not pin evidence-{label}")
        _, evidence_folder = checked_download(
            client, repo, evidence_item["id"], f"evidence-{label}", work,
            f"accept-{label}", ci_run_id, product_sha, windows["ci"])
        verify_acceptance(evidence_folder, label, rows[0], item)
    for name, item in ci_entry["artifacts"].items():
        if name in {f"CarrierSelector-{label}" for label in LABELS} | {
                f"evidence-{label}" for label in LABELS} | {"CarrierSelector-source"}:
            continue
        checked_download(client, repo, item["id"], name, work, f"extra-{name}",
                         ci_run_id, product_sha, windows["ci"])
    out.mkdir(parents=True, exist_ok=True)
    for label, path in collected.items():
        (out / path.name).write_bytes(path.read_bytes())

    stress_evidence: dict[str, Path] = {}
    for label in LABELS:
        name = f"stress-{label}"
        item = stress_entry["artifacts"][name]
        _, folder = checked_download(client, repo, item["id"], name, work, name,
                                     stress_run_id, product_sha, windows["stress"])
        stress_evidence[label] = folder
    verify_stress(stress_evidence)
    source_item = ci_entry["artifacts"]["CarrierSelector-source"]
    _, source_folder = checked_download(client, repo, source_item["id"],
                                        "CarrierSelector-source", work, "source",
                                        ci_run_id, product_sha, windows["ci"])
    sources = [path for path in source_folder.rglob(SOURCE_NAME) if path.is_file()]
    if len(sources) != 1:
        fail("source artifact does not contain exactly one source archive")

    reports: dict[str, Path] = {}
    for label, item in plan["responsiveness"].items():
        if item.get("source") == "current_run":
            continue
        _, folder = checked_download(client, repo, item["artifact_id"],
                                     item["artifact_name"], work, f"resp-{label}",
                                     ci_run_id, product_sha, windows["ci"])
        rows = [path for path in folder.rglob("responsiveness.json") if path.is_file()]
        if len(rows) != 1:
            fail(f"responsiveness artifact for {label} has no unique report")
        reports[label] = rows[0]

    if intel_run:
        if intel_run.get("run_id") != intel_run.get("expected_run_id"):
            fail("Intel measurement did not run in the current workflow run")
        run = client.get(f"{API}/repos/{repo}/actions/runs/{intel_run['run_id']}")
        expected = plan.get("intel_current_run", {})
        if run.get("head_sha") != policy_sha:
            fail("Intel measurement did not run on the policy commit")
        if expected.get("workflow_path") and run.get("path") != expected["workflow_path"]:
            fail(f"Intel measurement workflow {run.get('path')} != {expected['workflow_path']}")
        if intel_run.get("attempt") != run.get("run_attempt"):
            fail("Intel measurement attempt is not the current run attempt")
        attempt_jobs = client.pages(
            f"{API}/repos/{repo}/actions/runs/{intel_run['run_id']}"
            f"/attempts/{intel_run['attempt']}/jobs")
        job = next((candidate for candidate in attempt_jobs
                    if candidate["id"] == intel_run.get("job_id")), None)
        if job is None:
            fail("Intel measurement job is not part of the current attempt")
        if expected.get("job_name") and job["name"] != expected["job_name"]:
            fail(f"Intel measurement job is {job['name']!r}, "
                 f"expected {expected['job_name']!r}")
        log = job_log_text(client, repo, job["id"])
        if f"Artifact ID {intel_run['artifact_id']}" not in log:
            fail("the Intel artifact was not uploaded by the current-run job")
        _, intel_folder = checked_download(
            client, repo, intel_run["artifact_id"], expected.get("artifact_name",
                                                                 "responsiveness-policy-macos-intel"),
            work, "intel", intel_run["run_id"], policy_sha,
            attempt_window(attempt_jobs))
        rows = [path for path in intel_folder.rglob("responsiveness.json") if path.is_file()]
        if len(rows) != 1:
            fail("Intel responsiveness artifact has no unique report")
        if intel_report is None or not intel_report.is_file():
            fail("the current-run Intel report was not provided")
        if sha256_file(rows[0]) != sha256_file(intel_report):
            fail("the provided Intel report differs from the uploaded artifact")
        reports["macOS-Intel"] = rows[0]
        intel_run["artifact_name"] = expected.get("artifact_name",
                                                  "responsiveness-policy-macos-intel")

    statuses: dict[str, dict] = {}
    for label, item in plan["responsiveness"].items():
        if label not in reports:
            fail(f"responsiveness for {label} has no pinned report; "
                 "pin the current-run measurement before a release")
        baselines: list[Path] = []
        for artifact_id in plan["baselines"]["ci"].get(label, []):
            baseline_item = next((candidate for candidate in plan["responsiveness"].values()
                                  if candidate.get("artifact_id") == artifact_id), None)
            if artifact_id == item.get("artifact_id") and label in reports:
                baselines.append(reports[label])
                continue
            baseline_name = (baseline_item["artifact_name"] if baseline_item
                             else client.get(f"{API}/repos/{repo}/actions/artifacts/{artifact_id}")["name"])
            # Baselines may come from a later attempt of the same run.
            _, folder = checked_download(client, repo, artifact_id, baseline_name, work,
                                         f"base-{label}-{artifact_id}", ci_run_id,
                                         product_sha, (None, None))
            rows = [path for path in folder.rglob("responsiveness.json") if path.is_file()]
            if len(rows) != 1:
                fail(f"baseline artifact {artifact_id} for {label} has no unique report")
            baselines.append(rows[0])
        measurement_sha = (policy_sha if item.get("source") == "current_run"
                           else plan["product_sha"])
        document = reevaluate(reports[label], policy_path, baselines, "ci",
                              item["budget_policy"], measurement_sha, policy_sha,
                              evidence / f"reevaluation-{label}.json")
        if document.get("exit_code") != 0:
            fail(f"responsiveness for {label} fails the policy: "
                 f"{document.get('fatal_failures') or document.get('absolute_failures')}")
        statuses[label] = {"budget_policy": item["budget_policy"],
                          "performance_passed": document["performance_passed"],
                          "report_sha256": document["report_sha256"],
                          "source": item.get("source", "artifact")}

    summary = {
        "mode": "plan",
        "release": plan["release"],
        "product_sha": plan["product_sha"],
        "policy_sha": policy_sha,
        "plan_sha256": sha256_file(plan_path),
        "runs": runs,
        "assets": sorted(ARTIFACT_NAMES.values()),
        "source_archive": sources[0].name,
        "responsiveness_status": statuses,
        "intel_current_run": intel_run or {},
    }
    (evidence / "gate.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    print("release_gate: OK")
    return summary


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", required=True)
    parser.add_argument("--sha", required=False, default="")
    parser.add_argument("--plan", default="")
    parser.add_argument("--intel-report", default="")
    parser.add_argument("--intel-run-id", type=int, default=0)
    parser.add_argument("--intel-attempt", type=int, default=0)
    parser.add_argument("--intel-artifact-id", type=int, default=0)
    parser.add_argument("--intel-job-id", type=int, default=0)
    parser.add_argument("--expect-run-id", type=int, default=0)
    parser.add_argument("--out", required=True)
    parser.add_argument("--evidence", default="gate-evidence")
    parser.add_argument("--token-env", default="GH_TOKEN")
    args = parser.parse_args(argv[1:])

    token = os.environ.get(args.token_env, "")
    if not token:
        fail(f"{args.token_env} is empty")
    client = Client(token)
    out = Path(args.out).resolve()
    evidence = Path(args.evidence).resolve()
    work = evidence / "downloads"
    work.mkdir(parents=True, exist_ok=True)

    if args.plan:
        if not args.sha:
            fail("--sha is required with --plan")
        intel_run = None
        if args.intel_run_id:
            intel_run = {"run_id": args.intel_run_id, "attempt": args.intel_attempt,
                         "artifact_id": args.intel_artifact_id,
                         "job_id": args.intel_job_id,
                         "expected_run_id": args.expect_run_id}
        run_plan(client, args.repo, Path(args.plan), args.sha, out, evidence,
                 Path(args.intel_report) if args.intel_report else None, intel_run)
        return 0

    token = os.environ.get(args.token_env, "")
    if not token:
        fail(f"{args.token_env} is empty")
    client = Client(token)
    out = Path(args.out).resolve()
    evidence = Path(args.evidence).resolve()
    work = evidence / "downloads"
    work.mkdir(parents=True, exist_ok=True)

    runs = client.pages(f"{API}/repos/{args.repo}/actions/runs?head_sha={args.sha}")
    ci_run = select_run(runs, CI_WORKFLOW, args.sha)
    stress_run = select_run(runs, STRESS_WORKFLOW, args.sha)
    check_jobs(client, args.repo, ci_run, CI_JOBS)
    check_jobs(client, args.repo, stress_run, STRESS_JOBS)

    ci_artifacts = artifact_map(client, args.repo, ci_run, CI_ARTIFACTS, work, "ci")
    stress_artifacts = artifact_map(client, args.repo, stress_run, STRESS_ARTIFACTS, work, "stress")
    source = [path for path in ci_artifacts["CarrierSelector-source"].rglob(SOURCE_NAME) if path.is_file()]
    if len(source) != 1:
        fail("CI source archive artifact does not contain the source archive")
    responsiveness = verify_responsiveness(
        {label: ci_artifacts[RESPONSIVENESS[label]] for label in LABELS})
    verify_stress({label: stress_artifacts[f"stress-{label}"] for label in LABELS})
    collect_assets({label: ci_artifacts[f"CarrierSelector-{label}"] for label in LABELS}, out)

    summary = {
        "commit": args.sha,
        "branch": ci_run.get("head_branch"),
        "ci_run": ci_run["html_url"],
        "stress_run": stress_run["html_url"],
        "assets": sorted(ARTIFACT_NAMES.values()),
        "source_archive": source[0].name,
        "responsiveness": sorted(RESPONSIVENESS.values()),
        "responsiveness_status": responsiveness,
    }
    (evidence / "gate.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    print("release_gate: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
