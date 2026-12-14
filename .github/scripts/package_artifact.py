#!/usr/bin/env python3
"""Package the verified native build into the exact user artifact.

macOS keeps the approved branded DMG layout (background, icon positions,
Applications link); Windows and Linux get an archive of the PyInstaller
onedir folder plus a short user README. The script refuses development
materials and AppleDouble files, computes the artifact SHA-256 and writes a
sidecar that the acceptance step verifies.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import PLATFORMS, SOURCE_NAME, VERSION, artifact_name  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
BANNED_PARTS = {".git", "tests", "_preview", "work", "logs", "legacy_fixtures"}
BANNED_PREFIXES = ("test_", "stress_", "adaptive_")
DMG_VOLUME = f"CarrierSelector {VERSION}"
DMG_APP = "CarrierSelector.app"


def fail(message: str) -> None:
    print(f"package_artifact: {message}", file=sys.stderr)
    raise SystemExit(1)


def scan_tree(root: Path) -> None:
    for path in root.rglob("*"):
        relative = path.relative_to(root)
        name = path.name
        if name.startswith("._"):
            fail(f"AppleDouble file in the distribution: {relative}")
        if name in BANNED_PARTS:
            fail(f"development material in the distribution: {relative}")
        # Third-party stubs ship files such as test_*_pb2.pyi deep inside
        # libraries; only the top levels could expose our own test materials.
        if len(relative.parts) <= 2 and name.startswith(BANNED_PREFIXES):
            fail(f"development material in the distribution: {relative}")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def info_plist_version(app: Path) -> str:
    import plistlib
    data = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
    return str(data.get("CFBundleShortVersionString"))


def copy_tree(source: Path, destination: Path) -> None:
    shutil.copytree(source, destination, symlinks=True)


def package_macos(dist: Path, out: Path, work: Path, label: str) -> Path:
    app = dist / "CarrierSelector.app"
    if not app.is_dir() or app.is_symlink():
        fail(f"missing .app in {dist}")
    if info_plist_version(app) != VERSION:
        fail(f"Info.plist version {info_plist_version(app)} != {VERSION}")
    stage = work / "dmg-stage"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    subprocess.run(["ditto", str(app), str(stage / DMG_APP)], check=True)
    assets = ROOT / ".github" / "dmg"
    for name in (".DS_Store", ".background.tiff"):
        shutil.copy2(assets / name, stage / name)
    (stage / "Applications").symlink_to("/Applications")
    scan_tree(stage)
    rw = work / "CarrierSelector-rw.dmg"
    final = out / artifact_name(label)
    for path in (rw, final):
        if path.exists():
            path.unlink()
    subprocess.run(["hdiutil", "create", "-srcfolder", str(stage), "-volname", DMG_VOLUME,
                    "-fs", "HFS+", "-format", "UDRW", "-ov", str(rw)],
                   check=True, capture_output=True)
    subprocess.run(["hdiutil", "convert", str(rw), "-format", "UDZO",
                    "-imagekey", "zlib-level=9", "-o", str(final.with_suffix(""))],
                   check=True, capture_output=True)
    subprocess.run(["hdiutil", "verify", str(final)], check=True, capture_output=True)
    return final


def package_windows(dist: Path, out: Path, work: Path, label: str) -> Path:
    folder = dist / "CarrierSelector"
    if not (folder / "CarrierSelector.exe").is_file():
        fail(f"missing CarrierSelector.exe in {dist}")
    scan_tree(folder)
    final = out / artifact_name(label)
    if final.exists():
        final.unlink()
    with zipfile.ZipFile(final, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        forward = (ROOT / ".github" / "user" / "README-windows.txt")
        archive.write(forward, f"{folder.name}/README.txt")
        for path in sorted(folder.rglob("*")):
            relative = path.relative_to(folder)
            archive.write(path, f"{folder.name}/{relative.as_posix()}")
    return final


def package_linux(dist: Path, out: Path, work: Path, label: str) -> Path:
    folder = dist / "CarrierSelector"
    executable = folder / "CarrierSelector"
    if not executable.is_file() or not os.access(executable, os.X_OK):
        fail(f"missing executable CarrierSelector in {dist}")
    scan_tree(folder)
    final = out / artifact_name(label)
    if final.exists():
        final.unlink()
    with tempfile.TemporaryDirectory(dir=work) as temp:
        staged = Path(temp) / folder.name
        copy_tree(folder, staged)
        shutil.copy2(ROOT / ".github" / "user" / "README-linux.txt", staged / "README.txt")
        with zipfile.ZipFile(final, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for path in sorted(staged.rglob("*")):
                if not path.is_file():
                    continue
                info = zipfile.ZipInfo.from_file(path, path.relative_to(staged.parent).as_posix())
                # Preserve the executable bit: users unpack with unzip and run
                # ./CarrierSelector directly.
                info.external_attr = (path.stat().st_mode & 0xFFFF) << 16
                # writestr() honors info.compress_type (ZIP_STORED from
                # from_file()); the archive default alone stores the data.
                info.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(info, path.read_bytes(), compresslevel=9)
    return final


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dist", required=True)
    parser.add_argument("--label", required=True, choices=sorted(PLATFORMS))
    parser.add_argument("--out", required=True)
    parser.add_argument("--work", required=True)
    args = parser.parse_args(argv[1:])

    kind, extension, _ = PLATFORMS[args.label]
    if not artifact_name(args.label).endswith(extension):
        fail("platform table is inconsistent")
    dist = Path(args.dist).resolve()
    out = Path(args.out).resolve()
    work = Path(args.work).resolve()
    out.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    if dist.name == SOURCE_NAME:
        fail("refusing to package the source archive as a platform artifact")

    if kind == "macos":
        final = package_macos(dist, out, work, args.label)
    elif kind == "windows":
        final = package_windows(dist, out, work, args.label)
    else:
        final = package_linux(dist, out, work, args.label)

    digest = sha256(final)
    sidecar = final.with_name(final.name + ".sha256")
    sidecar.write_text(f"{digest}  {final.name}\n", encoding="utf-8")
    print(json.dumps({
        "artifact": str(final),
        "name": final.name,
        "size": final.stat().st_size,
        "sha256": digest,
        "label": args.label,
    }, indent=2))
    print(f"package_artifact: OK ({final.name}, {final.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
