# CarrierSelector 7.0 RC3 — final audit checkpoint

Date: 2026-12-09  
Mode: no physical iPhone, no real CDN, no final build/push/publication.

## 1. iOS policy

The declared minimum for **read, fetch, INSTALL, UPDATE, ROLLBACK and RESET** is
iOS **18.0**. There is no upper bound. The old 26.6 gate and source-build
restrictions have been removed from the active policy.

Stable, Developer Beta, Public Beta, RC and RC2 use the same technical checks:
target ProductType/HardwareModel/ProductVersion/BuildVersion, SIM/eSIM identity,
exact package provenance, Apple signatures, board compatibility, semantic
settings and recovery availability. Channel/channel text alone is not a block.

Package source build is not compared with the target iPhone build. Historical
compatible signed donor packages remain supported. iOS version is not a failure
reason by itself; the concrete operation must pass its technical gates.

| iOS | Read/fetch | INSTALL/UPDATE/RESET/ROLLBACK |
|---|---|---|
| < 18.0 | not declared supported | blocked by declared minimum |
| 18.0+ Stable | yes | technical checks; actual physical matrix tracked separately |
| 18.0+ Developer/Public Beta | yes | same technical checks; Beta warning |
| 18.0+ RC/RC2 | yes | same technical checks |
| Future stable/RC/RC2/Beta | yes, when index/package exists | same technical checks; never assumed without evidence |

Physical validation remains a separate claim: no iOS version was written in this
audit. The declared support matrix is not a physical certification.

## 2. UPDATE and ROLLBACK

- UPDATE reads actual connected SIM/eSIM bindings; no selected-profile or
  previous-iOS history is stored.
- Old and new packages may come from verified cache, embedded catalog or exact
  official dynamic source. Missing local cache is not a hard requirement when a
  unique verified source is available; ambiguous old identity blocks.
- New candidate must be the same operator and board-compatible. No automatic
  operator replacement; built-in iOS profiles are not updated.
- Full effective `carrier.plist` plus every matching hardware override is
  compared. Critical regression/removal, unknown functional roots, ambiguity or
  inability to compare block with no override.
- Same-version different content is detected and uses an explicit content-update
  path. Its final content cannot be read back from iOS, so it is never reported
  as a confirmed functional success.
- Before UPDATE, the exact current bundle is stored in
  `state_root()/recovery/<selector>/bundle` outside the package cache; an
  existing different recovery slot blocks. The original baseline is preserved.
- UPDATE is planned only when baseline and recovery availability allow a safe
  rollback; otherwise it is blocked before the first write.
- ROLLBACK is independent and confirmed: RESET the affected SIM(s), then install
  the exact saved recovery bundle. Downgrade guard stays active. If baseline or
  recovery is unavailable, rollback is blocked.
- INSTALL, UPDATE, ROLLBACK and RESET are independent UI actions with concrete
  changes/blockers, embedded panels, independent SIM control and operation
  states. Existing GUI design is retained.

## 3. Other fixes

- F01–F06/F12: exact identity, eSIM conflict, signature coverage, static/catalog
  provenance policy, write gates and cache path safety.
- F07: transactional recovery of pending bindings before send.
- F09: menu 7 = baseline restore, menu 9 = cache.
- F10: network vs integrity errors and cached metadata fallback.
- F11: damaged cache invalidates/refetches; offline fails closed.
- F13: no-device cache clear and targeted download.
- F14: lean-catalog audit warns and audits available donors.
- F15: failed extraction removes temporary directories.

## 4. Tests and legacy coverage

Full command:

```text
PYTHONDONTWRITEBYTECODE=1 python -m unittest -q \
  test_gui_backend test_device_art test_fetch_device_art test_gui_window \
  test_rc2_regressions test_gui_polish test_core_audit \
  test_legacy_crypto test_legacy_fake_phone
Ran 164 tests ... OK
```

- 25 core tests in `test_core_audit.py`: iOS capabilities/gates, identity,
  eSIM, signatures, cache/network, semantics, transactional recovery, F13/F14.
- Original 6.5.2 `fake_phone.py` copied under `legacy_fixtures/` with a smoke
  test; original D5 valid/tampered ECDSA fixtures and tests copied and passing.
- Legacy ARM consolidation, release pipeline, launcher, packaging and
  Windows-runtime tests target the old CLI/release layout and are not applicable
  to the RC3 GUI/core architecture. Their applicable core scenarios are covered
  by the new core suite; this exclusion is explicit, not silently skipped.

## 4a. GUI performance

