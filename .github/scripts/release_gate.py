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
import io
import json
import os
import sys
import zipfile
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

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


def download(client: Client, url: str, target: Path) -> None:
    request = Request(url, headers={
        "Authorization": f"Bearer {client.token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "CarrierSelector-release-gate",
    })
    try:
        with urlopen(request, timeout=300) as response:  # noqa: S310 - value from api.github.com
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


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", required=True)
    parser.add_argument("--sha", required=True)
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
