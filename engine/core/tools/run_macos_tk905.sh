#!/bin/bash
# Use a private, relinked _tkinter module so PyInstaller sees the selected libraries.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
: "${CS_PYTHON:?Set CS_PYTHON to the existing build venv Python}"
: "${CS_TCLTK_PREFIX:?Set CS_TCLTK_PREFIX to the verified Tcl/Tk 9.0.5 prefix}"
PREFIX="$(cd "$CS_TCLTK_PREFIX" && pwd)"
PY="$CS_PYTHON"
test "$(uname -s)" = Darwin
for f in lib/libtcl9.0.dylib lib/libtcl9tk9.0.dylib; do
    if [ ! -f "$PREFIX/$f" ]; then
        echo "ERROR: Missing $PREFIX/$f" >&2
        exit 1
    fi
    echo "FOUND: $PREFIX/$f"
done
# Never mutate the original Python or the freshly built Tcl/Tk libraries.
OVERLAY="$(mktemp -d "$PREFIX/.python-overlay.XXXXXX")"
trap 'rm -rf -- "$OVERLAY"' EXIT
ORIGINAL="$("$PY" -I -c 'import _tkinter; print(_tkinter.__file__)')"
MODULE="$OVERLAY/$(basename "$ORIGINAL")"
cp -p "$ORIGINAL" "$MODULE"
chmod u+w "$MODULE"
"$PY" -I - "$MODULE" <<'PY'
import pathlib, subprocess, sys
module = sys.argv[1]
output = subprocess.check_output(['otool','-L',module], text=True)
required = {'libtcl9.0.dylib','libtcl9tk9.0.dylib'}
found = set()
for row in output.splitlines()[1:]:
    old = row.strip().split(' (compatibility version', 1)[0]
    name = pathlib.PurePosixPath(old).name
    if name in required:
        subprocess.run(['install_name_tool','-change',old,
                        '@loader_path/../lib/'+name,module],check=True)
        found.add(name)
if found != required:
    raise SystemExit(f'Unexpected _tkinter linkage: {found}; original untouched')
PY
codesign --force --sign - "$MODULE"
codesign --verify --strict "$MODULE"
# Do not mask link errors with DYLD_LIBRARY_PATH.
unset DYLD_LIBRARY_PATH DYLD_FALLBACK_LIBRARY_PATH DYLD_FRAMEWORK_PATH DYLD_FALLBACK_FRAMEWORK_PATH DYLD_INSERT_LIBRARIES PYTHONHOME TCLLIBPATH
export PYTHONPATH="$OVERLAY"
export TCL_LIBRARY="$PREFIX/resources-9.0.5/tcl9.0"
export TK_LIBRARY="$PREFIX/resources-9.0.5/tk9.0"
# CI runs without a terminal; the patched Tk would otherwise create its
# console window during tests.
export TK_NO_CONSOLE=1

test -f "$TCL_LIBRARY/init.tcl"
test -f "$TK_LIBRARY/tk.tcl"

echo "TCL_LIBRARY=$TCL_LIBRARY"
echo "TK_LIBRARY=$TK_LIBRARY"

cd "$ROOT"
"$PY" -B -X faulthandler - "$MODULE" <<'PY'
import pathlib, sys, tkinter as tk, _tkinter
from release_info import verify_macos_tk
assert pathlib.Path(_tkinter.__file__).resolve() == pathlib.Path(sys.argv[1]).resolve()
r=tk.Tk(); r.update_idletasks()
print('Runtime:',verify_macos_tk(r),flush=True)
r.destroy()
PY
"$PY" -B -X faulthandler "$@"
