#!/bin/bash
# Build a CarrierSelector 7.1.1 package for one target.
# Usage: scripts/build-app.sh [osx-arm64|osx-x64|linux-x64|linux-arm64|win-x64|win-arm64]
# macOS produces a CarrierSelector.app and branded .dmg; Linux/Windows delegate to scripts/build-app.py.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
RID="${1:-osx-arm64}"
case "$RID" in
  osx-arm64) PY_ARCH="arm64" ;;
  osx-x64)   PY_ARCH="x86_64" ;;
  linux-x64|linux-arm64|win-x64|win-arm64)
    exec /usr/bin/python3 "$ROOT/scripts/build-app.py" "$RID"
    ;;
  *) echo "Unsupported RID: $RID" >&2; exit 2 ;;
esac

export DOTNET_ROOT="$ROOT/.toolchain/dotnet"
export DOTNET_CLI_HOME="$ROOT/.toolchain/cli-home"
export NUGET_PACKAGES="$ROOT/.toolchain/nuget"
export DOTNET_CLI_TELEMETRY_OPTOUT=1
export DOTNET_SKIP_FIRST_TIME_EXPERIENCE=1
DOTNET="$DOTNET_ROOT/dotnet"

PROJECT="$ROOT/ui/CarrierSelector.Avalonia/CarrierSelector.Avalonia.csproj"
PUB_DIR="$ROOT/artifacts/publish-$RID"
APP_PARENT="$ROOT/artifacts/app-$RID"
APP="$APP_PARENT/CarrierSelector.app"

(cd "$ROOT/ui" && "$DOTNET" publish "CarrierSelector.Avalonia/CarrierSelector.Avalonia.csproj" \
  -c Release -r "$RID" --self-contained true \
  -p:RuntimeFrameworkVersion=10.0.16 -p:DebugType=none -p:DebugSymbols=false \
  -p:RestoreLockedMode=true -o "$PUB_DIR")

rm -rf "$APP_PARENT"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources/engine/bridge"
cp -R "$PUB_DIR/." "$APP/Contents/MacOS/"
cp -R "$ROOT/engine/core" "$APP/Contents/Resources/engine/core"
find "$APP/Contents/Resources/engine/core" -name "._*" -delete 2>/dev/null || true
cp "$ROOT/engine/bridge/adapter.py" "$APP/Contents/Resources/engine/bridge/adapter.py"
cp "$ROOT/engine/bridge/i18n.py" "$APP/Contents/Resources/engine/bridge/i18n.py"
cp "$ROOT/engine/bridge/ru_recommendations.py" "$APP/Contents/Resources/engine/bridge/ru_recommendations.py"
mkdir -p "$APP/Contents/Resources/engine/bridge" "$APP/Contents/Resources/engine/locales"
cp "$ROOT/engine/locales/en.json" "$APP/Contents/Resources/engine/locales/en.json"
cp "$ROOT/engine/locales/ru.json" "$APP/Contents/Resources/engine/locales/ru.json"
cp "$ROOT/engine/locales/zh.json" "$APP/Contents/Resources/engine/locales/zh.json"
for required in \
  "$APP/Contents/Resources/engine/bridge/i18n.py" \
  "$APP/Contents/Resources/engine/bridge/ru_recommendations.py" \
  "$APP/Contents/Resources/engine/locales/en.json" \
  "$APP/Contents/Resources/engine/locales/ru.json" \
  "$APP/Contents/Resources/engine/locales/zh.json"; do
  test -s "$required" || { echo "Missing packaged localization: $required" >&2; exit 1; }
