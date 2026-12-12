#!/bin/bash
# Build Tcl/Tk 9.0.4 for the pinned Linux runtime with Xft font support.
#
# Why this exists: the python-build-standalone Linux runtime ships a Tk 9.0.4
# compiled without Xft, so Tk reports fontsystem x11, exposes only "fixed",
# ignores requested sizes and weights and measures long strings incorrectly.
# The GUI needs scalable fonts, bold headings and text fitting on Linux too.
#
# Run inside the pinned manylinux2014 image (glibc 2.17 baseline); the CI
# runtime action does exactly that. Inputs are the official tarballs whose
# SHA-256 values are pinned below.
#   CS_TCLTK_SRC_DIR=... CS_TCLTK_OUT=... tools/build_tcltk904_linux.sh
set -euo pipefail

SRC_DIR="${CS_TCLTK_SRC_DIR:?set CS_TCLTK_SRC_DIR}"
OUT="${CS_TCLTK_OUT:?set CS_TCLTK_OUT}"
PREFIX="${CS_TCLTK_PREFIX:-/opt/carrierselector/tcltk-9.0.4}"
JOBS="${CS_TCLTK_JOBS:-$(nproc)}"

TCL_VERSION="9.0.4"
TCL_SHA256="d0aed49230bc02a65c1e0229e65f34590a4b037ec40d546f32573b467f7551ea"
TK_VERSION="9.0.4"
TK_SHA256="d7a146d2917eb8b5cc95276dbf0e3d03c7464d2b19c1675357857c989301dbb4"
TCL_URL="https://prdownloads.sourceforge.net/tcl/tcl9.0.4-src.tar.gz"
TK_URL="https://prdownloads.sourceforge.net/tcl/tk9.0.4-src.tar.gz"
TCL_TAR="$SRC_DIR/tcl9.0.4-src.tar.gz"
TK_TAR="$SRC_DIR/tk9.0.4-src.tar.gz"

for pair in "$TCL_TAR:$TCL_SHA256" "$TK_TAR:$TK_SHA256"; do
    file="${pair%%:*}"; want="${pair##*:}"
    test -f "$file" || { echo "missing $file" >&2; exit 1; }
    got="$(sha256sum "$file" | awk '{print $1}')"
    test "$got" = "$want" || { echo "checksum mismatch: $file" >&2; exit 1; }
done

for tool in make gcc zip objdump ldd; do
    command -v "$tool" >/dev/null || { echo "missing build tool: $tool" >&2; exit 1; }
done

WORK="$(mktemp -d /tmp/cs-tcltk904-build.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT
tar -xzf "$TCL_TAR" -C "$WORK"
tar -xzf "$TK_TAR" -C "$WORK"

rm -rf "$PREFIX"
echo "== Tcl $TCL_VERSION configure"
(
    cd "$WORK/tcl9.0.4/unix"
    ./configure --prefix="$PREFIX" --enable-shared --disable-symbols
    LD_LIBRARY_PATH="$PWD" make -j"$JOBS"
    LD_LIBRARY_PATH="$PWD" make install
)
test -x "$PREFIX/bin/tclsh9.0" || { echo "missing installed tclsh" >&2; exit 1; }
"$PREFIX/bin/tclsh9.0" <<< "puts [info patchlevel]"

echo "== Tk $TK_VERSION configure (Xft)"
(
    cd "$WORK/tk9.0.4/unix"
    ./configure --prefix="$PREFIX" --with-tcl="$PREFIX/lib" \
        --enable-shared --disable-symbols --enable-xft
    make -j"$JOBS"
    make install
)

