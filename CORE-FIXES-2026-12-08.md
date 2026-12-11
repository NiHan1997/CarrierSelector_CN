# CarrierSelector 7.0 RC3 — core fix report F01–F06/F12

Date: 2026-12-08  
Scope: security/correctness fixes only. No physical iPhone, network, build or publication.

## Fixed findings

- **F01/F06 exact identity/build:** every write path now rechecks UDID,
  ProductType, HardwareModel, ProductVersion, BuildVersion and SIM selector
  immediately before transfer; manifests must contain `target`/`prepared_from`;
  product/hardware family lists are supported. Static profiles require the
  catalog target build and an exact static provenance marker; dynamic profiles
  retain exact index metadata.
- **F02 eSIM/kTwo ambiguity:** a single line whose candidates do not match its
  MCC/MNC is marked conflicted and unusable; multiple matching identities are
  also rejected.
- **F03:** temporary install floor is iOS **26.6**; read/download paths remain
  separate.
- **F04:** Beta/RC text and dynamic profile channel are rejected for write;
  stable channel is required.
- **F05:** every override file, including modem `der.pri` files, must have a
  matching Apple signature group.
- **F12:** the legacy TUI cache clear refuses symlinked roots/ancestors before
  enumeration or deletion.

The GUI presentation and approved layout were not changed. `gui_backend.py`
only adds the early version gate; the GUI worker still uses the existing core
checks.

## Changed files

- `carrier_app.py`
- `gui_backend.py`
- `carrier_cdn/index.py`
- `carrier_cdn/ipsw.py`
- `tools/read_phone_carrier_state.py`
- `tools/build_selector_ipcc.py`
- `tools/install_prepared_pair.py`
- `test_core_audit.py` (new)

## Core regression suite

`test_core_audit.py` contains 15 offline core tests covering the install gate,
identity/manifest checks, static fallback, eSIM, signature coverage, cache
symlink safety, dynamic channels, and actual `execute_plan` pre-send rejection.

Full command and result:

```text
PYTHONDONTWRITEBYTECODE=1 python -m unittest -q \
  test_gui_backend test_device_art test_fetch_device_art test_gui_window \
  test_rc2_regressions test_gui_polish test_core_audit
Ran 148 tests ... OK
```

## Checksums

- `carrier_app.py` — `f427d6f5e17e329b38144be84bed447f88a642363616a31ff8bfbf7d43dde46b`
- `gui_backend.py` — `bc364e65f8ff7d24ce395babb109f9934bd113a61966730f49ca4d043924387b`
- `carrier_cdn/index.py` — `2dd8550b3ca16415fdaa3f24cd3b6cf8750fa2bd1d7267dc5515165d6ad2dfe9`
- `carrier_cdn/ipsw.py` — `a4d981e5bf150f4fe3c88984ba93967aef0bcbad5b8b2273df2df7475572da39`
- `tools/read_phone_carrier_state.py` — `04cd1bca8c65958101a46002a373b83c54c44ec21738e1a762623da0cf64e2a3`
- `tools/build_selector_ipcc.py` — `575a21e76a059faee4f1ddae618cf0fe2b4a3864e8fdf3951decd7dafa6a0aa8`
- `tools/install_prepared_pair.py` — `1076dc888512a8ad6367a765e1d3b693c44806cdd01686be43fb86e92d393155`
- `test_core_audit.py` — `50f0cfa7a9085ec4167a9f47c5c3070158cfdef7f5ac0c53914e9983b6a1b8e4`

## Independent Codex review

Final Codex verdict: **no blocking/major findings** after the complete-provenance,
standalone/RESTORE, eSIM, signature, static-fallback and cache-symlink fixes.
Prior reviews found two bypasses; both are closed and covered by the final spot-check.

## Limits

- No physical iPhone, USB device, Apple CDN, build, notarization, release or
  publication was used.
- No full ECDSA test was executed by the external reviewer; the local core
  suite uses the shipped signed fixtures and rejects unpaired files before
  cryptographic verification.
- iOS runtime support beyond the temporary 26.6 stable floor is not claimed.
