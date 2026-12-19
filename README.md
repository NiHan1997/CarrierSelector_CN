English | [Русский](README.ru.md)

# CarrierSelector 7.1.1

[![CarrierSelector Avalonia CI](https://github.com/carrierselector/CarrierSelector/actions/workflows/avalonia-ci.yml/badge.svg)](https://github.com/carrierselector/CarrierSelector/actions/workflows/avalonia-ci.yml)

Cross-platform desktop tool for installing, updating, and restoring **Apple-signed iPhone carrier bundles** over USB — **without jailbreaking** and without modifying original signed Apple files.

Built with **Avalonia UI / .NET 10** and a verified Python core engine for **iOS 18.0+**, supporting physical SIMs and eSIMs with independent per-line bundle selection.

- [Releases & Downloads](https://github.com/carrierselector/CarrierSelector/releases)
- [Release notes (English)](release-notes/v7.1.1.en.md)
- [CI workflow](.github/workflows/avalonia-ci.yml)

> **Experimental software:** modifying carrier bundles can affect cellular data, voice calls, SMS, USSD, VoLTE, VoWiFi, and 5G behavior. Carrier availability depends on your carrier plan, iPhone model, and iOS build. All device operations run at your own risk and require explicit confirmation.

## Downloads (7.1.1)

| Platform / Package | File | Size (bytes) | SHA-256 |
| --- | --- | ---: | --- |
| macOS Apple Silicon (DMG) | `CarrierSelector-7.1.1-macOS-Apple-Silicon.dmg` | `82310892` | `c6b15a0ce1bf657211d1915e251735c74a45c1733d59c8279942020361cee574` |
| macOS Intel (DMG) | `CarrierSelector-7.1.1-macOS-Intel.dmg` | `88637188` | `222def265ba916ca8b62c6fc18b33182504de8a0637e75a9bb7de00a641f9408` |
| Windows x64 (ZIP) | `CarrierSelector-7.1.1-Windows-x64.zip` | `109361674` | `e14632fea6e3e731e45154aad6a3193cb122b0b2c6a11fff1b0778fda400954c` |
| Windows ARM64 (ZIP) | `CarrierSelector-7.1.1-Windows-arm64.zip` | `105228344` | `6d0ecfeeb54add1db60a47b2494b96aab6378130705665db2b2766d461b45311` |
| Linux x64 (ZIP) | `CarrierSelector-7.1.1-Linux-x64.zip` | `132375967` | `0aa037d34d647e9b048b9d6278e2428941e9622b05fb3d6f0512b95e81448697` |
| Linux ARM64 (ZIP) | `CarrierSelector-7.1.1-Linux-arm64.zip` | `112425791` | `acf6184b2ab9bfd920f28ace9aa882eb4223a189ad0fd472d234667d13d96a1d` |
| Complete source archive | `CarrierSelector-7.1.1-source.zip` | see `SHA256SUMS.txt` | see `SHA256SUMS.txt` / GitHub Release notes |
| Checksums | `SHA256SUMS.txt` | — | Verify downloaded packages with SHA-256 |

Verify checksums before running:

```bash
# macOS
shasum -a 256 -c SHA256SUMS.txt

# Linux
sha256sum -c SHA256SUMS.txt

# Windows (PowerShell)
Get-FileHash .\CarrierSelector-7.1.1-Windows-x64.zip -Algorithm SHA256
```

## Key Features and Safety Defaults

### What changed compared to `v7.0.1`

- **Unified Avalonia UI (.NET 10) across 6 release targets:** adds native **Windows ARM64** and **Linux ARM64** builds alongside macOS Apple Silicon, macOS Intel, Windows x64, and Linux x64, plus a deterministic `source.zip`.
- **Two UI languages (`en` and `ru`):** 760 paired localization keys with exact placeholder parity, OS language auto-detection, persistent manual override (`EN` / `RU` switcher in the top status bar, `--lang <en|ru|auto>`, or `CARRIERSELECTOR_LANG`), and live language switching without resetting the active tab, selected SIM, plan choices, or event-log scroll position.
- **Neutral English catalog:** region-specific carrier recommendations and APN/MMS guidance are isolated to the Russian locale (`ru`). In English (`en`), the catalog presents neutral technical metadata (bundle name, version, board/model/iOS compatibility, cache/source flags) and hides the regional APN/MMS page cleanly.
- **Apple OTA ZIP support (`carrier_cdn/ota.py`):** selective HTTPS Range downloads and extraction alongside IPSW firmware archives, caching verified bundles by model, hardware board, and iOS build.
- **Informative post-reboot progress and stricter matching (`wait_for_plan` / `execute_plan`):**
  - Replaced silent `VERIFY_TIMEOUT = 240` polling with `VERIFY_TIMEOUT = 90` and periodic progress reporting (remaining time, observed profiles on each SIM, and expected targets).
  - Defaults to strict exact version matching (`exact=True`) so a different existing version of the same carrier does not falsely satisfy a target version.
  - Reports explicit rollback/rejection diagnostics if the iPhone responds with different profiles when the timeout expires (keeping the attempt marked `pending`).
- **Windows AMDS helper:** read-only startup probe for `Apple Mobile Device Service` with an opt-in dialog that downloads the official Apple installer or accepts a local `.exe`/`.msi`, verifies Apple signatures, and avoids installing full iTunes. No UAC prompt, download, or modal runs automatically.
- **Catalog and log usability:** aligned filter buttons (4x1 on wide screens, 2x2 on narrow screens), immediate catalog refresh after profile downloads without re-reading the device, clear iOS/build/board source labels, improved event-log auto-follow, JSONL saved-log localization (`translate_log_json`), per-request warning deduplication, local-time retry timestamps in the display layer, and removal of legacy console item references.
- **Cross-platform data directory:** unified `CarrierSelector` directory across macOS, Windows, and Linux; fixed opening cache and log folders whose paths contain spaces.
- **Windows ARM64 packaging fix:** removed an unintended x64 `vcruntime140_1.dll` from the Windows ARM64 Python runtime.

### Safety Defaults (Mandatory Safeguards)

- **Expert mode (`expert_mode`) is disabled by default**, both on a clean profile and when recovering from a corrupted settings file (`gui-settings.json`). Enabling it manually exposes additional verified built-in and cached variants with explicit warnings.
- **Core safeguards remain mandatory in both standard and expert modes:**
  - Apple P-384 signature verification on downloaded and cached bundles.
  - Model, hardware board, and iOS build compatibility checks.
  - Cache integrity verification and device identity validation before every write.
  - Fresh-state binding updates (`Update bindings…`) without requiring a pre-existing `baseline`, plus `baseline`/`RESET` protections, standard rollback, cross-process `device.lock`, and unresolved-attempt (`RETRY`) blocks.
  - Explicit confirmation dialog required for every write operation; `autopair=False` prevents automatic device pairing.

See [release-notes/v7.1.1.en.md](release-notes/v7.1.1.en.md) for the complete changelog against `v7.0.1`.

## First Launch and Known Notes

- **macOS (12.0+):** `.app` bundles inside the DMG are **ad-hoc signed** without Developer ID or Apple notarization. On first launch, Gatekeeper may require right-click → **Open** or **System Settings → Privacy & Security → Open Anyway**. Do not disable Gatekeeper or SIP globally. Intel builds were verified under Rosetta 2 on Apple Silicon (not on native Intel hardware).
- **Windows (x64 / ARM64):** packages have no Authenticode signature. Keep the `engine/` directory next to `CarrierSelector.Avalonia.exe`. USB iPhone access requires **Apple Mobile Device Service** (from Apple Devices or iTunes, or installed via the opt-in in-app AMDS helper).
- **Linux (x64 / ARM64):** requires X11 or Wayland, ICU (`libicu`), `fontconfig`, and graphics libraries; USB iPhone access requires `usbmuxd` and `libusb`. Keep `engine/` next to `CarrierSelector.Avalonia`.
- **Physical iPhone verification:** automated CI does not attach a physical iPhone. Live install, `RESET`, and rollback operations require manual user verification on hardware.
- **Known Linux test caveat:** when `XDG_DATA_HOME` is explicitly set in the environment, `tests/test_adapter.py` (`test_real_mode_setup_isolates_all_state_roots`, line 813) fails. Unsetting `XDG_DATA_HOME` (as CI does) passes all adapter checks; this non-blocking issue is tracked for a future update.

### User Data and Shared Core State

| OS | App data (settings, cache, logs) | Core device state (`bindings`, `baselines`, `recovery`, `device.lock`) |
| --- | --- | --- |
| macOS | `~/Library/Application Support/CarrierSelector/` | `~/Library/Application Support/CarrierSelector/` |
| Linux | `$XDG_DATA_HOME/CarrierSelector/` (default `~/.local/share/CarrierSelector/`) | `$XDG_STATE_HOME/CarrierSelector/` (default `~/.local/state/CarrierSelector/`) |
| Windows | `%LOCALAPPDATA%\CarrierSelector\` | `%LOCALAPPDATA%\CarrierSelector\` |

Do not run concurrent real-device writes against the same iPhone from two CarrierSelector UIs at the same time.

## Repository Layout

- `ui/CarrierSelector.Avalonia/` — C# / .NET 10 / Avalonia 12.2.1 desktop shell (`osx-arm64`, `osx-x64`, `linux-x64`, `linux-arm64`, `win-x64`, `win-arm64`).
- `engine/bridge/` — JSON stdio adapter (`adapter.py`), localization engine (`i18n.py`), and runtime localization data (`ru_recommendations.py`).
- `engine/locales/{en,ru}.json` — shared UI and adapter dictionaries loaded by both C# and Python.
- `engine/core/` — frozen CarrierSelector core (`CarrierSelector-7.1.1-SHA256.txt`, `CarrierSelector-7.1.1-PROVENANCE.json`, 397 verified inputs).
- `engine/requirements-avalonia-*.lock` — pinned Python wheel inventories for all 6 targets.
- `scripts/` — build, runtime preparation, notice generation, deterministic archive, and VM CI helpers (`build-app.sh`, `build-app.py`, `make-source-archive.py`, `run-vm-ci.sh`).
- `tests/` — adapter, localization matrix, bridge, and reboot/downgrade regression tests.
- `release-notes/` — bilingual release notes ([v7.1.1.en.md](release-notes/v7.1.1.en.md), [v7.1.1.md](release-notes/v7.1.1.md)).
- `docs/` — license texts, [THIRD_PARTY_NOTICES.md](docs/THIRD_PARTY_NOTICES.md), [LZFSE-WIN-ARM64.md](docs/LZFSE-WIN-ARM64.md), and per-platform `docs/user/README-*.txt`.
- `.github/workflows/avalonia-ci.yml` — cross-platform GitHub Actions CI matrix.

## Build and Tests

### Build packages

```bash
scripts/build-app.sh osx-arm64   # macOS Apple Silicon DMG
scripts/build-app.sh osx-x64     # macOS Intel DMG
scripts/build-app.sh linux-x64   # Linux x64 ZIP
scripts/build-app.sh linux-arm64 # Linux ARM64 ZIP
scripts/build-app.sh win-x64     # Windows x64 ZIP
scripts/build-app.sh win-arm64   # Windows ARM64 ZIP
```

Build only the desktop shell with .NET 10 SDK:

```bash
dotnet build ui/CarrierSelector.Avalonia/CarrierSelector.Avalonia.csproj -c Release -nologo
```

### Run checks locally

```bash
# Frozen core integrity and provenance (397 inputs)
python3 engine/core/.github/scripts/verify_tree.py

# Core test discovery
(cd engine/core && python3 -m tools.check_test_discovery tests)

# Locale schema, placeholder parity, and English purity
python3 -c 'import sys; sys.path.insert(0, "engine/bridge"); import i18n; errs = i18n.validate_locales(); assert errs == [], errs; print("locales OK")'

# Bridge / adapter / i18n / reboot regression tests
env -u XDG_DATA_HOME python3 -m unittest \
  tests/test_adapter.py \
  tests/test_log_i18n_matrix.py \
  tests/test_reboot_and_downgrade_regressions.py \
  tests/test_v56_with_ru_data.py -q
```

For headless virtual-bench verification:

```bash
./CarrierSelector.Avalonia --self-test --lang en
./CarrierSelector.Avalonia --self-test --lang ru
./CarrierSelector.Avalonia --self-test --test-scenario ota22h352 --lang en
```

Automated CI runs across `ubuntu-22.04`, `macos-15`, and `windows-2022` on Python 3.13/3.14 and .NET 10 via [.github/workflows/avalonia-ci.yml](.github/workflows/avalonia-ci.yml). Local VM CI helper: [scripts/run-vm-ci.sh](scripts/run-vm-ci.sh).

## License and Third-Party Notices

- Core project license: [engine/core/ORIGINAL-LICENSE](engine/core/ORIGINAL-LICENSE) (MIT License)
- Third-party notices: [docs/THIRD_PARTY_NOTICES.md](docs/THIRD_PARTY_NOTICES.md) and [engine/core/ORIGINAL-THIRD_PARTY_NOTICES.md](engine/core/ORIGINAL-THIRD_PARTY_NOTICES.md)
- Windows ARM64 `lzfse` build notes: [docs/LZFSE-WIN-ARM64.md](docs/LZFSE-WIN-ARM64.md)
- Bundled Python dependencies include GPL-3.0-or-later and LGPL-3.0-or-later components; complete corresponding source, locks, and license texts ship with `CarrierSelector-7.1.1-source.zip`.
