#!/usr/bin/env python3
"""Accept the exact user artifact that will be published.

The checks run against the packaged file, not the build tree: checksum,
inventory (no development materials), platform metadata, code signature on
macOS, the frozen self-tests and a GUI capture pass. Any failure blocks the
release gate.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import plistlib
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import PLATFORMS, VERSION, artifact_name  # noqa: E402

BANNED_PARTS = {".git", "tests", "_preview", "work", "logs", "legacy_fixtures",
                "phone-state"}
BANNED_PREFIXES = ("test_", "stress_", "adaptive_")
TEXT_SUFFIXES = {".txt", ".md", ".json", ".plist", ".cfg", ".ini", ".sh", ".cmd", ".bat"}
SECRET_MARKERS = ("/Users/", "/home/", "C:\\Users", "ghp_", "github_pat_",
                  "BEGIN PRIVATE KEY", "AKIA")
MIN_CAPTURES = 20
MACOS_FLOOR = (11, 0, 0)
MACHO_MAGICS = {
    b"\xfe\xed\xfa\xce", b"\xce\xfa\xed\xfe",
    b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe",
    b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca",
    b"\xca\xfe\xba\xbf", b"\xbf\xba\xfe\xca",
}


def is_macho(path: Path) -> bool:
    try:
        with path.open("rb") as stream:
            return stream.read(4) in MACHO_MAGICS
    except OSError:
        return False


def version_tuple(value: str) -> tuple[int, int, int]:
    parts = [int(piece) for piece in value.split(".")]
    return tuple((parts + [0, 0, 0])[:3])


def otool_sections(output: str) -> list[tuple[str, list[str]]]:
    """Split otool output into per-architecture sections.

    Fat binaries print an "(architecture ...)" header per slice; thin
    binaries print a single headerless section led by the install name.
    """
    sections: list[tuple[str, list[str]]] = []
    architecture = None
    lines: list[str] = []
    for line in output.splitlines():
        match = re.match(r"^(.+) \(architecture (.+)\):$", line)
        if match:
            if architecture is not None:
                sections.append((architecture, lines))
            architecture = match.group(2)
            lines = []
        else:
            lines.append(line)
    if architecture is None:
        return [("default", lines)]
    sections.append((architecture, lines))
    return sections


def dependencies_from(listing: str) -> list[str]:
    dependencies = []
    for _, lines in otool_sections(listing):
        for line in lines:
            row = line.strip()
            if not row or row.endswith(":"):
                continue
            dependencies.append(row.split(" (compatibility version", 1)[0])
    return dependencies


def rpaths_from(load: str) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for architecture, lines in otool_sections(load):
        result[architecture] = re.findall(
            r"LC_RPATH[\s\S]{0,200}?path (.+?) \(offset", "\n".join(lines))
    return result


def minimum_versions_from(load: str) -> dict[str, list[tuple[int, int, int]]]:
    result: dict[str, list[tuple[int, int, int]]] = {}
    for architecture, lines in otool_sections(load):
        text = "\n".join(lines)
        versions = re.findall(r"\bminos\s+(\d+(?:\.\d+){0,2})", text)
        versions += re.findall(
            r"LC_VERSION_MIN_MACOSX[\s\S]{0,200}?version\s+(\d+(?:\.\d+){0,2})",
            text)
        result[architecture] = sorted({version_tuple(value) for value in versions})
    return result


def inspect_macho(relative: str, listing_rc: int, listing: str,
                  load_rc: int, load: str) -> tuple[list[str], list[str]]:
    problems: list[str] = []
    floors: list[str] = []
    if listing_rc != 0:
        problems.append(f"{relative}: otool -L failed")
    else:
        for dependency in dependencies_from(listing):
            if dependency.startswith(("@rpath", "@loader_path", "@executable_path",
                                      "/usr/lib", "/System")):
                continue
            problems.append(f"{relative} -> {dependency}")
    if load_rc != 0:
        problems.append(f"{relative}: otool -l failed")
        return problems, floors
    for architecture, paths in rpaths_from(load).items():
        for rpath in paths:
            if rpath.startswith(("/usr/local", "/opt/homebrew", "/Users")):
                problems.append(f"{relative} [{architecture}] rpath {rpath}")
    for architecture, versions in minimum_versions_from(load).items():
        if not versions:
            problems.append(f"{relative} [{architecture}]: no minimum macOS version")
            continue
        for value in versions:
            if value > MACOS_FLOOR:
                floors.append(f"{relative} [{architecture}] {'.'.join(map(str, value))}")
    return problems, floors


class Report:
    def __init__(self, label: str) -> None:
        self.label = label
        self.rows: list[dict[str, str]] = []

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        self.rows.append({"check": name, "status": "PASS" if ok else "FAIL",
                          "detail": detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")

    @property
    def failed(self) -> bool:
        return any(row["status"] == "FAIL" for row in self.rows)

    def finish(self) -> int:
        failed = [row for row in self.rows if row["status"] == "FAIL"]
        print(f"accept_artifact: {len(self.rows) - len(failed)} passed, {len(failed)} failed")
        return 0 if not failed else 1


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def clean_env() -> dict[str, str]:
    excluded = {"TCL_LIBRARY", "TK_LIBRARY", "TCLLIBPATH", "PYTHONPATH", "PYTHONHOME"}
    env = {key: value for key, value in os.environ.items()
           if not key.startswith("DYLD_") and key not in excluded}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUTF8"] = "1"
    return env


def run(executable: Path, *arguments: str, timeout: int = 600) -> subprocess.CompletedProcess:
    home = tempfile.mkdtemp(prefix="cs-accept-home-")
    workdir = tempfile.mkdtemp(prefix="cs-accept-cwd-")
    env = clean_env()
    env.update({"HOME": home, "USERPROFILE": home,
                "APPDATA": str(Path(home) / "AppData"),
                "LOCALAPPDATA": str(Path(home) / "AppData/Local"),
                "XDG_CACHE_HOME": str(Path(home) / ".cache"),
                "XDG_CONFIG_HOME": str(Path(home) / ".config"),
                "XDG_DATA_HOME": str(Path(home) / ".local/share")})
    try:
        return subprocess.run([str(executable), *arguments], capture_output=True,
                              text=True, timeout=timeout, env=env, cwd=workdir)
    finally:
        shutil.rmtree(home, ignore_errors=True)
        shutil.rmtree(workdir, ignore_errors=True)


def scan_materials(root: Path, report: Report) -> None:
    bad = []
    for path in root.rglob("*"):
        relative = path.relative_to(root)
        name = path.name
        if name.startswith("._"):
            bad.append(f"AppleDouble: {relative}")
        elif name in BANNED_PARTS:
            bad.append(f"development material: {relative}")
        elif len(relative.parts) <= 2 and name.startswith(BANNED_PREFIXES):
            bad.append(f"development material: {relative}")
    report.check("no development materials", not bad, "; ".join(bad[:5]))


def scan_texts(root: Path, report: Report) -> None:
    hits = []
    for path in root.rglob("*"):
        if any(part.endswith((".dist-info", ".egg-info")) for part in path.parts):
            # Third-party package metadata (SBOMs, direct_url.json) records the
            # upstream build paths; it is not our configuration or documentation.
            continue
        if not path.is_file() or path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        if path.stat().st_size > 4 * 1024 * 1024:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for marker in SECRET_MARKERS:
            if marker in text:
                hits.append(f"{path.relative_to(root)}: {marker}")
    report.check("no local paths or secrets in text files", not hits, "; ".join(hits[:5]))


def check_sidecar(artifact: Path, report: Report) -> None:
    sidecar = artifact.with_name(artifact.name + ".sha256")
    if not sidecar.is_file():
        report.check("artifact checksum sidecar", False, "missing .sha256 next to the artifact")
        return
    expected = sidecar.read_text(encoding="utf-8").split()[0]
    actual = sha256(artifact)
    report.check("artifact checksum", expected == actual,
                 f"{actual}" if expected == actual else f"{actual} != {expected}")


def attach_dmg(artifact: Path, mount: Path) -> None:
    mount.mkdir(parents=True, exist_ok=True)
    subprocess.run(["hdiutil", "attach", str(artifact), "-readonly", "-nobrowse",
                    "-mountpoint", str(mount)], check=True, capture_output=True)


def detach_dmg(mount: Path) -> None:
    subprocess.run(["hdiutil", "detach", str(mount), "-force"],
                   check=False, capture_output=True)


def png_ok(path: Path) -> bool:
    try:
        data = path.read_bytes()
    except OSError:
        return False
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        return False
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    return width >= 100 and height >= 100


def capture(app_executable: Path, directory: Path, report: Report, title: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    if sys.platform == "darwin":
        result = run(app_executable, "--capture-ui", str(directory), timeout=900)
        returncode, detail = result.returncode, result.stderr[-200:]
    else:
        result = subprocess.run(
            [sys.executable, str(Path(__file__).with_name("external_capture.py")),
             "--executable", str(app_executable), "--captures", str(directory),
             "--title", title], capture_output=True, text=True, timeout=1200)
        returncode, detail = result.returncode, (result.stderr or result.stdout)[-300:]
    produced = [path for path in directory.glob("*.png") if png_ok(path)]
    report.check("GUI capture pass",
                 returncode == 0 and len(produced) >= MIN_CAPTURES,
                 f"{len(produced)} screenshots, exit {returncode}" + (f", {detail}" if returncode else ""))


def self_tests(executable: Path, report: Report, *, macos: bool) -> None:
    result = run(executable, "--self-test", timeout=900)
    report.check("frozen self-test", result.returncode == 0,
                 f"exit {result.returncode}" + (f", {result.stderr[-200:]}" if result.returncode else ""))
    if macos:
        result = run(executable, "--scroll-test", timeout=900)
        report.check("frozen scroll test", result.returncode == 0,
                     f"exit {result.returncode}" + (f", {result.stderr[-200:]}" if result.returncode else ""))


def accept_macos(artifact: Path, expected_arch: str, work: Path, report: Report,
                 captures: Path) -> None:
    mount = work / "mounted"
    attach_dmg(artifact, mount)
    try:
        entries = {path.name for path in mount.iterdir()}
        app_name = "CarrierSelector.app"
        expected = {app_name, "Applications", ".background.tiff", ".DS_Store"}
        unexpected = {name for name in entries
                      if name not in expected and not name.startswith(".")}
        report.check("DMG inventory", expected <= entries and not unexpected,
                     f"{sorted(entries)}")
        app = mount / app_name
        scan_materials(app, report)
        scan_texts(app, report)
        plist = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
        report.check("bundle version", str(plist.get("CFBundleShortVersionString")) == VERSION,
                     str(plist.get("CFBundleShortVersionString")))
        executable = app / "Contents" / "MacOS" / "CarrierSelector"
        report.check("bundle executable", executable.is_file(), str(executable))
        verify = subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)],
                                capture_output=True, text=True)
        report.check("code signature verifies", verify.returncode == 0, verify.stderr[-200:])
        details = subprocess.run(["codesign", "-dv", "--verbose=4", str(app)],
                                 capture_output=True, text=True).stderr
        signature = next((line.split("=", 1)[1] for line in details.splitlines()
                          if line.startswith("Signature=")), "unknown")
        report.check("ad-hoc signature", signature == "adhoc",
                     f"Signature={signature}; Gatekeeper rejection is expected")
        arch = subprocess.run(["lipo", str(executable), "-verify_arch", expected_arch],
                              capture_output=True, text=True)
        report.check("architecture", arch.returncode == 0, f"expected {expected_arch}")
        library_dependencies(app, report)
        if executable.is_file():
            self_tests(executable, report, macos=True)
            capture(executable, captures, report, f"CarrierSelector {VERSION}")
    finally:
        detach_dmg(mount)


def library_dependencies(app: Path, report: Report) -> None:
    libraries = [path for path in app.rglob("*")
                 if path.is_file() and path.name.startswith(("libtcl9", "libtk9", "libtcl9tk9"))]
    problems: list[str] = []
    floors: list[str] = []
    machos = 0
    for binary in app.rglob("*"):
        if not binary.is_file() or binary.is_symlink():
            continue
        if not is_macho(binary):
            continue
        machos += 1
        relative = binary.relative_to(app)
        listing = subprocess.run(["otool", "-arch", "all", "-L", str(binary)],
                                 capture_output=True, text=True)
        load = subprocess.run(["otool", "-arch", "all", "-l", str(binary)],
                              capture_output=True, text=True)
        binary_problems, binary_floors = inspect_macho(
            str(relative), listing.returncode, listing.stdout,
            load.returncode, load.stdout)
        problems.extend(binary_problems)
        floors.extend(binary_floors)
        # Third-party wheels embed their upstream builder paths; only the
        # executable and Tcl/Tk libraries are built from this source tree.
        self_built = (relative.as_posix() == "Contents/MacOS/CarrierSelector"
                      or binary.name.startswith(("libtcl9", "libtk9", "libtcl9tk9")))
        if self_built and b"/Users/" in binary.read_bytes():
            problems.append(f"{relative} contains a build path")
    report.check("bundled Tcl/Tk libraries", bool(libraries),
                 "" if libraries else "no Tcl/Tk libraries inside the bundle")
    report.check("Mach-O dependencies", not problems, "; ".join(problems[:5]))
    report.check("Mach-O macOS floor <= 11.0", not floors, "; ".join(floors[:5]))


def extract_zip(artifact: Path, extract: Path, report: Report) -> bool:
    extract.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(artifact) as archive:
        bad = [name for name in archive.namelist()
               if name.startswith("/") or ".." in Path(name).parts]
        report.check("zip member paths", not bad, "; ".join(bad[:5]))
        if bad:
            return False
        for info in archive.infolist():
            archive.extract(info, extract)
            mode = (info.external_attr >> 16) & 0o777
            if mode:
                (extract / info.filename).chmod(mode)
    return True


def accept_zip(artifact: Path, work: Path, report: Report, captures: Path) -> None:
    extract = work / "zip"
    if not extract_zip(artifact, extract, report):
        return
    roots = [path for path in extract.iterdir() if path.is_dir()]
    report.check("single top-level folder", len(roots) == 1, f"{[p.name for p in roots]}")
    report.check("constant application folder", len(roots) == 1 and roots[0].name == "CarrierSelector",
                 f"{[p.name for p in roots]}")
    folder = roots[0]
    scan_materials(folder, report)
    scan_texts(folder, report)
    report.check("user README", (folder / "README.txt").is_file(), "README.txt")
    executable = folder / "CarrierSelector.exe"
    report.check("executable", executable.is_file(), str(executable))
    machine = pe_machine(executable) if executable.is_file() else 0
    report.check("PE architecture", machine == 0x8664, f"machine=0x{machine:04x}")
    if executable.is_file():
        self_tests(executable, report, macos=False)
        capture(executable, captures, report, f"CarrierSelector {VERSION}")


def pe_machine(path: Path) -> int:
    with path.open("rb") as handle:
        data = handle.read(4096)
    if len(data) < 0x40 or data[:2] != b"MZ":
        return 0
    offset = struct.unpack_from("<I", data, 0x3C)[0]
    if data[offset:offset + 4] != b"PE\0\0" or offset + 6 > len(data):
        return 0
    return struct.unpack_from("<H", data, offset + 4)[0]


def accept_zip_linux(artifact: Path, work: Path, report: Report, captures: Path) -> None:
    extract = work / "zip"
    if not extract_zip(artifact, extract, report):
        return
    roots = [path for path in extract.iterdir() if path.is_dir()]
    report.check("single top-level folder", len(roots) == 1, f"{[p.name for p in roots]}")
    report.check("constant application folder", len(roots) == 1 and roots[0].name == "CarrierSelector",
                 f"{[p.name for p in roots]}")
    folder = roots[0]
    scan_materials(folder, report)
    scan_texts(folder, report)
    report.check("user README", (folder / "README.txt").is_file(), "README.txt")
    executable = folder / "CarrierSelector"
    report.check("executable", executable.is_file() and os.access(executable, os.X_OK),
                 str(executable))
    if executable.is_file():
        machine = elf_machine(executable)
        report.check("ELF architecture", machine == 0x3E, f"machine=0x{machine:02x}")
        dependency_closure(folder, executable, report)
        glibc_baseline(folder, report)
        linux_tk_fonts(folder, executable, report)
        self_tests(executable, report, macos=False)
        capture(executable, captures, report, f"CarrierSelector {VERSION}")


def accept_tar(artifact: Path, work: Path, report: Report, captures: Path) -> None:
    extract = work / "tar"
    extract.mkdir(parents=True)
    with tarfile.open(artifact) as archive:
        members = archive.getmembers()
        bad = []
        for member in members:
            if member.name.startswith("/") or ".." in Path(member.name).parts:
                bad.append(member.name)
            if member.issym() or member.islnk():
                target = (Path(member.name).parent / member.linkname).as_posix()
                if target.startswith("/") or ".." in Path(target).parts:
                    bad.append(f"{member.name} -> {member.linkname}")
        report.check("tar member paths", not bad, "; ".join(bad[:5]))
        if bad:
            return
        archive.extractall(extract)
    roots = [path for path in extract.iterdir() if path.is_dir()]
    report.check("single top-level folder", len(roots) == 1, f"{[p.name for p in roots]}")
    report.check("constant application folder", len(roots) == 1 and roots[0].name == "CarrierSelector",
                 f"{[p.name for p in roots]}")
    folder = roots[0]
    scan_materials(folder, report)
    scan_texts(folder, report)
    report.check("user README", (folder / "README.txt").is_file(), "README.txt")
    executable = folder / "CarrierSelector"
    report.check("executable", executable.is_file() and os.access(executable, os.X_OK),
                 str(executable))
    if executable.is_file():
        machine = elf_machine(executable)
        report.check("ELF architecture", machine == 0x3E, f"machine=0x{machine:02x}")
        dependency_closure(folder, executable, report)
        self_tests(executable, report, macos=False)
        capture(executable, captures, report, f"CarrierSelector {VERSION}")


def linux_tk_fonts(folder: Path, executable: Path, report: Report) -> None:
    libraries = [path for path in folder.rglob("*")
                 if path.is_file() and path.name in ("libtcl9.0.so", "libtcl9tk9.0.so")]
    report.check("bundled Tcl/Tk libraries", len(libraries) == 2,
                 ", ".join(sorted(path.name for path in libraries)))
    if len(libraries) != 2:
        return
    internal = next(path.parent for path in libraries if path.name == "libtcl9tk9.0.so")
    env = {"PATH": os.environ.get("PATH", ""), "LD_LIBRARY_PATH": str(internal)}
    ldd = subprocess.run(["ldd", str(internal / "libtcl9tk9.0.so")],
                         capture_output=True, text=True, env=env).stdout
    report.check("Tk links libXft", "libXft.so" in ldd, ldd[:300])
    report.check("Tk links libfontconfig", "libfontconfig.so" in ldd, ldd[:300])
    if shutil.which("xvfb-run") is None:
        report.check("packaged font report", False, "xvfb-run is missing from the acceptance host")
        return
    result = subprocess.run(["xvfb-run", "-a", str(executable), "--font-report"],
                            capture_output=True, text=True, timeout=300,
                            env=clean_env(), cwd=tempfile.mkdtemp(prefix="cs-accept-font-"))
    line = next((row for row in result.stdout.splitlines() if row.startswith("FONT_REPORT ")), "")
    report.check("packaged font report runs", result.returncode == 0 and bool(line),
                 f"exit {result.returncode}, {result.stderr[-200:]}")
    if not line:
        return
    payload = json.loads(line.split(" ", 1)[1])
    report.check("packaged font system", payload.get("fontsystem") == "xft",
                 str(payload.get("fontsystem")))
    report.check("packaged scalable families",
                 any("DejaVu" in name for name in payload.get("families", [])),
                 str(payload.get("families", [])[:5]))
    requested = payload.get("requested", {})
    report.check("packaged 11 pt bold", requested.get("size") == 11 and requested.get("weight") == "bold",
                 json.dumps(requested, ensure_ascii=False))
    report.check("packaged long-string measurement", int(payload.get("measure", 0)) > 4000,
                 f"{payload.get('measure')} px for {payload.get('measure_chars')} characters")
    mapped = payload.get("libraries", [])
    inside = all(str(path).startswith(str(folder.resolve())) for path in mapped)
    report.check("packaged Tcl libraries loaded from the bundle",
                 bool(mapped) and inside and any("libtcl9tk9.0.so" in path for path in mapped),
                 f"{mapped}")


def glibc_baseline(folder: Path, report: Report) -> None:
    # The package bundles Python, PyInstaller and third-party wheels compiled
    # against glibc 2.35; the documented Linux baseline is 2.35.
    baseline = (2, 35)
    violations = []
    checked = 0
    for binary in folder.rglob("*"):
        if not binary.is_file():
            continue
        try:
            with binary.open("rb") as handle:
                if handle.read(4) != b"\x7fELF":
                    continue
        except OSError:
            continue
        checked += 1
        result = subprocess.run(["objdump", "-T", str(binary)], capture_output=True, text=True)
        if result.returncode != 0:
            violations.append(f"{binary.name}: objdump failed ({result.stderr.strip()[-120:]})")
            continue
        versions = [tuple(int(part) for part in match.split("."))
                    for match in re.findall(r"GLIBC_([0-9.]+)", result.stdout)]
        if not versions:
            continue
        version = max(versions)
        if version > baseline:
            violations.append(f"{binary.name}: GLIBC_{'.'.join(map(str, version))}")
    report.check("GLIBC baseline 2.35", not violations,
                 "; ".join(violations[:5]) if violations else f"{checked} ELF files")


def dependency_closure(folder: Path, executable: Path, report: Report) -> None:
    problems = []
    binaries = [executable] + [path for path in folder.rglob("*")
                               if path.is_file() and ".so" in path.name]
    internal = folder / "_internal"
    library_path = str(internal if internal.is_dir() else folder)
    # PyInstaller's bootloader puts the bundled directory on LD_LIBRARY_PATH at
    # runtime; ldd must see the same search path, otherwise relocated Tcl/Tk
    # libraries look missing even though the frozen app starts.
    env = {"PATH": os.environ.get("PATH", ""), "LD_LIBRARY_PATH": library_path}
    for binary in binaries:
        try:
            with binary.open("rb") as handle:
                if handle.read(4) != b"\x7fELF":
                    continue
        except OSError:
            continue
        result = subprocess.run(["ldd", str(binary)], capture_output=True, text=True, env=env)
        for line in result.stdout.splitlines():
            line = line.strip()
            if "not found" in line:
                problems.append(f"{binary.name}: {line}")
                continue
            if "=>" in line:
                path = line.split("=>", 1)[1].strip().split(" (", 1)[0]
            elif line.startswith("/"):
                path = line.split(" (", 1)[0]
            else:
                continue
            if path.startswith(("/lib", "/usr/lib", "/lib64")):
                continue
            try:
                Path(path).resolve().relative_to(folder.resolve())
            except (ValueError, OSError):
                problems.append(f"{binary.name} -> {path}")
    report.check("dependency closure", not problems, "; ".join(problems[:5]))


def elf_machine(path: Path) -> int:
    with path.open("rb") as handle:
        header = handle.read(20)
    if header[:4] != b"\x7fELF" or header[4] != 2:
        return 0
    return struct.unpack_from("<H", header, 18)[0]


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--artifact", required=True)
    parser.add_argument("--label", required=True, choices=sorted(PLATFORMS))
    parser.add_argument("--work", required=True)
    parser.add_argument("--captures", required=True)
    parser.add_argument("--report", required=True)
    args = parser.parse_args(argv[1:])

    kind, _, expected_arch = PLATFORMS[args.label]
    artifact = Path(args.artifact).resolve()
    if artifact.name != artifact_name(args.label):
        raise SystemExit(f"unexpected artifact name: {artifact.name}")
    work = Path(args.work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    captures = Path(args.captures).resolve()
    report = Report(args.label)

    check_sidecar(artifact, report)
    if report.failed:
        payload = {"label": args.label, "artifact": artifact.name,
                   "size": artifact.stat().st_size, "sha256": sha256(artifact),
                   "checks": report.rows}
        Path(args.report).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                                     encoding="utf-8")
        return report.finish()
    if kind == "macos":
        if sys.platform != "darwin":
            raise SystemExit("macOS artifacts can only be accepted on macOS")
        accept_macos(artifact, expected_arch, work, report, captures)
    elif kind == "windows":
        accept_zip(artifact, work, report, captures)
    else:
        accept_zip_linux(artifact, work, report, captures)

    payload = {
        "label": args.label,
        "artifact": artifact.name,
        "size": artifact.stat().st_size,
        "sha256": sha256(artifact),
        "checks": report.rows,
    }
    Path(args.report).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                                 encoding="utf-8")
    return report.finish()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
