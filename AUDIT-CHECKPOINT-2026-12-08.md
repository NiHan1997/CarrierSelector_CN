# CarrierSelector 7.0 GUI RC3 — checkpoint for core audit

Date: 2026-12-08  
Source: `/Users/yuri.leontiev/Documents/Projects/CarrierSelector/7.0-GUI-RC3`  
Scope: GUI operation-state presentation and GUI/backend adapter only.

## Baseline

The authoritative source is RC3 extracted from
`~/Desktop/CarrierSelector-7.0-Audit.zip`. The original archive checksums
(`RC3-SHA256.txt`, `AUDIT-SHA256.txt`) were verified before any edits.

The original archive manifests remain the baseline for the untouched core.
They are not a manifest of the modified GUI working tree.

## Core integrity

The following core files are byte-identical to the original RC3 archive:

- `carrier_app.py` — SHA-256 `d641a721a93f5f00d4696057ea9403396ca25cfcb7129df52d21a6506c834977`
- `carrier_cdn/` tree — SHA-256 `fb69d7056a37fac4eb46cf3fcdb5f671c8d8419ccfa69d4a1f85beb29d50aeab`

No core or security checks were changed.

## Changed GUI/test files

- `gui_app.py` — `3558c54071d61d29b4e778d104424d295ccea6f19cc9cc09a08b503ced90debd`
- `gui_polish.py` — `ca538402103feb71ac9cbc3e7be50ec557c3511eae53af4e797e846976be324d`
- `gui_backend.py` — `415e31f6f1444cdcef204b6591b70a09ffbb6dcbc0a2a7dbbade3e1b87f1dedc`
- `test_gui_polish.py` — `e5b9a3ffd62edf783ee9e73999e8945515fcff49033ab09b4bd9922295cde3aa`
- `test_rc2_regressions.py` — `a3a3b57492823f2cc3fa262d96e004de5e564d4f3d2c84997536dbe5beef3f21`

## Verification

Command:

```bash
PYTHONDONTWRITEBYTECODE=1 python -m unittest -q \
  test_gui_backend test_device_art test_fetch_device_art \
  test_gui_window test_rc2_regressions test_gui_polish
```

Result: **133 tests PASS** on macOS ARM64, Python 3.14 / Tk 9.

GUI screenshots: `audit-screenshots-operation-states-v5-all.zip`
(SHA-256 `3f3116be0c246d4206ee14b9ff27a649a5fc6ee170ae046f65f76e5a5e28bdd1`),
with dark/light archives alongside. Screenshots use a fake device; no iPhone was changed.

## Six Codex findings and fixes

1. **Cache confirmation/autoload race** — returning to the cache page could refresh before `reply`, making `start()` busy and preventing delete/clear. Fixed by releasing the caller before restoring the cache page; regression test `test_cache_confirmation_starts_operation_before_autoload`.
2. **RESET details selected every SIM** — a `BooleanVar` object was tested instead of its value. Fixed with `.get()`; regression test `test_confirmation_details_show_device_sim_and_change` asserts only the selected SIM.
3. **Download canceled when no iPhone was connected** — USB polling canceled every pending confirmation. Fixed with a device-requirement flag; only install/RESET require a device. Regression test `test_download_confirmation_survives_no_phone`.
4. **No-phone poll overwrote final global status** — fixed to preserve `success`/`error`/`cancelled`; regression test `test_no_phone_keeps_final_global_status`.
5. **Code-2 failure had a generic reason** — adapter now includes the concrete transcript reason; regression test `test_code_two_reason_is_specific`.
6. **Later device-read error overwrote a successful install/RESET result** — fixed to preserve the saved result and colors for all three final states; regression test `test_later_read_error_keeps_previous_operation_result`.

Additional finding from the follow-up review:

7. **«Текущие профили» kept stale text after a successful write** — `clear_view()` now clears the Text and `set_view()` rewrites it from the refreshed view; regression test `test_success_invalidates_stale_profiles_and_refresh_shows_new` checks old text is removed and fresh profiles appear.

## Remaining user checks

- Successful write clears stale profiles; after refresh both SIM cards show the actual new profiles. Covered by `test_success_invalidates_stale_profiles_and_refresh_shows_new`; success screenshots now show the refreshed Telia_dk profiles.
- Download, single-set deletion and full cache clear work without an iPhone. Covered by `test_download_without_iphone`, `test_cache_clear_without_iphone`, and cache-page tests; the cache page now explains both deletion scopes.

## Final independent review

Codex review of the six fixes: **no confirmed blocking/major findings**.  
The follow-up review found the stale «Текущие профили» page; it was fixed.  
Final focused Codex review: **no confirmed blocking/major findings**; 13 focused in-memory scenarios passed, with no regression of the six prior fixes.

## Limits

- No physical iPhone was modified.
- No release build, notarization, tag, push, GitHub release or 4PDA publication was performed.
- Screenshots are UI evidence from a fake device, not device-operation proof.
- The next core audit should target `carrier_app.py` and `carrier_cdn/` against the unchanged baseline hashes above.
