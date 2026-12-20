#!/usr/bin/env python3
"""Create the deterministic complete source archive for CarrierSelector 7.1.1."""
from __future__ import annotations

import os
import stat
import sys
import time
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from release_payload import archive_epoch  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
VERSION = "7.1.1"
OUT = ROOT / "artifacts" / f"CarrierSelector-{VERSION}-source.zip"
PREFIX = f"CarrierSelector-{VERSION}"
INCLUDE_ROOTS = (
    "README.md", "README.ru.md", "release-notes", "docs", "engine", "scripts", "tests", "ui",
    ".github/dmg", ".github/workflows",
)
EXCLUDED_PARTS = {".toolchain", "artifacts", "bin", "obj", "__pycache__", ".git", ".DS_Store"}
CORE_VERSION = "7.1.1"  # frozen engine/core snapshot updated for 7.1.1
EXCLUDED_SUFFIXES = {".pyc", ".pyo", ".log"}
INTERNAL_DOC_NAMES = {"PROJECT_CONTEXT.md", "SESSION_HISTORY.md", "MEMORY_INDEX.md"}
ALLOWED_EXACT: set[str] = set()


def allowed(relative: Path) -> bool:
    text = relative.as_posix()
    if text in ALLOWED_EXACT:
        return True
    if any(part in EXCLUDED_PARTS for part in relative.parts):
        return False
    if relative.name.startswith("._") or relative.name == ".DS_Store":
        return False
    if relative.name in INTERNAL_DOC_NAMES:
        return False
    if relative.name.lower().startswith("diag") and relative.name.lower().endswith(".log"):
        return False
    if relative.suffix in EXCLUDED_SUFFIXES:
        return False
    return True


def zip_time():
    return time.gmtime(max(archive_epoch(), 315532800))[:6]


def main() -> int:
    files: list[Path] = []
    for item in INCLUDE_ROOTS:
        base = ROOT / item
        if not base.exists():
            raise SystemExit(f"missing source archive input: {item}")
        if base.is_file():
            files.append(base)
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            relative = path.relative_to(ROOT)
            if allowed(relative):
                files.append(path)
    required = [
        "README.md", "README.ru.md", "release-notes/v7.1.1.md", "release-notes/v7.1.1.en.md",
        ".github/workflows/avalonia-ci.yml",
        "docs/THIRD_PARTY_NOTICES.md", "docs/licenses/GPL-3.0.txt",
        "docs/LZFSE-WIN-ARM64.md", "engine/bridge/adapter.py", "engine/bridge/i18n.py",
        "engine/bridge/ru_recommendations.py",
        "engine/locales/en.json", "engine/locales/ru.json", "engine/locales/zh.json",
        f"engine/core/CarrierSelector-{CORE_VERSION}-SHA256.txt",
        f"engine/core/CarrierSelector-{CORE_VERSION}-PROVENANCE.json",
        "engine/core/legacy_fixtures/fake_phone.py",
        "engine/core/tests/test_p3_fixes.py",
        "scripts/prepare-python-runtime.py", "scripts/build-app.py",
        "scripts/build-app.sh", "scripts/runtime-avalonia.json",
        "scripts/build-lzfse-win-arm64.sh",
        "scripts/vendor/wheels/lzfse-0.4.2.post1-cp314-cp314-win_arm64.whl",
        "scripts/vendor/sdist/lzfse-0.4.2.post1.tar.gz",
        "scripts/vendor/sdist/libfsapfs_python-20261030.tar.gz",
        "tests/test_adapter.py", "ui/global.json",
        "ui/CarrierSelector.Avalonia/CarrierSelector.Avalonia.csproj",
    ]
    present = {p.relative_to(ROOT).as_posix() for p in files}
    missing = [name for name in required if name not in present]
    if missing:
        raise SystemExit(f"source archive lacks required files: {missing}")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    if OUT.exists():
        OUT.unlink()
    stamp = zip_time()
    with zipfile.ZipFile(OUT, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for path in sorted(files):
            relative = path.relative_to(ROOT).as_posix()
            arc = f"{PREFIX}/{relative}"
            info = zipfile.ZipInfo(arc, date_time=stamp)
            info.create_system = 3
            info.compress_type = zipfile.ZIP_DEFLATED
            mode = 0o755 if path.suffix in (".sh", ".command") or os.access(path, os.X_OK) else 0o644
            if relative.startswith(("scripts/",)) and path.suffix in (".py",):
                mode = 0o755
            info.external_attr = (stat.S_IFREG | mode) << 16
            with open(path, "rb") as src, z.open(info, "w") as dst:
                while True:
                    chunk = src.read(1 << 20)
                    if not chunk:
                        break
                    dst.write(chunk)
    with zipfile.ZipFile(OUT, "r") as check:
        bad = check.testzip()
        if bad is not None:
            raise SystemExit(f"source archive CRC failure: {bad}")
        names = set(check.namelist())
        if any("tests/" not in n and "legacy_fixtures/" not in n and "/__pycache__/" in n for n in names):
            raise SystemExit("source archive contains __pycache__")
        if any("/._" in n or "/.DS_Store" in n or n.endswith("/.DS_Store") for n in names):
            raise SystemExit("source archive contains AppleDouble or .DS_Store")
        legacy_language_file = "zh-" + "Hans.json"
        if any(Path(n).name.lower() in {name.lower() for name in INTERNAL_DOC_NAMES}
               or Path(n).name.lower() == legacy_language_file.lower()
               or (Path(n).name.lower().startswith("diag") and n.lower().endswith(".log"))
               or "/engine/presets/" in n or n.endswith("/engine/presets") for n in names):
            raise SystemExit("source archive contains forbidden internal file")
        for name in required:
            full = f"{PREFIX}/{name}"
            if full not in names:
                raise SystemExit(f"source archive missing {full}")
    print(f"Source archive {OUT} ({OUT.stat().st_size} bytes, {len(files)} files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
