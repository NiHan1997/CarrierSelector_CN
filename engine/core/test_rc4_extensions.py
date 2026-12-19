"""7.0-only scenarios absent from the 6.5.2 suite: dynamic exact profiles and UPDATE."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import carrier_app
import gui_app
from carrier_cdn import integration
from carrier_semantics import bundle_digest
from legacy_fixtures.fake_phone import Sim
from virtual_iphone_bench import VirtualIPhoneBench

ROOT = Path(__file__).resolve().parent
DEVICE = "iPhone19,2"
BOARD = "V63AP"
HARDWARE = "v63"
BUILD = "24B156"
IOS = "27.2.1"
IDENT = "com.apple.Smartfren_id"
ATT = "com.apple.1and1_de"
BUNDLE = "1and1_de.bundle"


class DynamicExactProfileTests(unittest.TestCase):
    def test_index_profile_with_exact_board_settings_is_offered(self):
        catalog = carrier_app.load_catalog()
        phone = {"product": DEVICE, "hardware": BOARD, "version": IOS, "build": BUILD}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            indexes = root / "indexes"; indexes.mkdir()
            (indexes / f"{DEVICE}_{BUILD}_{HARDWARE}.json").write_text(json.dumps({
                "format": 1, "device": DEVICE, "build": BUILD, "ios": IOS,
                "hardware": HARDWARE, "channel": "stable",
                "profiles": {"Smartfren_id.bundle": {
                    "identifier": IDENT, "version": "73.0",
                    "override_groups": [[HARDWARE]],
                }},
            }))
            env = {
                "CARRIER_CDN_DISABLE": "0", "CARRIER_CDN_OFFLINE": "1",
                "CARRIER_CDN_INDEX_ROOT": str(indexes),
                "CARRIER_CDN_BUNDLE_ROOT": str(root / "bundles"),
                "CARRIER_CDN_CACHE_ROOT": str(root / "cache"),
                "CARRIER_CDN_METADATA_ROOT": str(root / "metadata"),
            }
            with mock.patch.dict(os.environ, env), \
                    mock.patch.object(integration, "_PROVIDER", None):
                family = carrier_app.matching_family(catalog, phone)
                offered = carrier_app.offered_profiles(carrier_app.profiles_for(catalog, family, phone))
                rows = [row for row in offered if row.get("identifier") == IDENT]
                self.assertTrue(rows)
                exact = [row for row in rows if int(row.get("compatibility_score", 0)) >= 400]
                self.assertTrue(exact, "exact V63 profile must be offered")
                self.assertEqual(str(exact[0]["version"]), "73.0")
                self.assertIn(HARDWARE, str(exact[0].get("compatibility", "")).lower())


class RecoveryUnlockTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def locked():
        from pymobiledevice3.exceptions import PasswordRequiredError
        exc = carrier_app.PreTransferConnectionError('service unavailable before transfer')
        exc.__cause__ = PasswordRequiredError('Device is password protected')
        return exc

    async def test_password_refusal_waits_and_rechecks_before_retry(self):
        send=mock.AsyncMock(side_effect=[self.locked(), None])
        recheck=mock.AsyncMock()
        with mock.patch.object(carrier_app,'send_once',send), mock.patch.object(carrier_app,'POLL_INTERVAL',0.001):
            await carrier_app._send_recovery_wait_unlock(b'payload','same-phone',recheck,timeout=1)
        self.assertEqual(send.await_args_list,[mock.call(b'payload',expected_serial='same-phone')]*2)
        recheck.assert_awaited_once()

    async def test_timeout_and_uncertain_transfer_never_retry(self):
        for exc in (self.locked(),carrier_app.InstallResultUnknownError('transfer may have started'),
                    carrier_app.PreTransferConnectionError('other connection error')):
            with self.subTest(error=type(exc).__name__):
                send=mock.AsyncMock(side_effect=exc);recheck=mock.AsyncMock()
                with mock.patch.object(carrier_app,'send_once',send):
                    with self.assertRaises(carrier_app.BuildError):
                        await carrier_app._send_recovery_wait_unlock(b'payload','same-phone',recheck,timeout=0)
                send.assert_awaited_once();recheck.assert_not_awaited()

    async def test_changed_device_or_sim_blocks_retry(self):
        send=mock.AsyncMock(side_effect=self.locked())
        recheck=mock.AsyncMock(side_effect=carrier_app.BuildError('SIM changed'))
        with mock.patch.object(carrier_app,'send_once',send), mock.patch.object(carrier_app,'POLL_INTERVAL',0.001):
            with self.assertRaisesRegex(carrier_app.BuildError,'SIM changed'):
                await carrier_app._send_recovery_wait_unlock(b'payload','same-phone',recheck,timeout=1)
        send.assert_awaited_once();recheck.assert_awaited_once()

    async def test_transient_recheck_error_keeps_waiting(self):
        # A USB read error while the owner unlocks is not a proof failure and
        # must not shorten the 180-second budget. The resend is allowed only
        # after a SUCCESSFUL recheck.
        send=mock.AsyncMock(side_effect=[self.locked(),None])
        calls=[]
        async def recheck():
            calls.append(True)
            if len(calls)==1:raise carrier_app.RecheckUnavailable('usb reconnect')
        with mock.patch.object(carrier_app,'send_once',send), mock.patch.object(carrier_app,'POLL_INTERVAL',0.001):
            await carrier_app._send_recovery_wait_unlock(b'payload','same-phone',recheck,timeout=2)
        self.assertEqual(send.await_count,2);self.assertEqual(len(calls),2)

    async def test_recheck_that_outlives_the_deadline_never_resends(self):
        # A successful recheck finishing after the budget must not authorize a
        # send: the 180-second deadline is absolute.
        send=mock.AsyncMock(side_effect=[self.locked(),AssertionError('must not resend')])
        async def slow_recheck():
            await __import__('asyncio').sleep(1.0)
        started=time.monotonic()
        with mock.patch.object(carrier_app,'send_once',send), mock.patch.object(carrier_app,'POLL_INTERVAL',0.001):
            with self.assertRaises(carrier_app.BuildError):
                await carrier_app._send_recovery_wait_unlock(b'payload','same-phone',slow_recheck,timeout=0.05)
        elapsed=time.monotonic()-started
        self.assertEqual(send.await_count,1)
        # The long recheck is cut at the deadline, not allowed to overrun it.
        self.assertLess(elapsed,0.3)

    async def test_unreachable_recheck_never_resends(self):
        # The phone stays unreadable: the wait must end at the deadline without
        # a second send, because no successful recheck was ever completed.
        send=mock.AsyncMock(side_effect=[self.locked(),AssertionError('must not resend')])
        recheck=mock.AsyncMock(side_effect=carrier_app.RecheckUnavailable('usb outage'))
        with mock.patch.object(carrier_app,'send_once',send), mock.patch.object(carrier_app,'POLL_INTERVAL',0.001):
            with self.assertRaises(carrier_app.BuildError):
                await carrier_app._send_recovery_wait_unlock(b'payload','same-phone',recheck,timeout=0.05)
        self.assertEqual(send.await_count,1)
        self.assertGreaterEqual(recheck.await_count,1)


class SuccessfulUpdateTests(unittest.TestCase):
    """72.0 -> 73.0 for 1&1 DE on iPhone 18, both from Apple-signed bundles."""

    def seed_baseline(self, bench):
        line = bench.engine.read()["lines"][0]
        with bench.engine.callbacks(lambda text: None, lambda prompt, transcript: False):
            carrier_app.remember_baseline(line, allow_current=True)

    def local_release(self, root: Path, ios: str, build: str, version: str,
                      source: Path) -> None:
        indexes = root / "indexes"; indexes.mkdir(exist_ok=True)
        metadata = root / "metadata"; metadata.mkdir(exist_ok=True)
        records_path = metadata / "ios-index.json"
        records = json.loads(records_path.read_text()) if records_path.is_file() else []
        records.append({
            "osStr": "iOS", "version": ios, "build": build, "released": "2020-01-01",
            "sources": [{"type": "ipsw", "deviceMap": [DEVICE], "links": [{
                "url": f"https://updates.cdn-apple.com/{DEVICE}_{ios}_{build}_Restore.ipsw"}]}],
        })
        records_path.write_text(json.dumps(records))
        (indexes / f"{DEVICE}_{build}_{HARDWARE}.json").write_text(json.dumps({
            "format": 1, "device": DEVICE, "build": build, "ios": ios,
            "hardware": HARDWARE, "channel": "stable",
            "profiles": {BUNDLE: {
                "identifier": ATT, "version": version, "override_groups": [[HARDWARE]],
            }},
        }))
        destination = root / "bundles" / DEVICE / build / HARDWARE / BUNDLE
        shutil.copytree(source, destination)

    def test_update_installs_the_next_signed_version_and_commits_recovery(self):
        old = ROOT / "tests" / "fixtures" / "update_pair" / "old.bundle"
        new = ROOT / "tests" / "fixtures" / "update_pair" / "new.bundle"
        if not old.is_dir() or not new.is_dir():
            self.fail("signed UPDATE pair fixtures are missing")
        with tempfile.TemporaryDirectory() as temp, \
                VirtualIPhoneBench(product=DEVICE, hardware=BOARD, ios=IOS, build=BUILD) as bench:
            root = Path(temp)
            self.local_release(root, "27.2", "24B100", "72.0", old)
            self.local_release(root, IOS, BUILD, "73.0", new)
            bench.phone.sims = [Sim("kOne", "262010000000001", "8949010000000000011",
                                    "262", "01", ATT, "72.0", user_active=True)]
            env = {
                "CARRIER_CDN_DISABLE": "0", "CARRIER_CDN_OFFLINE": "1",
                "CARRIER_CDN_INDEX_ROOT": str(root / "indexes"),
                "CARRIER_CDN_BUNDLE_ROOT": str(root / "bundles"),
                "CARRIER_CDN_CACHE_ROOT": str(root / "cache"),
                "CARRIER_CDN_METADATA_ROOT": str(root / "metadata"),
            }
            with mock.patch.dict(os.environ, env), \
                    mock.patch.object(integration, "_PROVIDER", None), \
                    mock.patch.object(integration, "_LAST_ERROR", None):
                bench.refresh_view()
                self.seed_baseline(bench)
                with bench.engine.callbacks(lambda text: None, lambda prompt, transcript: False):
                    plan = bench.engine.update_binding_plan()
                self.assertEqual(plan["blockers"], [], plan)
                self.assertEqual(len(plan["updates"]), 1)
                self.assertEqual(plan["updates"][0]["profile"]["version"], "73.0")
                before = [(sim.slot, sim.bundle, sim.version, sim.user_active) for sim in bench.phone.sims]
                code = bench.engine.update_binding_apply(plan)
                self.assertEqual(code, 0)
                self._write_evidence(old, new, before, bench, plan)
            self.assertEqual(bench.phone.sims[0].version, "73.0")
            self.assertEqual(bench.phone.sims[0].bundle, ATT)
            self.assertEqual(bench.phone.restarts, 1)
            state = bench.engine.read()["lines"][0]
            recovery = carrier_app.load_recovery_bundle(state)
            self.assertIsNotNone(recovery, "confirmed update must promote the pre-update recovery")
            self.assertEqual(recovery["version"], "72.0")

    def test_update_from_fresh_state_records_the_original_baseline(self):
        old = ROOT / "tests" / "fixtures" / "update_pair" / "old.bundle"
        new = ROOT / "tests" / "fixtures" / "update_pair" / "new.bundle"
        if not old.is_dir() or not new.is_dir():
            self.fail("signed UPDATE pair fixtures are missing")
        with tempfile.TemporaryDirectory() as temp, \
                VirtualIPhoneBench(product=DEVICE, hardware=BOARD, ios=IOS, build=BUILD) as bench:
            root = Path(temp)
            self.local_release(root, "27.2", "24B100", "72.0", old)
            self.local_release(root, IOS, BUILD, "73.0", new)
            bench.phone.sims = [Sim("kOne", "262010000000001", "8949010000000000011",
                                    "262", "01", ATT, "72.0", user_active=True)]
            env = {
                "CARRIER_CDN_DISABLE": "0", "CARRIER_CDN_OFFLINE": "1",
                "CARRIER_CDN_INDEX_ROOT": str(root / "indexes"),
                "CARRIER_CDN_BUNDLE_ROOT": str(root / "bundles"),
                "CARRIER_CDN_CACHE_ROOT": str(root / "cache"),
                "CARRIER_CDN_METADATA_ROOT": str(root / "metadata"),
            }
            with mock.patch.dict(os.environ, env), \
                    mock.patch.object(integration, "_PROVIDER", None), \
                    mock.patch.object(integration, "_LAST_ERROR", None):
                bench.refresh_view()
                line = bench.engine.read()["lines"][0]
                self.assertIsNone(carrier_app.load_baseline(line))
                with bench.engine.callbacks(lambda text: None, lambda prompt, transcript: False):
                    plan = bench.engine.update_binding_plan()
                self.assertEqual(plan["blockers"], [], plan)
                self.assertEqual(len(plan["updates"]), 1, plan)
                self.assertEqual(plan["updates"][0]["profile"]["version"], "73.0")
                code = bench.engine.update_binding_apply(plan)
                self.assertEqual(code, 0)
                baseline = carrier_app.load_baseline(bench.engine.read()["lines"][0])
                bench.refresh_view()
                with bench.engine.callbacks(lambda text: None, lambda prompt, transcript: False):
                    rollback = bench.engine.rollback_binding_plan()
                self.assertEqual(rollback["blockers"], [], rollback)
                with bench.engine.callbacks(lambda text: None, lambda prompt, transcript: False):
                    code = bench.engine.rollback_binding_apply(rollback)
                self.assertEqual(code, 0)
            # remember_baseline() raises the recorded original to the running
            # iOS built-in version when that is newer (here 73.0 for 27.2.1).
            self.assertEqual(baseline, {"bundle_identifier": ATT, "bundle_version": "73.0"})
            recovery = carrier_app.load_recovery_bundle(bench.engine.read()["lines"][0])
            self.assertIsNotNone(recovery, "pre-update recovery must be promoted")
            self.assertEqual(recovery["version"], "72.0")
            self.assertEqual(bench.phone.sims[0].version, "72.0")
            self.assertEqual(bench.phone.sims[0].bundle, ATT)

    def _write_evidence(self, old, new, before, bench, plan):
        target = os.environ.get("CS_EVIDENCE")
        if not target:
            return
        from tools.build_selector_ipcc import read_bundle, verify_apple_signatures
        state = bench.engine.read()["lines"][0]
        recovery = carrier_app.load_recovery_bundle(state)
        files_old, info_old = read_bundle(old)
        files_new, info_new = read_bundle(new)
        verify_apple_signatures(files_old)
        verify_apple_signatures(files_new)
        payload = {
            "profile": ATT,
            "old": {"path": str(old), "version": info_old["CFBundleVersion"],
                    "bundle_digest": bundle_digest(old),
                    "carrier_plist_sha256": hashlib.sha256(files_old["carrier.plist"]).hexdigest()
                    if "carrier.plist" in files_old else None,
                    "signature": "Apple P-384 verified"},
            "new": {"path": str(new), "version": info_new["CFBundleVersion"],
                    "bundle_digest": bundle_digest(new),
                    "carrier_plist_sha256": hashlib.sha256(files_new["carrier.plist"]).hexdigest()
                    if "carrier.plist" in files_new else None,
                    "signature": "Apple P-384 verified"},
            "plan": {"blockers": plan.get("blockers"), "updates": len(plan.get("updates", []))},
            "phone_before": before,
            "phone_after": [(sim.slot, sim.bundle, sim.version, sim.user_active)
                            for sim in bench.phone.sims],
            "restarts": bench.phone.restarts,
            "recovery": {key: recovery.get(key) for key in
                         ("identifier", "version", "digest", "selector_sha256")} if recovery else None,
        }
        Path(target).parent.mkdir(parents=True, exist_ok=True)
        Path(target).write_text(json.dumps(payload, ensure_ascii=False, indent=2))

    def test_missing_previous_release_is_reported_not_silently_updated(self):
        old = ROOT / "tests" / "fixtures" / "update_pair" / "old.bundle"
        new = ROOT / "tests" / "fixtures" / "update_pair" / "new.bundle"
        with tempfile.TemporaryDirectory() as temp, \
                VirtualIPhoneBench(product=DEVICE, hardware=BOARD, ios=IOS, build=BUILD) as bench:
            root = Path(temp)
            self.local_release(root, "27.2", "24B100", "72.0", old)
            self.local_release(root, IOS, BUILD, "73.0", new)
            shutil.rmtree(root / "bundles" / DEVICE / "24B100")
            bench.phone.sims = [Sim("kOne", "262010000000001", "8949010000000000011",
                                    "262", "01", ATT, "72.0")]
            env = {
                "CARRIER_CDN_DISABLE": "0", "CARRIER_CDN_OFFLINE": "1",
                "CARRIER_CDN_INDEX_ROOT": str(root / "indexes"),
                "CARRIER_CDN_BUNDLE_ROOT": str(root / "bundles"),
                "CARRIER_CDN_CACHE_ROOT": str(root / "cache"),
                "CARRIER_CDN_METADATA_ROOT": str(root / "metadata"),
            }
            with mock.patch.dict(os.environ, env), \
                    mock.patch.object(integration, "_PROVIDER", None), \
                    mock.patch.object(integration, "_LAST_ERROR", None):
                bench.refresh_view()
                self.seed_baseline(bench)
                with bench.engine.callbacks(lambda text: None, lambda prompt, transcript: False):
                    plan = bench.engine.update_binding_plan()
            self.assertEqual(plan["updates"], [])
            self.assertTrue(plan["blockers"], plan)
            reason = " ".join(plan["blockers"])
            self.assertIn("72.0", reason)
            self.assertIn("not cached", reason)
            self.assertEqual(bench.phone.sims[0].version, "72.0")
            self.assertEqual(bench.phone.sent_selectors, [])



    def test_full_cycle_install_update_rollback_reset(self):
        old = ROOT / "tests" / "fixtures" / "update_pair" / "old.bundle"
        new = ROOT / "tests" / "fixtures" / "update_pair" / "new.bundle"
        if not old.is_dir() or not new.is_dir():
            self.fail("signed UPDATE pair fixtures are missing")
        with tempfile.TemporaryDirectory() as temp, \
                VirtualIPhoneBench(product=DEVICE, hardware=BOARD, ios="27.0", build="24A341") as bench:
            root = Path(temp)
            self.local_release(root, "27.0", "24A341", "72.0", old)
            native = ("com.apple.MTN_cy", "72.0")
            sim = Sim("kOne", "262010000000001", "8949010000000000011",
                      "262", "01", native[0], native[1])
            bench.phone.sims = [sim]
            env = {
                "CARRIER_CDN_DISABLE": "0", "CARRIER_CDN_OFFLINE": "1",
                "CARRIER_CDN_INDEX_ROOT": str(root / "indexes"),
                "CARRIER_CDN_BUNDLE_ROOT": str(root / "bundles"),
                "CARRIER_CDN_CACHE_ROOT": str(root / "cache"),
                "CARRIER_CDN_METADATA_ROOT": str(root / "metadata"),
            }
            with mock.patch.dict(os.environ, env), \
                    mock.patch.object(integration, "_PROVIDER", None), \
                    mock.patch.object(integration, "_LAST_ERROR", None):
                bench.refresh_view()
                catalog = carrier_app.load_catalog()
                line = bench.engine.read()["lines"][0]
                family = carrier_app.matching_family(catalog, line)
                profiles = carrier_app.profiles_for(catalog, family, line)
                row = next(r for r in profiles
                           if r.get("identifier") == ATT and r.get("version") == "72.0")
                prepared = carrier_app.prepare_package(row, line)
                with bench.engine.callbacks(lambda text: None, lambda prompt, transcript: True):
                    self.assertEqual(asyncio.run(carrier_app.execute_plan([(line, row, prepared)])), 0)
                self.assertEqual((bench.phone.sims[0].bundle, bench.phone.sims[0].version),
                                 (ATT, "72.0"))
                # OTA to 27.2.1: the built-in profile rises to 73.0 and the
                # next iOS release appears.
                bench.phone.ios = IOS; bench.phone.build = BUILD
                bench.phone.sims[0].system = native
                self.local_release(root, IOS, BUILD, "73.0", new)
                integration.reset_provider()
                bench.refresh_view()
                with bench.engine.callbacks(lambda text: None, lambda prompt, transcript: False):
                    plan = bench.engine.update_binding_plan()
                self.assertEqual(plan["blockers"], [], plan)
                self.assertEqual(bench.engine.update_binding_apply(plan), 0)
                self.assertEqual(bench.phone.sims[0].version, "73.0")
                bench.refresh_view()
                with bench.engine.callbacks(lambda text: None, lambda prompt, transcript: False):
                    rollback = bench.engine.rollback_binding_plan()
                self.assertEqual(rollback["blockers"], [], rollback)
                self.assertEqual(bench.engine.rollback_binding_apply(rollback), 0)
                self.assertEqual(bench.phone.sims[0].version, "72.0")
                self.assertEqual(bench.phone.resets, 1)
                bench.refresh_view()
                with bench.engine.callbacks(lambda text: None, lambda prompt, transcript: True):
                    self.assertEqual(bench.engine.reset(["kOne"]), 0)
                self.assertEqual((bench.phone.sims[0].bundle, bench.phone.sims[0].version),
                                 native)
                self.assertFalse(bench.phone.sims[0].user_active)
                self.assertFalse(bench.phone.orphans)




    def test_ota_update_and_rollback_keep_stale_baseline_without_requiring_old_native_bundle(self):
        self._ota_rollback_case()

    def test_rollback_waits_for_unlock_before_recovery_transfer(self):
        self._ota_rollback_case(lock_case='unlock')

    def test_rollback_resumes_after_locked_timeout_without_repeating_reset(self):
        self._ota_rollback_case(lock_case='timeout')

    def _ota_rollback_case(self, lock_case=None):
        old = ROOT / "tests" / "fixtures" / "update_pair" / "old.bundle"
        new = ROOT / "tests" / "fixtures" / "update_pair" / "new.bundle"
        self.assertTrue(old.is_dir() and new.is_dir())
        with tempfile.TemporaryDirectory() as temp, \
                VirtualIPhoneBench(product=DEVICE, hardware=BOARD, ios=IOS, build=BUILD) as bench:
            root = Path(temp)
            self.local_release(root, "27.2", "24B100", "72.0", old)
            self.local_release(root, IOS, BUILD, "73.0", new)
            native = ("com.apple.MTN_cy", "72.0")
            if lock_case:
                # Explicit native mapping for the synthetic SIM, with genuine
                # signed MTN bytes; do not mock RESET evidence or binding state.
                native_bundle = ROOT / 'embedded_catalog/mtn-v63/MTN_cy.bundle'
                index = root / 'indexes' / f'{DEVICE}_{BUILD}_{HARDWARE}.json'
                data = json.loads(index.read_text())
                data['profiles']['MTN_cy.bundle'] = {'identifier':native[0],
                    'version':native[1], 'override_groups':[[HARDWARE]]}
                data['numeric_aliases'] = {'26201':'MTN_cy.bundle'}
                index.write_text(json.dumps(data))
                shutil.copytree(native_bundle, root/'bundles'/DEVICE/BUILD/HARDWARE/'MTN_cy.bundle')
            sim = Sim("kOne", "262010000000001", "8949010000000000011",
                      "262", "01", ATT, "72.0", user_active=True)
            sim.system = native
            bench.phone.sims = [sim]
            env = {"CARRIER_CDN_DISABLE": "0", "CARRIER_CDN_OFFLINE": "1",
                   "CARRIER_CDN_INDEX_ROOT": str(root / "indexes"),
                   "CARRIER_CDN_BUNDLE_ROOT": str(root / "bundles"),
                   "CARRIER_CDN_CACHE_ROOT": str(root / "cache"),
                   "CARRIER_CDN_METADATA_ROOT": str(root / "metadata")}
            with mock.patch.dict(os.environ, env), \
                    mock.patch.object(integration, "_PROVIDER", None), \
                    mock.patch.object(integration, "_LAST_ERROR", None):
                bench.refresh_view()
                line = bench.engine.read()["lines"][0]
                baseline = {"bundle_identifier": native[0], "bundle_version": "71.0"}
                path = carrier_app.baseline_path(line)
                carrier_app.make_private_dir(path.parent)
                carrier_app.write_receipt(path, {"format": 1,
                    "selector_sha256": carrier_app.selector_digest(line),
                    "original": baseline, "identifiers_recorded": False})
                before = path.read_bytes()
                profiles = bench.engine._profiles(bench.engine.read())
                self.assertIsNone(carrier_app.exact_profile(profiles, baseline))
                self.assertIsNone(carrier_app.compatible_original_profile(profiles, baseline))
                with bench.engine.callbacks(lambda t: None, lambda p,t: False):
                    plan = bench.engine.update_binding_plan()
                    self.assertEqual(plan['blockers'], [], plan)
                    self.assertEqual(len(plan['updates']), 1)
                    self.assertEqual(bench.engine.update_binding_apply(plan), 0)
                self.assertEqual((sim.bundle, sim.version), (ATT, '73.0'))
                self.assertEqual(path.read_bytes(), before)
                line = bench.engine.read()['lines'][0]
                recovery = carrier_app.load_recovery_bundle(line)
                self.assertEqual(recovery['digest'], bundle_digest(old))
                self.assertEqual(recovery['version'], '72.0')
                with bench.engine.callbacks(lambda t: None, lambda p,t: False):
                    rollback = bench.engine.rollback_binding_plan()
                    self.assertEqual(rollback['blockers'], [], rollback)
                    if not lock_case:
                        self.assertEqual(bench.engine.rollback_binding_apply(rollback), 0)
                    else:
                        from contextlib import asynccontextmanager
                        from pymobiledevice3.exceptions import PasswordRequiredError
                        refused = []
                        @asynccontextmanager
                        async def locked_service(lockdown):
                            if bench.phone.resets and (lock_case == 'timeout' or not refused):
                                refused.append(True)
                                raise PasswordRequiredError('Device is password protected')
                            async with bench.phone.installation_proxy(lockdown) as service:
                                yield service
                        with mock.patch('pymobiledevice3.services.installation_proxy.InstallationProxyService', locked_service), \
                                mock.patch.object(carrier_app, 'ROLLBACK_UNLOCK_TIMEOUT', 0 if lock_case=='timeout' else 1):
                            code = bench.engine.rollback_binding_apply(rollback)
                        self.assertTrue(refused, 'must encounter password refusal after RESET')
                        if lock_case == 'unlock':
                            self.assertEqual(code, 0)
                            self.assertEqual(len(refused), 1)
                        else:
                            self.assertEqual(code, 2)
                            self.assertEqual((sim.bundle, sim.version), native)
                            self.assertEqual(bench.phone.resets, 1)
                            self.assertEqual(bench.phone.restarts, 2)
                            state = bench.engine.read()['lines'][0]
                            self.assertEqual(carrier_app.load_binding(state)['status'], carrier_app.BINDING_UNBOUND)
                            self.assertEqual(carrier_app.load_binding(state)['reason'], 'send-not-started')
                            resumed = bench.engine.rollback_binding_plan()
                            self.assertEqual(resumed['blockers'], [], resumed)
                            self.assertTrue(resumed['updates'][0].get('resume_reset'), resumed)
                            self.assertEqual(bench.engine.rollback_binding_apply(resumed), 0)
                self.assertEqual((sim.bundle, sim.version), (ATT, '72.0'))
                self.assertEqual(bench.phone.resets, 1)
                self.assertEqual(bench.phone.restarts, 3)
                self.assertEqual(path.read_bytes(), before)
                self.assertFalse(bench.phone.orphans)

    def test_iphone18_prefers_exact_dynamic_profile_over_generic_fallback(self):
        catalog = carrier_app.load_catalog()
        phone = {"product": DEVICE, "hardware": BOARD, "version": IOS, "build": BUILD}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            indexes = root / "indexes"; indexes.mkdir()
            (indexes / f"{DEVICE}_{BUILD}_{HARDWARE}.json").write_text(json.dumps({
                "format": 1, "device": DEVICE, "build": BUILD, "ios": IOS,
                "hardware": HARDWARE, "channel": "stable",
                "profiles": {"Smartfren_id.bundle": {
                    "identifier": IDENT, "version": "73.0", "override_groups": [[HARDWARE]]}},
            }))
            env = {"CARRIER_CDN_DISABLE": "0", "CARRIER_CDN_OFFLINE": "1",
                   "CARRIER_CDN_INDEX_ROOT": str(indexes),
                   "CARRIER_CDN_BUNDLE_ROOT": str(root / "bundles"),
                   "CARRIER_CDN_CACHE_ROOT": str(root / "cache"),
                   "CARRIER_CDN_METADATA_ROOT": str(root / "metadata")}
            with mock.patch.dict(os.environ, env), mock.patch.object(integration, "_PROVIDER", None):
                family = carrier_app.matching_family(catalog, phone)
                offered = carrier_app.offered_profiles(carrier_app.profiles_for(catalog, family, phone))
            exact = [r for r in offered if r.get("identifier") == IDENT and int(r.get("compatibility_score", 0)) >= 400]
            self.assertTrue(exact)
            self.assertEqual(str(exact[0]["version"]), "73.0")
            self.assertTrue(str(exact[0].get("path", "")).startswith("cdn/"))


class AuditObligationTests(unittest.TestCase):
    def test_test_discovery_covers_root_and_tests(self):
        from tools.check_test_discovery import missing_modules
        root = ROOT
        self.assertEqual(missing_modules(root), [], "root test module lost")
        self.assertEqual(missing_modules(root / "tests"), [], "ported test module lost")

    def test_ios27_does_not_offer_ios26_profiles(self):
        catalog = carrier_app.load_catalog()
        phone = {"product": "iPhone16,1", "hardware": "D83AP",
                 "version": "27.2.1", "build": "24B156"}
        family = carrier_app.matching_family(catalog, phone)
        offered = carrier_app.offered_profiles(carrier_app.profiles_for(catalog, family, phone))
        self.assertTrue(offered)
        old = [row for row in offered
               if str(row.get("ios", "")).startswith("26.") and not row.get("legacy")]
        self.assertEqual(old, [], "iOS 27 must not offer current iOS 26 profiles")

    def test_confirmation_is_consumed_exactly_once(self):
        import tkinter as tk
        from test_gui_backend import FakeCore
        core = FakeCore(); self.addCleanup(core.tmp.cleanup)
        root = tk.Tk(); self.addCleanup(root.destroy)
        app = gui_app.Window(root, gui_app.Engine(core), autoload=False)
        answers = []
        app.confirm_inline("Удалить комплект кеша", "Проверка", "План", answers.append)
        root.update()
        finish = app.pending_confirm
        finish(False); finish(False)
        self.assertEqual(answers, [False])
        self.assertIsNone(app.pending_confirm)



    def test_model_binding_audit_runs_on_the_full_catalog(self):
        from tools import verify_model_binding
        if not (ROOT / "embedded_catalog" / "full-v63").is_dir():
            self.skipTest("full 6.5 catalog is required for the binding audit")
        import contextlib, io
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = verify_model_binding.main(["--ios", "27.2.1"])
        self.assertIn("ПРОБЛЕМ: 0", output.getvalue())
        self.assertEqual(code, 0)



_PREFS = None


def setUpModule():
    """Never read or write the developer's real preferences in tests."""
    global _PREFS
    from test_gui_backend import isolate_preferences
    _PREFS = isolate_preferences()
    _PREFS.start()


def tearDownModule():
    _PREFS.stop()


if __name__ == "__main__":
    unittest.main()
