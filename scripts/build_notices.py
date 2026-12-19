#!/usr/bin/env python3
"""Build the complete THIRD_PARTY_NOTICES.txt for a packaged runtime.

The output combines the project license summary, canonical license texts from
docs/licenses/, .NET third-party notices, and the license files actually
shipped inside the bundled Python runtime's *.dist-info directories.
"""
from __future__ import annotations

import argparse
import email.parser
import hashlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION = "7.1.1"
LICENSE_DIR = ROOT / "docs" / "licenses"

STATIC_COMPONENTS = [
    ("CarrierSelector (Avalonia UI, bridge, engine)", VERSION, "MIT (ORIGINAL-LICENSE)"),
    (".NET runtime / SDK components", "10.0.16 / 10.0.405", "MIT (docs/licenses/MIT-dotnet.txt); docs/licenses/dotnet-ThirdPartyNotices.txt"),
    ("Avalonia UI / Avalonia.Desktop / Avalonia.Themes.Fluent", "12.2.1", "MIT (docs/licenses/MIT-Avalonia.txt)"),
    ("SkiaSharp / SkiaSharp native assets", "3.119.4", "MIT (docs/licenses/MIT-SkiaSharp.txt)"),
    ("HarfBuzzSharp / native assets", "8.3.1.3", "MIT (docs/licenses/MIT-HarfBuzzSharp.txt)"),
    ("CPython (python-build-standalone)", "3.14.10+20261124", "PSF License (docs/licenses/PSF.txt)"),
    ("pymobiledevice3", "11.49.1", "GPL-3.0-or-later (docs/licenses/GPL-3.0.txt)"),
    ("libfsapfs-python (pyfsapfs)", "20261030", "LGPL-3.0-or-later (docs/licenses/LGPL-3.0.txt, docs/licenses/GPL-3.0-libfsapfs.txt)"),
    ("lzfse", "0.4.2.post1", "BSD-3-Clause and MIT bindings (docs/licenses/BSD-3-Clause-lzfse.txt, docs/licenses/MIT-lzfse-python.txt)"),
    ("pywin32 (Windows)", "312", "PSF License and Mark Hammond/contributors notices (docs/licenses/pywin32-license.txt)"),
    ("cryptography", "51.0.1 / 48.0.1 (macOS Intel)", "Apache-2.0 OR BSD-3-Clause (docs/licenses/Apache-2.0.txt, docs/licenses/BSD-3-Clause-cryptography.txt)"),
    ("pyhpke", "0.6.5", "MIT / Apache-2.0 per wheel metadata"),
]
STATIC_LICENSE_FILES = [
    "MIT-dotnet.txt",
    "MIT-Avalonia.txt",
    "MIT-SkiaSharp.txt",
    "MIT-HarfBuzzSharp.txt",
    "PSF.txt",
    "GPL-3.0.txt",
    "GPL-3.0-libfsapfs.txt",
    "LGPL-3.0.txt",
    "Apache-2.0.txt",
    "BSD-3-Clause-cryptography.txt",
    "BSD-3-Clause-lzfse.txt",
    "MIT-lzfse-python.txt",
    "pywin32-license.txt",
]
LICENSE_PREFIXES = ("license", "licence", "copying", "notice", "authors", "copyright")


def _metadata(path: Path) -> email.message.Message:
    return email.parser.Parser().parsestr(path.read_text(encoding="utf-8", errors="replace"))


