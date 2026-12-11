# CarrierSelector 7.0 GUI RC3 — core audit

Date: 2026-12-08  
Mode: read-only source audit. No source changes, no physical iPhone, no build or publication.
Baseline: `AUDIT-CHECKPOINT-2026-12-08.md`; RC3 original manifests verified before GUI work.

## Evidence status

- Source: `carrier_app.py`, `carrier_cdn/`, and the `tools/` modules imported by the core.
- Comparison baseline: `03-исходники/CarrierSelector-6.5.1/carrier_app.py` (6.5.2 source).
- Static checks executed without device access: `require_supported_ios` and
  `check_state` with deliberately mismatched fake identity data.
- The 133-test RC3 suite covers the GUI adapter and presentation; there is no
  separate core regression suite in RC3. No real USB/CDN/iPhone test was run.
- Independent Codex review is recorded at the end of this report.

## P0–P3 confirmed defect registry

### P1 (F03) — minimum iOS gate removed

**Evidence:** In RC3 `require_supported_ios()` is a no-op
(`carrier_app.py:3093-3100`). 6.5.2 had `MIN_SUPPORTED_IOS = (26, 6)` and
rejected older versions (`carrier_app-6.5.2.py:2966-2977`). RC3 has no
`MIN_SUPPORTED_IOS` symbol. `Engine.bind` (`gui_backend.py:366`) and
`Engine.reset` (`gui_backend.py:399`) do not call a version gate; core
`install_interactive` calls the no-op.

**Reproduction:** `require_supported_ios({'version': '18.3'})`,
`26.5`, `27.2.1`, `27.4 beta`, and `27.4 RC` all returned normally (allowed).

**Impact:** the GUI and core can begin a write on iOS 18.x, iOS 26.0–26.5,
or beta/RC builds that 6.5.2 explicitly rejected. Package selection and
installation are not separated. This is a release-blocking compatibility
regression and a P1 write-safety issue.

**Required decision:** restore an explicit install gate at the minimum
verified version (6.5.2 baseline: 26.6), with a separate read/download-only
path for unsupported, beta, and RC builds.

### P1 (F01/F06) — exact build/identity is not revalidated after confirmation or OTA

**Evidence:** `check_state()` (`tools/install_prepared_pair.py:192-197`)
validates only the SIM selector hash and that the active bundle identifier
starts with `com.apple.`. `_state_matches_manifest()`
(`carrier_app.py:2550-2555`) delegates to it. `execute_plan()`
(`carrier_app.py:2616-2637`) re-reads the phone but compares only the UDID
before using `_state_matches_manifest`; it does not compare ProductType,
HardwareModel, ProductVersion, or BuildVersion with the plan. `execute_reset()`
(`carrier_app.py:3579` onward) similarly locates lines by selector digest only.
`profiles_for()` (`carrier_app.py:704-725`) selects static rows by iOS release,
not by exact BuildVersion; top-level `target_build` is unused by the core
selection path.

**Reproduction:** `check_state()` accepted a fake state whose ProductType,
HardwareModel, ProductVersion, and BuildVersion were all deliberately different
from the manifest. Codex independently reached the reset send path after a
simulated OTA to build `24B999`.

**Impact:** an OTA build change with the same UDID, or a build change between
the confirmation and the final fresh read, can send a package prepared for the
old build. The model/board gate may still pass because it only checks the
board. Reset can likewise use a donor selected for the old iOS. This affects
the OTA scenario in the request and is P1.

**Required decision:** bind the prepared plan to the exact
ProductType/HardwareModel/ProductVersion/BuildVersion and revalidate all four
in the final fresh read before every send and reset. Static fallback packages
must not be used for a different build without an explicit compatibility
decision.

### P1 (F02) — single eSIM line can be attributed to a non-matching identity

**Evidence:** `read_states()` (`tools/read_phone_carrier_state.py:159-197`)
handles a single active `kTwo` row (typical for an eSIM-only phone) by trying
the root and `2`-suffixed identifier sets. The comment says that if neither
set matches the row's MCC/MNC, the line must be unusable. The implementation
instead does `options = matching or candidates` (`:187`); when `matching` is
empty it still selects the non-matching candidate and sets
`identity_conflict = False`. The resulting line has usable IMSI/ICCID and can
be packaged for the wrong eSIM.

