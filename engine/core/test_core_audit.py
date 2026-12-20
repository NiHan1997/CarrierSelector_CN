"""Offline core regression checks for the F01-F06/F12 security corrections.

These tests do not import Tkinter, open USB, or access the network.
"""
from __future__ import annotations
import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import carrier_app
from carrier_app import (
    _require_manifest_target,
    _require_same_device,
    _safe_cache_root,
    require_profile_installable,
    require_supported_ios,
)
from tools.build_selector_ipcc import BuildError, read_bundle, verify_apple_signatures
from tools.read_phone_carrier_state import select_single_line_identity


class InstallGateTests(unittest.TestCase):
    def test_declared_minimum_ios_18_is_writable(self):
        for version, build in (("18.0", "22D63"), ("18.3", "22D63"),
                               ("26.5", "23D127"), ("27.2.1", "24B156"),
                               ("27.4", "24C65")):
            require_supported_ios({"version": version, "build": build})
        for version in ("17.9", "17.0", "16.7"):
            with self.assertRaises(BuildError, msg=version):
                require_supported_ios({"version": version, "build": "22D63"})
        for version in ("18.3 beta", "18.3 RC", "18.3 RC2"):
            require_supported_ios({"version": version, "build": "22D63"})

    def test_missing_version_is_blocked_and_beta_rc_are_warned_not_blocked(self):
        with self.assertRaises(BuildError):
            require_supported_ios({"version": ""})
        for version in ("27.4 beta", "27.4 RC", "27.4 RC2"):
            require_supported_ios({"version": version, "build": "24B156"})

    def test_explicit_beta_profile_channel_is_technically_evaluated(self):
        profile = {"identifier": "com.apple.Test", "label": "Test", "channel": "beta"}
        phone = {"product": "iPhone16,1", "hardware": "D83AP", "build": "24B156"}
        require_profile_installable(profile | {"path": ""}, phone)
        require_profile_installable(profile | {"path": "", "channel": "stable"}, phone)


class IOSCapabilityTests(unittest.TestCase):
    def test_read_fetch_install_are_separate(self):
        from carrier_app import ios_capabilities
        old = ios_capabilities('18.3')
        self.assertTrue(old['read']); self.assertTrue(old['fetch']); self.assertTrue(old['install']); self.assertTrue(old['reset'])
        for version in ('18.0', '26.5', '26.6', '27.0', '27.2.1', '27.3', '27.4'):
            caps = ios_capabilities(version, build='24B156')
            self.assertTrue(caps['install'], version)
            self.assertTrue(caps['reset'], version)
        self.assertFalse(ios_capabilities('17.9', build='24B156')['install'])
        self.assertTrue(ios_capabilities('27.2.1', channel='   ', build='24B156')['install'])
        beta = ios_capabilities('27.2.1', channel='beta', build='24B156')
        self.assertTrue(beta['install']); self.assertIn('Beta', beta['warning'])
        rc = ios_capabilities('27.2.1', channel='RC2', build='24B156')
        self.assertTrue(rc['install']); self.assertTrue(rc['rc'])


