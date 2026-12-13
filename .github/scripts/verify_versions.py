#!/usr/bin/env python3
"""Prove the CI runtime is exactly the pinned one; never accept a silent swap.

The Python distribution is python-build-standalone 3.14.10+20261124, verified
by SHA-256 before extraction and re-identified here. macOS additionally runs
this script through tools/run_macos_tk905.sh, so Tk must be 9.0.5 Aqua; the
Windows build installs the Tcl/Tk 9.0.5 build made from the same pinned
sources, and Linux uses the Tk 9.0.4 bundled in the pinned archive.

Environment:
  CS_RUNTIME_KEY          macos-arm64 | macos-x86_64 | linux-x64 | windows-x64
  CS_PYTHON_ARCHIVE_SHA   SHA-256 of the archive the runner downloaded/restored
"""
from __future__ import annotations

import json
import os
import platform
import re
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / ".github" / "runtime.json"
EXPECTED_PYTHON = (3, 14, 10)
EXPECTED_TK_NON_MACOS = {"win32": "9.0.5", "linux": "9.0.4"}


def fail(message: str) -> None:
    print(f"verify_versions: {message}", file=sys.stderr)
    raise SystemExit(1)


def pinned_requirements() -> dict[str, str]:
    pins: dict[str, str] = {}
    for line in (ROOT / "requirements-build.txt").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        requirement, _, marker = line.partition(";")
        requirement = requirement.strip()
        marker = marker.strip()
        if marker:
            from packaging.markers import Marker
            if not Marker(marker).evaluate():
                continue
        match = re.fullmatch(r"([A-Za-z0-9_.-]+)==([^\s]+)", requirement)
        if match:
            pins[match.group(1)] = match.group(2)
    pins["PyInstaller"] = json.loads(RUNTIME.read_text(encoding="utf-8"))["pyinstaller"]
    return pins


def check_python(key: str, data: dict) -> None:
    if sys.version_info[:3] != EXPECTED_PYTHON:
        fail(f"Python is {platform.python_version()}, expected 3.14.10")
    expected_sha = data["python"]["platforms"][key]["sha256"]
    actual_sha = os.environ.get("CS_PYTHON_ARCHIVE_SHA", "")
    if actual_sha != expected_sha:
        fail(f"runtime archive SHA {actual_sha!r} does not match the pinned {expected_sha}")


def check_tk(key: str) -> None:
    import tkinter
    if key.startswith("macos-"):
        try:
            root = tkinter.Tk()
        except tkinter.TclError as exc:
            fail(f"Tk cannot start on macOS: {exc}")
        try:
            actual = (str(root.tk.call("info", "patchlevel")),
                      str(root.tk.call("package", "provide", "Tk")),
                      str(root.tk.call("tk", "windowingsystem")))
        finally:
            root.destroy()
        if actual != ("9.0.5", "9.0.5", "aqua"):
            fail(f"macOS needs Tcl/Tk 9.0.5 Aqua, found {actual}")
        return
    expected = EXPECTED_TK_NON_MACOS[sys.platform]
    patchlevel = str(tkinter.Tcl().eval("info patchlevel"))
    if patchlevel != expected:
        fail(f"{sys.platform} Tk must be {expected}, found {patchlevel}")
    if float(tkinter.TkVersion) != 9.0:
        fail(f"unexpected TkVersion {tkinter.TkVersion}")
    expected_system = "win32" if sys.platform == "win32" else "x11"
    try:
        root = tkinter.Tk()
    except tkinter.TclError as exc:
        fail(f"Tk cannot start: {exc}")
    try:
        system = str(root.tk.call("tk", "windowingsystem"))
        tk_level = str(root.tk.call("package", "provide", "Tk"))
        tcl_level = str(root.tk.call("info", "patchlevel"))
    finally:
        root.destroy()
    if system != expected_system:
        fail(f"windowingsystem is {system}, expected {expected_system}")
    if tk_level != expected or tcl_level != expected:
        fail(f"expected Tcl/Tk {expected}, found Tcl {tcl_level}, Tk {tk_level}")


def check_packages() -> None:
    for name, expected in sorted(pinned_requirements().items()):
        try:
            actual = version(name)
        except PackageNotFoundError:
            fail(f"required package {name}=={expected} is not installed")
        if actual != expected:
            fail(f"{name} is {actual}, expected {expected}")


def main() -> int:
    data = json.loads(RUNTIME.read_text(encoding="utf-8"))
    key = os.environ.get("CS_RUNTIME_KEY", "")
    if key not in data["python"]["platforms"]:
        fail(f"CS_RUNTIME_KEY {key!r} is not one of {sorted(data['python']['platforms'])}")
    check_python(key, data)
    check_tk(key)
    check_packages()
    print(json.dumps({
        "runtime": key,
        "python": platform.python_version(),
        "python_archive_sha256": data["python"]["platforms"][key]["sha256"],
        "tk": "9.0.5" if key.startswith("macos-") else EXPECTED_TK_NON_MACOS[sys.platform],
        "packages": pinned_requirements(),
    }, indent=2))
    print("verify_versions: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
