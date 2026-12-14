#!/usr/bin/env python3
"""Verify the cached Xft-enabled Tcl/Tk 9.0.4 Linux build.

A cache restore cannot masquerade as the pinned build: every file named in the
manifest is hashed again, Xft and fontconfig must be linked, and no symbol may
require a GLIBC newer than the 2.17 runtime baseline.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path


def fail(message: str) -> None:
    print(f"verify_tcltk904_linux: {message}", file=sys.stderr)
    raise SystemExit(1)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def glibc_max(path: Path) -> str | None:
    output = subprocess.run(["objdump", "-T", str(path)], capture_output=True, text=True, check=True).stdout
    versions = re.findall(r"GLIBC_([0-9.]+)", output)
    if not versions:
        return None
    return max(versions, key=lambda v: tuple(int(x) for x in v.split(".")))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--prefix", required=True)
    parser.add_argument("--tkinter", help="the runtime _tkinter extension module")
    args = parser.parse_args(argv)
    root = Path(args.prefix).resolve()
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        fail(f"missing manifest: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("glibc_baseline") != "2.17":
        fail(f"unexpected glibc baseline {manifest.get('glibc_baseline')!r}")
    for relative, expected in {**manifest["libraries"], **manifest["scripts"]}.items():
        path = root / relative
        if not path.is_file():
            fail(f"missing {relative}")
        actual = digest(path)
        if actual != expected:
            fail(f"{relative} hash {actual} does not match the manifest {expected}")
    libraries = [root / relative for relative in manifest["libraries"]]
    for library in libraries:
        soname = subprocess.run(["readelf", "-d", str(library)], capture_output=True, text=True,
                                check=True).stdout
        soname_lines = [line.strip() for line in soname.splitlines() if "SONAME" in line]
        if not soname_lines or f"[{library.name}]" not in soname:
            fail(f"{library.name} SONAME mismatch: {soname_lines or 'none'}")
        print(f"verify_tcltk904_linux: {library.name} SONAME OK")
    if args.tkinter:
        extension = Path(args.tkinter).resolve()
        if not extension.is_file():
            fail(f"missing _tkinter extension: {extension}")
        defined: set[str] = set()
        for library in libraries:
            output = subprocess.run(["nm", "-D", "--defined-only", str(library)],
                                    capture_output=True, text=True, check=True).stdout
            defined.update(row.split()[-1].split("@")[0] for row in output.splitlines() if row.split())
        undefined = subprocess.run(["nm", "-D", "--undefined-only", str(extension)],
                                   capture_output=True, text=True, check=True).stdout
        missing = sorted({row.split()[-1].split("@")[0] for row in undefined.splitlines() if row.split()}
                         - defined)
        missing = [symbol for symbol in missing if symbol.startswith(("Tcl_", "Tk_", "_Tcl", "_Tk"))]
        if missing:
            fail(f"_tkinter needs symbols missing from the rebuilt libraries: {missing[:8]}")
        print(f"verify_tcltk904_linux: _tkinter symbol closure OK ({len(defined)} exported symbols)")
    for relative in manifest["libraries"]:
        library = root / relative
        ldd = subprocess.run(["ldd", str(library)], capture_output=True, text=True, check=True).stdout
        if "not found" in ldd:
            fail(f"unresolved dependency in {relative}")
        if library.name == "libtcl9tk9.0.so":
            if "libXft.so" not in ldd:
                fail(f"{relative} is not linked against libXft")
            if "libfontconfig.so" not in ldd:
                fail(f"{relative} is not linked against libfontconfig")
        version = glibc_max(library)
        if version is None:
            fail(f"{relative} has no GLIBC symbol versions")
        if tuple(int(x) for x in version.split(".")) > (2, 17):
            fail(f"{relative} requires GLIBC_{version}, above the 2.17 baseline")
        print(f"verify_tcltk904_linux: {relative} sha256 OK, GLIBC_{version} <= 2.17, Xft linked")
    print(f"verify_tcltk904_linux: OK ({manifest['name']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
