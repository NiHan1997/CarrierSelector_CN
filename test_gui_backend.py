"""Offline tests; fakes are test-only, never imported by the application."""
import contextlib
import copy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from gui_backend import Engine, Choice, identity, slot_map

def isolate_preferences():
    """Keep a test module away from the developer's real macOS preferences."""
    return mock.patch('gui_polish.prefs_path', side_effect=lambda legacy: legacy)


P1={'identifier':'com.apple.Telia_dk','version':'68.0','path':'telia','label':'Telia_dk 68.0','compatibility':'точная плата','compatibility_score':400}
P2={'identifier':'com.apple.Vodafone_tr','version':'73.0','path':'vodafone','label':'Vodafone_tr 73.0','compatibility':'точная плата','compatibility_score':400}
class FakeCore:
    class BuildError(ValueError): pass
    APN_HELP_RU='Справочник APN/MMS (тест)'
    def __init__(self):
        self.o={'udid':'test-device','product':'iPhone16,1','hardware':'D83AP','version':'27.2.1','build':'24B156','lines':[]}
        self.o['lines']=[dict(self.o,slot=s,imsi=f'imsi{i}',iccid=f'iccid{i}',bundle_identifier='com.apple.MTS_ru',bundle_version='73.0',mcc='250',mnc='01') for i,s in enumerate(('kOne','kTwo'))];self.called=[];self.profiles=[P1,P2];self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
    def load_catalog(self): return {'families':[{'products':['iPhone16,1'],'hardwares':['D83AP']}]}
    async def read_states(self):return copy.deepcopy(self.o)
    def require_model(self,o):pass
    def log_overview(self,o):pass
    def matching_family(self,c,o):return None
    def profiles_for(self,c,f,o):return self.profiles
    def offered_profiles(self,p):return p
    def valid_line(self,l):return bool(l.get('imsi') and l.get('iccid'))
    def selector_digest(self,l):return l['imsi']+l['iccid']
    def device_proof(self,s):return f"proof:{s.get('udid','')}|{s.get('product','')}|{s.get('hardware','')}"
    def recovery_dir(self,l):return self.root/'recovery'/str(l.get('imsi',''))
    BINDING_PENDING='pending'; BINDING_BOUND='bound'; BINDING_UNBOUND='unbound'
    def load_binding(self,l):return None
    def recovery_owner(self,record):
        if 'device' not in record or record.get('device') is None:
            return 'legacy',{},''
        device=record.get('device')
        if not isinstance(device,dict):
            return 'damaged',{},'поле device имеет неверный формат'
        missing=[k for k in ('udid','product','hardware') if not str(device.get(k) or '').strip()]
        if missing:
            return 'damaged',{},'в поле device нет '+', '.join(missing)
        return 'valid',device,''

    def recovery_bundle_state(self,l):
        loader=getattr(self,'load_recovery_bundle',None)
        record=loader(l) if callable(loader) else None
        return ('absent',None,'') if record is None else ('valid',record,'')
    def pending_recovery_bundle_state(self,l):
        loader=getattr(self,'load_pending_recovery_bundle',None)
        record=loader(l) if callable(loader) else None
        return ('absent',None,'') if record is None else ('valid',record,'')

    def operator_name(self,l):return 'МТС'
    def carrier_name(self,l):return l['bundle_identifier']
    def line_status(self,l):return 'готова'
    def recommended_rows(self,rows,line):return [(rows[0],'Рекомендуется')] if rows else []
    def is_active_row(self,r,l):return False
    def is_mts_russia(self,l):return False
    def profile_warnings(self,r,l):return []
    def _offer_rank(self,row):return 0
    def _cdn_integration(self):return None
    def normalized_search(self,s):return str(s).lower()
    def scrub(self,s):return str(s)
    def explain_error(self,s):return str(s)
    def state_root(self):return self.root
    @contextlib.contextmanager
    def device_operation_lock(self):
        self.called.append('lock')
        yield
    def build_plan(self,profiles,chosen,selected,*,allow_legacy_prompt):
        assert not allow_legacy_prompt;self.called.append(('plan',[(l['slot'],selected[l['slot']]['identifier']) for l in chosen]));return [(l,selected[l['slot']],Path('test')) for l in chosen]
    def confirm_plan(self,plan,word,**kw):self.called.append(('confirm',word));return 0 if self.input('Подтвердите '+word)==word else 2
    def build_restore_plan(self,p,chosen,*,allow_legacy_prompt):self.called.append(('restore',len(chosen)));return [(l,P1,Path('test')) for l in chosen],[]
    def build_reset_items(self,c,chosen):self.called.append(('reset',len(chosen)));return [{'state':l,'expected_label':'исходный'} for l in chosen]
    def line_label(self,l,*args):return l['slot']
    async def execute_reset(self,items):self.called.append(('execute_reset',len(items)));return 0

