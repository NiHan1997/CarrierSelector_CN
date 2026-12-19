"""RC2 offline regressions. Real Apple signature checks on original embedded bundles."""
import json
from pathlib import Path
import tempfile
import zipfile
import hashlib
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock
import tkinter as tk

from carrier_cdn.provider import DynamicProvider
from carrier_cdn.cache import BundleCache
from carrier_cdn.errors import DynamicError, IndexError, OfflineCacheMiss, IntegrityError
from carrier_cdn import integration
from gui_backend import Engine, older_note, gui_message
from gui_app import Window
from test_gui_backend import FakeCore, P1, P2
import build_native

ROOT=Path(__file__).resolve().parent
DEVICE='iPhone16,1'; BUILD='24B156'; IOS='27.2.1'; NAME='Telia_dk.bundle'; IDENT='com.apple.Telia_dk'; VER='68.0'
def target(board='D83AP'):
    return {'product':DEVICE,'build':BUILD,'version':IOS,'hardware':board}
def idx(board='d83', *, profiles=None):
    return {'format':1,'device':DEVICE,'build':BUILD,'ios':IOS,'hardware':board,
            'profiles':profiles or {NAME:{'identifier':IDENT,'version':VER,'override_groups':[['d83']]}},
            'numeric_aliases':{'25001':NAME}}

class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.indexes=self.root/'indexes';self.indexes.mkdir();self.cache=self.root/'cache'
    def provider(self,**kw):return DynamicProvider(index_root=self.indexes,cache_root=self.cache,offline=kw.pop('offline',True),**kw)
    def write(self,board,data):
        path=self.indexes/f'{DEVICE}_{BUILD}_{board}.json';path.write_text(json.dumps(data));return path
    def test_isolated_rows_memory_disk_and_virtual_path(self):
        self.write('d83',idx());self.write('d84',idx('d84'))
        p=self.provider();a=p.profiles(target())[0];b=p.profiles(target('D84AP'))[0]
        self.assertEqual((a['compatibility_score'],b['compatibility_score']),(400,50))
        self.assertNotEqual(a['path'],b['path']);self.assertEqual(a['cdn']['hardware'],'d83');self.assertEqual(b['cdn']['hardware'],'d84')
        self.assertEqual(self.provider().profiles(target('d83ap'))[0]['path'],a['path'])
        self.assertEqual(p.profiles(target())[0]['compatibility_score'],400)
    def test_legacy_boardless_index_ignored(self):
        d=idx();d.pop('hardware');old=self.indexes/f'{DEVICE}_{BUILD}.json';old.write_text(json.dumps(d));self.assertEqual(self.provider().profiles(target()),[]);self.assertTrue(old.exists())
    def test_wrong_board_index_rejected(self):
        self.write('d83',idx('d84'));self.assertRaises(IndexError,self.provider().profiles,target())
    def test_wrong_ios_index_rejected(self):
        data=idx();data['ios']='27.2';self.write('d83',data);self.assertRaises(IndexError,self.provider().profiles,target())
    def test_generated_index_checked_before_publish(self):
        with patch('carrier_cdn.ipsw.fetch_index',return_value=idx('d84')):
            self.assertRaises(IndexError,self.provider(offline=False).profiles,target())
        self.assertEqual(list(self.indexes.iterdir()),[])
    def test_generated_index_published_under_board(self):
        with patch('carrier_cdn.ipsw.fetch_index',return_value=idx()) as fetch:
            p=self.provider(offline=False);p.profiles(target());p.profiles(target());self.assertEqual(fetch.call_count,1)
        self.assertTrue((self.indexes/f'{DEVICE}_{BUILD}_d83.json').is_file())
        self.assertEqual(len(self.provider().profiles(target())),1)
    def test_native_lookup_is_board_specific(self):
        self.write('d83',idx());self.write('d84',idx('d84',profiles={NAME:{'identifier':IDENT,'version':'73.0'}}))
        p=self.provider();a=dict(target(),mcc='250',mnc='01');b=dict(target('D84AP'),mcc='250',mnc='01')
        self.assertEqual(p.native_version(a,IDENT),'68.0');self.assertEqual(p.native_version(b,IDENT),'73.0')
        self.assertNotEqual(p.native_profile(a)['path'],p.native_profile(b)['path'])
    def test_real_signed_bundle_isolated_by_board(self):
        src=ROOT/'embedded_catalog/telia-d83'/NAME
        self.write('d83',idx());self.write('d84',idx('d84'));p=self.provider();a=p.profiles(target())[0];b=p.profiles(target('D84AP'))[0]
        cached=p.cache.put(src,DEVICE,BUILD,VER,NAME,IDENT,'fixture',hardware='D83AP')
        self.assertEqual(p.cached_bundle(a['path']),cached);self.assertIsNone(p.cached_bundle(b['path']))
        self.assertRaises(OfflineCacheMiss,p.materialize,b)
        self.assertEqual(self.provider().materialize_virtual(a['path']),cached)
        self.assertRaises(DynamicError,p.materialize_virtual,f'cdn/{DEVICE}/{BUILD}/{VER}/{NAME}')
    def test_cache_metadata_board_mismatch_rejected(self):
        p=self.provider();src=ROOT/'embedded_catalog/telia-d83'/NAME
        p.cache.put(src,DEVICE,BUILD,VER,NAME,IDENT,'fixture',hardware='D83AP')
        meta=p.cache.metadata_path(DEVICE,BUILD,VER,NAME,hardware='d83');d=json.loads(meta.read_text());d['hardware']='d84';meta.write_text(json.dumps(d))
        self.assertRaises(DynamicError,p.cache.get,DEVICE,BUILD,VER,NAME,IDENT,hardware='d83')
    def test_tampered_signed_bundle_rejected(self):
        p=self.provider();src=ROOT/'embedded_catalog/telia-d83'/NAME
        loc=p.cache.put(src,DEVICE,BUILD,VER,NAME,IDENT,'fixture',hardware='d83');(loc/'carrier.plist').write_bytes(b'tampered')
        self.assertRaises(IntegrityError,p.cache.get,DEVICE,BUILD,VER,NAME,IDENT,hardware='d83')

