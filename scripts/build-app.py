#!/usr/bin/env python3
"""Build a self-contained CarrierSelector 7.1.1 package for Linux or Windows.

The same application sources, UI and engine are used for every target.  This
script prepares the platform payload (self-contained .NET publish + bundled
Python runtime, pruned core and bridge), verifies target integrity and
hygiene, and writes a ready-to-run folder and deterministic release ZIP.
"""
from __future__ import annotations

import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import release_payload  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
VERSION = "7.1.1"
UNCHANGED_NAMES = ("_tkinter", "tcl", "tk")
REMOVE_PACKAGES = {
    "Crypto", "IPython", "PIL", "pillow", "aiofiles", "annotated_doc", "annotated_types",
    "ansilogs", "anyio", "apple_compress", "apple_symbols", "arrow",
    "asgi_middleware_static_file", "asgi_webdav", "asgiref", "asn1", "asttokens",
    "bpylist2", "construct", "daemonize", "dataclass_wizard", "dateutil",
    "defusedxml", "developer_disk_image", "dotenv", "executing", "fastapi",
    "gifs", "h11", "hyperframe", "ipsw_parser", "ipython_pygments_lexers",
    "jedi", "loguru", "lzss", "markdown_it", "matplotlib_inline", "mdurl",
    "opack2", "opentelemetry", "overrides", "parso", "pcapng", "pexpect",
    "pip", "pmd_net_addr", "pmd_net_proto", "pmd_pytcp", "ptyprocess",
    "pure_eval", "pycparser", "pycrashreport", "pydantic", "pydantic_core",
    "pyimg4", "pyiosbackup", "pykdebugparser", "pytun_pmd3", "qh3",
    "remotezip2", "shellingham", "stack_data", "starlette", "symbolicator_server",
    "termcolor", "traitlets", "typer", "typer_injector", "typing_inspection",
    "tzdata", "uvicorn", "wsproto", "xmltodict", "pytest", "_pytest",
}
REMOVE_DIST = {
    "ipython", "ipython-pygments-lexers", "jedi", "parso", "fastapi",
    "starlette", "pydantic", "pydantic-core", "annotated-types", "annotated-doc",
    "typing-inspection", "uvicorn", "pip", "pillow", "pycryptodome", "qh3",
    "pyimg4", "pyiosbackup", "pykdebugparser", "pytun-pmd3", "remotezip2",
    "traitlets",
    "matplotlib-inline", "asttokens", "executing", "pure-eval", "stack-data",
    "pexpect", "ptyprocess", "markdown-it-py", "mdurl", "gifs", "anyio", "h11",
    "hyperframe", "wsproto", "ipsw-parser", "apple-compress", "apple-symbols",
    "arrow", "python-dateutil", "tzdata", "asn1", "construct", "bpylist2",
    "dataclass-wizard", "defusedxml", "developer-disk-image", "daemonize",
    "loguru", "lzss", "pylzss", "opack2", "opentelemetry-api", "overrides",
    "pycrashreport", "python-pcapng", "pcapng", "pmd-net-addr", "pmd-net-proto",
    "pmd-pytcp", "symbolicator-server", "termcolor", "typer", "typer-injector",
    "shellingham", "aiofiles", "ansilogs", "asgimiddlewarestaticfile",
    "asgiwebdav", "asgiref",
}

TARGETS = {
    "linux-x64": {
        "rid": "linux-x64", "platform": "linux", "arch": "x64",
        "runtime": "python-linux-x64", "lock": "requirements-avalonia-linux-x64.lock",
    },
    "linux-arm64": {
        "rid": "linux-arm64", "platform": "linux", "arch": "arm64",
        "runtime": "python-linux-arm64", "lock": "requirements-avalonia-linux-arm64.lock",
    },
    "win-x64": {
        "rid": "win-x64", "platform": "windows", "arch": "x64",
        "runtime": "python-win-x64", "lock": "requirements-avalonia-windows-x64.lock",
    },
    "win-arm64": {
        "rid": "win-arm64", "platform": "windows", "arch": "arm64",
        "runtime": "python-win-arm64", "lock": "requirements-avalonia-windows-arm64.lock",
    },
}


