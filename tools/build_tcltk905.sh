#!/bin/bash
# Build Tcl/Tk 9.0.5 from the official sources with a neutral prefix.
#
# Why this exists: the app must be self-contained. A Tcl/Tk built with a
# prefix inside the developer tree makes Tk probe that path at launch (the
# console window falls back to the embedded zipfs image), which on macOS
# triggers a Documents access prompt. This build uses a neutral prefix and
# disables zipfs, so every script is loaded from the bundle directories that
# the packaging step collects.
#
# Reproducible for GitHub Actions (macOS arm64 runner with Xcode CLT):
#   CS_TCLTK_SRC_DIR=... CS_TCLTK_OUT=... tools/build_tcltk905.sh
# Inputs are the official tarballs; their SHA-256 values are pinned below.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PROJECT_ROOT="$(cd "$ROOT/.." && pwd)"

default_src() {
    for candidate in "$ROOT/_preview/tcltk-9.0.5-src" "$PROJECT_ROOT/_preview/tcltk-9.0.5-src"; do
        if [ -f "$candidate/tcl9.0.5-src.tar.gz" ]; then echo "$candidate"; return; fi
    done
    echo "$ROOT/_preview/tcltk-9.0.5-src"
}
default_out() {
    if [ -d "$PROJECT_ROOT/_preview/toolchain" ]; then
        echo "$PROJECT_ROOT/_preview/toolchain/tcltk-9.0.5-build-20261210"
    else
        echo "$ROOT/_preview/toolchain/tcltk-9.0.5-build-20261210"
    fi
}
SRC_DIR="${CS_TCLTK_SRC_DIR:-$(default_src)}"
OUT="${CS_TCLTK_OUT:-$(default_out)}"
BUILD_PREFIX="${CS_TCLTK_PREFIX_BUILD:-/opt/carrierselector/tcltk-9.0.5}"
MINOS="${CS_TCLTK_MINOS:-11.0}"
JOBS="${CS_TCLTK_JOBS:-$(sysctl -n hw.ncpu)}"

TCL_SHA256="30976086a2aa577dca715736085d089ba32b4171f4fdac1798e115cf1b4e678d"
TK_SHA256="89034276e316d4b0df9c94f3e7437e574d574751fc74880fc8bf0fffed69c629"
TCL_TAR="$SRC_DIR/tcl9.0.5-src.tar.gz"
TK_TAR="$SRC_DIR/tk9.0.5-src.tar.gz"

for pair in "$TCL_TAR:$TCL_SHA256" "$TK_TAR:$TK_SHA256"; do
    file="${pair%%:*}"; want="${pair##*:}"
    test -f "$file" || { echo "missing $file" >&2; exit 1; }
    got="$(shasum -a 256 "$file" | awk '{print $1}')"
    test "$got" = "$want" || { echo "checksum mismatch: $file" >&2; exit 1; }
done

WORK="$(mktemp -d /tmp/cs-tcltk-build.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT
STAGE="$WORK/stage"
mkdir -p "$STAGE"

tar -xzf "$TCL_TAR" -C "$WORK"
tar -xzf "$TK_TAR" -C "$WORK"

# Finder launches have no terminal, so Tk would create its console window.
# The patch makes that conditional on TK_NO_CONSOLE (set by the frozen app).
python3 "$ROOT/tools/patch_tk_no_console.py" "$WORK/tk9.0.5/macosx/tkMacOSXInit.c"

export MACOSX_DEPLOYMENT_TARGET="$MINOS"
export CFLAGS="-mmacosx-version-min=$MINOS ${CFLAGS:-}"
export LDFLAGS="-mmacosx-version-min=$MINOS ${LDFLAGS:-}"

echo "== Tcl configure"
(
    cd "$WORK/tcl9.0.5/unix"
    ./configure --prefix="$BUILD_PREFIX" --enable-shared --disable-symbols --disable-zipfs
    make -j"$JOBS"
    make install DESTDIR="$STAGE"
)

echo "== Tk configure"
(
    cd "$WORK/tk9.0.5/unix"
    ./configure --prefix="$BUILD_PREFIX" --with-tcl="$WORK/tcl9.0.5/unix" \
        --enable-shared --disable-symbols --enable-aqua --without-x --disable-zipfs
    make -j"$JOBS"
    make install DESTDIR="$STAGE"
)

INSTALL="$STAGE$BUILD_PREFIX"
test -f "$INSTALL/lib/libtcl9.0.dylib" || { echo "missing libtcl9.0.dylib" >&2; exit 1; }
# The compiled pkgPath must not leak into auto_path at runtime.
python3 "$ROOT/tools/patch_tcl_init.py" "$INSTALL/lib/tcl9.0/init.tcl"
if [ -f "$INSTALL/lib/libtcl9tk9.0.dylib" ]; then
    TK_LIBRARY_FILE="$INSTALL/lib/libtcl9tk9.0.dylib"
elif [ -f "$INSTALL/lib/libtk9.0.dylib" ]; then
    TK_LIBRARY_FILE="$INSTALL/lib/libtk9.0.dylib"
else
    echo "missing Tk shared library" >&2; exit 1
fi

rm -rf "$OUT"
mkdir -p "$OUT"
cp -R "$INSTALL/." "$OUT/"