class AdapterTests(unittest.TestCase):
    def setUp(self):self.c=FakeCore();self.addCleanup(self.c.tmp.cleanup);self.e=Engine(self.c)
    def test_target_board_checked_before_network(self):
        with patch.object(integration,'provider') as provider:
            self.assertRaises(self.c.BuildError,self.e.download,target('D84AP'),lambda:False,lambda *a:None)
            provider.assert_not_called()
    def test_target_valid_case_insensitive(self): self.e.validate_target(target('d83ap'))
    def test_target_unknown_product(self): self.assertRaises(self.c.BuildError,self.e.validate_target,dict(target(),product='iPhone99,1'))
    def test_target_accepts_beta_rc_labels_and_rejects_junk(self):
        for version in ('27.4 beta', '27.4 beta 2', '27.4 RC', '27.4 RC 2', '26.3 (a)'):
            self.e.validate_target(dict(target(), version=version))
        for version in ('27.4 SDK', '27.4 Simulator', '27.4 beta junk', '../27.4', 'beta'):
            self.assertRaises(self.c.BuildError, self.e.validate_target,
                              dict(target(), version=version))
    def test_beta_target_is_normalized_for_cache_and_download(self):
        beta = dict(target(), version='27.4 beta')
        provider = Mock()
        index = {'format': 1, 'ios': '27.4'}
        provider.index_for.return_value = index
        provider.profiles.return_value = []
        self.c.bundle_settings = Mock()
        with patch.object(integration, 'provider', return_value=provider):
            self.assertEqual(self.e.cached_target_summary(beta)['total'], 0)
            provider._check_index.assert_called_once_with(index, DEVICE, BUILD, 'D83AP', '27.4')
            provider.profiles.reset_mock()
            provider.profiles.return_value = [{'label': 'x', 'path': 'p'}]
            result = self.e.download(beta, lambda: True, lambda *a: None)
            provider.profiles.assert_called_once_with(dict(beta, version='27.4'))
            self.assertEqual(result['target'], beta)
    def test_numeric_old_version_not_rank_and_tested_flag(self):
        a=dict(P1,key='telia-test',legacy=True,tested=True);b=dict(a,version='73.0');self.assertEqual(older_note(a,[a,b]),'Проверенная старая версия')
        self.assertEqual(older_note(dict(a,tested=False),[a,b]),'Старая версия')
        self.assertEqual(older_note(dict(a,legacy=False),[a]),'')
        self.assertEqual(older_note(dict(a,cdn={},key='catalog-x',tested=False),[a,b]),'Старая версия')
        self.assertEqual(older_note(dict(a,tested=True),[a]),'Проверенная старая версия')
    def test_console_references_remapped(self):
        self.assertEqual(gui_message('Пункт 4; пунктом 3; пункт 7; ответьте Q'),'главный экран, кнопка «Обновить устройство»; раздел «Сброс привязок»; резервный механизм восстановления (через поддержку); нажмите «Отмена»')
        with self.e.callbacks(lambda t:None,lambda p,t:False): self.c.print('пункт 7');self.assertIn('резервный механизм восстановления',self.e.transcript[0])
    def test_full_cache_counts_hidden_rows(self):
        full=[dict(P1,cdn={'hardware':'d83'}),dict(P2,cdn={'hardware':'d83'}),dict(P2,path='extra',cdn={'hardware':'d83'})]
        self.c.profiles=full[:1];provider=Mock();provider.index_for.return_value={'format':1};provider.profiles.return_value=full;provider.cached_bundle.side_effect=lambda p:Path('cached') if p=='telia' else None
        self.c._cdn_integration=lambda:SimpleNamespace(enabled=lambda:True,last_error=lambda:None,provider=lambda:provider)
        v=self.e.refresh();self.assertEqual(len(v['rows']),1);self.assertEqual(v['cache_summary'],{'total':3,'cached':1,'missing':2,'errors':0})
    def test_selected_firmware_cache_read_without_usb(self):
        provider=Mock();provider.index_for.return_value=None
        with patch.object(integration,'provider',return_value=provider):self.assertIsNone(self.e.cached_target_summary(target()))
        provider.profiles.assert_not_called();self.assertIsNone(self.e.snapshot)
    def test_cancel_download_reports_entire_cache(self):
        rows=[dict(P1,cdn={'hardware':'d83'}),dict(P2,cdn={'hardware':'d83'})];provider=Mock();provider.profiles.return_value=rows;provider.cached_bundle.side_effect=lambda p:Path('cache') if p=='telia' else None
        self.c._cdn_integration=lambda:SimpleNamespace(provider=lambda:provider);self.c.bundle_settings=Mock()
        with patch.object(integration,'provider',return_value=provider): result=self.e.download(target(),lambda:True,lambda *a:None)
        self.assertTrue(result['canceled']);self.assertEqual(result['cache_summary'],{'total':2,'cached':1,'missing':1,'errors':0});provider.materialize.assert_not_called()