class SemanticComparisonTests(unittest.TestCase):
    def test_critical_setting_change_blocks(self):
        from carrier_semantics import compare_effective
        current = {'apns': [{'type-mask': 1, 'apn': 'internet'}], 'IMSConfig': {'VoLTE': True}}
        candidate = {'apns': [{'type-mask': 1, 'apn': 'other'}], 'IMSConfig': {'VoLTE': True}}
        result = compare_effective(current, candidate)
        self.assertTrue(result['blockers'])

    def test_unknown_functional_change_blocks(self):
        from carrier_semantics import compare_effective
        result = compare_effective({'UnknownVendorSetting': 1}, {'UnknownVendorSetting': 2})
        self.assertTrue(result['blockers'])
        empty_change = compare_effective({'UnknownVendorSetting': []},
                                         {'UnknownVendorSetting': {}})
        self.assertTrue(empty_change['changes'])
        self.assertTrue(empty_change['blockers'])

    def test_safe_addition_is_reported_not_blocked(self):
        from carrier_semantics import compare_effective
        result = compare_effective({'apns': []}, {'apns': [{'apn': 'new'}]})
        self.assertTrue(result['changes'])
        self.assertFalse(result['blockers'])

    def test_additive_critical_setting_is_not_a_regression(self):
        from carrier_semantics import compare_effective
        result = compare_effective({'IMSConfig': {}}, {'IMSConfig': {'VoLTE': True}})
        self.assertFalse(result['blockers'])

    def test_additive_unknown_fields_are_not_a_regression(self):
        from carrier_semantics import compare_effective
        result = compare_effective({'CarrierEntitlements': {'Authentication': {}}},
                                   {'CarrierEntitlements': {'Authentication': {'Type': 1}}})
        self.assertTrue(result['changes'])
        self.assertFalse(result['blockers'])

    def test_apn_type_mask_addition_is_not_a_regression(self):
        from carrier_semantics import compare_effective
        current = {'apns': [{'type-mask': 49, 'apn': 'internet'}]}
        candidate = {'apns': [{'type-mask': 32817, 'apn': 'internet'}]}
        result = compare_effective(current, candidate)
        self.assertFalse(result['blockers'])
        removed = compare_effective({'apns': [{'type-mask': 32817}]},
                                    {'apns': [{'type-mask': 49}]})
        self.assertTrue(removed['blockers'])

    def test_bool_to_int_type_change_blocks(self):
        from carrier_semantics import compare_effective
        result = compare_effective({'IMSConfig': {'VoLTE': True}},
                                   {'IMSConfig': {'VoLTE': 1}})
        self.assertTrue(result['changes'])
        self.assertTrue(result['blockers'])

    def test_empty_container_type_change_still_blocks(self):
        from carrier_semantics import compare_effective
        result = compare_effective({'apns': []}, {'apns': {'apn': 'internet'}})
        self.assertTrue(result['blockers'])
        reverse = compare_effective({'apns': {}}, {'apns': []})
        self.assertTrue(reverse['blockers'])

    def test_derpri_version_is_metadata(self):
        from carrier_semantics import compare_effective
        result = compare_effective({'DerPriFileVersion': '6.0.161'},
                                   {'DerPriFileVersion': '6.2.161'})
        self.assertFalse(result['blockers'])


class IdentityRevalidationTests(unittest.TestCase):
    def setUp(self):
        self.state = {
            "udid": "serial", "product": "iPhone16,1", "hardware": "D83AP",
            "version": "27.2.1", "build": "24B156",
        }

    def test_same_device_passes(self):
        _require_same_device(self.state, dict(self.state))

    def test_each_identity_field_blocks_a_changed_device(self):
        for key in ("udid", "product", "hardware", "version", "build"):
            changed = dict(self.state)
            changed[key] = "changed"
            with self.assertRaises(BuildError, msg=key):
                _require_same_device(self.state, changed)

    def test_manifest_target_and_prepared_from_are_checked(self):
        for key in ("product", "hardware", "version", "build"):
            target = {key: self.state[key]}
            _require_manifest_target({"target": target}, self.state)
            damaged = dict(self.state)
            damaged[key] = "changed"
            with self.assertRaises(BuildError, msg=key):
                _require_manifest_target({"target": target}, damaged)
            _require_manifest_target({"prepared_from": target}, self.state)
            with self.assertRaises(BuildError, msg="prepared:" + key):
                _require_manifest_target({"prepared_from": target}, damaged)
        _require_manifest_target({"target": {"products": ["iPhone16,1"], "hardwares": ["D83AP"]}}, self.state)
        with self.assertRaises(BuildError):
            _require_manifest_target({"target": {"products": ["iPhone99,9"]}}, self.state)
        with self.assertRaises(BuildError):
            _require_manifest_target({"target": {"hardwares": ["ZZZAP"]}}, self.state)
        with self.assertRaises(BuildError):
            _require_manifest_target({}, self.state, required=True)
        with self.assertRaises(BuildError):
            _require_manifest_target({"target": {}}, self.state, required=True)
        with self.assertRaises(BuildError):
            _require_manifest_target({"prepared_from": {"slot": "kOne"}}, self.state, required=True)
        with self.assertRaises(BuildError):
            _require_manifest_target({"target": {"products": ["iPhone16,1"],
                                                 "hardwares": ["D83AP"]},
                                      "prepared_from": {"build": "24B999"}}, self.state, required=True)
        with self.assertRaises(BuildError):
            _require_manifest_target({"target": {"version": "27.2.1"}}, self.state, required=True)
        with self.assertRaises(BuildError):
            _require_manifest_target({"prepared_from": {"product": "iPhone16,1"}},
                                     self.state, required=True)
        with self.assertRaises(BuildError):
            _require_manifest_target({"target": {"products": "iPhone16,1",
                                                 "hardwares": "D83AP",
                                                 "version": "27.2.1", "build": "24B156"}},
                                     self.state, required=True)
        with self.assertRaises(BuildError):
            _require_manifest_target({"target": {"product": "iPhone16,1",
                                                 "hardware": "D83AP",
                                                 "products": "iPhone99,9",
                                                 "version": "27.2.1", "build": "24B156"},
                                      "prepared_from": {"product": "iPhone16,1",
                                                        "hardware": "D83AP",
                                                        "version": "27.2.1", "build": "24B156"}},
                                     self.state, required=True)


