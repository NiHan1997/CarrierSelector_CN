#!/usr/bin/env python3
"""Drive the frozen app's external-capture handshake on Windows and Linux.

gui_app.py writes the name of the next screenshot into _capture-state.txt and
waits for the external tool to acknowledge it. On macOS the app uses
screencapture itself; here the window is captured with ImageMagick/xdotool on
Linux and with the user32 CopyFromScreen API on Windows.

The app's own recording is not modified: this is the handshake it already
provides for visual acceptance.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def fail(message: str) -> None:
    print(f"external_capture: {message}", file=sys.stderr)
    raise SystemExit(1)


def png_ok(path: Path) -> bool:
    try:
        data = path.read_bytes()
    except OSError:
        return False
    if len(data) < 24 or data[:8] != PNG_SIGNATURE or data[12:16] != b"IHDR":
        return False
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    return width >= 100 and height >= 100


def capture_linux(title: str, target: Path) -> None:
    search = subprocess.run(["xdotool", "search", "--name", title],
                            capture_output=True, text=True)
    ids = [line for line in search.stdout.splitlines() if line.strip()]
    if not ids:
        fail(f"window not found: {title}")
    window = ids[-1]
    subprocess.run(["import", "-window", window, str(target)], check=True)


def capture_windows(title: str, target: Path) -> None:
    powershell = shutil.which("pwsh") or shutil.which("powershell")
    if not powershell:
        fail("PowerShell is not available")
    result = subprocess.run([powershell, "-NoProfile", "-ExecutionPolicy", "Bypass",
                             "-File", str(SCRIPT / "capture_window.ps1"),
                             "-Title", title, "-File", str(target)],
                            capture_output=True, text=True)
    if result.returncode != 0 or not target.is_file():
        fail(f"window capture failed: {result.stderr.strip()[:200]}")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--executable", required=True)
    parser.add_argument("--captures", required=True)
    parser.add_argument("--title", default="CarrierSelector")
    parser.add_argument("--timeout", type=int, default=900)
    args = parser.parse_args(argv[1:])

    executable = Path(args.executable).resolve()
    captures = Path(args.captures).resolve()
    captures.mkdir(parents=True, exist_ok=True)
    state = captures / "_capture-state.txt"
    if state.exists():
        state.unlink()
    home = tempfile.mkdtemp(prefix="cs-capture-home-")
    env = {key: value for key, value in os.environ.items()
           if not key.startswith("DYLD_") and key not in
           {"TCL_LIBRARY", "TK_LIBRARY", "TCLLIBPATH", "PYTHONPATH", "PYTHONHOME"}}
    env.update({"CS_EXTERNAL_CAPTURE": "1", "HOME": home,
                "USERPROFILE": home, "APPDATA": str(Path(home) / "AppData"),
                "LOCALAPPDATA": str(Path(home) / "AppData/Local"),
                "XDG_CACHE_HOME": str(Path(home) / ".cache"),
                "XDG_CONFIG_HOME": str(Path(home) / ".config"),
                "XDG_DATA_HOME": str(Path(home) / ".local/share")})
    workdir = tempfile.mkdtemp(prefix="cs-capture-cwd-")
    process = subprocess.Popen([str(executable), "--capture-ui", str(captures)],
                               cwd=workdir, env=env)
    started = time.monotonic()
    try:
        while process.poll() is None:
            if time.monotonic() - started > args.timeout:
                process.kill()
                fail("capture timed out")
            if state.exists():
                name = state.read_text(encoding="utf-8", errors="replace").strip()
                target = captures / f"{name}.png"
                if sys.platform == "win32":
                    capture_windows(args.title, target)
                else:
                    capture_linux(args.title, target)
                state.unlink(missing_ok=True)
                if not png_ok(target):
                    fail(f"screenshot is not a decodable PNG: {target.name}")
            time.sleep(0.03)
    finally:
        shutil.rmtree(home, ignore_errors=True)
        shutil.rmtree(workdir, ignore_errors=True)
    if process.returncode != 0:
        fail(f"app exited with {process.returncode}")
    images = [path for path in captures.glob("*.png") if png_ok(path)]
    if len(images) < 20:
        fail(f"expected at least 20 screenshots, produced {len(images)}")
    print(f"external_capture: OK ({len(images)} screenshots)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
