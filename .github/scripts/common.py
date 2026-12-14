"""Shared release identities for the CI scripts and their tests.

The version always comes from release_info.py, so the same infrastructure
serves every future release without editing the workflow files.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from release_info import APP_VERSION as VERSION  # noqa: E402

SOURCE_NAME = f"CarrierSelector-{VERSION}-source.tar.gz"
CHECKSUMS_NAME = "SHA256SUMS.txt"
RELEASE_NOTES = ROOT / "release-notes" / f"v{VERSION}.md"

# label -> (kind, extension, architecture)
PLATFORMS = {
    "macOS-Apple-Silicon": ("macos", ".dmg", "arm64"),
    "macOS-Intel": ("macos", ".dmg", "x86_64"),
    "Windows-x64": ("windows", ".zip", "x86_64"),
    "Linux-x64": ("linux", ".zip", "x86_64"),
}

ARTIFACT_NAMES = {
    label: f"CarrierSelector-v{VERSION}-{label}{extension}"
    for label, (_, extension, _) in PLATFORMS.items()
}


def artifact_name(label: str) -> str:
    try:
        return ARTIFACT_NAMES[label]
    except KeyError:
        raise SystemExit(f"unknown platform label: {label}") from None