TCL_LIB="$PREFIX/lib/libtcl9.0.so"
TK_LIB="$PREFIX/lib/libtcl9tk9.0.so"
test -f "$TCL_LIB" || { echo "missing libtcl9.0.so" >&2; exit 1; }
test -f "$TK_LIB" || { echo "missing libtcl9tk9.0.so" >&2; exit 1; }
for lib in "$TCL_LIB" "$TK_LIB"; do
    echo "== $lib"
    if ldd "$lib" | grep -q 'not found'; then echo "unresolved dependency in $lib" >&2; exit 1; fi
    if [ "$lib" = "$TK_LIB" ]; then
        ldd "$lib" | grep -Eq 'libXft\.so' || { echo "missing libXft dependency" >&2; exit 1; }
        ldd "$lib" | grep -Eq 'libfontconfig\.so' || { echo "missing libfontconfig dependency" >&2; exit 1; }
    fi
    max_glibc="$(objdump -T "$lib" | grep -o 'GLIBC_[0-9.]*' | sed 's/GLIBC_//' | sort -Vu | tail -1)"
    echo "max glibc symbol version: $max_glibc"
    test -n "$max_glibc" || { echo "no GLIBC symbol versions in $lib" >&2; exit 1; }
    if [ "$(printf '%s\n%s\n' 2.17 "$max_glibc" | sort -V | tail -1)" != "2.17" ]; then
        echo "$lib requires GLIBC_$max_glibc, above the 2.17 baseline" >&2
        exit 1
    fi
done

# $OUT may be a container mount point and cannot be removed itself.
mkdir -p "$OUT"
find "$OUT" -mindepth 1 -maxdepth 1 -exec rm -rf {} +
cp -R "$PREFIX/." "$OUT/"

tcl_sha="$(sha256sum "$OUT/lib/libtcl9.0.so" | awk '{print $1}')"
tk_sha="$(sha256sum "$OUT/lib/libtcl9tk9.0.so" | awk '{print $1}')"
test -f "$OUT/lib/tk9.0/tk.tcl" || { echo "missing Tk script library" >&2; exit 1; }
# Tcl 9.0.4 may install its script library on disk or keep it in the
# embedded zipfs image; both are self-contained. Record it only when present.
tcl_init_rel=""
tcl_init_sha=""
for candidate in "$OUT/lib/tcl9.0" "$OUT/lib/tcl9/9.0" "$OUT/lib/tcl9"; do
    if [ -f "$candidate/init.tcl" ]; then
        tcl_init_rel="${candidate#"$OUT/"}/init.tcl"
        tcl_init_sha="$(sha256sum "$candidate/init.tcl" | awk '{print $1}')"
        break
    fi
done
[ -n "$tcl_init_rel" ] || echo "Tcl script library is embedded in libtcl9.0.so (zipfs)"
tk_tcl_sha="$(sha256sum "$OUT/lib/tk9.0/tk.tcl" | awk '{print $1}')"
if [ -n "$tcl_init_rel" ]; then
    scripts_json="$(printf '    "%s": "%s",\n    "%s": "%s"' "$tcl_init_rel" "$tcl_init_sha" "lib/tk9.0/tk.tcl" "$tk_tcl_sha")"
else
    scripts_json="$(printf '    "%s": "%s"' "lib/tk9.0/tk.tcl" "$tk_tcl_sha")"
fi
cat > "$OUT/manifest.json" <<JSON
{
  "name": "Tcl/Tk 9.0.4 Linux Xft build",
  "prefix": "$PREFIX",
  "tcl": {"url": "$TCL_URL", "sha256": "$TCL_SHA256", "version": "9.0.4"},
  "tk": {"url": "$TK_URL", "sha256": "$TK_SHA256", "version": "9.0.4"},
  "configure": {
    "tcl": ["--enable-shared", "--disable-symbols"],
    "tk": ["--enable-shared", "--disable-symbols", "--enable-xft"]
  },
  "glibc_baseline": "2.17",
  "libraries": {
    "lib/libtcl9.0.so": "$tcl_sha",
    "lib/libtcl9tk9.0.so": "$tk_sha"
  },
  "scripts": {
    $scripts_json
  }
}
JSON
echo "manifest written"

echo "== built $OUT"
sha256sum "$OUT/lib/libtcl9.0.so" "$OUT/lib/libtcl9tk9.0.so"
