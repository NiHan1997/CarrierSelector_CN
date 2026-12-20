"""RC4 integration scenarios. All writes go through the virtual phone only."""
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from carrier_cdn.provider import DynamicProvider
from carrier_cdn.errors import DynamicError

ROOT = Path(__file__).resolve().parent
DEVICE = 'iPhone16,1'
BOARD = 'D83AP'
NAME = 'Vodafone_ro.bundle'
IDENT = 'com.apple.Vodafone_ro'
VERSION = '73.0'
SOURCE = ROOT / 'embedded_catalog' / 'vodafone-d83' / NAME


def local_releases(root):
    """Synthetic release metadata; the bundle bytes are unmodified Apple originals."""
    records = []
    indexes = root / 'indexes'
    indexes.mkdir(exist_ok=True)
    metadata = root / 'metadata'
    metadata.mkdir(exist_ok=True)
    for ios, build in [('27.2', '24B100'), ('27.2.1', '24B156')]:
        records.append({'osStr': 'iOS', 'version': ios, 'build': build,
                        'released': '2020-01-01', 'sources': [{'type': 'ipsw',
                        'deviceMap': [DEVICE], 'links': [{'url':
                        f'https://updates.cdn-apple.com/{DEVICE}_{ios}_{build}_Restore.ipsw'}]}]})
        data = {'format': 1, 'device': DEVICE, 'build': build, 'ios': ios,
                'hardware': 'd83', 'channel': 'stable', 'profiles': {
                    NAME: {'identifier': IDENT, 'version': VERSION,
                           'override_groups': [['d83']]}}}
        (indexes / f'{DEVICE}_{build}_d83.json').write_text(json.dumps(data))
        destination = root / 'bundles' / DEVICE / build / 'd83' / NAME
        shutil.copytree(SOURCE, destination)
    (metadata / 'ios-index.json').write_text(json.dumps(records))