done
/usr/bin/python3 - "$ROOT" "$APP/Contents/Resources/engine" <<'PYPAYLOAD'
import sys
from pathlib import Path
root = Path(sys.argv[1]); engine = Path(sys.argv[2])
sys.path.insert(0, str(root / "scripts"))
import release_payload
release_payload.copy_virtual_bench(engine / "core", engine / "bridge")
release_payload.prune_core(engine / "core")
release_payload.verify_core_clean(engine / "core")
print("macOS release core pruned and verified")
PYPAYLOAD
cp -R "$ROOT/.toolchain/python-$PY_ARCH" "$APP/Contents/Resources/engine/python"
cp "$ROOT"/engine/requirements-avalonia-*.lock "$APP/Contents/Resources/engine/"
cp "$ROOT/engine/core/assets/CarrierSelector.icns" "$APP/Contents/Resources/CarrierSelector.icns"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key><string>ru</string>
  <key>CFBundleExecutable</key><string>CarrierSelector.Avalonia</string>
  <key>CFBundleIdentifier</key><string>com.carrierselector.app</string>
  <key>CFBundleIconFile</key><string>CarrierSelector</string>
  <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
  <key>CFBundleName</key><string>CarrierSelector</string>
  <key>CFBundleDisplayName</key><string>CarrierSelector</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>7.1.1</string>
  <key>CFBundleVersion</key><string>7.1.1</string>
  <key>LSMinimumSystemVersion</key><string>12.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSPrincipalClass</key><string>NSApplication</string>
</dict>
</plist>
PLIST

# Trim the bundled Python runtime to modules used by the adapter and the
# release core. The source toolchain under .toolchain is untouched.
/usr/bin/python3 - "$APP/Contents/Resources/engine/python" <<'PRUNE'
import os, shutil, sys
from pathlib import Path

root = Path(sys.argv[1])
site = root / "lib" / "python3.14" / "site-packages"
stdlib = root / "lib" / "python3.14"

for rel in ("include", "share", "lib/pkgconfig"):
    shutil.rmtree(root / rel, ignore_errors=True)
for pattern in ("tcl*", "tk*", "itcl*", "thread*", "libtcl*", "libtk*"):
    for path in (root / "lib").glob(pattern):
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        elif path.exists() or path.is_symlink():
            path.unlink()
for name in ("idlelib", "ensurepip", "tkinter", "pydoc_data", "config-3.14-darwin", "lib2to3", "turtledemo"):
    shutil.rmtree(stdlib / name, ignore_errors=True)

remove_packages = {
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
remove_lower = {name.lower() for name in remove_packages}
if site.is_dir():
    for entry in list(site.iterdir()):
        base = entry.name.split(".")[0]
        if base.lower() in remove_lower:
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry, ignore_errors=True)
            else:
                try: entry.unlink()
                except OSError: pass
    # Remove metadata for packages whose code is no longer bundled.
    remove_dist = {
        "ipython", "ipython-pygments-lexers", "jedi", "parso", "fastapi",
        "starlette", "pydantic", "pydantic-core", "annotated-types", "annotated-doc",
        "typing-inspection", "uvicorn", "pip", "pillow", "pycryptodome", "qh3",
        "pyimg4", "pyiosbackup", "pykdebugparser",
        "pytun-pmd3", "remotezip2",
        "traitlets", "matplotlib-inline", "asttokens", "executing", "pure-eval",
        "stack-data", "pexpect", "ptyprocess", "markdown-it-py", "mdurl", "gifs",
        "anyio", "h11", "hyperframe", "wsproto", "ipsw-parser", "apple-compress",
        "apple-symbols", "arrow", "python-dateutil", "tzdata", "asn1", "construct",
        "bpylist2", "dataclass-wizard", "defusedxml", "developer-disk-image",
        "daemonize", "loguru", "lzss", "pylzss", "opack2", "opentelemetry-api",
        "overrides", "pycrashreport", "python-pcapng", "pcapng", "pmd-net-addr",
        "pmd-net-proto", "pmd-pytcp", "symbolicator-server", "termcolor", "typer",
        "typer-injector", "shellingham", "aiofiles", "ansilogs",
        "asgimiddlewarestaticfile", "asgiwebdav", "asgiref",
    }
    for entry in list(site.glob("*.dist-info")):
        dist = entry.name.split("-")[0].lower().replace("_", "-")
        if dist in remove_dist:
            shutil.rmtree(entry, ignore_errors=True)
    for entry in list(site.glob("*.egg-info")):
        dist = entry.name.split("-")[0].lower().replace("_", "-")
        if dist in remove_dist:
            shutil.rmtree(entry, ignore_errors=True)
    for path in list(site.rglob("tests")):
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
    for pattern in ("test_*.py", "test_*.pyi"):
        for path in list(site.rglob(pattern)):
            try: path.unlink()
            except OSError: pass
