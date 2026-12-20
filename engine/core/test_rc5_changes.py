"""RC5 policy and presentation regressions; no USB or network."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock, ANY
import tkinter as tk
from test_gui_backend import FakeCore
from gui_backend import Engine
from gui_app import Window
from carrier_cdn.cache import BundleCache
from carrier_cdn.provider import DynamicProvider

class RC5PolicyTests(unittest.TestCase):
    def test_scoped_history_cache_excludes_other_boards(self):
        import json
        with tempfile.TemporaryDirectory() as td:
            cache=BundleCache(Path(td))
            for device,board in [('iPhone18,2','v54'),('iPhone16,1','d83'),('iPhone18,2','v55')]:
                p=cache.metadata_path(device,'24B156','73.0','MTN_cy.bundle',hardware=board)
                p.parent.mkdir(parents=True)
                p.write_text(json.dumps(dict(device=device,hardware=board,build='24B156',version='73.0',bundle='MTN_cy.bundle',identifier='com.apple.MTN_cy')))
            with patch.object(cache,'get',side_effect=lambda d,b,v,n,i,hardware: Path(d)/b/hardware) as get:
                self.assertEqual(cache.find_identities('com.apple.MTN_cy','73.0',device='iPhone18,2',hardware='V54AP'),[Path('iPhone18,2/24B156/v54')])
                self.assertEqual(get.call_count,1)

    def test_scoped_lookup_fails_closed_on_damaged_matching_metadata(self):
        import tempfile
        from carrier_cdn.errors import IntegrityError
        with tempfile.TemporaryDirectory() as td:
            cache=BundleCache(Path(td))
            broken=cache.metadata_path('iPhone18,2','24B156','73.0','MTN_cy.bundle',hardware='v54')
            broken.parent.mkdir(parents=True);broken.write_text('{}')
            with self.assertRaises(IntegrityError):
                cache.find_identities('com.apple.MTN_cy','73.0',device='iPhone18,2',hardware='V54AP')
        with tempfile.TemporaryDirectory() as td:
            cache=BundleCache(Path(td))
            other=cache.metadata_path('iPhone18,2','24B156','73.0','Other.bundle',hardware='v54')
            other.parent.mkdir(parents=True);other.write_text('{}')
            self.assertEqual(cache.find_identities('com.apple.MTN_cy','73.0',
                                                   device='iPhone18,2',hardware='V54AP'),[])

    def test_scoped_lookup_fails_closed_when_entry_metadata_is_missing(self):
        import tempfile
        from carrier_cdn.errors import IntegrityError
        with tempfile.TemporaryDirectory() as td:
            cache=BundleCache(Path(td))
            entry=cache.entry_dir('iPhone18,2','24B156','73.0','MTN_cy.bundle',hardware='v54')
            entry.mkdir(parents=True)
            with self.assertRaises(IntegrityError):
                cache.find_identities('com.apple.MTN_cy','73.0',
                                      device='iPhone18,2',hardware='V54AP')

    def test_cached_source_not_forced_to_previous_release(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); p=DynamicProvider(index_root=root/'idx',cache_root=root/'cache',offline=True)
            donor=root/'signed.bundle';donor.mkdir();(donor/'carrier.plist').write_text('fixture')
            with patch.object(p.cache,'find_identities',return_value=[donor]), patch.object(p,'find_previous_release_bundle',side_effect=AssertionError('previous-release lookup must not override scoped cache')):
                self.assertEqual(p.find_update_source_bundle('com.apple.MTN_cy','73.0',dict(product='iPhone18,2',hardware='V54AP',build='24C65',version='27.3')),donor)

    def test_semantic_differences_do_not_block_but_warn(self):
        from carrier_cdn import integration
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);old=root/'old';new=root/'new';old.mkdir();new.mkdir()
            (old/'carrier.plist').write_text('old');(new/'carrier.plist').write_text('new')
            c=FakeCore();self.addCleanup(c.tmp.cleanup);c.o['lines']=c.o['lines'][:1]
            c.o['lines'][0].update(bundle_identifier='com.apple.MTN_cy',bundle_version='73.0')
            row=dict(key='new',path='cdn/new',identifier='com.apple.MTN_cy',version='74.0',label='MTN_cy 74.0',compatibility_score=400,cdn=dict(device=c.o['product'],hardware=c.o['hardware'],build=c.o['build']))
            c.profiles=[row];c.require_supported_ios=Mock();c.load_baseline=Mock(return_value={'original':True});c.native_profile=Mock(return_value=None);c.slot_label=Mock(return_value='SIM 1');c.version_tuple=lambda v:tuple(map(int,v.split('.')));c.require_suitable=Mock();c.refuse_unresolved_attempt=Mock();c.profile_compatibility=Mock(return_value=(400,'точная плата'));c.UNSUITABLE_SCORE=50;c.log=Mock()
            p=Mock();p.profiles.return_value=[row];p.materialize.return_value=new;p.find_update_source_bundle.return_value=old;p.find_previous_release_bundle.return_value=old;p.cache.find_identities.return_value=[]
            with patch.object(integration,'provider',return_value=p), patch('carrier_cdn.cache.validate_bundle'),patch('carrier_semantics.compare_bundles',return_value={'blockers':['Изменён APN'],'changes':[]}):
                plan=Engine(c).update_binding_plan()
            self.assertEqual(plan['blockers'],[],plan)
            self.assertEqual(len(plan['updates']),1,plan)
            self.assertIn('Изменён APN',' '.join(plan['updates'][0]['changes']))
            self.assertIn('риск',' '.join(plan['warnings']).lower())

class RC5PresentationTests(unittest.TestCase):
    def setUp(self):
        self.core=FakeCore();self.addCleanup(self.core.tmp.cleanup)
        # Keep the user's real macOS preference file out of the test: it
        # carries a previously chosen theme and must neither be read nor
        # written here.
        prefs=patch('gui_polish.prefs_path',side_effect=lambda legacy:legacy)
        prefs.start();self.addCleanup(prefs.stop)
        self.root=tk.Tk();self.addCleanup(self.root.destroy)
        self.app=Window(self.root,Engine(self.core),autoload=False);self.root.update()
    def test_no_notes_column(self):
        self.assertNotIn('notes',self.app.tree['columns'])
        self.assertLess(self.root.winfo_width(),1600)
        self.assertLess(self.root.winfo_height(),980)
    def test_system_theme_and_manual_override(self):
        self.assertEqual(self.app.theme_choice.get(),'Системная')
        with patch('gui_app.system_theme',return_value='dark'):
            self.app._refresh_system_theme(force=True)
            self.assertEqual(self.app.theme.get(),'dark')
        self.app.theme_choice.set('Светлая');self.app.save_settings()
        with patch('gui_app.system_theme',return_value='dark'):
            self.app._refresh_system_theme(force=True)
            self.assertEqual(self.app.theme.get(),'light')
        self.app.theme_choice.set('Системная')
        with patch('gui_app.system_theme',return_value='dark'):
            self.app.save_settings()
            self.assertEqual(self.app.theme.get(),'dark')
        with patch('gui_app.system_theme',return_value='light'):
            self.app._refresh_system_theme(force=True)
            self.assertEqual(self.app.theme.get(),'light')

class SignedUpdatePolicyTests(unittest.TestCase):
    """Use genuine signed fixture bytes; mock only unavailable core/transport calls."""
    def setUp(self):
        import shutil
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.old=self.root/'old.bundle';self.new=self.root/'new.bundle'
        fixtures=Path(__file__).parent/'tests/fixtures/update_pair'
        shutil.copytree(fixtures/'old.bundle',self.old);shutil.copytree(fixtures/'new.bundle',self.new)
        self.c=FakeCore();self.addCleanup(self.c.tmp.cleanup)
        self.c.o.update(product='iPhone19,2',hardware='V63AP',version='27.2.1',build='24B156')
        self.c.o['lines']=self.c.o['lines'][:1]
        self.c.o['lines'][0].update(product='iPhone19,2',hardware='V63AP',version='27.2.1',build='24B156',bundle_identifier='com.apple.1and1_de',bundle_version='72.0')
        self.row=dict(key='new',path='cdn/new',identifier='com.apple.1and1_de',version='73.0',label='1and1_de 73.0',compatibility_score=400,cdn=dict(device='iPhone19,2',hardware='v63',build='24B156'))
        self.c.profiles=[self.row]
        self.c.require_supported_ios=Mock();self.c.load_baseline=Mock(return_value={'original':True})
        self.c.native_profile=Mock(return_value=None);self.c.slot_label=lambda s:'SIM 1' if s=='kOne' else 'SIM 2'
        self.c.version_tuple=lambda v:tuple(map(int,v.split('.')))
        self.c.require_suitable=Mock();self.c.refuse_unresolved_attempt=Mock();self.c.profile_compatibility=Mock(return_value=(400,'точная плата'));self.c.UNSUITABLE_SCORE=50;self.c.log=Mock()
        self.provider=Mock();self.provider.profiles.return_value=[self.row];self.provider.materialize.return_value=self.new;self.provider.find_update_source_bundle.return_value=self.old
        self.engine=Engine(self.c)
    def plan(self):
        with patch('carrier_cdn.integration.provider',return_value=self.provider):
            return self.engine.update_binding_plan()
    def test_signed_pair_and_optional_semantics_failure(self):
        from carrier_semantics import bundle_digest
        with patch('carrier_semantics.compare_bundles',side_effect=ValueError('unknown functional field')):
            plan=self.plan()
        self.assertEqual(plan['blockers'],[],plan)
        self.assertEqual(len(plan['updates']),1)
        self.assertEqual(plan['updates'][0]['current_digest'],bundle_digest(self.old))
        self.assertEqual(plan['updates'][0]['candidate_digest'],bundle_digest(self.new))
        self.assertIn('unknown functional field',' '.join(plan['updates'][0]['changes']))
        self.assertTrue(any(x.kwargs['result']=='available' for x in self.c.log.call_args_list))
    def test_bad_apple_signature_still_blocks(self):
        p=self.new/'carrier.plist';p.write_bytes(p.read_bytes()+b'changed')
        plan=self.plan()
        self.assertFalse(plan['updates']);self.assertTrue(plan['blockers'])
        self.assertFalse(plan['no_update'])
    def test_unresolved_attempt_is_not_reported_as_no_update(self):
        c=self.c
        c.native_profile=Mock(return_value={'identifier':'com.apple.1and1_de','version':'72.0'})
        c.refuse_unresolved_attempt=Mock(side_effect=c.BuildError('прошлая установка не доведена'))
        plan=self.plan()
        self.assertEqual(plan['updates'],[]);self.assertEqual(plan['no_update'],[])
        self.assertTrue(any('прошлая установка' in b for b in plan['blockers']),plan)

    def test_update_plan_blocks_pending_recovery_from_another_iphone(self):
        from carrier_semantics import bundle_digest
        c=self.c
        c.pending_recovery_bundle_state=Mock(return_value=('valid',{
            'path':'recovery/pending','digest':bundle_digest(self.old),
            'identifier':'com.apple.1and1_de','version':'72.0',
            'device':{'udid':'another-phone','product':c.o['product'],'hardware':c.o['hardware']}},''))
        plan=self.plan()
        self.assertEqual(plan['updates'],[])
        self.assertTrue(any('другом iPhone' in b for b in plan['blockers']),plan)

    def test_foreign_pending_blocks_only_its_own_sim(self):
        from carrier_semantics import bundle_digest
        c=self.c
        self.c.o['lines'].append(dict(self.c.o['lines'][0],slot='kTwo',imsi='other-imsi',iccid='other-iccid'))
        foreign={'path':'recovery/pending','digest':bundle_digest(self.old),
                 'identifier':'com.apple.1and1_de','version':'72.0',
                 'device':{'udid':'another-phone','product':c.o['product'],'hardware':c.o['hardware']}}
        c.pending_recovery_bundle_state=Mock(
            side_effect=lambda line: ('valid',dict(foreign),'') if line['slot']=='kOne' else ('absent',None,''))
        plan=self.plan()
        self.assertEqual([x['slot'] for x in plan['updates']],['kTwo'],plan)
        self.assertTrue(any('другом iPhone' in b for b in plan['blockers']),plan)

    def test_update_plan_blocks_damaged_pending_device_metadata(self):
        c=self.c
        c.pending_recovery_bundle_state=Mock(
            return_value=('damaged',None,'метаданные устройства восстановления повреждены: в поле device нет udid'))
        plan=self.plan()
        self.assertEqual(plan['updates'],[])
        self.assertTrue(any('повреждена' in b and 'udid' in b for b in plan['blockers']),plan)

    def test_update_plan_allows_legacy_pending_without_device(self):
        from carrier_semantics import bundle_digest
        c=self.c
        c.pending_recovery_bundle_state=Mock(return_value=('valid',{
            'path':'recovery/pending','digest':bundle_digest(self.old),
            'identifier':'com.apple.1and1_de','version':'72.0'},''))
        plan=self.plan()
        self.assertEqual(plan['blockers'],[],plan)
        self.assertEqual(len(plan['updates']),1,plan)

    def test_update_apply_rejects_pending_recovery_from_another_iphone(self):
        plan=self.plan();c=self.c
        self.assertEqual(len(plan['updates']),1)
        c.load_binding=Mock(return_value=None)
        c.recovery_dir=Mock(return_value=self.root/'recovery')
        c.pending_recovery_bundle_state=Mock(return_value=('valid',{
            'path':'recovery/pending','digest':'x','identifier':'com.apple.1and1_de','version':'72.0',
            'device':{'udid':'another-phone','product':c.o['product'],'hardware':c.o['hardware']}},''))
        c.execute_plan=Mock()
        with self.assertRaisesRegex(c.BuildError,'другом iPhone'):
            self.engine.update_binding_apply(plan)
        c.execute_plan.assert_not_called()

    def test_update_apply_rejects_damaged_pending_metadata(self):
        plan=self.plan();c=self.c
        c.load_binding=Mock(return_value=None)
        c.recovery_dir=Mock(return_value=self.root/'recovery')
        c.pending_recovery_bundle_state=Mock(
            return_value=('damaged',None,'контрольная сумма пакета не совпадает'))
        c.execute_plan=Mock()
        with self.assertRaisesRegex(c.BuildError,'повреждена'):
            self.engine.update_binding_apply(plan)
        c.execute_plan.assert_not_called()

    def test_update_apply_reuses_legacy_pending_without_device(self):
        plan=self.plan();c=self.c
        item=plan['updates'][0]
        c.load_binding=Mock(return_value=None)
        c.recovery_dir=Mock(return_value=self.root/'recovery')
        c.pending_recovery_bundle_state=Mock(return_value=('valid',{
            'path':'recovery/pending','digest':item['current_digest'],
            'identifier':'com.apple.1and1_de','version':'72.0'},''))
        c.build_plan=Mock(return_value=[])
        c.execute_plan=Mock()
        with self.assertRaisesRegex(c.BuildError,'Не удалось подготовить'):
            self.engine.update_binding_apply(plan)
        c.execute_plan.assert_not_called()

    def test_update_plan_does_not_require_saved_baseline(self):
        self.c.load_baseline=Mock(return_value=None)
        plan=self.plan()
        self.assertEqual(plan['blockers'],[],plan)
        self.assertEqual(len(plan['updates']),1,plan)

    def test_update_apply_records_missing_baseline_before_planning(self):
        plan=self.plan();c=self.c
        c.load_baseline=Mock(return_value=None)
        c.remember_baseline=Mock(return_value={'bundle_identifier':'com.apple.1and1_de','bundle_version':'72.0'})
        c.load_binding=Mock(return_value=None)
        c.build_plan=Mock(return_value=[])
        c.execute_plan=Mock()
        with self.assertRaisesRegex(c.BuildError,'Не удалось подготовить'):
            self.engine.update_binding_apply(plan)
        c.remember_baseline.assert_called_once()
        record=c.remember_baseline.call_args.args[0]
        self.assertEqual(record['bundle_identifier'],'com.apple.1and1_de')
        self.assertEqual(record['bundle_version'],'72.0')
        self.assertEqual(record['product'],'iPhone19,2')
        self.assertEqual(record['hardware'],'V63AP')
        self.assertEqual(record['version'],'27.2.1')
        self.assertEqual(record['build'],'24B156')
        self.assertEqual(record['udid'],'test-device')
        self.assertEqual(c.remember_baseline.call_args.kwargs,
                         {'allow_current':True,'allow_legacy_prompt':False})
        c.execute_plan.assert_not_called()

    def test_update_apply_reports_baseline_recording_exception(self):
        plan=self.plan();c=self.c
        c.load_baseline=Mock(return_value=None)
        c.remember_baseline=Mock(side_effect=c.BuildError('диск недоступен'))
        c.load_binding=Mock(return_value=None)
        c.build_plan=Mock(return_value=[])
        c.execute_plan=Mock()
        with self.assertRaisesRegex(c.BuildError,'не удалось сохранить исходный профиль: диск недоступен'):
            self.engine.update_binding_apply(plan)
        c.build_plan.assert_not_called()
        c.execute_plan.assert_not_called()

    def test_update_apply_refuses_when_second_sim_baseline_fails(self):
        self.c.o['lines'].append(dict(self.c.o['lines'][0],slot='kTwo',imsi='imsi2',iccid='iccid2'))
        plan=self.plan();c=self.c
        self.assertEqual(len(plan['updates']),2,plan)
        c.load_baseline=Mock(return_value=None)
        c.remember_baseline=Mock(side_effect=[
            {'bundle_identifier':'com.apple.1and1_de','bundle_version':'72.0'},None])
        c.load_binding=Mock(return_value=None)
        c.build_plan=Mock(return_value=[])
        c.execute_plan=Mock()
        with self.assertRaisesRegex(c.BuildError,'не удалось сохранить исходный профиль'):
            self.engine.update_binding_apply(plan)
        self.assertEqual(c.remember_baseline.call_count,2)
        c.build_plan.assert_not_called()
        c.execute_plan.assert_not_called()

    def test_update_apply_keeps_an_existing_baseline(self):
        plan=self.plan();c=self.c
        c.load_baseline=Mock(return_value={'bundle_identifier':'com.apple.1and1_de','bundle_version':'71.0'})
        c.remember_baseline=Mock()
        c.load_binding=Mock(return_value=None)
        c.build_plan=Mock(return_value=[])
        c.execute_plan=Mock()
        with self.assertRaisesRegex(c.BuildError,'Не удалось подготовить'):
            self.engine.update_binding_apply(plan)
        c.remember_baseline.assert_not_called()

    def test_update_apply_refuses_when_baseline_cannot_be_recorded(self):
        plan=self.plan();c=self.c
        c.load_baseline=Mock(return_value=None)
        c.remember_baseline=Mock(return_value=None)
        c.load_binding=Mock(return_value=None)
        c.build_plan=Mock(return_value=[])
        c.execute_plan=Mock()
        with self.assertRaisesRegex(c.BuildError,'не удалось сохранить исходный профиль'):
            self.engine.update_binding_apply(plan)
        c.build_plan.assert_not_called()
        c.execute_plan.assert_not_called()

    def test_missing_rollback_is_blocker_not_no_update(self):
        self.provider.find_update_source_bundle.side_effect=ValueError('old package not cached')
        plan=self.plan()
        self.assertEqual(plan['updates'],[]);self.assertEqual(plan['no_update'],[])
        self.assertIn('old package not cached',' '.join(plan['blockers']))
    def test_latest_version_does_not_need_old_package(self):
        self.row['version']='72.0'
        plan=self.plan()
        self.assertEqual(plan['blockers'],[]);self.assertEqual(plan['updates'],[])
        self.assertIn('актуален',' '.join(plan['no_update']))
        self.provider.find_update_source_bundle.assert_not_called()
    def test_wrong_board_not_offered(self):
        self.row['cdn']['hardware']='d83'
        plan=self.plan()
        self.assertTrue(plan['blockers']);self.assertFalse(plan['updates'])
        self.provider.materialize.assert_not_called()
    def test_one_sim_can_update_while_other_is_excluded(self):
        second=dict(self.c.o['lines'][0],slot='kTwo',imsi='other-imsi',iccid='other-iccid',bundle_identifier='com.apple.Telia_dk',bundle_version='68.0')
        self.c.o['lines'].append(second)
        plan=self.plan()
        self.assertEqual([x['slot'] for x in plan['updates']],['kOne'])
        self.assertIn('Telia_dk',' '.join(plan['blockers']))
    def test_expert_update_allows_incompatible_candidate_and_warns(self):
        self.row['compatibility_score'] = 50
        self.c.install_compatibility = Mock()
        self.c.source_compatibility_warnings = Mock(return_value=[])
        self.c.profile_compatibility = Mock(return_value=(50, 'общие настройки; отдельного override платы нет'))
        self.engine.expert_mode = True
        plan = self.plan()
        self.assertEqual(plan['blockers'], [], plan)
        self.assertEqual(len(plan['updates']), 1, plan)
        self.assertIn('несовместим', ' '.join(plan['warnings']))
        self.assertIn('несовместим', ' '.join(plan['updates'][0]['changes']))
        self.provider.find_update_source_bundle.assert_called_with(
            'com.apple.1and1_de', '72.0', self.c.o, progress=ANY, expert=True)

    def test_expert_update_allows_older_version_and_apply_still_stock_checks(self):
        c = self.c
        c.o['lines'][0]['bundle_version'] = '73.0'
        self.row['version'] = '72.0'
        self.provider.materialize.return_value = self.old
        self.provider.find_update_source_bundle.return_value = self.new
        c.install_compatibility = Mock()
        c.source_compatibility_warnings = Mock(return_value=[])
        with patch('carrier_cdn.integration.provider', return_value=self.provider), \
                patch('carrier_cdn.cache.validate_bundle'), \
                patch('carrier_semantics.compare_bundles',
                      return_value={'changes': ['APN изменён'], 'blockers': []}):
            self.engine.expert_mode = False
            stock_plan = self.engine.update_binding_plan()
            self.assertEqual(stock_plan['updates'], [])
            self.assertTrue(any('старый пакет' in b for b in stock_plan['blockers']), stock_plan)
            self.engine.expert_mode = True
            plan = self.engine.update_binding_plan()
        self.assertEqual(plan['blockers'], [], plan)
        self.assertEqual(len(plan['updates']), 1, plan)
        self.assertEqual(plan['updates'][0]['profile']['version'], '72.0')
        self.assertIn('понижение версии', ' '.join(plan['warnings']))
        self.assertIn('понижение версии', ' '.join(plan['updates'][0]['changes']))

        c.load_binding = Mock(return_value=None)
        c.build_plan = Mock(return_value=[])
        c.execute_plan = Mock()
        with patch('carrier_cdn.cache.validate_bundle'):
            self.engine.expert_mode = False
            with self.assertRaisesRegex(c.BuildError, 'более новой версии'):
                self.engine.update_binding_apply(plan)
            c.build_plan.assert_not_called()
            self.engine.expert_mode = True
            with self.assertRaisesRegex(c.BuildError, 'Не удалось подготовить'):
                self.engine.update_binding_apply(plan)
            c.build_plan.assert_called_once()
            self.assertTrue(c.build_plan.call_args.kwargs['expert'])
        c.execute_plan.assert_not_called()

    def test_expert_update_allows_telia_historical_and_same_version_with_warning(self):
        c = self.c
        c.o['lines'][0].update(bundle_identifier='com.apple.Telia_dk', bundle_version='68.0')
        self.row.update(identifier='com.apple.Telia_dk', version='68.0')
        c.install_compatibility = Mock()
        c.source_compatibility_warnings = Mock(return_value=[])
        with patch('carrier_cdn.integration.provider', return_value=self.provider), \
                patch('carrier_cdn.cache.validate_bundle'), \
                patch('carrier_semantics.compare_bundles',
                      return_value={'changes': [], 'blockers': []}):
            self.engine.expert_mode = False
            stock_plan = self.engine.update_binding_plan()
            self.assertEqual(stock_plan['updates'], [])
            self.assertTrue(any('UPDATE отключён' in b for b in stock_plan['blockers']), stock_plan)
            self.engine.expert_mode = True
            plan = self.engine.update_binding_plan()
        self.assertEqual(plan['blockers'], [], plan)
        self.assertEqual(len(plan['updates']), 1, plan)
        text = ' '.join(plan['warnings']) + ' ' + ' '.join(plan['updates'][0]['changes'])
        self.assertIn('Telia_dk', text)
        self.assertIn('экспертном режиме', text)
        self.assertIn('повторная установка', text)

    def test_expert_source_warning_uses_selected_candidate_not_skipped_row(self):
        self.row['compatibility_score'] = 50
        older = dict(self.row, key='old', version='70.0', title='older')
        self.provider.profiles.return_value = [self.row, older]
        self.c.install_compatibility = Mock()
        self.c.source_compatibility_warnings = Mock(return_value=['источник старого пакета'])
        self.c.profile_compatibility = Mock(return_value=(50, 'общие настройки'))
        self.engine.expert_mode = True
        plan = self.plan()
        self.assertEqual(plan['blockers'], [], plan)
        self.assertEqual(len(plan['updates']), 1, plan)
        self.c.source_compatibility_warnings.assert_called_once_with(self.row, ANY)

    def test_stale_snapshot_blocks_update_plan_until_refresh(self):
        self.assertEqual(len(self.plan()['updates']), 1)
        self.engine.snapshot = dict(self.c.o, build='24B999')
        with self.assertRaisesRegex(self.c.BuildError, 'изменились'):
            self.plan()

    def test_real_rollback_ipcc_can_be_prepared_from_signed_old_bundle(self):
        import argparse,json,zipfile
        from tools.build_selector_ipcc import build_selection
        target=self.root/'rollback-ipcc'
        state=dict(self.c.o['lines'][0],imsi='262010000000001',iccid='8949010000000000011')
        args=argparse.Namespace(donor=self.old,donor_identifier='com.apple.1and1_de',donor_slug='rc5-old',legacy_donor=False,donor_channel='stable',catalog_build='',static_only=False,state=state,state_json=None,output=target)
        self.assertEqual(build_selection(args),0)
        manifest=json.loads((target/'manifest.json').read_text())
        self.assertEqual(manifest['packages'][0]['bundle_version'],'72.0')
        self.assertEqual(manifest['target']['hardware'],'V63AP')
        ipcc=next(target.glob('*.ipcc'))
        with zipfile.ZipFile(ipcc) as z:self.assertIsNone(z.testzip())
    def test_corrupted_scoped_cache_is_not_silently_ignored(self):
        cache=BundleCache(self.root/'cache')
        cache.put(self.old,'iPhone19,2','24B100','72.0','1and1_de.bundle','com.apple.1and1_de','https://updates.cdn-apple.com/fixture',hardware='v63')
        self.assertEqual(len(cache.find_identities('com.apple.1and1_de','72.0',device='iPhone19,2',hardware='V63AP')),1)
        path=cache.metadata_path('iPhone19,2','24B100','72.0','1and1_de.bundle',hardware='v63');path.write_text('{')
        from carrier_cdn.errors import IntegrityError
        with self.assertRaises(IntegrityError):cache.find_identities('com.apple.1and1_de','72.0',device='iPhone19,2',hardware='V63AP')
    def test_apply_does_not_send_if_rollback_preparation_fails(self):
        from carrier_semantics import bundle_digest
        import asyncio,shutil
        plan=self.plan();self.assertEqual(len(plan['updates']),1,plan)
        c=self.c;recovery=self.root/'recovery';recovery.mkdir()
        c.load_binding=Mock(return_value=None);c.recovery_dir=Mock(return_value=recovery)
        saved={}
        def save(line,source,identifier,version,**kwargs):
            shutil.copytree(source,recovery/'pending');saved.update(path='recovery/pending',digest=bundle_digest(source),identifier=identifier,version=version);return saved['path']
        def discard(line):
            shutil.rmtree(recovery/'pending');saved.clear()
        c.load_pending_recovery_bundle=Mock(side_effect=lambda line:dict(saved) if saved else None)
        c.save_recovery_bundle=Mock(side_effect=save);c.discard_recovery_pending=Mock(side_effect=discard)
        c.build_plan=Mock(return_value=[('prepared',)])
        c.bundle_path=Mock(return_value=recovery/'pending')
        c.prepare_package=Mock(side_effect=ValueError('rollback IPCC preparation failed'))
        c.execute_plan=__import__('unittest.mock',fromlist=['AsyncMock']).AsyncMock()
        with self.assertRaisesRegex(ValueError,'rollback IPCC preparation failed'):self.engine.update_binding_apply(plan)
        c.execute_plan.assert_not_awaited();c.discard_recovery_pending.assert_called_once()
        self.assertFalse((recovery/'pending').exists())

    def test_update_revalidates_prepared_recovery_target_before_send(self):
        from carrier_semantics import bundle_digest
        from unittest.mock import AsyncMock
        import shutil
        plan=self.plan();c=self.c
        self.assertEqual(len(plan['updates']),1,plan)
        recovery=self.root/'recovery';recovery.mkdir()
        c.load_binding=Mock(return_value=None);c.recovery_dir=Mock(return_value=recovery)
        saved={}
        def save(line,source,identifier,version,**kwargs):
            shutil.copytree(source,recovery/'pending')
            saved.update(path='recovery/pending',digest=bundle_digest(source),identifier=identifier,version=version)
            return saved['path']
        def discard(line):
            shutil.rmtree(recovery/'pending');saved.clear()
        c.load_pending_recovery_bundle=Mock(side_effect=lambda line:dict(saved) if saved else None)
        c.save_recovery_bundle=Mock(side_effect=save);c.discard_recovery_pending=Mock(side_effect=discard)
        c.build_plan=Mock(return_value=[('prepared',)])
        c.bundle_path=Mock(return_value=recovery/'pending')
        c.prepare_package=Mock(return_value=self.root/'prepared')
        c.load_manifest=Mock(return_value={'selector_sha256':c.selector_digest(c.o['lines'][0])})
        c.check_state=Mock()
        c._require_manifest_target=Mock(side_effect=c.BuildError('recovery prepared for another build'))
        c.package_entry_for=Mock(return_value={'bundle_identifier':'com.apple.1and1_de','bundle_version':'72.0'})
        c.inspect_package=Mock(return_value=b'prepared')
        c.execute_plan=AsyncMock(return_value=0);c.BINDING_BOUND='bound'
        with patch.object(self.engine,'_profiles',side_effect=AssertionError('historical catalog must not be reloaded')):
            with self.assertRaisesRegex(c.BuildError,'recovery prepared for another build'):
                self.engine.update_binding_apply(plan)
        c.execute_plan.assert_not_awaited()
        self.assertEqual(c.build_plan.call_args.args[0],[])
        self.assertTrue(c.build_plan.call_args.kwargs['preserve_baseline'])
        c.discard_recovery_pending.assert_called_once()
        self.assertFalse((recovery/'pending').exists())

    def rollback_fixture(self):
        from carrier_semantics import bundle_digest
        from unittest.mock import AsyncMock
        c=self.c
        c.o['lines'][0]['bundle_version']='73.0'
        line=dict(c.o['lines'][0]); digest=bundle_digest(self.old)
        recovery=dict(path='recovery/old',identifier='com.apple.1and1_de',version='72.0',digest=digest)
        c.load_baseline=Mock(return_value=dict(bundle_identifier='com.apple.VimpelCom_ru',bundle_version='73.0'))
        c.load_pending_recovery_bundle=Mock(return_value=None)
        c.load_recovery_bundle=Mock(return_value=recovery)
        c.bundle_path=Mock(return_value=self.old)
        c.exact_profile=Mock(return_value=None)
        c.compatible_original_profile=Mock(return_value=None)
        c.prepare_package=Mock(return_value=self.root/'prepared')
        c.load_manifest=Mock(return_value={'selector_sha256':c.selector_digest(line)})
        c.inspect_package=Mock(return_value=b'prepared')
        c.check_state=Mock()
        c._require_manifest_target=Mock()
        c.package_entry_for=Mock(return_value={'bundle_identifier':recovery['identifier'],'bundle_version':recovery['version']})
        c.build_reset_items=Mock(return_value=[{'state':line}])
        async def reset(items):
            c.o['lines'][0].update(bundle_identifier='com.apple.VimpelCom_ru',bundle_version='74.0')
            return 0
        c.execute_reset=AsyncMock(side_effect=reset)
        c.build_plan=Mock(return_value=[('prepared',)])
        c.execute_plan=AsyncMock(return_value=0)
        plan=self.engine.rollback_binding_plan()
        self.assertEqual(plan['blockers'],[],plan)
        self.assertEqual(len(plan['updates']),1)
        return plan,recovery

    def test_rollback_prepares_exact_recovery_without_old_native_package(self):
        plan,recovery=self.rollback_fixture();c=self.c
        order=[]
        c.prepare_package.side_effect=lambda *a,**k:order.append('prepare') or self.root/'prepared'
        original_reset=c.execute_reset.side_effect
        async def reset(items):
            order.append('reset');return await original_reset(items)
        c.execute_reset.side_effect=reset
        self.assertEqual(self.engine.rollback_binding_apply(plan),0)
        self.assertEqual(order,['prepare','reset'])
        self.assertEqual(c.prepare_package.call_args.args[0]['package_digest'],recovery['digest'])
        c.exact_profile.assert_not_called();c.compatible_original_profile.assert_not_called()
        c.check_state.assert_called_once();c._require_manifest_target.assert_called_once()
        self.assertEqual(c.build_plan.call_args.args[0],[])
        self.assertTrue(c.build_plan.call_args.kwargs['preserve_baseline'])
        self.assertEqual(c.build_plan.call_args.args[2]['kOne']['package_digest'],recovery['digest'])
        c.execute_plan.assert_awaited_once()

    def _confirmed_reset_fixture(self):
        plan,recovery=self.rollback_fixture();c=self.c
        recovery['device']=dict(plan['overview'])
        c.BINDING_UNBOUND='unbound'
        c.load_binding=Mock(return_value={'status':'unbound','reason':'reset-confirmed','attempt':'reset-verified',
                                          'device_proof':c.device_proof(plan['overview'])})
        c.native_profile=Mock(return_value={'identifier':'com.apple.VimpelCom_ru','version':'74.0'})
        c.o['lines'][0].update(bundle_identifier='com.apple.VimpelCom_ru',bundle_version='74.0')
        return self.engine.rollback_binding_plan(),recovery

    def test_resume_confirmed_reset_skips_reset_and_preserves_exact_recovery(self):
        plan,recovery=self._confirmed_reset_fixture();c=self.c
        self.assertTrue(plan['updates'][0].get('resume_reset'))
        self.assertEqual(self.engine.rollback_binding_apply(plan),0)
        c.execute_reset.assert_not_awaited()
        c.build_reset_items.assert_not_called()
        self.assertEqual(c.build_plan.call_args.args[2]['kOne']['package_digest'],recovery['digest'])
        c.execute_plan.assert_awaited_once()

    def test_resume_after_pretransfer_failure_preserves_reset_attempt(self):
        plan,recovery=self._confirmed_reset_fixture();c=self.c
        c.load_binding.return_value['reason']='send-not-started'
        plan=self.engine.rollback_binding_plan()
        self.assertEqual(plan['updates'][0]['resume_reset'],'reset-verified')
        self.assertEqual(self.engine.rollback_binding_apply(plan),0)
        c.execute_reset.assert_not_awaited();c.build_reset_items.assert_not_called()
        c.execute_plan.assert_awaited_once()

    def test_mixed_rollback_resets_only_the_line_still_bound(self):
        plan,recovery=self._confirmed_reset_fixture();c=self.c
        first=c.o['lines'][0]
        second=dict(first,slot='kTwo',imsi='imsi1',iccid='iccid1',
                    bundle_identifier='com.apple.1and1_de',bundle_version='73.0')
        c.o['lines'].append(second)
        reset_record={'status':'unbound','reason':'send-not-started','attempt':'reset-verified',
                      'device_proof':c.device_proof(c.o)}
        c.load_binding.side_effect=lambda line: reset_record if line['imsi']==first['imsi'] else {'status':'bound','reason':'install-verified','attempt':'bound-second'}
        c.build_reset_items.side_effect=lambda catalog,lines:[{'state':line} for line in lines]
        async def reset(items):
            self.assertEqual([x['state']['slot'] for x in items],['kTwo'])
            second.update(bundle_identifier='com.apple.VimpelCom_ru',bundle_version='74.0')
            return 0
        c.execute_reset.side_effect=reset
        plan=self.engine.rollback_binding_plan()
        self.assertEqual([bool(x.get('resume_reset')) for x in plan['updates']],[True,False])
        self.assertEqual(self.engine.rollback_binding_apply(plan),0)
        c.execute_reset.assert_awaited_once()
        self.assertEqual([line['slot'] for line in c.build_plan.call_args.args[1]],['kOne','kTwo'])

    def test_resume_rechecks_reset_record_before_any_write(self):
        plan,_=self._confirmed_reset_fixture();c=self.c
        c.load_binding.return_value={'status':'bound','reason':'install-verified','attempt':'other'}
        with self.assertRaises(c.BuildError):self.engine.rollback_binding_apply(plan)
        c.execute_reset.assert_not_awaited();c.execute_plan.assert_not_awaited()

    def test_native_identity_alone_is_not_reset_proof(self):
        plan,_=self._confirmed_reset_fixture();c=self.c
        c.load_binding.return_value=None
        plan=self.engine.rollback_binding_plan()
        self.assertFalse(plan['updates'][0].get('resume_reset'))

    def test_resume_requires_matching_device_and_native_version(self):
        plan,recovery=self._confirmed_reset_fixture();c=self.c
        # A recovery saved on another iPhone is now blocked before any RESET,
        # not merely denied a resumed RESET.
        recovery['device']=dict(plan['overview'],udid='another-phone')
        blocked=self.engine.rollback_binding_plan()
        self.assertEqual(blocked['updates'],[])
        self.assertTrue(any('другом iPhone' in b for b in blocked['blockers']),blocked)
        recovery['device']=dict(plan['overview'])
        c.native_profile.return_value={'identifier':'com.apple.VimpelCom_ru','version':'73.0'}
        self.assertFalse(self.engine.rollback_binding_plan()['updates'][0].get('resume_reset'))

    def test_rollback_preparation_failure_never_resets(self):
        plan,_=self.rollback_fixture();c=self.c
        c.prepare_package.side_effect=ValueError('recovery IPCC cannot be prepared')
        with self.assertRaisesRegex(ValueError,'recovery IPCC cannot be prepared'):
            self.engine.rollback_binding_apply(plan)
        c.execute_reset.assert_not_awaited();c.execute_plan.assert_not_awaited()

    def test_rollback_wrong_prepared_manifest_never_resets(self):
        plan,_=self.rollback_fixture();c=self.c
        c.package_entry_for.return_value={'bundle_identifier':'com.apple.1and1_de','bundle_version':'99.0'}
        with self.assertRaisesRegex(c.BuildError,'пакет восстановления'):
            self.engine.rollback_binding_apply(plan)
        c.execute_reset.assert_not_awaited();c.execute_plan.assert_not_awaited()

    def test_resume_rejects_a_reset_record_from_another_phone(self):
        plan,_recovery=self._confirmed_reset_fixture();c=self.c
        c.load_binding.return_value['device_proof']='proof:OTHER|iPhone16,1|D83AP'
        plan=self.engine.rollback_binding_plan()
        self.assertFalse(plan['updates'][0].get('resume_reset'))
        self.assertEqual(self.engine.rollback_binding_apply(plan),0)
        c.execute_reset.assert_awaited_once()

    def test_resume_stays_valid_after_an_ios_upgrade_on_the_same_phone(self):
        plan,recovery=self._confirmed_reset_fixture();c=self.c
        recovery['device']=dict(plan['overview'],version='27.2',build='24B100')
        plan=self.engine.rollback_binding_plan()
        self.assertTrue(plan['updates'][0].get('resume_reset'))
        self.assertEqual(self.engine.rollback_binding_apply(plan),0)
        c.execute_reset.assert_not_awaited()

    def test_resume_survives_a_missing_builtin_profile(self):
        # iOS has no built-in profile of its own for this SIM: the core judges
        # such a RESET by the iPhone log, so the durable confirmed-unbound
        # record is the evidence and the RESET is not repeated.
        plan,_recovery=self._confirmed_reset_fixture();c=self.c
        c.native_profile=Mock(return_value=None)
        plan=self.engine.rollback_binding_plan()
        self.assertTrue(plan['updates'][0].get('resume_reset'))
        self.assertEqual(self.engine.rollback_binding_apply(plan),0)
        c.execute_reset.assert_not_awaited()

    def test_rollback_rejects_recovery_saved_on_another_iphone(self):
        plan,recovery=self.rollback_fixture();c=self.c
        recovery['device']=dict(plan['overview'],udid='another-phone')
        plan=self.engine.rollback_binding_plan()
        self.assertEqual(plan['updates'],[])
        self.assertTrue(any('другом iPhone' in b for b in plan['blockers']),plan)
        with self.assertRaisesRegex(c.BuildError,'другом iPhone'):
            self.engine.rollback_binding_apply(
                dict(plan,updates=[dict(recovery=recovery,line=dict(c.o['lines'][0]),slot='kOne',
                                        profile={'path':recovery['path'],'identifier':recovery['identifier'],
                                                 'version':recovery['version']})]))
        c.execute_reset.assert_not_awaited()

    def test_rollback_allows_recovery_after_an_ios_upgrade_on_same_phone(self):
        plan,recovery=self.rollback_fixture();c=self.c
        recovery['device']=dict(plan['overview'],version='27.2',build='24B100')
        plan=self.engine.rollback_binding_plan()
        self.assertEqual(len(plan['updates']),1,plan)

    def test_damaged_active_with_valid_pending_still_offers_the_recovery(self):
        plan,recovery=self.rollback_fixture();c=self.c
        c.pending_recovery_bundle_state=Mock(return_value=('valid',recovery,''))
        c.recovery_bundle_state=Mock(return_value=('damaged',None,'контрольная сумма пакета не совпадает'))
        plan=self.engine.rollback_binding_plan()
        self.assertEqual(plan['blockers'],[],plan)
        self.assertEqual(len(plan['updates']),1,plan)
        self.assertEqual(plan['updates'][0]['recovery'],recovery)
        self.assertEqual(self.engine.rollback_binding_apply(plan),0)

    def test_damaged_active_recovery_blocks_with_a_reason(self):
        plan,recovery=self.rollback_fixture();c=self.c
        c.load_recovery_bundle.return_value=None
        c.recovery_bundle_state=Mock(
            return_value=('damaged',None,'контрольная сумма пакета не совпадает'))
        plan=self.engine.rollback_binding_plan()
        self.assertEqual(plan['updates'],[])
        self.assertTrue(any('контрольная сумма' in b for b in plan['blockers']),plan)

    def test_damaged_recovery_of_one_sim_does_not_block_the_other(self):
        plan,recovery=self._confirmed_reset_fixture();c=self.c
        first=c.o['lines'][0]
        c.o['lines'].append(dict(first,slot='kTwo',imsi='imsi1',iccid='iccid1'))
        original=c.recovery_bundle_state
        def state(line):
            if line['imsi']==first['imsi']:
                return ('damaged',None,'контрольная сумма пакета не совпадает')
            return original(line)
        c.recovery_bundle_state=Mock(side_effect=state)
        plan=self.engine.rollback_binding_plan()
        self.assertEqual(len(plan['updates']),1,plan)
        self.assertTrue(any(str(b).startswith('SIM 1') and 'контрольная сумма' in str(b)
                            for b in plan['blockers']),plan)

    def test_already_restored_sim_is_not_reset_again(self):
        plan,recovery=self.rollback_fixture();c=self.c
        c.load_binding=Mock(return_value={'status':'bound','reason':'install-verified','attempt':'a',
                                          'package_digest':recovery['digest'],
                                          'identity':{'bundle_identifier':recovery['identifier'],
                                                      'bundle_version':recovery['version']}})
        c.o['lines'][0].update(bundle_identifier=recovery['identifier'],bundle_version=recovery['version'])
        plan=self.engine.rollback_binding_plan()
        self.assertEqual(plan['updates'],[])
        self.assertTrue(plan['no_rollback'])

    def test_same_version_different_variant_is_not_already_restored(self):
        plan,recovery=self.rollback_fixture();c=self.c
        c.load_binding=Mock(return_value={'status':'bound','reason':'install-verified','attempt':'a',
                                          'package_digest':'a'*64,
                                          'identity':{'bundle_identifier':recovery['identifier'],
                                                      'bundle_version':recovery['version']}})
        c.o['lines'][0].update(bundle_identifier=recovery['identifier'],bundle_version=recovery['version'])
        plan=self.engine.rollback_binding_plan()
        self.assertEqual(len(plan['updates']),1,plan)
        self.assertEqual(plan['no_rollback'],[])

    def test_damaged_pending_recovery_blocks_instead_of_falling_back(self):
        plan,recovery=self.rollback_fixture();c=self.c
        c.pending_recovery_bundle_state=Mock(
            return_value=('damaged',None,'контрольная сумма пакета не совпадает'))
        plan=self.engine.rollback_binding_plan()
        self.assertEqual(plan['updates'],[])
        self.assertTrue(any('контрольная сумма' in b for b in plan['blockers']),plan)

    def test_unavailable_sim_does_not_block_another_rollback(self):
        plan,_recovery=self._confirmed_reset_fixture();c=self.c
        c.o['lines'].append(dict(c.o['lines'][0],slot='kTwo',imsi='',iccid=''))
        plan=self.engine.rollback_binding_plan()
        self.assertEqual(len(plan['updates']),1,plan)
        self.assertTrue(any(str(b).startswith('SIM 2') for b in plan['blockers']),plan)
        self.assertEqual(self.engine.rollback_binding_apply(plan),0)

class ExpertUpdateDonorTests(unittest.TestCase):
    def test_expert_update_resolves_embedded_donor_for_telia_68(self):
        import carrier_app
        from pathlib import Path
        from unittest.mock import AsyncMock
        from carrier_semantics import bundle_digest
        imsi, iccid, udid = "250011234567890", "8970101234567890123", "00008150-000000000000002E"
        state = dict(slot="kOne", imsi=imsi, iccid=iccid, mcc="250", mnc="01",
                     product="iPhone16,1", hardware="D83AP", version="27.2.1",
                     build="24B156", udid=udid, bundle_identifier="com.apple.Telia_dk",
                     bundle_version="68.0")
        overview = {key: state[key] for key in ("udid", "product", "hardware", "version", "build")}
        overview["lines"] = [state]
        target = carrier_app.bundle_path("telia62-d83/Telia_dk.bundle")
        row = dict(key="telia62", path="telia62-d83/Telia_dk.bundle",
                   identifier="com.apple.Telia_dk", version="62.0",
                   label="Telia_dk 62.0", compatibility_score=400,
                   cdn=dict(device="iPhone16,1", build="24B156", hardware="d83",
                            version="62.0", bundle="Telia_dk.bundle"))
        provider = Mock()
        provider.profiles.return_value = [row]
        provider.materialize.return_value = target
        provider.find_update_source_bundle.side_effect = AssertionError(
            "expert donor must resolve embedded/cached variants without scoped cache")
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(carrier_app, "state_root", return_value=Path(temp)), \
                patch.object(carrier_app, "read_states", AsyncMock(return_value=overview)), \
                patch.object(carrier_app, "require_supported_ios", Mock()), \
                patch.object(carrier_app, "native_profile", return_value=None), \
                patch.object(carrier_app, "cached_profiles", return_value=[]), \
                patch("carrier_cdn.integration.provider", return_value=provider), \
                patch("carrier_semantics.compare_bundles",
                      return_value={"changes": [], "blockers": []}):
            engine = Engine(carrier_app)
            engine.expert_mode = True
            plan = engine.update_binding_plan()
        self.assertEqual(plan["blockers"], [], plan)
        self.assertEqual(len(plan["updates"]), 1, plan)
        update = plan["updates"][0]
        self.assertEqual(update["profile"]["version"], "62.0")
        expected_donor = carrier_app.bundle_path("telia-d83/Telia_dk.bundle")
        self.assertEqual(bundle_digest(update["current"]), bundle_digest(expected_donor))
        provider.find_update_source_bundle.assert_not_called()

    def _helper_engine(self, carrier_app):
        engine = Engine(carrier_app)
        engine.expert_mode = True
        return engine

    def test_donor_ranking_ignores_stale_metadata_score(self):
        import carrier_app
        overview = dict(product="iPhone16,1", hardware="D83AP")
        rows = [
            dict(path="telia62-d49/Telia_dk.bundle", identifier="com.apple.Telia_dk",
                 version="62.0", compatibility_score=400),
            dict(path="telia62-d83/Telia_dk.bundle", identifier="com.apple.Telia_dk",
                 version="62.0", compatibility_score=50),
        ]

        def score(path, _overview):
            return (400, "точная плата") if path.parent.name == "telia62-d83" else (50, "другая плата")

        provider = Mock()
        provider.find_update_source_bundle.side_effect = AssertionError("must use embedded donor")
        engine = self._helper_engine(carrier_app)
        engine._expert_profile_rows = Mock(return_value=rows)
        engine._cached_profiles = Mock(return_value=[])
        with patch.object(carrier_app, "profile_compatibility", side_effect=score):
            found = engine._find_expert_update_source_bundle(
                provider, "com.apple.Telia_dk", "62.0", overview)
        self.assertEqual(found.parent.name, "telia62-d83")
        provider.find_update_source_bundle.assert_not_called()

    def test_donor_resolves_verified_foreign_cache_variant(self):
        import carrier_app
        from carrier_semantics import bundle_digest
        overview = dict(product="iPhone16,1", hardware="D83AP")
        source = carrier_app.bundle_path("telia62-d49/Telia_dk.bundle")
        with tempfile.TemporaryDirectory() as temp:
            cache_root = Path(temp) / "cache"
            cache = BundleCache(cache_root)
            cache.put(source, "iPhone14,3", "21D61", "62.0", "Telia_dk.bundle",
                      "com.apple.Telia_dk", "https://example.invalid", hardware="d49")
            provider = Mock()
            provider.find_update_source_bundle.side_effect = AssertionError(
                "must use verified foreign cache donor")
            engine = self._helper_engine(carrier_app)
            engine._expert_profile_rows = Mock(return_value=[])
            with patch.object(carrier_app, "_cache_root", return_value=cache_root), \
                    patch.object(carrier_app, "_cache_index_root",
                                 return_value=Path(temp) / "indexes"):
                found = engine._find_expert_update_source_bundle(
                    provider, "com.apple.Telia_dk", "62.0", overview)
            self.assertEqual(bundle_digest(found), bundle_digest(source))
            self.assertIn("iPhone14,3", found.parts)
            self.assertEqual(found.name, "Telia_dk.bundle")
        provider.find_update_source_bundle.assert_not_called()

    def test_donor_refuses_genuine_best_score_tie(self):
        import carrier_app
        overview = dict(product="iPhone16,1", hardware="D83AP")
        rows = [
            dict(path="telia-d49/Telia_dk.bundle", identifier="com.apple.Telia_dk",
                 version="68.0", compatibility_score=400),
            dict(path="telia-d83/Telia_dk.bundle", identifier="com.apple.Telia_dk",
                 version="68.0", compatibility_score=400),
        ]
        provider = Mock()
        engine = self._helper_engine(carrier_app)
        engine._expert_profile_rows = Mock(return_value=rows)
        engine._cached_profiles = Mock(return_value=[])
        with patch.object(carrier_app, "profile_compatibility", return_value=(200, "равная оценка")):
            with self.assertRaisesRegex(carrier_app.BuildError, "неоднозначен"):
                engine._find_expert_update_source_bundle(
                    provider, "com.apple.Telia_dk", "68.0", overview)
        provider.find_update_source_bundle.assert_not_called()


class CatalogReloadAfterDownloadTests(unittest.TestCase):
    """Downloading packages must be visible in view() without a new USB read."""

    def _environment(self, root):
        import os
        from unittest.mock import AsyncMock
        import carrier_app
        from carrier_cdn import integration
        indexes = root / "indexes"
        indexes.mkdir(parents=True)
        current = {
            "format": 1, "device": "iPhone16,1", "build": "24B100",
            "ios": "27.2", "hardware": "d83", "channel": "stable",
            "profiles": {"Vodafone_ro.bundle": {
                "identifier": "com.apple.Vodafone_ro", "version": "73.0",
                "override_groups": [["d83"]]}},
        }
        foreign = {
            "format": 1, "device": "iPhone14,3", "build": "22H352",
            "ios": "18.7.8", "hardware": "d64", "channel": "stable",
            "profiles": {"Vodafone_ro.bundle": {
                "identifier": "com.apple.Vodafone_ro", "version": "73.0",
                "override_groups": [["d64"]]}},
        }
        (indexes / "iPhone16,1_24B100_d83.json").write_text(
            __import__("json").dumps(current), encoding="utf-8")
        (indexes / "iPhone14,3_22H352_d64.json").write_text(
            __import__("json").dumps(foreign), encoding="utf-8")
        state = dict(
            slot="kOne", imsi="250011234567890", iccid="8970101234567890123",
            mcc="250", mnc="01", product="iPhone16,1", hardware="D83AP",
            version="27.2", build="24B100", udid="00008150-000000000000002E",
            bundle_identifier="com.apple.MTS_ru", bundle_version="73.0")
        overview = {key: state[key] for key in
                    ("udid", "product", "hardware", "version", "build")}
        overview["lines"] = [state]
        env = {
            "CARRIER_CDN_INDEX_ROOT": str(indexes),
            "CARRIER_CDN_CACHE_ROOT": str(root / "cache"),
            "CARRIER_CDN_BUNDLE_ROOT": str(root / "missing-bundles"),
            "CARRIER_CDN_OFFLINE": "0",
        }
        reads = AsyncMock(return_value=overview)
        patches = [
            patch.dict(os.environ, env),
            patch.object(carrier_app, "state_root", return_value=root / "state"),
            patch.object(carrier_app, "read_states", reads),
        ]
        for item in patches:
            item.start()
        (root / "state").mkdir(parents=True)
        integration.reset_provider()
        try:
            provider = integration.provider()
            provider.offline = False
            source = carrier_app.bundle_path("vodafone-d83/Vodafone_ro.bundle")
            provider.fetcher = lambda **kwargs: source
            yield carrier_app, reads, provider
        finally:
            integration.reset_provider()
            for item in reversed(patches):
                item.stop()

    def test_expert_download_foreign_ios_is_visible_without_refresh_or_usb_read(self):
        import contextlib
        import carrier_app
        current_target = dict(product="iPhone16,1", hardware="D83AP",
                              version="27.2", build="24B100")
        foreign_target = dict(product="iPhone14,3", hardware="D64AP",
                              version="18.7.8", build="22H352")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with contextlib.ExitStack() as stack:
                env_ctx = contextlib.contextmanager(self._environment)
                carrier_app_mod, reads, provider = stack.enter_context(env_ctx(root))
                engine = Engine(carrier_app_mod)
                stock = engine.refresh()
                self.assertEqual(reads.await_count, 1)
                engine.set_expert_mode(True)
                expert_before = engine.view()
                self.assertEqual(reads.await_count, 1)
                self.assertGreater(len(expert_before["rows"]), len(stock["rows"]))
                result = engine.download(foreign_target, lambda: False, lambda *a: None)
                self.assertFalse(result["canceled"])
                after = engine.view()
                self.assertEqual(reads.await_count, 1)
                path = "cache/iPhone14,3/22H352/d64/73.0/Vodafone_ro.bundle"
                cached_rows = [row for row in after["rows"]
                               if row["choice"].path == path]
                self.assertEqual(len(cached_rows), 1, after["rows"])
                row = cached_rows[0]
                self.assertTrue(row["cached"], row)
                self.assertEqual(row["cache"], "Проверен")
                self.assertIn("iPhone14,3", row["source"])
                self.assertIn("18.7.8", row["source"])
                self.assertIn("Vodafone_ro", row["label"])
                self.assertEqual(provider.index_for(
                    "iPhone14,3", "22H352", "D64AP")["ios"], "18.7.8")

    def test_stock_download_updates_current_cache_without_exposing_foreign_cache(self):
        import contextlib
        import carrier_app
        current_target = dict(product="iPhone16,1", hardware="D83AP",
                              version="27.2", build="24B100")
        foreign_target = dict(product="iPhone14,3", hardware="D64AP",
                              version="18.7.8", build="22H352")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with contextlib.ExitStack() as stack:
                env_ctx = contextlib.contextmanager(self._environment)
                carrier_app_mod, reads, _provider = stack.enter_context(env_ctx(root))
                engine = Engine(carrier_app_mod)
                initial = engine.refresh()
                self.assertEqual(reads.await_count, 1)
                self.assertFalse(engine.expert_mode)
                engine.download(foreign_target, lambda: False, lambda *a: None)
                only_foreign = engine.view()
                self.assertEqual(reads.await_count, 1)
                self.assertFalse(any(
                    row["choice"].path.startswith("cache/iPhone14,3") or row["cached"]
                    for row in only_foreign["rows"]), only_foreign["rows"])
                engine.download(current_target, lambda: False, lambda *a: None)
                after = engine.view()
                self.assertEqual(reads.await_count, 1)
                row = next(row for row in after["rows"]
                           if row["identifier"] == "Vodafone_ro" and row["version"] == "73.0")
                self.assertEqual(row["cache"], "Проверен")
                self.assertEqual(after["cache_summary"],
                                 {"total": 1, "cached": 1, "missing": 0, "errors": 0})
                self.assertFalse(any(
                    row["choice"].path.startswith("cache/iPhone14,3") or row["cached"]
                    for row in after["rows"]), after["rows"])
                self.assertEqual(initial["cache_summary"]["cached"], 0)


class SystemThemeProbeTests(unittest.TestCase):
    def test_macos_light_dark_and_fallback(self):
        from gui_polish import system_theme
        for stdout,code,expected in [('Dark\n',0,'dark'),('',1,'light'),('Light\n',0,'light')]:
            with self.subTest(expected=expected),patch('gui_polish.sys.platform','darwin'),patch('gui_polish.subprocess.run',return_value=Mock(returncode=code,stdout=stdout)) as run:
                self.assertEqual(system_theme(),expected);self.assertEqual(run.call_args.args[0],['/usr/bin/defaults','read','-g','AppleInterfaceStyle'])
    def test_linux_portal_and_headless_fallback(self):
        from gui_polish import system_theme
        import os
        for value,expected in [('(<uint32 1>,)','dark'),('(<uint32 2>,)','light')]:
            with patch('gui_polish.sys.platform','linux'),patch.dict(os.environ,{'DBUS_SESSION_BUS_ADDRESS':'test'},clear=True),patch('gui_polish.subprocess.run',return_value=Mock(returncode=0,stdout=value)):
                self.assertEqual(system_theme(),expected)
        with patch('gui_polish.sys.platform','linux'),patch.dict(os.environ,{},clear=True):self.assertEqual(system_theme(),'light')
    def test_windows_uses_apps_preference(self):
        from gui_polish import system_theme
        import sys
        registry=Mock();registry.OpenKey.return_value.__enter__=Mock();registry.OpenKey.return_value.__exit__=Mock(return_value=False)
        with patch('gui_polish.sys.platform','win32'),patch.dict(sys.modules,{'winreg':registry}):
            for value,expected in [(0,'dark'),(1,'light')]:
                registry.QueryValueEx.return_value=(value,4)
                self.assertEqual(system_theme(),expected)
                self.assertEqual(registry.QueryValueEx.call_args.args[1],'AppsUseLightTheme')

class ThemeEventTests(unittest.TestCase):
    def test_async_probe_uses_existing_event_pump_and_ignores_stale_results(self):
        import time
        c=FakeCore();self.addCleanup(c.tmp.cleanup);root=tk.Tk();self.addCleanup(root.destroy)
        prefs=patch('gui_polish.prefs_path',side_effect=lambda legacy:legacy);prefs.start();self.addCleanup(prefs.stop)
        with patch('gui_app.system_theme',return_value='light'):app=Window(root,Engine(c),autoload=False)
        root.update();app._next_theme_probe=0
        with patch('gui_app.system_theme',return_value='dark'):
            app._refresh_system_theme()
            deadline=time.monotonic()+2
            while app._theme_probe_pending and time.monotonic()<deadline:
                root.update();app._drain_events();time.sleep(.01)
        self.assertEqual(app.theme.get(),'dark')
        epoch=app._theme_probe_epoch
        app.theme_choice.set('Светлая');app.save_settings()
        app.events.put(('system_theme',(epoch,'dark')));app._drain_events()
        self.assertEqual(app.theme.get(),'light')

_PREFS = None


def setUpModule():
    """Never read or write the developer's real preferences in tests."""
    global _PREFS
    from test_gui_backend import isolate_preferences
    _PREFS = isolate_preferences()
    _PREFS.start()


def tearDownModule():
    _PREFS.stop()