**Reproduction:** Codex's fake-device probe obtained a root IMSI belonging to
`310260` while the row was `25001`, with `conflict=False` and `valid_line=True`.

**Impact:** a package may be prepared for the wrong SIM selector on a single
eSIM-only line. This is a release-blocking identity/write-safety defect (P1).
The line must be marked unusable/conflicted when no candidate matches the
reported PLMN.

### P2 (F05) — unpaired override binaries are outside signature coverage

`read_bundle()` (`tools/build_selector_ipcc.py:86-130`) requires a paired
`signatures/overrides_*.plist` only for `overrides_*.plist` payloads.
`verify_apple_signatures()` (`:182-260`) skips an unpaired non-plist override
instead of rejecting it, and `build_one()` packages every file in the bundle.
A probe injecting `overrides_D83.der.pri` left all signature digest inputs
unchanged. The extra binary is therefore not authenticated by the Apple
signature while still being installable. Genuine bundles may contain such
auxiliary files, so the correction needs a reviewed allowlist/content digest,
not a blanket rejection.

### P2 (F08) — same carrier version with changed content is invisible

**Evidence:** `_is_active()` (`carrier_app.py:2430-2436`) and
`already_active()` (`carrier_app.py:2995-3010`) compare only bundle identifier
and version. Binding records store identifier/version
(`_identity()` around `carrier_app.py:1689`); they do not store a package
content digest or build-specific content identity. The dynamic index carries
file names but no content digest in `index.make_profile`.

**Impact:** a new iOS build that ships the same CFBundleVersion but different
carrier-bundle content is treated as already active and cannot be offered as an
update. The current code also cannot prove that the installed content differs
from a candidate. A future update feature must compare package content digests
or explicit index/build metadata, and must fail closed when the installed
content cannot be established.

### P2 (F07) — a local baseline write failure leaves a permanent pending binding

`execute_plan()` publishes the required `BINDING_PENDING` records before the
send, then calls `remember_baseline()` (`carrier_app.py:2750-2755`) without a
rollback path. Codex reproduced an `ENOSPC`-equivalent failure there: no byte
was sent, but the pending binding remained and the next install is blocked by
`refuse_unresolved_attempt`. The operation is safe for the phone but not
recoverable automatically; the user must reset or repair local state.

### P2 (F08) — no "Обновить привязки" implementation

No core/GUI function or state machine exists for detecting the actual current
binding per SIM and offering a compatible package for the installed build.
The current paths are install (`build_plan`/`execute_plan`), restore, and
RESET only. This is a missing requested capability, not an accidental
regression; no history or selection should be introduced to implement it.

### P2 (F12) — legacy TUI cache clear follows a symlinked cache root

`cache_management_interactive()` (`carrier_app.py:3895-3905`) obtains
`cdn_cache_root()`, checks `root.is_dir()` and iterates `root.iterdir()`;
it does not reject a symlink root or symlink ancestors. A root that is a
symlink is followed, and its target children can be unlinked or removed with
`shutil.rmtree`. The GUI adapter has explicit symlink/path checks
(`Engine.clear_cache`, `gui_backend.py:518-539`), but the legacy TUI path does
not. Codex reproduced this as a spy-only test. This is a destructive path
safety defect (P1), even though the default cache path is normally private.

### P3 (F13) — legacy core TUI cache/download still require an attached iPhone

`cache_management_interactive()` (`carrier_app.py:3873`) and
`download_all_interactive()` (`carrier_app.py:3914`) call `read_states()` first.
The GUI adapter paths work without a phone (`Engine.cache_inventory`,
`Engine.delete_cache_set`, `Engine.clear_cache`, `Engine.download`), but the
legacy core commands remain device-bound. This is an inconsistency with the
no-iPhone requirement for package management.

### P3 (F14) — catalog audit aborts on missing full roots

`audit_catalog()` (`carrier_app.py:2970`) calls `catalog_profiles()` and raises
when a declared full root is absent, before it can audit the available donor
bundles. In the lean RC3 copy, 27 full roots are declared and 0 full root
directories are present (Codex `CATALOG_COPY`), so the audit cannot complete
on its own advertised catalog. This is a verification/completeness defect, not
a write-safety defect.

### P2 (F11) — damaged verified cache blocks an online repair