for cache in list(root.rglob("__pycache__")):
    shutil.rmtree(cache, ignore_errors=True)
for pyc in list(root.rglob("*.pyc")):
    try: pyc.unlink()
    except OSError: pass
PRUNE

# Verify that the trimmed bundled runtime still loads the production AEA/APFS
# path and device services (must fail the build, not a real download later).
BUNDLED_PY="$APP/Contents/Resources/engine/python/bin/python3.14"
RUN_PY=("$BUNDLED_PY")
if [ "$(uname -m)" = "arm64" ] && [ "$RID" = "osx-x64" ]; then
  RUN_PY=(arch -x86_64 "$BUNDLED_PY")
fi
"${RUN_PY[@]}" -I -B - "$APP/Contents/Resources/engine/core" <<'PYCHECK'
import io, sys
sys.path.insert(0, sys.argv[1])
import pyfsapfs, pyhpke, cryptography
from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.services import os_trace, diagnostics, installation_proxy
from carrier_cdn import ipsw
assert callable(pyfsapfs.open_file_object)
obj = object.__new__(ipsw.AEAImage)
class Tiny(io.RawIOBase):
    def readable(self): return True
    def seekable(self): return True
    def get_size(self): return 8
    def read(self, n=-1): return b"NXSB\0\0\0\0"[:8]
    def seek(self, offset, whence=0): return 0
obj.apfs_reader = lambda: Tiny()
try:
    obj.container()
except Exception as exc:
    if type(exc).__name__ == "DynamicError" and "APFS reader is unavailable" in str(exc):
        raise SystemExit("pyfsapfs binding missing")
else:
    raise SystemExit("unexpectedly opened invalid APFS")
import carrier_app, gui_backend, release_info
# engine/core is the frozen 7.1.1 snapshot; the shell/adapter release is 7.1.1.
assert release_info.APP_VERSION == "7.1.1", release_info.APP_VERSION
assert carrier_app.__file__.startswith(sys.argv[1])
print("Bundled runtime imports and APFS binding OK")
PYCHECK

find "$APP" -name "._*" -delete 2>/dev/null || true
find "$APP" -name ".DS_Store" -delete 2>/dev/null || true
/usr/bin/python3 - "$ROOT" "$APP" "$APP/Contents/Resources/engine/python" <<'PYDOCS'
import sys
from pathlib import Path
root = Path(sys.argv[1]); app = Path(sys.argv[2]); runtime = Path(sys.argv[3])
sys.path.insert(0, str(root / "scripts"))
import release_payload
release_payload.write_release_docs(app / "Contents" / "Resources", "macos", runtime)
release_payload.verify_package_clean(app)
print("macOS release notices and hygiene OK")
PYDOCS

codesign --force --deep --sign - "$APP" >/dev/null
codesign --verify --strict --deep "$APP"
echo "Built $APP"
if [ "$RID" = "osx-arm64" ]; then
  DMG_LABEL="Apple-Silicon"
else
  DMG_LABEL="Intel"
fi
"$ROOT/scripts/package-macos-dmg.sh" "$APP" "$ROOT/artifacts/CarrierSelector-7.1.1-macOS-$DMG_LABEL.dmg" "CarrierSelector 7.1.1"