# Flat script directories used by tools/run_macos_tk905.sh and by the
# packaging step that collects _tcl_data/_tk_data. Use the installed trees:
# they carry the generated package indexes that the plain source library lacks.
TCL_SCRIPTS="$INSTALL/lib/tcl9.0"
[ -d "$TCL_SCRIPTS" ] || TCL_SCRIPTS="$INSTALL/lib/tcl9/9.0"
TK_SCRIPTS="$INSTALL/lib/tk9.0"
test -d "$TCL_SCRIPTS" || { echo "missing Tcl script directory" >&2; exit 1; }
test -d "$TK_SCRIPTS" || { echo "missing Tk script directory" >&2; exit 1; }
mkdir -p "$OUT/resources-9.0.5/tcl9.0" "$OUT/resources-9.0.5/tk9.0"
cp -R "$TCL_SCRIPTS/." "$OUT/resources-9.0.5/tcl9.0/"
cp -R "$TK_SCRIPTS/." "$OUT/resources-9.0.5/tk9.0/"
test -f "$OUT/resources-9.0.5/tcl9.0/init.tcl"
test -f "$OUT/resources-9.0.5/tk9.0/tk.tcl"
test -f "$OUT/resources-9.0.5/tk9.0/pkgIndex.tcl"
# Tcl modules (msgcat, clock support, http, ...) live next to the library in
# the install tree; ::tcl::tm::Defaults resolves them from [info library].
mkdir -p "$OUT/resources-9.0.5/tcl9"
cp -R "$INSTALL/lib/tcl9/9.0" "$OUT/resources-9.0.5/tcl9/9.0"
test -f "$OUT/resources-9.0.5/tcl9/9.0/msgcat-1.7.2.tm" || { echo "missing msgcat module" >&2; exit 1; }

echo "== minos"
for lib in "$OUT/lib/libtcl9.0.dylib" "$OUT"/lib/libtcl9tk9.0.dylib "$OUT"/lib/libtk9.0.dylib; do
    [ -f "$lib" ] || continue
    minos="$(otool -l "$lib" | awk '/LC_BUILD_VERSION/{seen=1} seen && /minos/{print $2; exit}')"
    echo "$(basename "$lib") minos=$minos"
    if [ -n "$minos" ] && [ "$(printf '%s\n%s\n' "$MINOS" "$minos" | sort -V | head -1)" != "$minos" ]; then
        echo "$(basename "$lib"): minos $minos exceeds $MINOS; rebuild with the correct SDK" >&2
        exit 1
    fi
done

{
    echo "Tcl/Tk 9.0.5 build"
    echo "date: $(date -u +%FT%TZ)"
    echo "tcl source: https://prdownloads.sourceforge.net/tcl/tcl9.0.5-src.tar.gz"
    echo "tk  source: https://prdownloads.sourceforge.net/tcl/tk9.0.5-src.tar.gz"
    echo "tcl sha256: $TCL_SHA256"
    echo "tk  sha256: $TK_SHA256"
    echo "patch console: $(shasum -a 256 "$ROOT/tools/patch_tk_no_console.py" | awk '{print $1}')"
    echo "patch init:    $(shasum -a 256 "$ROOT/tools/patch_tcl_init.py" | awk '{print $1}')"
    echo "prefix: $BUILD_PREFIX"
    echo "minos: $MINOS"
    echo "clang: $(clang --version | head -1)"
    echo "sdk: $(xcrun --sdk macosx --show-sdk-version)"
    echo "tcl configure: --prefix=$BUILD_PREFIX --enable-shared --disable-symbols --disable-zipfs"
    echo "tk  configure: --prefix=$BUILD_PREFIX --with-tcl=<tcl build>/unix --enable-shared --disable-symbols --enable-aqua --without-x --disable-zipfs"
    echo "zipfs: disabled"
    echo "modules: resources-9.0.5/tcl9/9.0 (msgcat and friends)"
    echo "init.tcl: tcl_pkgPath is not added to auto_path"
    echo "tk patch: console window requires TK_NO_CONSOLE and takes precedence over TK_CONSOLE"
    if [ -n "${CS_PYTHON:-}" ]; then
        echo "_tkinter: $("$CS_PYTHON" -c 'import _tkinter,sys; print(sys.version.split()[0], _tkinter.TCL_VERSION)' 2>/dev/null || echo unknown)"
    fi
} > "$OUT/BUILD-INFO.txt"

echo "== verify"
for lib in "$OUT/lib/libtcl9.0.dylib" "$OUT/lib/libtcl9tk9.0.dylib"; do
    if ! found="$(strings -a "$lib")"; then
        echo "scanner failed for $lib" >&2; exit 1
    fi
    set +e
    matches="$(printf '%s\n' "$found" | grep -E "/Users/|_preview/toolchain")"
    match_rc=$?
    set -e
    if [ "$match_rc" -eq 0 ]; then
        echo "build-machine path in $lib:" >&2; echo "$matches" >&2; exit 1
    elif [ "$match_rc" -gt 1 ]; then
        echo "path scanner failed for $lib (status $match_rc)" >&2; exit 1
    fi
    # Apple's linker only ad-hoc signs arm64 output; Intel output arrives
    # unsigned, so sign every build before the verification below.
    codesign --force --sign - "$lib"
    codesign --verify --strict "$lib"
done
set +e
script_hits="$(grep -R -l "/opt/carrierselector" "$OUT/resources-9.0.5/tcl9.0" "$OUT/resources-9.0.5/tk9.0" 2>/dev/null)"
scan_rc=$?
set -e
if [ "$scan_rc" -eq 0 ]; then
    echo "build prefix in Tcl/Tk scripts:" >&2; echo "$script_hits" >&2; exit 1
elif [ "$scan_rc" -gt 1 ]; then
    echo "script scanner failed with status $scan_rc" >&2; exit 1
fi
echo "built $OUT"