The visible built app was instrumented with `--profile-ui`. The measured
bottleneck was Tk 9 nine-slice redraw of rounded page panels (1.3–2.7 s).
Native panel backgrounds with small corner tiles, native navigation with
corner tiles, batched log rendering, cached device art and adaptive idle
draining reduced loaded-tab switching to 12–80 ms. The worker-thread Tk
status write was moved to the event queue. Details and before/after numbers:
`build-output/Darwin-arm64/PERFORMANCE-REPORT-2026-12-09.md`.

## 5. Independent Codex

Final reviews for F01–F12, F13–F15, iOS policy and F08 returned no confirmed
blocking/major findings after correction rounds. Codex used stubbed USB/network/
filesystem effects; real ECDSA and physical-device behavior remain outside its
sandbox.

## 6. Checksums

- `carrier_app.py` — `cc6fb61ba27b70f585c8a0dd5d6848f77a7ef9c6c5c18e9bff6f4d46e9fc743b`
- `gui_backend.py` — `112b85c5bf6cb0cc121cee82cc2a06540c161929d8c0110a3e17c4d89d12e203`
- `gui_app.py` — `913010302b2622fba6e7bd1e216c2f7b739a830a3657d2a85c8605bb2962e4d9`
- `gui_polish.py` — `49868239c603e2d7327510a1ddb92f8dbac10671d1f0881386d6f95ec154d768`
- `carrier_cdn/cache.py` — `8a1a30f165d740b9607d1cc9c08b7ae32d57108a19da7b8eb591cd2d15477cab`
- `carrier_cdn/provider.py` — `c97de7abba04124edf0ba5cec3708bce1b92bcc14e41e1f61759c09c795279b4`
- `carrier_cdn/errors.py` — `b293f08832cd6b9d4a1bdc4afc252646c74adb2fe3c1d98fb58d84fdad8dfded`
- `carrier_cdn/http.py` — `b937233129087c388eb83f64ff6c3c7219190481f2dc88a5702be2f0af912d94`
- `carrier_cdn/discovery.py` — `68fdf3df88c2bd17dc85ed0abac15874cb9f101b35053b2db1ee12a140a5c83f`
- `carrier_cdn/index.py` — `2dd8550b3ca16415fdaa3f24cd3b6cf8750fa2bd1d7267dc5515165d6ad2dfe9`
- `carrier_cdn/ipsw.py` — `1b01a525f672a39e973ab5255ef82acb5ebf6c881895ce70746f3b1e6630ac1c`
- `carrier_semantics.py` — `93d5685876ee78b3687b625add915f18e0b76dda24ec35abe08c26bfb7c5632d`
- `tools/read_phone_carrier_state.py` — `04cd1bca8c65958101a46002a373b83c54c44ec21738e1a762623da0cf64e2a3`
- `tools/build_selector_ipcc.py` — `575a21e76a059faee4f1ddae618cf0fe2b4a3864e8fdf3951decd7dafa6a0aa8`
- `tools/install_prepared_pair.py` — `55cc77a85a510deccc88cb8141a64cd3d85b13a00b10dc17df67821cedd2446b`
- `test_core_audit.py` — `1020b9c3ab8c42cd51b82eb9312a2e98a80fa6cfa2d5b53f890745f409bd023e`
- `test_gui_polish.py` — `70ce7c88db9d1154996f444213aec07d09b53f850ea3ae32811b753ea6b830a4`
- `test_legacy_crypto.py` — `fec2c28e8b2c636a861546c49f1e8dd90d70d7e59cb2ff88b161c1fc5a378dcc`
- `test_legacy_fake_phone.py` — `05bc8296b58b3899ce7e13436df3e31c593daed37f903e7ac5db41174042e678`
- `README-BUILD.md` — `89fa097bdba17ba926091388d4130062fb29e50489769e5f25df092ec167ed67`

Core tree SHA-256:
`01a50483c6d32851d90dfff9946dddadb4fd900e36b08732aab467ebdc5dcfbb`

## 7. Physical test plan

1. iOS 18.0/18.3 read/fetch and read-only catalog; then INSTALL/RESET on a lab device.
2. iOS 26.3/26.6, 27.x stable install and UPDATE; source donor and dynamic
   exact-build candidates separately.
3. Developer/Public Beta and RC/RC2 with technical checks; Beta warning.
4. Two SIM/eSIM: UPDATE one, leave the other untouched.
5. Same-version changed content: verify unconfirmed outcome handling.
6. UPDATE → ROLLBACK via RESET + exact recovery; baseline preservation.
7. USB loss, partial execution, damaged cache and ambiguous old-package identity.
8. Confirm no operator substitution and no built-in-profile update.

No physical execution is authorized by this checkpoint.
