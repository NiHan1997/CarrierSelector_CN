# CarrierSelector 7.1.1 — Third-Party Notices

CarrierSelector is distributed with third-party components under their own
licenses. This document is the human-readable component summary; every user
package contains the complete generated `THIRD_PARTY_NOTICES.txt` (including
the full license texts of the bundled Python wheels and the canonical texts
below) and the project license `ORIGINAL-LICENSE`.

The complete corresponding source code, including the pinned wheel lock files,
runtime pins, `scripts/prepare-python-runtime.py`, the `lzfse` Windows ARM64
wheel build instructions/wheel and `scripts/vendor/wheels/`, plus the complete
upstream source distributions `scripts/vendor/sdist/lzfse-0.4.2.post1.tar.gz`
(SHA-256 `4120481728af8a1d12e73b59173ccf1941896bf2fb593b7758aec99e60a16ced`) and
`scripts/vendor/sdist/libfsapfs_python-20261030.tar.gz`
(SHA-256 `422c2c5fe457bc2859efe38d9450a801929964c9ba84e15ab5fc16adc29b4b16`),
is included in `CarrierSelector-7.1.1-source.zip`. The `libfsapfs-python` sdist
contains the LGPL-3.0-or-later libfsapfs and bundled libyal sources used to build
the shipped `pyfsapfs` binary wheels; pymobiledevice3 is pure Python and its
source `.py` files are bundled in the runtime of every user package (and in the
pinned wheel referenced by the lock files); the source archive carries the lock
files and runtime preparation tooling rather than a duplicate copy of that
wheel. No network fetch is required to obtain the corresponding source for the
bundled binary components.

## Components

| Component | Version | License | Full text / provenance |
|---|---:|---|---|
| CarrierSelector (Avalonia UI, adapter, engine) | 7.1.1 | MIT | `ORIGINAL-LICENSE` |
| .NET runtime and SDK components | 10.0.16 / 10.0.405 | MIT | `docs/licenses/MIT-dotnet.txt`, `docs/licenses/dotnet-ThirdPartyNotices.txt` |
| Avalonia UI (Avalonia, Avalonia.Desktop, Avalonia.Themes.Fluent, platform backends) | 12.2.1 | MIT | `docs/licenses/MIT-Avalonia.txt` |
| SkiaSharp / SkiaSharp native assets | 3.119.4 | MIT | `docs/licenses/MIT-SkiaSharp.txt` |
| HarfBuzzSharp / native assets | 8.3.1.3 | MIT | `docs/licenses/MIT-HarfBuzzSharp.txt` |
| Avalonia.Angle.Windows.Natives | 2.1.27548.20260419 | MIT | wheel/package metadata, full text in `THIRD_PARTY_NOTICES.txt` |
| CPython (python-build-standalone) | 3.14.10+20261124 | PSF License | `docs/licenses/PSF.txt` |
| pymobiledevice3 | 11.49.1 | GPL-3.0-or-later | `docs/licenses/GPL-3.0.txt` |
| libfsapfs-python (`pyfsapfs`) | 20261030 | LGPL-3.0-or-later | `docs/licenses/LGPL-3.0.txt`, `docs/licenses/GPL-3.0-libfsapfs.txt`; corresponding source `scripts/vendor/sdist/libfsapfs_python-20261030.tar.gz` |
| lzfse | 0.4.2.post1 | BSD-3-Clause (Apple reference), MIT (Python bindings) | `docs/licenses/BSD-3-Clause-lzfse.txt`, `docs/licenses/MIT-lzfse-python.txt`; source `scripts/vendor/sdist/lzfse-0.4.2.post1.tar.gz` |
| pywin32 (Windows runtime) | 312 | PSF License / Mark Hammond contributor notice | `docs/licenses/pywin32-license.txt` |
| cryptography | 51.0.1 (all except macOS Intel), 48.0.1 (macOS Intel) | Apache-2.0 OR BSD-3-Clause | `docs/licenses/Apache-2.0.txt`, `docs/licenses/BSD-3-Clause-cryptography.txt` |
| pyhpke | 0.6.5 | MIT / Apache-2.0 (wheel metadata) | wheel `METADATA` in `THIRD_PARTY_NOTICES.txt` |
| Other transitive Python wheels | pinned versions | as declared by each wheel | complete wheel license files in generated `THIRD_PARTY_NOTICES.txt`; hashes in `engine/requirements-avalonia-*.lock` |

## Source and license obligations

`THIRD_PARTY_NOTICES.txt` inside each package is generated from the actual
bundled Python runtime (`scripts/build_notices.py`) and includes every
license file shipped in the runtime's `*.dist-info` directories as well as the
canonical licenses in `docs/licenses/`. The bundled Python components include
GPL-3.0-or-later and LGPL-3.0-or-later software; the complete corresponding
source code is provided in the source archive accompanying the release.

The pinned runtime archives and wheel inventories are recorded in
`scripts/runtime-avalonia.json` and `engine/requirements-avalonia-*.lock`.