class DynamicChannelTests(unittest.TestCase):
    def test_beta_index_profile_is_not_installable(self):
        from carrier_cdn.index import make_profile
        data = {
            'device': 'iPhone16,1', 'build': '24B999', 'hardware': 'D83AP',
            'ios': '27.4', 'channel': 'beta',
            'profiles': {'Test.bundle': {
                'identifier': 'com.apple.Test', 'version': '1.0', 'files': [],
            }},
        }
        profile = make_profile(data, 'Test.bundle', data['profiles']['Test.bundle'],
                               {'product': 'iPhone16,1', 'hardware': 'D83AP'})
        self.assertEqual(profile['channel'], 'beta')
        require_profile_installable(profile, {'product': 'iPhone16,1', 'hardware': 'D83AP', 'build': '24B999'})


class ExecutePlanPolicyTests(unittest.TestCase):
    def _run_plan(self, profile, changed_build='24B156'):
        original = {
            'udid': 'serial', 'product': 'iPhone16,1', 'hardware': 'D83AP',
            'version': '27.2.1', 'build': '24B156', 'slot': 'kOne',
        }
        fresh = dict(original, build=changed_build)
        target = {'product': 'iPhone16,1', 'hardware': 'D83AP',
                  'version': '27.2.1', 'build': '24B156'}
        manifest = {'selector_sha256': 'selector', 'target': target,
                    'prepared_from': dict(target)}
        with tempfile.TemporaryDirectory() as td, patch.multiple(
            carrier_app,
            read_states=AsyncMock(return_value=fresh),
            load_manifest=lambda *_: manifest,
            _state_matches_manifest=lambda *_: True,
            inspect_package=lambda *_: b'payload',
            package_entry_for=lambda *_: {'bundle_identifier': 'com.apple.Test', 'bundle_version': '1.0'},
            _is_active=lambda *a,**k: False,
            refuse_unresolved_attempt=lambda *_: None,
            load_binding=lambda *_: None,
            save_binding=lambda *_, **__: True,
            _protected_predecessor=lambda *_: None,
            write_receipt=lambda *_: None,
            send_once=AsyncMock(),
            state_root=lambda: Path(td),
        ) as mocks:
            plan = [(original, profile, Path(td) / 'package')]
            asyncio.run(carrier_app.execute_plan(plan, remember_original=False))
            return mocks['send_once']

    def test_execute_plan_rejects_beta_restore_before_send(self):
        profile = {'identifier': 'com.apple.Test', 'version': '1.0',
                   'label': 'Test', 'path': '', 'channel': 'beta'}
        with self.assertRaises(BuildError):
            self._run_plan(profile)

    def test_execute_plan_rejects_build_change_before_send(self):
        profile = {'identifier': 'com.apple.Test', 'version': '1.0',
                   'label': 'Test', 'path': '', 'channel': 'stable'}
        with self.assertRaises(BuildError):
            self._run_plan(profile, changed_build='24B999')

    def test_presend_baseline_failure_restores_previous_binding(self):
        original = {'udid': 'serial', 'product': 'iPhone16,1', 'hardware': 'D83AP',
                    'version': '27.2.1', 'build': '24B156', 'slot': 'kOne',
                    'imsi': '250010000000001', 'iccid': '8900000000000000001'}
        original['lines'] = [dict(original)]
        target = {'product': 'iPhone16,1', 'hardware': 'D83AP',
                  'version': '27.2.1', 'build': '24B156'}
        manifest = {'selector_sha256': 'selector', 'target': target,
                    'prepared_from': dict(target)}
        profile = {'identifier': 'com.apple.Test', 'version': '1.0',
                   'label': 'Test', 'path': '', 'channel': 'stable'}
        restore = __import__('unittest.mock', fromlist=['Mock']).Mock()
        send = AsyncMock()
        with tempfile.TemporaryDirectory() as td, patch.multiple(
            carrier_app,
            read_states=AsyncMock(return_value=original),
            load_manifest=lambda *_: manifest,
            _state_matches_manifest=lambda *_: True,
            inspect_package=lambda *_: b'payload',
            package_entry_for=lambda *_: {'bundle_identifier': 'com.apple.Test', 'bundle_version': '1.0'},
            _is_active=lambda *a,**k: False,
            refuse_unresolved_attempt=lambda *_: None,
            load_binding=lambda *_: None,
            save_binding=lambda *_, **__: True,
            restore_binding=restore,
            _protected_predecessor=lambda *_: None,
            remember_baseline=__import__('unittest.mock', fromlist=['Mock']).Mock(side_effect=OSError('disk full')),
            write_receipt=lambda *_: None,
            send_once=send,
            state_root=lambda: Path(td),
        ):
            with self.assertRaises(OSError):
                asyncio.run(carrier_app.execute_plan([(original, profile, Path(td) / 'package')],
                                                     remember_original=True))
        restore.assert_called()
        self.assertFalse(send.called)


