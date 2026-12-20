#!/usr/bin/env python3
"""Shared release payload helpers for Linux/Windows and macOS builds."""
from __future__ import annotations

import os
import shutil
import stat
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION = "7.1.1"
DEFAULT_SOURCE_DATE_EPOCH = 1767225600  # 2026-01-01T00:00:00Z
BANNED_DIR_NAMES = {"tests", "legacy_fixtures", ".github", "__pycache__"}
BANNED_FILE_PREFIXES = ("test_", "stress_", "._")
INTERNAL_DOC_NAMES = {"PROJECT_CONTEXT.md", "SESSION_HISTORY.md", "MEMORY_INDEX.md"}
BANNED_FILE_NAMES = {".DS_Store", *INTERNAL_DOC_NAMES}
EXECUTABLE_NAMES = {"CarrierSelector.Avalonia"}


def archive_epoch() -> int:
    raw = os.environ.get("SOURCE_DATE_EPOCH", "").strip()
    try:
        return max(0, int(raw)) if raw else DEFAULT_SOURCE_DATE_EPOCH
    except ValueError:
        return DEFAULT_SOURCE_DATE_EPOCH


def remove_tree(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)
    elif path.exists() or path.is_symlink():
        try:
            path.unlink()
        except OSError:
            pass


def copy_virtual_bench(core_dir: Path, bridge_dir: Path) -> None:
    source = core_dir / "legacy_fixtures" / "fake_phone.py"
    if not source.is_file():
        raise RuntimeError(f"missing virtual bench fixture: {source}")
    shutil.copy2(source, bridge_dir / "virtual_bench.py")


