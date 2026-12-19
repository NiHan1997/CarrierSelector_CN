# Local `lzfse` wheel build for Windows ARM64

The Windows ARM64 Python runtime uses a locally cross-compiled `lzfse` wheel
because upstream did not publish `win_arm64` wheels. The wheel is pinned in
`engine/requirements-avalonia-windows-arm64.lock`:

```
lzfse==0.4.2.post1 --hash=sha256:c11da2b949aab0aa190ac1c7e1625dbe8c80ddc5749be1df5f5051849e95f778
```

## Pinned inputs

- Source distribution: `scripts/vendor/sdist/lzfse-0.4.2.post1.tar.gz`
  - SHA-256 `4120481728af8a1d12e73b59173ccf1941896bf2fb593b7758aec99e60a16ced`
  - upstream package `lzfse==0.4.2.post1` (MIT bindings + BSD-3-Clause Apple LZFSE core)
- Python 3.14.10 Windows ARM64 `python-build-standalone` runtime
  `windows-arm64` pin in `scripts/runtime-avalonia.json`; it provides
  `include/` headers and `libs/python314.lib`.
- llvm-mingw 20261215 UCRT macOS universal:
  `https://github.com/mstorsjo/llvm-mingw/releases/download/20261215/llvm-mingw-20261215-ucrt-macos-universal.tar.xz`
  - SHA-256 `b4351e7d29b9b0a706802a29e9006b0c617e06608d8d781d521d463c783bf46c`

## Build

```bash
mkdir -p /tmp/lzfse-build && tar -xzf scripts/vendor/sdist/lzfse-0.4.2.post1.tar.gz -C /tmp/lzfse-build
SRC=/tmp/lzfse-build/lzfse-0.4.2.post1
PY=/path/to/python-win-arm64            # extracted windows-arm64 runtime
MINGW=/path/to/llvm-mingw/bin           # extracted llvm-mingw-20261215

"$MINGW/aarch64-w64-mingw32-clang" -shared -O2 -DNDEBUG \
  -I"$PY/include" -I"$SRC/lzfse/src" \
  $(find "$SRC/lzfse/src" -maxdepth 1 -name '*.c' ! -name 'lzfse_main.c' | sort) \
  "$SRC/pylzfse.c" -L"$PY/libs" -lpython314 -o lzfse.cp314-win_arm64.pyd
```

The resulting PE is ARM64 (`0xAA64`), imports `python314.dll`, `KERNEL32.dll`
and the UCRT API sets only, and exports `PyInit_lzfse`. To reproduce the
pinned wheel bytes, package the resulting `.pyd` with `METADATA`:

```
Metadata-Version: 2.1
Name: lzfse
Version: 0.4.2.post1
Summary: Python bindings for LZFSE
License: BSD-3-Clause
Requires-Python: >=3.6
```

and `WHEEL`:

```
Wheel-Version: 1.0
Generator: llvm-mingw-w64-cross
Root-Is-Purelib: false
Tag: cp314-cp314-win_arm64
```

as `lzfse-0.4.2.post1-cp314-cp314-win_arm64.whl`, and place it in
`scripts/vendor/wheels/`. `scripts/build-lzfse-win-arm64.sh` performs the
compile and wheel assembly with the same layout.

## Verification

Check the PE architecture and imports with `llvm-readobj --coff-imports`,
check the wheel SHA-256 against the lock file, and confirm that
`python-win-arm64/Lib/site-packages/lzfse.cp314-win_arm64.pyd` is present in the
built Windows ARM64 ZIP. A native Windows ARM64 runtime is not available in
this local environment; static PE/import/hash checks are performed during the
build. The pinned `python-build-standalone` Windows ARM64 runtime archive also
contains an unused x86_64 `vcruntime140_1.dll`; `scripts/build-app.py` removes
that file after verifying no ARM64 PE in the runtime imports it, and verifies
that every packaged Windows runtime PE matches the target architecture.