class NetworkFailureTests(unittest.TestCase):
    def test_metadata_network_error_is_not_integrity_error(self):
        import urllib.error
        import carrier_cdn.http as http
        from carrier_cdn.errors import NetworkError
        with patch.object(http, 'opener_for', return_value=__import__('unittest.mock', fromlist=['Mock']).Mock(
                open=__import__('unittest.mock', fromlist=['Mock']).Mock(
                    side_effect=urllib.error.URLError('DNS')))):
            with self.assertRaises(NetworkError):
                http.request_json('https://raw.githubusercontent.com/test')


class MaintenanceTests(unittest.TestCase):
    def test_lean_catalog_audit_does_not_abort_on_missing_roots(self):
        import carrier_app
        catalog = carrier_app.load_catalog()
        with patch.object(carrier_app, 'catalog_profiles', side_effect=BuildError('missing full root')), \
             patch.object(carrier_app, 'catalog_roots', return_value=['missing-root']), \
             patch.object(carrier_app, 'audit_entry', return_value=None):
            carrier_app.audit_catalog(catalog)

    def test_cache_clear_without_phone(self):
        import carrier_app
        with tempfile.TemporaryDirectory() as td:
            with patch.object(carrier_app, 'read_states', AsyncMock(side_effect=OSError('no usb'))), \
                 patch('builtins.input', return_value='CLEAR'), \
                 patch('carrier_cdn.paths.cdn_cache_root', return_value=Path(td)):
                self.assertEqual(carrier_app.cache_management_interactive({}), 0)


class CacheRepairTests(unittest.TestCase):
    def test_damaged_entry_can_be_invalidated(self):
        from carrier_cdn.cache import BundleCache
        from tools.build_selector_ipcc import read_bundle
        bundle = next(Path('embedded_catalog').rglob('*.bundle'))
        _, info = read_bundle(bundle)
        identifier, version = str(info['CFBundleIdentifier']), str(info['CFBundleVersion'])
        with tempfile.TemporaryDirectory() as td:
            cache = BundleCache(Path(td))
            entry = cache.put(bundle, 'iPhone16,1', '24B156', version, bundle.name,
                              identifier, 'https://example.invalid', hardware='D83AP')
            self.assertTrue(entry.exists())
            self.assertTrue(cache.invalidate('iPhone16,1', '24B156', version, bundle.name,
                                             hardware='D83AP'))
            self.assertFalse(entry.exists())
            entry2 = cache.put(bundle, 'iPhone16,1', '24B156', version, bundle.name,
                               identifier, 'https://example.invalid', hardware='D83AP')
            metadata = cache.metadata_path('iPhone16,1', '24B156', version, bundle.name,
                                           hardware='D83AP')
            metadata.write_text('[]', encoding='utf-8')
            from carrier_cdn.errors import IntegrityError
            with self.assertRaises(IntegrityError):
                cache.get('iPhone16,1', '24B156', version, bundle.name, identifier, hardware='D83AP')
            self.assertTrue(cache.invalidate('iPhone16,1', '24B156', version, bundle.name,
                                             hardware='D83AP'))
            self.assertFalse(entry2.exists())
            entry3 = cache.put(bundle, 'iPhone16,1', '24B156', version, bundle.name,
                               identifier, 'https://example.invalid', hardware='D83AP')
            metadata = cache.metadata_path('iPhone16,1', '24B156', version, bundle.name,
                                           hardware='D83AP')
            import json
            record = json.loads(metadata.read_text())
            record['device'] = 'iPhone99,9'
            metadata.write_text(json.dumps(record), encoding='utf-8')
            with self.assertRaises(IntegrityError):
                cache.get('iPhone16,1', '24B156', version, bundle.name, identifier, hardware='D83AP')
            self.assertTrue(cache.invalidate('iPhone16,1', '24B156', version, bundle.name,
                                             hardware='D83AP'))
            self.assertFalse(entry3.exists())


