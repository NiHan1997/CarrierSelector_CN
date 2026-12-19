#!/usr/bin/env python3
"""Prepare one pinned CarrierSelector Avalonia Python runtime.

Downloads the SHA-256 pinned python-build-standalone archive, extracts it to
.toolchain/python-<runtime>, installs the target's hashed wheel lock with the
host pip (cross-platform wheels), and keeps the source tree reproducible.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PINS = json.loads((ROOT / "scripts" / "runtime-avalonia.json").read_text(encoding="utf-8"))
TARGETS = {
    "linux-x64": ("linux-x64", "python-linux-x64", "requirements-avalonia-linux-x64.lock",
                  ["manylinux_2_28_x86_64", "manylinux_2_17_x86_64", "manylinux2014_x86_64", "linux_x86_64"]),
    "linux-arm64": ("linux-arm64", "python-linux-arm64", "requirements-avalonia-linux-arm64.lock",
                    ["manylinux_2_28_aarch64", "manylinux_2_17_aarch64", "manylinux2014_aarch64", "linux_aarch64"]),
    "win-x64": ("windows-x64", "python-win-x64", "requirements-avalonia-windows-x64.lock", ["win_amd64"]),
    "win-arm64": ("windows-arm64", "python-win-arm64", "requirements-avalonia-windows-arm64.lock", ["win_arm64"]),
}


def main(argv):
    if len(argv) != 1 or argv[0] not in TARGETS:
        raise SystemExit("usage: scripts/prepare-python-runtime.py {linux-x64|linux-arm64|win-x64|win-arm64}")
    target = argv[0]
    pin_key, runtime_name, lock_name, platforms = TARGETS[target]
    entry = PINS["python"]["platforms"][pin_key]
    downloads = ROOT / ".toolchain" / "downloads"
    downloads.mkdir(parents=True, exist_ok=True)
    archive = downloads / entry["file"]
    if not archive.is_file() or hashlib.sha256(archive.read_bytes()).hexdigest() != entry["sha256"]:
        url = PINS["python"]["url_template"].format(
            release=PINS["python"]["release"], file=entry["file"])
        print("Downloading", url)
        with urllib.request.urlopen(url, timeout=300) as response, open(archive, "wb") as handle:
            while True:
                chunk = response.read(1 << 20)
                if not chunk:
                    break
                handle.write(chunk)
    actual = hashlib.sha256(archive.read_bytes()).hexdigest()
    if actual != entry["sha256"]:
        raise SystemExit(f"SHA mismatch for {archive.name}: {actual}")
    runtime = ROOT / ".toolchain" / runtime_name
    if runtime.exists():
        import shutil
        shutil.rmtree(runtime)
    runtime.mkdir(parents=True)
    with tarfile.open(archive, "r:gz") as tar:
        for member in tar.getmembers():
            parts = Path(member.name).parts
            if not parts or parts[0] != "python":
                continue
            member.name = "/".join(parts[1:])
            if member.name:
                if hasattr(tarfile, "data_filter"):
                    tar.extract(member, runtime, filter="data")
                else:
                    tar.extract(member, runtime)
    site = runtime / ("Lib/site-packages" if pin_key.startswith("windows-") else "lib/python3.14/site-packages")
    site.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "pip", "install", "--no-deps", "--no-compile",
           "--disable-pip-version-check", "--require-hashes", "--only-binary=:all:",
           "--python-version", "3.14", "--implementation", "cp", "--abi", "cp314",
           "--target", str(site), "--find-links", str(ROOT / ".toolchain" / "wheels"),
           "--find-links", str(ROOT / "scripts" / "vendor" / "wheels"),
           "-r", str(ROOT / "engine" / lock_name)]
    for platform in platforms:
        cmd += ["--platform", platform]
    subprocess.run(cmd, check=True)
    print("Prepared", runtime)


if __name__ == "__main__":
    main(sys.argv[1:])