def run(args, *, cwd=None, env=None):
    print("+", " ".join(str(a) for a in args))
    subprocess.run([str(a) for a in args], cwd=cwd, env=env, check=True)


def dotnet_env():
    env = os.environ.copy()
    env["DOTNET_ROOT"] = str(ROOT / ".toolchain" / "dotnet")
    env["DOTNET_CLI_HOME"] = str(ROOT / ".toolchain" / "cli-home")
    env["NUGET_PACKAGES"] = str(ROOT / ".toolchain" / "nuget")
    env["DOTNET_CLI_TELEMETRY_OPTOUT"] = "1"
    env["DOTNET_SKIP_FIRST_TIME_EXPERIENCE"] = "1"
    return env


def _remove_tree(path: Path):
    release_payload.remove_tree(path)


def prune_runtime(runtime_root: Path, platform: str):
    if platform == "windows":
        site = runtime_root / "Lib" / "site-packages"
        stdlib = runtime_root / "Lib"
        for rel in ("include", "libs", "Scripts", "tcl", "Doc", "Tools"):
            _remove_tree(runtime_root / rel)
        for pattern in ("*.pdb",):
            for path in runtime_root.rglob(pattern):
                _remove_tree(path)
        for name in ("idlelib", "ensurepip", "tkinter", "pydoc_data", "turtledemo", "test", "lib2to3"):
            _remove_tree(stdlib / name)
        for path in (runtime_root / "DLLs").glob("_tkinter*"):
            _remove_tree(path)
        for path in (runtime_root / "DLLs").glob("_test*"):
            _remove_tree(path)
    else:
        site = runtime_root / "lib" / "python3.14" / "site-packages"
        stdlib = runtime_root / "lib" / "python3.14"
        for rel in ("include", "share", "lib/pkgconfig"):
            _remove_tree(runtime_root / rel)
        for pattern in ("tcl*", "tk*", "itcl*", "thread*", "libtcl*", "libtk*"):
            for path in (runtime_root / "lib").glob(pattern):
                _remove_tree(path)
        for name in ("idlelib", "ensurepip", "tkinter", "pydoc_data", "lib2to3", "turtledemo"):
            _remove_tree(stdlib / name)
        for pattern in ("config-3.14-*", "_tkinter*.so"):
            for path in list(stdlib.glob(pattern)) + list((stdlib / "lib-dynload").glob(pattern)):
                _remove_tree(path)
    remove_lower = {name.lower() for name in REMOVE_PACKAGES}
    if site.is_dir():
        for entry in list(site.iterdir()):
            base = entry.name.split(".")[0]
            if base.lower() in remove_lower:
                _remove_tree(entry)
        for entry in list(site.glob("*.dist-info")) + list(site.glob("*.egg-info")):
            dist = entry.name.split("-")[0].lower().replace("_", "-")
            if dist in REMOVE_DIST:
                _remove_tree(entry)
    # Documentation/test assets inside kept distributions are unnecessary.
    for name in ("win32/test", "win32com/test", "pythonwin/test", "win32/lib/test"):
        _remove_tree(site / name)
    if site.is_dir():
        for path in list(site.rglob("tests")):
            if path.is_dir():
                _remove_tree(path)
        for pattern in ("test_*.py", "test_*.pyi"):
            for path in list(site.rglob(pattern)):
                _remove_tree(path)
    for path in site.glob("*.chm"):
        _remove_tree(path)
    for cache in list(runtime_root.rglob("__pycache__")):
        if ".dist-info" not in str(cache):
            _remove_tree(cache)


def pe_machine(path: Path):
    data = path.read_bytes()
    if len(data) < 0x40 or data[:2] != b"MZ":
        return None
    off = struct.unpack_from("<I", data, 0x3C)[0]
    if data[off:off + 4] != b"PE\0\0":
        return None
    return struct.unpack_from("<H", data, off + 4)[0]