class GateTests(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.out=Path(self.tmp.name)
    def response(self,code,stdout='',stderr=''):return SimpleNamespace(returncode=code,stdout=stdout,stderr=stderr)
    def test_rejected_gate(self):
        with patch.object(build_native,'capture',side_effect=[self.response(0,'assessments enabled'),self.response(3,stderr='rejected')]):
            self.assertRaises(RuntimeError,build_native.gatekeeper_gate,self.out/'app',self.out)
        self.assertIn('FAIL',(self.out/'GATEKEEPER.txt').read_text())
    def test_disabled_gate_rejects_even_exit_zero(self):
        with patch.object(build_native,'capture',side_effect=[self.response(0,'assessments disabled'),self.response(0,'accepted')]):
            self.assertRaises(RuntimeError,build_native.gatekeeper_gate,self.out/'app',self.out)
    def test_enabled_and_accepted(self):
        with patch.object(build_native,'capture',side_effect=[self.response(0,'assessments enabled'),self.response(0,'accepted')]):build_native.gatekeeper_gate(self.out/'app',self.out)
        self.assertIn('PASS',(self.out/'GATEKEEPER.txt').read_text())
    def test_stale_release_removed(self):
        archive=self.out/'release.zip';archive.touch();(self.out/'SHA256SUMS.txt').touch();build_native.clear_release_outputs(self.out,archive);self.assertFalse(archive.exists());self.assertFalse((self.out/'SHA256SUMS.txt').exists())

    def test_partial_archive_is_not_published(self):
        archive=self.out/'release.zip';bundle=self.out/'app';bundle.mkdir()
        def fail(*args,**kwargs):
            Path(args[-1]).write_bytes(b'partial')
            raise RuntimeError('ditto failed')
        with patch.object(build_native,'run',side_effect=fail):
            self.assertRaises(RuntimeError,build_native.publish_archive,bundle,archive,self.out,macos=True)
        self.assertFalse(archive.exists());self.assertFalse((self.out/'SHA256SUMS.txt').exists());self.assertEqual(list(self.out.glob('*.zip')),[])
    def test_verified_archive_published_with_checksum(self):
        archive=self.out/'release.zip';bundle=self.out/'app';bundle.mkdir();(bundle/'contents.txt').write_text('test')
        build_native.publish_archive(bundle,archive,self.out,macos=False)
        with zipfile.ZipFile(archive) as z:self.assertIsNone(z.testzip());self.assertEqual(z.read('app/contents.txt'),b'test')
        self.assertEqual((self.out/'SHA256SUMS.txt').read_text().split()[0],hashlib.sha256(archive.read_bytes()).hexdigest())

class WindowRegressionTests(unittest.TestCase):
    def setUp(self):
        self.c=FakeCore();self.addCleanup(self.c.tmp.cleanup);self.e=Engine(self.c);self.root=tk.Tk();self.root.withdraw();self.app=Window(self.root,self.e,autoload=False);self.app.set_view(self.e.refresh())
    def tearDown(self):self.root.destroy()
    def test_readonly_model_and_board_survive_worker(self):
        self.app.busy=True;self.app.update_controls();self.app.busy=False;self.app.update_controls()
        for w in (self.app.model_combo,self.app.board_combo,self.app.firmware_combo):self.assertEqual(str(w['state']),'readonly')
    def test_clear_view_resets_cache_summary(self):
        self.app.view['cache_summary']={'total':3,'cached':2,'missing':1,'errors':0};self.app.update_cache_summary();self.assertIn('3',self.app.cache_summary['text']);self.app.clear_view();self.assertNotIn('3',self.app.cache_summary['text']);self.assertIn('iPhone не подключён',self.app.cache_summary['text'])
    def test_firmware_change_resets_download_and_cache(self):
        self.app.use_current_device();self.app.target_cache_text.set('старый кеш');self.app.progress.configure(value=12);self.app.model_var.set('');self.assertNotEqual(self.app.target_cache_text.get(),'старый кеш');self.assertEqual(float(self.app.progress['value']),0);self.assertIsNone(self.app.selected_target())


_PREFS = None


def setUpModule():
    """Never read or write the developer's real preferences in tests."""
    global _PREFS
    from test_gui_backend import isolate_preferences
    _PREFS = isolate_preferences()
    _PREFS.start()


def tearDownModule():
    _PREFS.stop()


if __name__=='__main__':unittest.main()