def prune_core(core_dir: Path) -> None:
    for name in ("tests", "legacy_fixtures", ".github"):
        remove_tree(core_dir / name)
    for path in sorted(core_dir.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if path.is_dir() and path.name in BANNED_DIR_NAMES:
            remove_tree(path)
            continue
        if not path.is_file():
            continue
        if (path.name.startswith(BANNED_FILE_PREFIXES) or path.name in BANNED_FILE_NAMES
                or path.suffix == ".pyc" or path.suffix == ".log"):
            remove_tree(path)
    for name in ("gui_app.py", "virtual_iphone_bench.py", "capture_pages.py",
                 "requirements-build.txt", "BUILD-macOS.command",
                 "device-fronts-review.png"):
        remove_tree(core_dir / name)


def verify_core_clean(core_dir: Path) -> None:
    required = ("carrier_app.py", "gui_backend.py", "gui_polish.py", "device_art.py",
                "release_info.py", "carrier_semantics.py", "carrier_cdn/ota.py",
                "tools/build_selector_ipcc.py", "embedded_catalog/catalog.json",
                "assets/logo-rounded-2x.png")
    missing = [name for name in required if not (core_dir / name).is_file()]
    if missing:
        raise RuntimeError(f"release core is missing required files: {missing}")
    problems = []
    for path in core_dir.rglob("*"):
        rel = path.relative_to(core_dir).as_posix()
        if path.is_dir() and path.name in BANNED_DIR_NAMES:
            problems.append(rel)
        elif path.is_file() and (path.name.startswith(BANNED_FILE_PREFIXES)
                                 or path.name in BANNED_FILE_NAMES
                                 or path.suffix in (".pyc", ".log")
                                 or (path.name.lower().startswith("diag") and path.name.lower().endswith(".log"))):
            problems.append(rel)
    if problems:
        raise RuntimeError(f"development/test material in release core: {problems[:12]}")


def prune_python_entry_scripts(app_root: Path) -> None:
    """Remove unused build-time Python entry-point scripts carrying host shebangs."""
    for rel in (
        Path("engine/python/lib/python3.14/site-packages/bin"),
        Path("engine/python/Lib/site-packages/bin"),
        Path("Contents/Resources/engine/python/lib/python3.14/site-packages/bin"),
    ):
        remove_tree(app_root / rel)
    for rel in (
        Path("engine/python/bin"),
        Path("Contents/Resources/engine/python/bin"),
    ):
        bin_dir = app_root / rel
        if not bin_dir.is_dir():
            continue
        for entry in list(bin_dir.iterdir()):
            if entry.is_symlink() or not entry.is_file():
                continue
            if entry.name in ("python", "python3", "python3.14", "python3-config", "python3.14-config"):
                continue
            try:
                head = entry.read_bytes()[:256]
            except OSError:
                continue
            if head.startswith(b"#!") and (b"/Users/" in head or b"/home/" in head or b"\\.toolchain\\" in head):
                remove_tree(entry)


def _dynamic_host_markers() -> tuple[bytes, ...]:
    """Build host-specific markers at runtime without embedding personal strings."""
    import socket
    markers: set[bytes] = set()
    home = Path.home()
    home_str = str(home)
    if len(home_str) >= 6:
        markers.add(home_str.encode("utf-8"))
    home_name = home.name
    if len(home_name) >= 4 and home_name.lower() not in ("root", "home", "user", "runner", "admin"):
        markers.add(home_name.encode("utf-8"))
    host = socket.gethostname().split(".", 1)[0]
    if len(host) >= 5 and host.lower() not in ("localhost", "runner", "ubuntu"):
        markers.add(host.encode("utf-8"))
    for key in ("USER", "LOGNAME", "USERNAME"):
        val = os.environ.get(key, "").strip()
        if len(val) >= 4 and val.lower() not in ("root", "user", "runner", "admin", "debian"):
            markers.add(val.encode("utf-8"))
    return tuple(sorted(markers))


def verify_package_clean(app_root: Path) -> None:
    prune_python_entry_scripts(app_root)
    problems = []
    host_markers = _dynamic_host_markers()
    for path in app_root.rglob("*"):
        name = path.name
        if name.startswith("._") or name in BANNED_FILE_NAMES:
            problems.append(path.relative_to(app_root).as_posix())
        rel = path.relative_to(app_root).as_posix()
        if any(part in ("tests", "legacy_fixtures") for part in path.relative_to(app_root).parts):
            problems.append(rel)
        elif path.is_file() and (name.startswith(("test_", "stress_"))
                                 or path.suffix in (".pyc", ".log")):
            problems.append(rel)
        elif path.is_file() and not path.is_symlink():
            if rel.endswith("engine/core/AUDIT-CHECKPOINT-2026-12-08.md"):
                continue
            if path.parent.name == "bin" and "/python/" in f"/{rel}/":
                if path.name not in ("python", "python3", "python3.14", "python3-config", "python3.14-config"):
                    try:
                        head = path.read_bytes()[:256]
                    except OSError:
                        continue
                    if head.startswith(b"#!") and (b"/Users/" in head or any(m in head for m in host_markers)):
                        problems.append(f"build-shebang:{rel}")
            elif path.suffix.lower() in (".py", ".sh", ".txt", ".md", ".json", ".cs", ".axaml", ".yml", ".yaml", ".csproj"):
                try:
                    data = path.read_bytes()
                except OSError:
                    continue
                if any(m in data for m in host_markers):
                    problems.append(f"host-path:{rel}")
    if problems:
        raise RuntimeError(f"release package hygiene failed: {problems[:12]}")


def write_release_docs(product_root: Path, platform: str, runtime_root: Path) -> None:
    sys.path.insert(0, str(ROOT / "scripts"))
    import build_notices
    shutil.copy2(ROOT / "engine" / "core" / "ORIGINAL-LICENSE", product_root / "ORIGINAL-LICENSE")
    readme_name = {"linux": "README-linux.txt", "windows": "README-windows.txt",
                   "macos": "README-macos.txt"}[platform]
    shutil.copy2(ROOT / "docs" / "user" / readme_name, product_root / "README.txt")
    notices = build_notices.render(runtime_root)
    (product_root / "THIRD_PARTY_NOTICES.txt").write_text(notices, encoding="utf-8")


def _zip_epoch() -> tuple:
    return time.gmtime(max(archive_epoch(), 315532800))[:6]


def write_release_zip(archive: Path, app_root: Path, *, platform: str,
                      arcroot: str = "CarrierSelector") -> None:
    """Write a deterministic release ZIP with explicit Unix modes."""
    if archive.exists():
        archive.unlink()
    zip_time = _zip_epoch()
    create_system = 0 if platform == "windows" else 3
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for path in sorted(app_root.rglob("*")):
            if path.is_symlink() or not path.is_file():
                continue
            if path.name == ".DS_Store" or path.name.startswith("._"):
                continue
            rel = path.relative_to(app_root)
            rel_text = rel.as_posix()
            arc = Path(arcroot) / rel
            info = zipfile.ZipInfo(arc.as_posix(), date_time=zip_time)
            info.create_system = create_system
            info.compress_type = zipfile.ZIP_DEFLATED
            mode = 0o644
            if platform == "linux" and (path.name in EXECUTABLE_NAMES
                                        or rel_text.startswith("engine/python/bin/python")):
                mode = 0o755
            info.external_attr = (stat.S_IFREG | mode) << 16
            with open(path, "rb") as src, z.open(info, "w") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
    with zipfile.ZipFile(archive, "r") as check:
        bad = check.testzip()
        if bad is not None:
            raise RuntimeError(f"ZIP CRC verification failed for {archive}: {bad}")
        names = check.namelist()
        if any("tests/" in n or "legacy_fixtures/" in n or "/._" in n
               or n.endswith("/.DS_Store") for n in names):
            raise RuntimeError(f"release archive contains forbidden entries: {archive}")
    print(f"Archive {archive} ({archive.stat().st_size} bytes)")