def elf_machine(path: Path):
    data = path.read_bytes()[:20]
    if data[:4] != b"\x7fELF":
        return None
    return struct.unpack_from("<H", data, 18)[0]


def prune_wrong_arch_runtime(runtime_root: Path, target: str):
    """Drop the unused x64 vcruntime140_1.dll shipped in the win-arm64 runtime archive.

    The pinned python-build-standalone 20261124 windows-arm64 archive contains an
    unused x86_64 vcruntime140_1.dll (its ARM64 CPython and extensions import
    only VCRUNTIME140.dll). Remove it only when no other PE in the runtime
    references it, so the package never carries a wrong-architecture DLL.
    """
    spec = TARGETS[target]
    if spec["platform"] != "windows" or spec["arch"] != "arm64":
        return
    expected = 0xAA64
    path = runtime_root / "vcruntime140_1.dll"
    if not path.is_file() or pe_machine(path) in (None, expected):
        return
    needle = b"VCRUNTIME140_1.DLL"
    for other in runtime_root.rglob("*"):
        if other == path or other.is_symlink() or not other.is_file():
            continue
        if other.suffix.lower() in (".dll", ".pyd", ".exe") and needle in other.read_bytes().upper():
            raise RuntimeError(f"wrong-architecture runtime DLL is imported by {other.relative_to(runtime_root)}")
    path.unlink()


def verify_runtime_static(runtime_root: Path, target: str):
    spec = TARGETS[target]
    platform = spec["platform"]
    if platform == "windows":
        python = runtime_root / "python.exe"
        site = runtime_root / "Lib" / "site-packages"
        expected = 0x8664 if spec["arch"] == "x64" else 0xAA64
        if pe_machine(python) != expected:
            raise RuntimeError(f"python.exe architecture mismatch for {target}")
        for path in runtime_root.rglob("*"):
            if path.is_symlink() or not path.is_file():
                continue
            if path.suffix.lower() in (".pyd", ".dll", ".exe"):
                machine = pe_machine(path)
                if machine != expected:
                    raise RuntimeError(f"wrong PE architecture in {path.relative_to(runtime_root)}")
    else:
        python = runtime_root / "bin" / "python3.14"
        site = runtime_root / "lib" / "python3.14" / "site-packages"
        expected = 0x3E if spec["arch"] == "x64" else 0xB7
        if elf_machine(python) != expected:
            raise RuntimeError(f"python3.14 architecture mismatch for {target}")
        if not os.access(python, os.X_OK):
            os.chmod(python, 0o755)
        for path in runtime_root.rglob("*"):
            if path.is_symlink() or not path.is_file():
                continue
            if elf_machine(path) is not None and elf_machine(path) != expected:
                raise RuntimeError(f"wrong ELF architecture in {path.relative_to(runtime_root)}")
    required = ("pymobiledevice3", "cryptography", "pyhpke", "libfsapfs_python",
                "lzfse", "pyfsapfs")
    for name in required:
        if not any(site.glob(name + "*")):
            raise RuntimeError(f"bundled Python runtime lacks {name} for {target}")
    if platform == "windows":
        pywin = site / "win32" / "win32security.pyd"
        if not pywin.is_file():
            raise RuntimeError("bundled Windows runtime lacks pywin32")
        if not (site / "pywin32_system32" / "pywintypes314.dll").is_file():
            raise RuntimeError("bundled Windows runtime lacks pywin32 DLLs")