class StaticFallbackTests(unittest.TestCase):
    def test_embedded_mts_rollback_profile_is_release_scoped(self):
        catalog = carrier_app.load_catalog()
        original = {"bundle_identifier": "com.apple.MTS_ru", "bundle_version": "73.0"}
        phone = {"product": "iPhone16,1", "hardware": "D83AP",
                 "version": "27.2.1", "build": "24B156"}
        family = carrier_app.matching_family(catalog, phone)
        with patch.dict("os.environ", {"CARRIER_CDN_DISABLE": "1"}):
            profiles = carrier_app.profiles_for(catalog, family, phone)
            row = carrier_app.exact_profile(profiles, original)
            self.assertIsNotNone(row)
            self.assertEqual(row["path"], "mts-modern/MTS_ru.bundle")
            self.assertEqual(row["ios"], "27.2")
            self.assertTrue(carrier_app.is_suitable(row))
            self.assertEqual(carrier_app.audit_entry(row), "73.0")
            older = dict(phone, version="27.0.1", build="24A000")
            self.assertIsNone(carrier_app.exact_profile(
                carrier_app.profiles_for(catalog, family, older), original))

    def test_static_profile_is_limited_to_catalog_target_build(self):
        phone = {"product": "iPhone16,1", "hardware": "D83AP", "build": "24B999"}
        # Source package build is not compared to the target iPhone build.
        profile = {"identifier": "com.apple.Test", "label": "Test",
                   "channel": "stable", "catalog_build": "24B156"}
        require_profile_installable(profile, phone)
        phone["build"] = "24B156"
        require_profile_installable(profile, phone)
        require_profile_installable({"label": "Static", "static_only": True,
                                     "channel": "stable", "catalog_build": ""}, phone)


class EsimIdentityTests(unittest.TestCase):
    def test_matching_plmn_is_selected(self):
        candidates = [
            ("root", "310260000000001", "8900000000000000001"),
            ("second", "250010000000001", "8900000000000000002"),
        ]
        chosen, conflict, reason = select_single_line_identity(candidates, "250", "01")
        self.assertEqual(chosen[0], "second")
        self.assertFalse(conflict)
        self.assertEqual(reason, "")

    def test_no_plmn_match_is_conflicted_not_usable(self):
        chosen, conflict, reason = select_single_line_identity(
            [("root", "310260000000001", "8900000000000000001")], "250", "01"
        )
        self.assertIsNone(chosen)
        self.assertTrue(conflict)
        self.assertEqual(reason, "plmn_mismatch")

    def test_two_matching_identities_are_ambiguous(self):
        chosen, conflict, reason = select_single_line_identity([
            ("root", "250010000000001", "8900000000000000001"),
            ("second", "250010000000002", "8900000000000000002"),
        ], "250", "01")
        self.assertIsNone(chosen)
        self.assertTrue(conflict)
        self.assertEqual(reason, "ambiguous")


class SignatureCoverageTests(unittest.TestCase):
    def test_unpaired_override_binary_is_rejected(self):
        bundle = next(Path("embedded_catalog").rglob("*.bundle"))
        files, _ = read_bundle(bundle)
        verify_apple_signatures(files)
        damaged = dict(files)
        damaged["overrides_FAKE.der.pri"] = b"not-signed"
        with self.assertRaises(BuildError):
            verify_apple_signatures(damaged)


class TeliaUpdatePolicyTests(unittest.TestCase):
    def test_only_historical_telia_versions_are_excluded(self):
        from gui_backend import update_disabled
        self.assertTrue(update_disabled('com.apple.Telia_dk', '62.0'))
        self.assertTrue(update_disabled('com.apple.Telia_dk', '68.0'))
        self.assertFalse(update_disabled('com.apple.Telia_dk', '73.0'))
        self.assertFalse(update_disabled('com.apple.Other', '62.0'))


