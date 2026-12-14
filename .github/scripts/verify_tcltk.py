#!/usr/bin/env python3
"""Verify a built or cache-restored Tcl/Tk 9.0.5 prefix on macOS."""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

MINOS = (11, 0, 0)


def fail(message: str) -> None:
    print(f"verify_tcltk: {message}", file=sys.stderr)
    raise SystemExit(1)


def version(text: str) -> tuple[int, int, int]:
    parts = [int(part) for part in text.split(".")]
    return tuple(parts + [0] * (3 - len(parts)))  # type: ignore[return-value]


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--prefix", required=True)
    parser.add_argument("--version", default="9.0.5")
    args = parser.parse_args(argv[1:])
    prefix = Path(args.prefix).resolve()
    for relative in ("lib/libtcl9.0.dylib", "lib/libtcl9tk9.0.dylib",
                     "resources-9.0.5/tcl9.0/init.tcl",
                     "resources-9.0.5/tk9.0/tk.tcl",
                     "resources-9.0.5/tk9.0/pkgIndex.tcl",
                     "resources-9.0.5/tcl9/9.0/msgcat-1.7.2.tm"):
        if not (prefix / relative).is_file():
            fail(f"missing {relative}")
    build_info = prefix / "BUILD-INFO.txt"
    if not build_info.is_file():
        fail("BUILD-INFO.txt is missing")
    text = build_info.read_text(encoding="utf-8")
    if f"Tcl/Tk {args.version} build" not in text:
        fail(f"BUILD-INFO does not state Tcl/Tk {args.version}")
    if "tcl9.0.5-src.tar.gz" not in text or "tk9.0.5-src.tar.gz" not in text:
        fail("BUILD-INFO does not name the pinned source archives")
    if "zipfs: disabled" not in text:
        fail("zipfs is not disabled in BUILD-INFO")
    import hashlib
    root = Path(__file__).resolve().parents[2]
    for label, name in (("patch console", "patch_tk_no_console.py"),
                        ("patch init", "patch_tcl_init.py")):
        digest = hashlib.sha256((root / "tools" / name).read_bytes()).hexdigest()
        if f"{label}:    {digest}" not in text and f"{label}: {digest}" not in text:
            fail(f"cache was built with a different {name}")
    for library in (prefix / "lib/libtcl9.0.dylib", prefix / "lib/libtcl9tk9.0.dylib"):
        output = subprocess.run(["otool", "-arch", "all", "-l", str(library)],
                                capture_output=True, text=True, check=True).stdout
        for value in re.findall(r"minos\s+(\d+(?:\.\d+){1,2})", output):
            if version(value) > MINOS:
                fail(f"{library.name} requires macOS {value}, floor is 11.0")
        if b"/Users/" in library.read_bytes():
            fail(f"{library.name} contains a developer path")
        signature = subprocess.run(["codesign", "--verify", "--strict", str(library)],
                                   capture_output=True, text=True)
        if signature.returncode != 0:
            fail(f"{library.name} signature does not verify")
    print(f"verify_tcltk: OK (Tcl/Tk {args.version}, minos <= 11.0)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