class BackendTests(unittest.TestCase):
    def setUp(self):self.c=FakeCore();self.addCleanup(self.c.tmp.cleanup);self.e=Engine(self.c);self.e.refresh()
    def run_confirmed(self,f):
        with self.e.callbacks(lambda t:None,lambda p,t:True):return f()
    def test_independent_dual(self):
        self.assertEqual(self.run_confirmed(lambda:self.e.bind({'kOne':identity(P1),'kTwo':identity(P2)})),0)
        self.assertIn(('plan',[('kOne',P1['identifier']),('kTwo',P2['identifier'])]),self.c.called)
    def test_single(self):
        self.run_confirmed(lambda:self.e.bind({'kTwo':identity(P2)}));self.assertIn(('plan',[('kTwo',P2['identifier'])]),self.c.called)
    def test_device_swapped(self):
        self.c.o['udid']='different';self.assertRaises(self.c.BuildError,self.e.bind,{'kOne':identity(P1)});self.assertFalse(any(isinstance(x,tuple) and x[0]=='plan' for x in self.c.called))
    def test_sim_swapped(self):
        self.c.o['lines'][0]['iccid']='different';self.assertRaises(self.c.BuildError,self.e.bind,{'kOne':identity(P1)})
    def test_firmware_swapped(self):
        self.c.o['build']='24B999';self.assertRaises(self.c.BuildError,self.e.bind,{'kOne':identity(P1)})
    def test_profile_changed(self):
        self.c.o['lines'][0]['bundle_version']='99.0';self.assertRaises(self.c.BuildError,self.e.bind,{'kOne':identity(P1)})
    def test_invalid_sim(self):
        self.c.o['lines'][1]['imsi']='';self.assertRaises(self.c.BuildError,self.e.bind,{'kTwo':identity(P2)})
    def test_missing_package(self):
        self.c.profiles=[P2];self.assertRaises(self.c.BuildError,self.e.bind,{'kOne':identity(P1)})
    def test_path_changed(self):self.assertRaises(self.c.BuildError,self.e.bind,{'kOne':Choice(P1['identifier'],P1['version'],'different')})
    def test_empty_plan(self):self.assertRaises(self.c.BuildError,self.e.bind,{})
    def test_duplicate_slots(self):
        self.c.o['lines'][1]['slot']='kOne';self.assertRaises(self.c.BuildError,self.e.refresh)
    def test_restore(self):self.run_confirmed(lambda:self.e.restore(['kTwo']));self.assertIn(('restore',1),self.c.called);self.assertIn(('confirm','RESTORE'),self.c.called)
    def test_reset(self):self.run_confirmed(lambda:self.e.reset(['kTwo']));self.assertIn(('execute_reset',1),self.c.called)
    def test_reset_cancel(self):
        with self.e.callbacks(lambda t:None,lambda p,t:False):self.e.reset(['kOne'])
        self.assertNotIn(('execute_reset',1),self.c.called)
    def test_unknown_prompt_fails_closed(self):
        with self.e.callbacks(lambda t:None,lambda p,t:True):self.assertRaises(self.c.BuildError,self.c.input,'unknown prompt')
        self.assertFalse(hasattr(self.c,'input'))
    def test_cancel_install(self):
        with self.e.callbacks(lambda t:None,lambda p,t:False):self.assertEqual(self.e.bind({'kOne':identity(P1)}),2)
    def test_no_private_selectors_in_view(self):
        v=str(self.e.view());self.assertNotIn('imsi0',v);self.assertNotIn('iccid0',v);self.assertNotIn('test-device',v)
    def test_lock_for_read_and_install(self):self.run_confirmed(lambda:self.e.bind({'kOne':identity(P1)}));self.assertEqual(self.c.called.count('lock'),2)
    def test_callbacks_restored_on_exception(self):
        with self.assertRaises(RuntimeError):
            with self.e.callbacks(lambda t:None,lambda p,t:True):raise RuntimeError('test')
        self.assertFalse(hasattr(self.c,'input'));self.assertFalse(hasattr(self.c,'print'))

if __name__=='__main__':unittest.main()
