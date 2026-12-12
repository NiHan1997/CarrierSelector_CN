#!/usr/bin/env python3
"""Prove the font system the GUI actually gets from the pinned Tk runtime.

--expect x11 is the negative control: it must fail against stock
python-build-standalone Tk 9.0.4, which has no Xft and exposes only "fixed".
--expect xft is the acceptance check for the rebuilt runtime.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
import tkinter as tk
from tkinter import font as tkfont

SAMPLE = "Очень длинное сообщение о проверке пакета " * 30


def measure_chunks(font: tkfont.Font, text: str) -> int:
    return sum(font.measure(text[i:i + 64]) for i in range(0, len(text), 64))


def script_available(library: str, marker: str) -> bool:
    # The 9.0.4 builds carry their script library inside zipfs; both an
    # embedded image and a real directory are valid self-contained sources.
    return (Path(library) / marker).is_file() or library.startswith(("//zipfs:", "/zipfs:"))


def mapped_libraries() -> list[str]:
    try:
        with open("/proc/self/maps", encoding="utf-8", errors="replace") as handle:
            return sorted({line.split()[-1] for line in handle if "libtcl" in line})
    except OSError:
        return []


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--expect", required=True, choices=("x11", "xft"))
    args = parser.parse_args(argv)
    root = tk.Tk()
    root.withdraw()
    try:
        fontsystem = str(root.tk.eval("::tk::pkgconfig get fontsystem"))
        families = sorted(str(name) for name in root.tk.call("font", "families"))
        default = tkfont.nametofont("TkDefaultFont", root=root)
        requested = tkfont.Font(root=root, family=default.actual("family"), size=11, weight="bold")
        measured = measure_chunks(default, SAMPLE)
        info_library = str(root.tk.call("info", "library"))
        tk_library = str(root.tk.call("set", "tk_library"))
        auto_path = [str(item) for item in root.tk.splitlist(root.tk.call("set", "auto_path"))]
        ttk_version = str(root.tk.call("package", "require", "ttk"))
        encodings = [str(name) for name in root.tk.splitlist(root.tk.call("encoding", "names"))]
        report = {
            "patchlevel": str(root.tk.call("info", "patchlevel")),
            "info_library": info_library,
            "tk_library": tk_library,
            "auto_path_first": auto_path[:2],
            "ttk": ttk_version,
            "encodings": len(encodings),
            "fontsystem": fontsystem,
            "default_family": str(default.actual("family")),
            "families": families[:20],
            "families_count": len(families),
            "requested_actual": {key: requested.actual(key) for key in ("family", "size", "weight")},
            "measure": measured,
            "measure_chars": len(SAMPLE),
            "libraries": mapped_libraries(),
        }
        print("verify_tk_fonts", json.dumps(report, ensure_ascii=False, sort_keys=True))
        problems: list[str] = []
        if report["patchlevel"] != "9.0.4":
            problems.append(f"Tk is {report['patchlevel']}, expected 9.0.4")
        if not script_available(info_library, "init.tcl"):
            problems.append(f"Tcl script library does not resolve: {info_library}")
        if not script_available(tk_library, "tk.tcl"):
            problems.append(f"Tk script library does not resolve: {tk_library}")
        if not auto_path:
            problems.append("auto_path is empty")
        if not ttk_version:
            problems.append("ttk did not load")
        if "utf-8" not in encodings:
            problems.append("utf-8 encoding is missing")
        if args.expect == "x11":
            if fontsystem != "x11":
                problems.append(f"stock runtime reports {fontsystem}, expected x11 (negative control invalid)")
            if families != ["fixed"]:
                problems.append(f"stock runtime exposes {len(families)} families, expected only fixed")
            if measured > 3000:
                problems.append(f"stock runtime measures {measured} px, expected the broken small value")
        else:
            if fontsystem != "xft":
                problems.append(f"font system is {fontsystem}, expected xft")
            if not any("DejaVu" in name for name in families):
                problems.append("no DejaVu family is visible to Tk")
            if report["requested_actual"]["size"] != 11:
                problems.append(f"requested 11 pt came back as {report['requested_actual']['size']}")
            if report["requested_actual"]["weight"] != "bold":
                problems.append(f"requested bold came back as {report['requested_actual']['weight']}")
            if measured < 4000:
                problems.append(f"long-string measurement {measured} px is implausible for 1260 characters")
            if not any("libtcl9" in path and ".runtime" in path for path in report["libraries"]):
                problems.append(f"Tcl libraries are not loaded from the pinned runtime: {report['libraries']}")
        if problems:
            for problem in problems:
                print(f"verify_tk_fonts: {problem}", file=sys.stderr)
            return 1
        print(f"verify_tk_fonts: OK ({args.expect})")
        return 0
    finally:
        root.destroy()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