def _license_files(dist_info: Path) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for path in sorted(dist_info.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(dist_info).as_posix()
        name = path.name.lower()
        if not (relative.lower().startswith("licenses/") or name.startswith(LICENSE_PREFIXES)):
            continue
        if name in ("record", "wheel", "metadata") or name.endswith(('.py', '.pyc')):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        if text:
            found.append((relative, text))
    return found


def _declared_license(meta: email.message.Message) -> str:
    values = []
    for key in ("License-Expression", "License"):
        value = (meta.get(key) or "").strip()
        if value:
            values.append(value)
    values.extend(value.strip() for value in (meta.get_all("Classifier") or [])
                  if value.strip().startswith("License ::"))
    return "; ".join(dict.fromkeys(values))


def _runtime_components(runtime_root: Path):
    site = runtime_root / "Lib" / "site-packages"
    if not site.is_dir():
        site = runtime_root / "lib" / "python3.14" / "site-packages"
    components = []
    if not site.is_dir():
        return components
    for dist_info in sorted(site.glob("*.dist-info")):
        if not dist_info.is_dir():
            continue
        meta_path = dist_info / "METADATA"
        if not meta_path.is_file():
            continue
        meta = _metadata(meta_path)
        name = (meta.get("Name") or dist_info.name).strip()
        version = (meta.get("Version") or "").strip()
        components.append((name, version, _declared_license(meta),
                           _license_files(dist_info), str(dist_info.name)))
    components.sort(key=lambda item: item[0].casefold())
    return components


def render(runtime_root: Path) -> str:
    lines: list[str] = []
    lines += [
        f"CarrierSelector {VERSION} — THIRD-PARTY NOTICES",
        "=" * 58,
        "",
        "This file is included in every CarrierSelector user package. It lists",
        "the third-party components bundled with the application and includes",
        "the full license texts required for redistribution. The CarrierSelector",
        "project itself is licensed under the MIT License (see ORIGINAL-LICENSE).",
        "The complete corresponding source code is provided in the",
        f"CarrierSelector-{VERSION}-source.zip source archive accompanying the release,",
        "including scripts/vendor/sdist/libfsapfs_python-20261030.tar.gz (LGPL) and",
        "scripts/vendor/sdist/lzfse-0.4.2.post1.tar.gz.",
        "",
        "The bundled Python runtime includes GPL-3.0-or-later (pymobiledevice3)",
        "and LGPL-3.0-or-later (libfsapfs-python) components. Their complete",
        "license texts are included below together with the other licenses.",
        "",
        "1. COMPONENT SUMMARY",
        "-" * 19,
    ]
    for name, version, license_name in STATIC_COMPONENTS:
        lines.append(f"- {name} {version}: {license_name}")
    lines += ["", "Bundled Python distributions in this runtime:", ""]
    runtime = _runtime_components(runtime_root)
    for name, version, declared, licenses, dist_name in runtime:
        license_note = declared or (", ".join(rel for rel, _ in licenses) if licenses else "see wheel metadata")
        lines.append(f"- {name} {version}: {license_note}")
    lines += ["", "2. THIRD-PARTY LICENSE TEXTS FOR BUNDLED PYTHON DISTRIBUTIONS", "-" * 60]

    seen_texts: dict[str, str] = {}

    def emit_text(label: str, text: str):
        digest = hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()
        if digest in seen_texts:
            lines.append(f"(Full text already included above at {seen_texts[digest]})")
            return
        seen_texts[digest] = label
        if not text.endswith("\n"):
            text += "\n"
        lines.append(text)

    for name, version, declared, licenses, dist_name in runtime:
        lines += ["", "=" * 72, f"{name} {version} ({dist_name})", "=" * 72, ""]
        if declared:
            lines.append("Declared license metadata: " + declared)
            lines.append("")
        if licenses:
            for relative, text in licenses:
                lines.append(f"License file: {relative}")
                lines.append("-" * 72)
                emit_text(f"{name} / {relative}", text)
                lines.append("")
        else:
            lines.append("No license file is included in this wheel; see the declared metadata above.")
            lines.append("")

    lines += ["", "3. CANONICAL LICENSE TEXTS FOR RUNTIME / UI / NATIVE COMPONENTS", "-" * 65]
    for filename in STATIC_LICENSE_FILES:
        path = LICENSE_DIR / filename
        if not path.is_file():
            raise SystemExit(f"Missing canonical license file: {path}")
        lines += ["", "=" * 72, f"FILE: docs/licenses/{filename}", "=" * 72, ""]
        emit_text(f"docs/licenses/{filename}", path.read_text(encoding="utf-8", errors="replace").strip())

    dotnet_third_party = LICENSE_DIR / "dotnet-ThirdPartyNotices.txt"
    if dotnet_third_party.is_file():
        lines += ["", "=" * 72, "FILE: docs/licenses/dotnet-ThirdPartyNotices.txt", "=" * 72, ""]
        emit_text("docs/licenses/dotnet-ThirdPartyNotices.txt",
                  dotnet_third_party.read_text(encoding="utf-8", errors="replace").strip())

    original = ROOT / "engine" / "core" / "ORIGINAL-LICENSE"
    if original.is_file():
        lines += ["", "=" * 72, "FILE: ORIGINAL-LICENSE (CarrierSelector project license)", "=" * 72, ""]
        emit_text("ORIGINAL-LICENSE", original.read_text(encoding="utf-8", errors="replace").strip())

    lines += ["", "END OF THIRD-PARTY NOTICES", ""]
    return "\n".join(lines)


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("runtime")
    parser.add_argument("output")
    args = parser.parse_args(argv)
    runtime = Path(args.runtime).resolve()
    output = Path(args.output).resolve()
    text = render(runtime)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(text, encoding="utf-8")
    print(f"Notices written: {output} ({output.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