`BundleCache.get()` raises `IntegrityError` for a damaged file/hash/signature.
`DynamicProvider.materialize()` only catches `OfflineCacheMiss`
(`carrier_cdn/provider.py:137-164`); an `IntegrityError` propagates instead of
fetching a fresh signed copy. Codex confirmed that a damaged downloaded bundle
blocks materialization. This is a recoverability defect: the cache is safe but
cannot self-heal without manual deletion.

### P3 (F14) — embedded full catalog is incomplete

The lean RC3 bundle declares 27 full catalog roots but ships 0 full root
directories; only 27 curated donor bundles are present
(`CATALOG_COPY` probe). `_all_profile_sources()` silently skips missing roots.
Dynamic indexes therefore provide most catalog completeness, and offline use
is limited to curated donors. This is an intentional lean-build tradeoff, but
it must be surfaced as a capability limitation, not mistaken for a complete
offline catalog.

### P2 (F09) — lost user-facing restore route

`run_menu()` (`carrier_app.py:4005`) sends menu item 7 to cache management,
while RESET messages still advise using item 7 and `restore_interactive` /
`Engine.restore` exist. The previous recovery route is no longer reachable by
the documented menu path. This is a functional regression/inconsistency (F09),
not a write-safety defect.

### P2 (F10) — network errors are classified as integrity failures

`request_json()` (`carrier_cdn/http.py:66`) converts DNS/connection
`URLError` into `IntegrityError`; `integration.dynamic_profiles`
(`carrier_cdn/integration.py:41`) then refuses the embedded fallback. A
metadata-service outage can therefore block otherwise available fallback data.
This is a recoverability/network-classification defect (F10), not a signature
bypass.

### P2 (F04) — beta/RC discovery is not gated

`Discovery._channel()` (`carrier_cdn/discovery.py:32-39`) recognizes beta and
RC records. Dynamic discovery can expose them, but there is no separate
verification/installation policy. Combined with the missing minimum gate, a
beta/RC package can enter the install path even though no physical installation
evidence exists.

### P3 (F15) — failed dynamic fetch leaves temporary directories

`fetch_bundle()` (`carrier_cdn/ipsw.py:564` onward) creates a
`tempfile.mkdtemp(prefix="cs-cdn-")` per URL attempt and only removes it on the
successful return path through `DynamicProvider.materialize`. A failure during
`extract_bundle()` leaves the `cs-cdn-*` directory behind. This is a local
resource leak, not a write-safety defect.

### P3 — duplicate serial check in reset polling

`wait_for_reset()` contains the same
`if serials and str(overview.get("udid", "")) not in serials: continue` check
twice. It is harmless but should be removed during any future correction.

### P3 — stale build documentation

`README-BUILD.md` still states 60 tests and RC2-era status while RC3 has 133
tests. This is documentation debt; no runtime behavior is affected.

**P0:** no confirmed P0 defect in the read-only audit. The two P1 findings are
the release gates.

## Verified protective mechanisms

The audit confirmed these are present in the current source:

- exact ProductType and HardwareModel gates for package suitability
  (`require_suitable`, `bundle_path` path checks);
- Apple P-384 signature verification before packaging and after cache reads;
- no symlink/path traversal in package, cache and state paths;
- per-SIM selector digest, duplicate-selector rejection and ambiguous eSIM
  handling;
- cross-process device lock, one-shot install marker, binding pending/bound
  records and no blind retry after ambiguous sends;
- one reboot, post-reboot verification, and explicit confirmation paths;
- state directory mode 0700 and scrubbed logs;
- dynamic cache validates file hashes and Apple signatures on every read.

## iOS compatibility matrix

This matrix distinguishes **package availability** from **installation
policy**. "Code allows" is not a physical-device certification.