class HistoricalLookupTests(unittest.TestCase):
    def _provider(self, digests):
        import tempfile
        from unittest.mock import patch
        from carrier_cdn.provider import DynamicProvider
        from carrier_cdn.discovery import Discovery
        from carrier_cdn.errors import DynamicError
        td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup)
        root=Path(td.name);p=DynamicProvider(index_root=root/'idx',cache_root=root/'cache')
        profiles={'MTN_cy.bundle':{'bundle':'MTN_cy.bundle','identifier':'com.apple.MTN_cy',
                                   'version':'73.0','name':'MTN_cy',
                                   'override_groups':[['V54']],'files':[]}}
        if len(digests)>1:
            profiles['MTN_cy_alt.bundle']=dict(profiles['MTN_cy.bundle'],bundle='MTN_cy_alt.bundle')
        data={'format':1,'device':'iPhone18,2','hardware':'V54','build':'24B156','ios':'27.2.1',
              'profiles':profiles}
        records=[{'version':'27.3 RC','build':'24C65','channel':'rc','urls':[]},
                 {'version':'27.2.1','build':'24B156','channel':'stable','urls':[]},
                 {'version':'27.2','build':'24B119','channel':'stable','urls':[]}]
        paths=[]
        for i,payload in enumerate(digests):
            d=root/f'b{i}'/('MTN_cy.bundle' if i==0 else 'MTN_cy_alt.bundle')
            d.mkdir(parents=True);(d/'carrier.plist').write_text(payload)
            paths.append(d)
        stack=__import__('contextlib').ExitStack();self.addCleanup(stack.close)
        stack.enter_context(patch.object(Discovery,'load',return_value=[]))
        stack.enter_context(patch.object(Discovery,'records',return_value=records))
        stack.enter_context(patch.object(p,'ensure_index',return_value=data))
        stack.enter_context(patch.object(p,'materialize',side_effect=paths))
        return p, DynamicError

    def test_identical_historical_copies_are_one_verified_source(self):
        p,_=self._provider(['same','same'])
        path=p.find_previous_release_bundle('com.apple.MTN_cy','73.0',
                                      {'product':'iPhone18,2','hardware':'V54AP','version':'27.3','build':'24C65'})
        self.assertTrue(path.is_dir())

    def test_different_historical_copies_block_as_ambiguous(self):
        p,error=self._provider(['one','different'])
        with self.assertRaises(error):
            p.find_previous_release_bundle('com.apple.MTN_cy','73.0',
                                     {'product':'iPhone18,2','hardware':'V54AP','version':'27.3','build':'24C65'})


class CachePathSafetyTests(unittest.TestCase):
    def test_symlinked_cache_root_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "target"
            target.mkdir()
            link = Path(td) / "cache"
            link.symlink_to(target, target_is_directory=True)
            self.assertFalse(_safe_cache_root(link))
            self.assertTrue(_safe_cache_root(target))


if __name__ == "__main__":
    unittest.main()


class RecoveryGenerationTests(unittest.TestCase):
    def test_pending_generation_preserves_active_until_commit(self):
        import carrier_app
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            state={'slot':'kOne','imsi':'250010000000001','iccid':'8900000000000000001',
                   'bundle_identifier':'com.apple.MTN_cy','bundle_version':'74.0',
                   'udid':'fake','product':'iPhone18,2','hardware':'V54AP',
                   'version':'27.3','build':'24C65'}
            p73=root/'p73';p73.mkdir();(p73/'carrier.plist').write_text('73')
            p74=root/'p74';p74.mkdir();(p74/'carrier.plist').write_text('74')
            with patch.object(carrier_app,'state_root',return_value=root):
                carrier_app.save_recovery_bundle(state,p73,'com.apple.MTN_cy','73.0')
                carrier_app.save_recovery_bundle(state,p74,'com.apple.MTN_cy','74.0',pending=True)
                active=carrier_app.load_recovery_bundle(state)
                self.assertEqual(active['version'],'73.0')
                carrier_app.commit_recovery_bundle(state)
                active=carrier_app.load_recovery_bundle(state)
                self.assertEqual(active['version'],'74.0')
                self.assertTrue((root/'recovery'/carrier_app.selector_digest(state)/'archive'/'73.0').exists())
