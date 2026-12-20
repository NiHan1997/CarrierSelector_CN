#!/bin/bash
# Cross-compile the pinned lzfse wheel for Windows ARM64 with llvm-mingw.
# Usage: scripts/build-lzfse-win-arm64.sh <python-win-arm64-runtime> <llvm-mingw-dir> <output-whl>
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${1:?path to extracted windows-arm64 Python runtime}"
MINGW_DIR="${2:?path to extracted llvm-mingw directory}"
OUT="${3:-$ROOT/scripts/vendor/wheels/lzfse-0.4.2.post1-cp314-cp314-win_arm64.whl}"
SDIST="$ROOT/scripts/vendor/sdist/lzfse-0.4.2.post1.tar.gz"
EXPECTED_SDIST="4120481728af8a1d12e73b59173ccf1941896bf2fb593b7758aec99e60a16ced"

[ -f "$SDIST" ] || { echo "missing sdist: $SDIST" >&2; exit 2; }
actual="$(/usr/bin/shasum -a 256 "$SDIST" | awk '{print $1}')"
[ "$actual" = "$EXPECTED_SDIST" ] || { echo "sdist SHA-256 mismatch: $actual" >&2; exit 2; }

WORK="$(mktemp -d "${TMPDIR:-/tmp}/cs-lzfse-build.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
tar -xzf "$SDIST" -C "$WORK"
SRC="$WORK/lzfse-0.4.2.post1"
PYDIR="$(cd "$PY" && pwd)"
MINGW="$(cd "$MINGW_DIR" && pwd)/bin"
"$MINGW/aarch64-w64-mingw32-clang" -shared -O2 -DNDEBUG \
  -I"$PYDIR/include" -I"$SRC/lzfse/src" \
  $(find "$SRC/lzfse/src" -maxdepth 1 -name '*.c' ! -name 'lzfse_main.c' | sort) \
  "$SRC/pylzfse.c" -L"$PYDIR/libs" -lpython314 -o "$WORK/lzfse.cp314-win_arm64.pyd"

mkdir -p "$WORK/lzfse-0.4.2.post1.dist-info"
printf 'Metadata-Version: 2.1\nName: lzfse\nVersion: 0.4.2.post1\nSummary: Python bindings for LZFSE\nLicense: BSD-3-Clause\nRequires-Python: >=3.6\n' \
  > "$WORK/lzfse-0.4.2.post1.dist-info/METADATA"
printf 'Wheel-Version: 1.0\nGenerator: llvm-mingw-w64-cross\nRoot-Is-Purelib: false\nTag: cp314-cp314-win_arm64\n' \
  > "$WORK/lzfse-0.4.2.post1.dist-info/WHEEL"

mkdir -p "$(dirname "$OUT")"
python3 - "$WORK" "$OUT" <<'PY'
import base64, hashlib, io, sys, zipfile
from pathlib import Path
work = Path(sys.argv[1]); out = Path(sys.argv[2])
files = ["lzfse.cp314-win_arm64.pyd",
         "lzfse-0.4.2.post1.dist-info/METADATA",
         "lzfse-0.4.2.post1.dist-info/WHEEL"]
records = []
for name in files:
    data = (work / name).read_bytes()
    digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
    records.append(f"{name},sha256={digest},{len(data)}")
records.append("lzfse-0.4.2.post1.dist-info/RECORD,,")
(work / "lzfse-0.4.2.post1.dist-info/RECORD").write_text("\n".join(records) + "\n", encoding="utf-8")
files.append("lzfse-0.4.2.post1.dist-info/RECORD")
with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as z:
    for name in files:
        z.write(work / name, name)
print(out)
PY