| iOS | Static catalog / donors | Dynamic exact index | Package download | Install path / evidence |
|---|---|---|---|---|
| 18.0–18.2 | No static root; some 18.3 donors are newer and filtered | Possible if AppleDB has the exact build | Possible in principle; no device test | RC3 allows (P1); 6.5.2 blocked (<26.6); unsupported/unverified |
| 18.3 | Some static donors marked `ios: 18.3` (e.g. Telia 62) | Possible | Possible | RC3 allows (P1); 6.5.2 blocked; no physical evidence |
| 26.0–26.5 | No static root; some 26.3 donors; 26.6 root is newer | Possible | Possible | RC3 allows (P1); 6.5.2 blocked (<26.6); unverified |
| 26.6 | `ios2662-*` roots | Possible | Possible | 6.5.2 minimum; RC3 path allows; core tests absent |
| 27.0 | `full-*` roots | Possible | Possible | Code allows; exact build not enforced |
| 27.2.1 / 24B156 | `ios2721-*`, catalog target build 24B156 | Possible | Possible | Source comment/test reference; no physical audit |
| 27.3+ | Static 27.2 fallback; no exact static root | Possible if index exists | Possible | Code allows; exact-build gap (P1) |
| Beta / RC | Dynamic records only unless static version matches | Possible | Possible | No policy gate; installation unverified; should be read/download-only until explicitly supported |

**Minimum supported version:** 6.5.2 enforced 26.6. RC3 has no effective
minimum. The safe target for this release is therefore 26.6+, with exact-build
verification added before installation. iOS 18.x and 26.0–26.5 must be treated
as read/download-only until separately verified. Beta/RC must not be silently
promoted to supported writes.

## "Обновить привязки" — technical plan

No history of selected profiles or prior iOS versions is to be stored. The
feature must use only the actual connected iPhone and live package metadata.

1. Read the live state with `read_states()`: ProductType, HardwareModel,
   ProductVersion, BuildVersion and each SIM's current bundle identifier and
   version. This is the only source of truth.
2. Determine whether each line currently has a user package. A built-in profile
   has no update candidate; do not replace the operator automatically.
3. For each bound line, request the dynamic index for the exact current
   `product + hardware + build + version`. Validate the index identity and
   Apple signatures. Do not use a static fallback for a different build.
4. Find candidates with the **same carrier identifier** only. Never switch to
   another operator automatically. Select only packages with exact board
   compatibility.
5. Compare candidate version and content. A same CFBundleVersion is not enough:
   compare the package/manifest content digest and build metadata. If the
   installed content digest cannot be established from the phone, do not claim
   an update; show that content equality is unverified and require explicit
   confirmation before any optional replacement.
6. Prepare rollback/baseline for the new build, run the existing binding,
   downgrade, signature, path and device checks, and show a confirmation with:
   current build/profile, candidate build/profile, each affected SIM and the
   proposed content change.
7. Execute one confirmed plan with the existing `execute_plan`, one reboot and
   post-reboot verification. Never resend after an ambiguous result.
8. If iOS is below the verified minimum, beta/RC, or the exact index/package is
   unavailable, offer read/download only and block writes. No automatic
   operator substitution or history-based fallback.
9. The same-version/content-changed case is supported only when the candidate's
   content digest differs from a provable current-package digest; otherwise it
   remains an unverified candidate requiring confirmation, not an automatic
   update.

## 6.5.2 comparison

The RC3 core retains the 6.5.2 function set (`recover_private_state_baseline`,
package preparation, binding/rollback records, one-shot install, reset
evidence, signature and path checks). RC3 adds dynamic CDN/index/cache and GUI
adapter paths. The confirmed regression is the removal of the 6.5.2
`MIN_SUPPORTED_IOS` install gate. No other 6.5.2 core function was removed by
name; the exact-build and OTA gaps are design gaps that also affect the new
dynamic path.

## Limits

- No physical iPhone was read or written during this audit.
- No real Apple CDN/IPSW request was made.
- No build, notarization, release, tag, push or publication was performed.
- No core-specific unit suite exists in RC3; the 133 tests cover the GUI
  adapter/presentation and do not replace physical-device or CDN validation.
- Beta/RC and iOS 18.x/26.x physical behavior remains unverified.

## Independent Codex review

Final independent Codex result: **P0 not found; three P1 confirmed (F01 exact
build, F02 eSIM identity, F03 minimum iOS), plus F04–F12 P2 and F13–F15 P3.**
F01/F07 are pre-existing in 6.5.2; F03/F09 and the CDN/lean-path findings are
new RC3 changes. Codex confirmed the findings in memory with file/network
side effects stubbed; real ECDSA and the full suite were not run in its
environment. No files were changed by Codex.

The consolidated registry is F01–F15; the detailed sections above use the same
evidence. P0 remains none. The three P1 findings block calling the installation
path security-audited or release-ready. The OTA plan below uses only live
connected-device data: no selected-profile history or prior-iOS history is to
be stored.