class OfflinePreviousReleaseTests(unittest.TestCase):
    def test_exact_previous_release_uses_local_metadata_and_signed_bundle(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            local_releases(root)
            with patch.dict('os.environ', {'CARRIER_CDN_METADATA_ROOT': str(root / 'metadata')}), \
                    patch('carrier_cdn.discovery.request_json', side_effect=AssertionError('network forbidden')) as request:
                provider = DynamicProvider(index_root=root/'indexes', bundle_root=root/'bundles',
                                           cache_root=root/'cache', offline=True)
                path = provider.find_previous_release_bundle(IDENT, VERSION, {
                    'product': DEVICE, 'hardware': BOARD, 'build': '24B156', 'version': '27.2.1'})
                self.assertEqual(path.resolve(strict=True), (root/'bundles'/DEVICE/'24B100'/'d83'/NAME).resolve(strict=True))
                request.assert_not_called()

    def test_missing_offline_metadata_never_contacts_network(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch.dict('os.environ', {'CARRIER_CDN_METADATA_ROOT': str(root/'metadata')}), \
                    patch('carrier_cdn.discovery.request_json', side_effect=AssertionError('network forbidden')) as request:
                provider = DynamicProvider(index_root=root/'indexes', cache_root=root/'cache', offline=True)
                with self.assertRaisesRegex(DynamicError, 'not cached'):
                    provider.find_previous_release_bundle(IDENT, VERSION, {
                        'product': DEVICE, 'hardware': BOARD, 'build': '24B156', 'version': '27.2.1'})
                request.assert_not_called()


class VirtualOperationMatrix(unittest.TestCase):
    def bench(self, **kwargs):
        from virtual_iphone_bench import VirtualIPhoneBench
        return VirtualIPhoneBench(**kwargs)

    def approve(self, b, text):
        self.assertTrue(b.pump(8, lambda: b.app.pending_confirm is not None))
        def widgets(w):
            for child in w.winfo_children():
                yield child
                yield from widgets(child)
        buttons = [w for w in widgets(b.app.confirm_frame)
                   if w.winfo_class() == 'TButton' and w.cget('text') == text]
        self.assertEqual(len(buttons), 1, text)
        buttons[0].invoke()
        self.assertTrue(b.pump(8, lambda: not b.app.busy and b.app.pending_confirm is None))

    def test_dual_install_and_independent_reset_via_gui(self):
        with self.bench(dual_sim=True) as b:
            b.refresh_view()
            for name in b.app.nav:
                b.app.nav[name].invoke()
                b.root_window.update()
                self.assertEqual(b.app.current_page, name)
                self.assertTrue(b.pump(8, lambda: not b.app.busy))
            b.refresh_view()
            b.app.nav['Пакеты'].invoke()
            b.app.plan_vars['kOne'].set('Telia_dk 68.0')
            b.app.plan_vars['kTwo'].set('Vodafone_ro 73.0')
            b.app.bind_button.invoke()
            self.approve(b, 'Привязать пакеты')
            self.assertEqual(b.app.operation_state, 'success')
            self.assertEqual([(s.bundle, s.version) for s in b.phone.sims],
                             [('com.apple.Telia_dk', '68.0'), (IDENT, VERSION)])
            self.assertCountEqual(b.phone.sent_selectors, [s.selector for s in b.phone.sims])
            self.assertEqual(b.phone.restarts, 1)
            b.refresh_view()
            b.app.nav['RESET'].invoke()
            opts, _, button = b.app.actions['RESET']
            opts['kOne'].set(True); opts['kTwo'].set(False)
            button.invoke()
            self.assertTrue(b.pump(8, lambda: b.app.pending_confirm is not None))
            action = b.app.confirm_title.cget('text')
            self.approve(b, action)
            self.assertEqual(b.app.operation_state, 'success')
            self.assertEqual(b.phone.resets, 1)
            self.assertFalse(b.phone.sims[0].user_active)
            self.assertEqual((b.phone.sims[0].bundle,b.phone.sims[0].version), b.phone.sims[0].system)
            self.assertTrue(b.phone.sims[1].user_active)
            self.assertEqual((b.phone.sims[1].bundle,b.phone.sims[1].version),(IDENT,VERSION))
            self.assertFalse(b.phone.orphans)

    def test_update_same_signed_bundle_is_noop(self):
        with self.bench() as b:
            self.assertEqual(b.install_first_profile(), 0)
            local_releases(b.root)
            from carrier_cdn import integration
            before = list(b.phone.sent_selectors)
            with patch.dict('os.environ', {'CARRIER_CDN_DISABLE':'0'}), \
                    patch('carrier_cdn.discovery.request_json', side_effect=AssertionError('network forbidden')) as request, \
                    b.engine.callbacks(lambda t: None, lambda p,t: False):
                integration.reset_provider()
                plan = b.engine.update_binding_plan()
                self.assertEqual(plan['blockers'], [])
                self.assertEqual(plan['updates'], [])
                self.assertTrue(any('актуален' in text for text in plan['no_update']), plan)
                request.assert_not_called()
            self.assertEqual(b.phone.sent_selectors, before)
            self.assertEqual(b.phone.restarts, 1)

    def recovery_plan(self, b):
        """Seed a verified pre-update recovery point, simulate a later live version.

        This exercises rollback, not successful UPDATE: 74.0 is a simulated
        live version only, no purported Apple bundle of that version is made.
        """
        self.assertEqual(b.install_first_profile(), 0)
        c = b.engine.core
        line = b.engine.read()['lines'][0]
        c.save_recovery_bundle(line, SOURCE, IDENT, VERSION)
        b.phone.sims[0].version = '74.0'
        b.refresh_view()
        with b.engine.callbacks(lambda t: None, lambda p,t: False):
            plan = b.engine.rollback_binding_plan()
        self.assertEqual(plan['blockers'], [])
        self.assertEqual(len(plan['updates']), 1)
        return plan

    def test_rollback_reinstalls_exact_signed_package(self):
        with self.bench() as b:
            plan = self.recovery_plan(b)
            with b.engine.callbacks(lambda t: None, lambda p,t: False):
                self.assertEqual(b.engine.rollback_binding_apply(plan), 0)
            self.assertEqual(b.phone.resets, 1)
            self.assertEqual(b.phone.restarts, 3)
            self.assertEqual((b.phone.sims[0].bundle,b.phone.sims[0].version),(IDENT,VERSION))
            self.assertTrue(b.phone.sims[0].user_active)
            self.assertFalse(b.phone.orphans)

    def test_rollback_rejects_changed_live_profile_before_reset(self):
        with self.bench() as b:
            plan = self.recovery_plan(b)
            b.phone.sims[0].version = '75.0'
            with self.assertRaisesRegex(b.engine.core.BuildError, 'SIM или профиль изменились'):
                b.engine.rollback_binding_apply(plan)
            self.assertEqual(b.phone.resets, 0)
            self.assertEqual(b.phone.restarts, 1)

    def test_rollback_rejects_damaged_recovery_before_reset(self):
        with self.bench() as b:
            plan = self.recovery_plan(b)
            path = b.engine.core.bundle_path(plan['updates'][0]['recovery']['path'])
            (path/'carrier.plist').write_bytes(b'damaged test fixture')
            with self.assertRaisesRegex(b.engine.core.BuildError, 'повреждён'):
                b.engine.rollback_binding_apply(plan)
            self.assertEqual(b.phone.resets, 0)
            self.assertEqual(b.phone.restarts, 1)


if __name__ == '__main__':
    unittest.main()