def assemble(target: str):
    spec = TARGETS[target]
    rid = spec["rid"]
    platform = spec["platform"]
    runtime_src = ROOT / ".toolchain" / spec["runtime"]
    if not runtime_src.is_dir():
        raise SystemExit(f"Missing prepared Python runtime: {runtime_src}")
    pub_dir = ROOT / "artifacts" / f"publish-{rid}"
    app_parent = ROOT / "artifacts" / f"app-{rid}"
    app_root = app_parent / "CarrierSelector"
    if app_parent.exists():
        shutil.rmtree(app_parent)
    pub_dir.mkdir(parents=True, exist_ok=True)
    if pub_dir.exists():
        shutil.rmtree(pub_dir)
    pub_dir.mkdir(parents=True)
    env = dotnet_env()
    dotnet = ROOT / ".toolchain" / "dotnet" / ("dotnet.exe" if os.name == "nt" else "dotnet")
    run([
        str(dotnet), "publish",
        "CarrierSelector.Avalonia/CarrierSelector.Avalonia.csproj",
        "-c", "Release", "-r", rid, "--self-contained", "true",
        "-p:RuntimeFrameworkVersion=10.0.16", "-p:DebugType=none",
        "-p:DebugSymbols=false", "-p:RestoreLockedMode=true", "-o", str(pub_dir),
    ], cwd=ROOT / "ui", env=env)
    app_root.mkdir(parents=True)
    for entry in pub_dir.iterdir():
        dest = app_root / entry.name
        if entry.is_dir():
            shutil.copytree(entry, dest)
        else:
            shutil.copy2(entry, dest)
    engine_dir = app_root / "engine"
    engine_dir.mkdir()
    core_copy = engine_dir / "core"
    shutil.copytree(ROOT / "engine" / "core", core_copy,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "._*", ".DS_Store"))
    (engine_dir / "bridge").mkdir()
    release_payload.copy_virtual_bench(core_copy, engine_dir / "bridge")
    shutil.copy2(ROOT / "engine" / "bridge" / "adapter.py", engine_dir / "bridge" / "adapter.py")
    shutil.copy2(ROOT / "engine" / "bridge" / "i18n.py", engine_dir / "bridge" / "i18n.py")
    shutil.copy2(ROOT / "engine" / "bridge" / "ru_recommendations.py",
                 engine_dir / "bridge" / "ru_recommendations.py")
    shutil.copytree(ROOT / "engine" / "locales", engine_dir / "locales",
                    ignore=shutil.ignore_patterns("._*", ".DS_Store"))
    for required in (
        engine_dir / "bridge" / "adapter.py",
        engine_dir / "bridge" / "i18n.py",
        engine_dir / "bridge" / "ru_recommendations.py",
        engine_dir / "locales" / "en.json",
        engine_dir / "locales" / "ru.json",
        engine_dir / "locales" / "zh.json",
    ):
        if not required.is_file() or required.stat().st_size == 0:
            raise RuntimeError(f"missing packaged localization: {required}")
    release_payload.prune_core(core_copy)
    release_payload.verify_core_clean(core_copy)
    shutil.copytree(runtime_src, engine_dir / "python", symlinks=True)
    prune_runtime(engine_dir / "python", platform)
    prune_wrong_arch_runtime(engine_dir / "python", target)
    verify_runtime_static(engine_dir / "python", target)
    for lock in sorted((ROOT / "engine").glob("requirements-avalonia-*.lock")):
        shutil.copy2(lock, engine_dir / lock.name)
    # Ensure launcher executable bit on Linux.
    if platform == "linux":
        exe = app_root / "CarrierSelector.Avalonia"
        if exe.is_file():
            os.chmod(exe, 0o755)
        for name in ("python3.14", "python3", "python"):
            p = engine_dir / "python" / "bin" / name
            if p.exists():
                os.chmod(p, 0o755)
    # Remove any AppleDouble or temporary files before generating notices/archive.
    for path in list(app_root.rglob("._*")) + list(app_root.rglob(".DS_Store")):
        release_payload.remove_tree(path)
    release_payload.write_release_docs(app_root, platform, engine_dir / "python")
    release_payload.verify_package_clean(app_root)
    archive = ROOT / "artifacts" / (
        f"CarrierSelector-{VERSION}-"
        f"{'Linux' if platform == 'linux' else 'Windows'}-{spec['arch']}.zip")
    release_payload.write_release_zip(archive, app_root, platform=platform)
    print(f"Built {app_root}")


def main(argv):
    if len(argv) != 1 or argv[0] not in TARGETS:
        raise SystemExit("usage: scripts/build-app.py {linux-x64|linux-arm64|win-x64|win-arm64}")
    assemble(argv[0])
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
