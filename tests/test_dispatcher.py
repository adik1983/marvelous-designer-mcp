"""Dispatcher contract tests with explicit fake native modules.

These tests verify validation, durability and adapter call/readback contracts.
They do not claim Marvelous Designer compatibility or garment quality.
"""
import contextlib
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
import zipfile

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('md_dispatcher_contract',ROOT/'bridge/dispatcher.py')
bridge=importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)


@contextlib.contextmanager
def host_stubs(names=()):
    """Context manager / test decorator: run with another host stub list (config/host.json stubbed_api).

    The default (no stubs) models a host whose bindings work, so contract tests of code paths that the
    current MD build stubs stay meaningful; tests of the real build use the loaded list unchanged."""
    previous=bridge.HOST_STUBBED_API
    bridge.HOST_STUBBED_API=frozenset(names)
    try:
        yield
    finally:
        bridge.HOST_STUBBED_API=previous


class FakeNative:
    """Minimum native contract fake; intentionally not a simulator."""
    def __init__(self):
        self.patterns=[]
        self.fabrics=['Default']
        self.seams=[]
        self.calls=[]
        self.raise_on_create=False
        self.bad_lengths=False
        self.version=bridge.HOST.copy()
        self.name='Untitled'
        self.path=''
        self.sim_steps=0
        self.modules={
            'pattern_api':SimpleNamespace(GetPatternCount=lambda:len(self.patterns),
                GetPatternPieceName=lambda i:self.patterns[i]['name'],
                SetPatternPieceName=self.set_name,
                GetParticleDistanceOfPattern=lambda i:self.patterns[i]['pd'],
                SetParticleDistanceOfPattern=self.set_pd,
                GetBoundingBoxOfPattern=self.bounds,
                GetPatternPieceArea=self.area,
                GetPatternInformation=lambda i:json.dumps({'name':self.patterns[i]['name']}),
                GetPatternInputInformation=lambda i:json.dumps({'Pattern InputInformation':[{'PointList':[
                    {'Point index':str(n),'Point positionX':p[0],'Point positionY':p[1]}
                    for n,p in enumerate(self.patterns[i]['points'])]}]}),
                GetPatternLineInfo=lambda i:json.dumps({'status':'success','lineCount':len(self.patterns[i]['points']),
                    'lines':[{'lineIndex':n} for n in range(len(self.patterns[i]['points']))]}),
                GetSeamlinePairGroupCount=lambda:len(self.seams),
                GetSeamlinePairGroupListInPattern=lambda i:[n for n,s in enumerate(self.seams) if i in (s[0],s[2])],
                GetSeamlinePairGroupName=lambda i:'Seam '+str(i),
                GetAllStitchProperty=lambda:json.dumps(self.seams),
                CreatePatternWithPoints=self.create,
                GetLineLength=self.length,
                AddSeamlinePairGroup=self.sew),
            'fabric_api':SimpleNamespace(GetFabricCount=lambda current=True:len(self.fabrics),
                GetFabricName=lambda i:self.fabrics[i],GetFabricInfo=lambda i:json.dumps({'name':self.fabrics[i]}),
                GetFabricIndexForPattern=lambda i:self.patterns[i]['fabric'],
                SetFabricName=self.set_fabric_name,AddFabric=self.add_fabric,AssignFabricToPattern=self.assign),
            'utility_api':SimpleNamespace(GetMajorVersion=lambda:self.version['major'],
                GetMinorVersion=lambda:self.version['minor'],GetPatchVersion=lambda:self.version['patch'],
                GetProjectName=lambda:self.name,GetProjectFilePath=lambda:self.path,Simulate=self.simulate),
            'export_api':SimpleNamespace(ExportZPrj=self.save,ExportOBJ=self.obj),
            'import_api':SimpleNamespace(ImportZprj=self.open),
            'ApiTypes':SimpleNamespace(ImportZPRJOption=SimpleNamespace,ImportExportOption=SimpleNamespace,
                FULLY_WELDED=2,FULLY_UNWELDED=0)}

    def create(self,points):
        self.calls.append(('create',points))
        self.patterns.append({'name':'Pattern','points':points,'pd':20.,'fabric':0})
        if self.raise_on_create:raise RuntimeError('fake interruption after mutation')
        return len(self.patterns)-1

    def set_name(self,i,name):self.patterns[i]['name']=name
    def set_pd(self,i,value):self.patterns[i]['pd']=value
    def set_fabric_name(self,i,name):self.fabrics[i]=name
    def add_fabric(self,path):self.fabrics.append('Imported');return len(self.fabrics)-1
    def assign(self,fi,pi,option):self.calls.append(('assign',fi,pi,option));self.patterns[pi]['fabric']=fi;return True
    def bounds(self,i):
        pts=self.patterns[i]['points']
        return {'minX':str(min(p[0] for p in pts)),'maxX':str(max(p[0] for p in pts)),
                'minY':str(min(p[1] for p in pts)),'maxY':str(max(p[1] for p in pts))}
    def area(self,i):
        pts=self.patterns[i]['points'];return abs(sum(a[0]*b[1]-b[0]*a[1] for a,b in zip(pts,pts[1:]+pts[:1])))/2
    def length(self,i,line):
        pts=self.patterns[i]['points']
        if line>=len(pts):return -1
        return math.dist(pts[line][:2],pts[(line+1)%len(pts)][:2])*(2 if self.bad_lengths else 1)
    def sew(self,a,la,b,lb,da,db):self.seams.append((a,la,b,lb,da,db));return True
    def simulate(self,steps):self.sim_steps+=steps;return True
    def save(self,path,thumbnail):
        self.calls.append(('save',path,thumbnail))
        with zipfile.ZipFile(path,'w') as f:f.writestr('project.json',json.dumps({'patterns':self.patterns,'fabrics':self.fabrics,'seams':self.seams}))
        return path
    def open(self,path,options):
        self.calls.append(('open',path,vars(options)))
        with zipfile.ZipFile(path) as f:data=json.loads(f.read('project.json'))
        self.patterns=data['patterns'];self.fabrics=data['fabrics'];self.seams=data['seams']
        self.path=path;self.name=Path(path).stem
        return True
    def obj(self,path,options):
        self.calls.append(('obj',path,vars(options)))
        Path(path).write_text('v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n')
        mtl=Path(path).with_suffix('.mtl');mtl.write_text('newmtl Default\n')
        return [path,str(mtl)]


class DispatcherContractTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.fake=FakeNative()
        self.counter=0

    def tearDown(self):self.temp.cleanup()

    def request(self,command,guard=True,**extra):
        self.counter+=1
        guards={}
        if guard and command.get('kind') in bridge.Dispatcher(self.root,self.fake.modules).catalog and bridge.Dispatcher(self.root,self.fake.modules).catalog[command['kind']]['mutating']:
            state=bridge.Dispatcher(self.root,self.fake.modules).state()
            guards={'document_id':state['document_id'],'expected_observation':state['observation_id']}
        return {'schema_version':'1','operation_id':'contract-'+str(self.counter),
                'arguments_hash':bridge.canonical_hash(command),'expires_at':time.time()+120,
                'command':command,'expected_host':bridge.HOST,'allowed_roots':[str(self.root)],**guards,**extra}

    def dispatch(self,command,**extra):
        return bridge.Dispatcher(self.root,self.fake.modules).dispatch(self.request(command,**extra))

    @staticmethod
    def polygon(name='Panel',x=0):
        return {'kind':'pattern.create','name':name,'units':'mm','space':'pattern_2d',
                'outline':[{'x':x,'y':0,'kind':'corner'},{'x':x+100,'y':0,'kind':'corner'},
                           {'x':x+100,'y':200,'kind':'corner'},{'x':x,'y':200,'kind':'corner'}]}

    def test_system_and_state(self):
        r=self.dispatch({'kind':'sys.info'})
        self.assertEqual(r['status'],'succeeded')
        self.assertEqual(r['result']['host'],bridge.HOST)
        s=self.dispatch({'kind':'state.get'})['result']
        self.assertEqual(s['pattern_count'],0)
        self.assertTrue(s['observation_id'].startswith('obs-'))

    def test_polygon_call_and_native_lengths(self):
        r=self.dispatch(self.polygon())
        self.assertEqual(r['status'],'succeeded')
        self.assertEqual(r['verification']['level'],'verified')
        self.assertEqual(r['result']['edge_lengths_mm'],[100.,200.,100.,200.])
        self.assertTrue(all(p[2]==0 for p in self.fake.calls[0][1]))

    def test_create_dedupe_survives_new_dispatcher(self):
        req=self.request(self.polygon())
        a=bridge.Dispatcher(self.root,self.fake.modules).dispatch(req)
        b=bridge.Dispatcher(self.root,self.fake.modules).dispatch(req)
        self.assertEqual(a,b)
        self.assertEqual(len(self.fake.patterns),1)
        self.assertEqual(json.loads((self.root/'runtime/outbox'/f"{req['operation_id']}.json").read_text()),a)

    def test_id_conflict_does_not_mutate(self):
        req=self.request(self.polygon())
        bridge.Dispatcher(self.root,self.fake.modules).dispatch(req)
        req['command']['name']='Other';req['arguments_hash']=bridge.canonical_hash(req['command'])
        r=bridge.Dispatcher(self.root,self.fake.modules).dispatch(req)
        self.assertEqual(r['error']['code'],'operation_id_conflict')
        self.assertEqual(len(self.fake.patterns),1)

    def test_pending_journal_blocks_duplicate_mutation(self):
        req=self.request(self.polygon())
        d=self.root/'runtime/dispatcher-journal';d.mkdir(parents=True)
        (d/(req['operation_id']+'.json')).write_text(json.dumps({'arguments_hash':req['arguments_hash'],'state':'dispatching'}))
        r=bridge.Dispatcher(self.root,self.fake.modules).dispatch(req)
        self.assertEqual(r['status'],'unknown')
        self.assertEqual(r['error']['code'],'outcome_unknown')
        self.assertEqual(len(self.fake.patterns),0)

    def test_corrupt_journal_blocks_duplicate_mutation(self):
        req=self.request(self.polygon())
        d=self.root/'runtime/dispatcher-journal';d.mkdir(parents=True)
        path=d/(req['operation_id']+'.json');path.write_text('{partial')
        r=bridge.Dispatcher(self.root,self.fake.modules).dispatch(req)
        self.assertEqual(r['status'],'unknown')
        self.assertEqual(r['error']['code'],'outcome_unknown')
        self.assertEqual(path.read_text(),'{partial')
        self.assertEqual(len(self.fake.patterns),0)

    def test_same_bounds_changed_geometry_invalidates_observation(self):
        self.dispatch(self.polygon())
        state=self.dispatch({'kind':'state.get'})['result']
        self.fake.patterns[0]['points'].insert(1,(50.,30.,0))
        current=self.dispatch({'kind':'state.get'})['result']
        self.assertEqual(state['patterns'][0]['bounds_native'],current['patterns'][0]['bounds_native'])
        self.assertNotEqual(state['observation_id'],current['observation_id'])

    def test_invalid_sewing_line_never_calls_native_sew(self):
        self.dispatch(self.polygon('A'));self.dispatch(self.polygon('B',300))
        r=self.dispatch({'kind':'sewing.create','pattern_a':0,'line_a':99,'pattern_b':1,'line_b':3})
        self.assertEqual(r['status'],'failed');self.assertEqual(r['error']['code'],'object_not_found')
        self.assertEqual(len(self.fake.seams),0)

    def test_native_interruption_reports_unknown_without_reexecution(self):
        self.fake.raise_on_create=True
        req=self.request(self.polygon())
        r=bridge.Dispatcher(self.root,self.fake.modules).dispatch(req)
        self.assertEqual(r['status'],'unknown')
        self.assertEqual(bridge.Dispatcher(self.root,self.fake.modules).dispatch(req),r)
        self.assertEqual(len(self.fake.patterns),1)

    def test_postcondition_failure_is_partial(self):
        self.fake.bad_lengths=True
        r=self.dispatch(self.polygon())
        self.assertEqual(r['status'],'partial')
        self.assertEqual(r['verification']['level'],'not_verified')

    def test_pattern_properties_readback(self):
        self.dispatch(self.polygon())
        r=self.dispatch({'kind':'pattern.set','index':0,'name':'New','particle_distance_mm':12})
        self.assertEqual(r['status'],'succeeded')
        self.assertEqual(r['result']['name'],'New')
        self.assertEqual(r['result']['particle_distance_mm'],12)

    def test_bounded_simulation_truthful_verification(self):
        self.dispatch(self.polygon())
        r=self.dispatch({'kind':'simulation.step','steps':3})
        self.assertEqual(r['status'],'succeeded')
        self.assertEqual(r['verification']['level'],'observed')
        self.assertFalse(r['result']['convergence_verified'])
        self.assertEqual(self.fake.sim_steps,3)
        self.assertEqual(self.dispatch({'kind':'simulation.step','steps':11})['status'],'failed')

    def test_sewing_verifies_both_memberships(self):
        self.dispatch(self.polygon('A'))
        self.dispatch(self.polygon('B',300))
        r=self.dispatch({'kind':'sewing.create','pattern_a':0,'line_a':1,'pattern_b':1,'line_b':3,'direction_b':False})
        self.assertEqual(r['status'],'succeeded')
        self.assertEqual(r['result']['group_index'],0)
        self.assertFalse(self.fake.seams[0][-1])

    def test_fabric_import_assignment_and_name(self):
        (self.root/'a.jfab').write_text('{}')
        self.dispatch(self.polygon())
        r=self.dispatch({'kind':'fabric.add','path':'a.jfab','name':'Cotton'})
        self.assertEqual(r['status'],'succeeded')
        self.assertEqual(self.dispatch({'kind':'fabric.assign','fabric_index':1,'pattern_index':0})['status'],'succeeded')
        self.assertIn(('assign',1,0,1),self.fake.calls)
        self.assertEqual(self.dispatch({'kind':'fabric.set','index':1,'name':'Renamed'})['result']['name'],'Renamed')

    def test_save_archive_hash_and_no_overwrite(self):
        r=self.dispatch({'kind':'document.save','path':'output/project.zprj'})
        self.assertEqual(r['status'],'succeeded')
        self.assertTrue(zipfile.is_zipfile(self.root/'output/project.zprj'))
        self.assertEqual(r['result']['artifact']['sha256'],hashlib.sha256((self.root/'output/project.zprj').read_bytes()).hexdigest())
        self.assertFalse(r['result']['reopen_verified'])
        r2=self.dispatch({'kind':'document.save','path':'output/project.zprj'})
        self.assertEqual(r2['error']['code'],'file_exists')
        self.assertEqual(r2['status'],'failed')

    def test_open_creates_recovery_before_native_replace(self):
        self.dispatch({'kind':'document.save','path':'saved.zprj'})
        r=self.dispatch({'kind':'document.open','path':'saved.zprj','recovery_path':'recovery.zprj'})
        self.assertEqual(r['status'],'succeeded')
        self.assertEqual(r['verification']['level'],'verified')
        self.assertTrue(r['result']['core_snapshot_verified'])
        self.assertTrue((self.root/'recovery.zprj').is_file())
        self.assertEqual(self.fake.calls[-1][0],'open')
        self.assertFalse(self.fake.calls[-1][2]['bAppend'])

    def test_mutations_require_both_fresh_guards(self):
        for extra in ({},{'document_id':'doc-only'},{'expected_observation':'obs-only'}):
            request=self.request(self.polygon(),guard=False,**extra)
            r=bridge.Dispatcher(self.root,self.fake.modules).dispatch(request)
            self.assertEqual(r['status'],'failed')
            self.assertEqual(r['error']['code'],'precondition_required')
        self.assertEqual(len(self.fake.patterns),0)

    def test_reopen_restores_saved_core_geometry(self):
        self.dispatch(self.polygon())
        saved=self.dispatch({'kind':'checkpoint.create','path':'snapshot.zprj'})
        self.assertIn('snapshot',saved['result'])
        self.dispatch({'kind':'pattern.set','index':0,'name':'Changed','particle_distance_mm':7})
        self.fake.patterns[0]['points'][1]=(80,5,0)
        reopened=self.dispatch({'kind':'checkpoint.restore','path':'snapshot.zprj','recovery_path':'changed.zprj'})
        self.assertEqual(reopened['status'],'succeeded')
        self.assertTrue(reopened['result']['core_snapshot_verified'])
        self.assertEqual(self.fake.patterns[0]['name'],'Panel')
        self.assertEqual(self.fake.patterns[0]['pd'],20.)
        self.assertEqual(self.fake.patterns[0]['points'][1],[100.,0.,0])
        self.assertFalse(reopened['result']['content_roundtrip_verified'])

    def test_reopen_snapshot_mismatch_returns_partial(self):
        self.dispatch(self.polygon())
        self.dispatch({'kind':'document.save','path':'saved.zprj'})
        original=self.fake.modules['import_api'].ImportZprj
        def incomplete_import(path,opts):
            ok=original(path,opts)
            self.fake.patterns[0]['pd']=99
            return ok
        self.fake.modules['import_api'].ImportZprj=incomplete_import
        r=self.dispatch({'kind':'document.open','path':'saved.zprj','recovery_path':'recovery.zprj'})
        self.assertEqual(r['status'],'partial')
        self.assertEqual(r['error']['code'],'verification_failed')
        self.assertIn('patterns',r['error']['details']['comparison']['mismatched_sections'])
        self.assertTrue((self.root/'recovery.zprj').is_file())

    def test_reopen_external_project_reports_observed_limited_scope(self):
        self.fake.save(str(self.root/'external.zprj'),False)
        r=self.dispatch({'kind':'document.open','path':'external.zprj','recovery_path':'recovery.zprj'})
        self.assertEqual(r['status'],'succeeded')
        self.assertEqual(r['verification']['level'],'observed')
        self.assertFalse(r['result']['core_snapshot_verified'])

    def test_snapshot_tampering_prevents_import(self):
        saved=self.dispatch({'kind':'document.save','path':'saved.zprj'})
        sidecar=Path(saved['result']['snapshot']['path'])
        data=json.loads(sidecar.read_text());data['content']['pattern_count']=999
        sidecar.write_text(json.dumps(data))
        r=self.dispatch({'kind':'document.open','path':'saved.zprj','recovery_path':'recovery.zprj'})
        self.assertEqual(r['status'],'failed');self.assertEqual(r['error']['code'],'invalid_snapshot')
        self.assertFalse(any(c[0]=='open' for c in self.fake.calls))

    def test_save_journal_supplies_legacy_snapshot(self):
        self.dispatch(self.polygon())
        saved=self.dispatch({'kind':'document.save','path':'saved.zprj'})
        Path(saved['result']['snapshot']['path']).unlink()
        r=self.dispatch({'kind':'document.open','path':'saved.zprj','recovery_path':'recovery.zprj'})
        self.assertEqual(r['status'],'succeeded')
        self.assertTrue(r['result']['core_snapshot_verified'])
        self.assertEqual(r['result']['snapshot_comparison']['mode'],'legacy_observation_subset')

    def test_obj_publishes_all_companion_files(self):
        self.dispatch(self.polygon())
        r=self.dispatch({'kind':'export.obj','path':'assets/panel.obj'})
        self.assertEqual(r['status'],'succeeded')
        self.assertEqual(r['result']['vertices'],3)
        self.assertTrue((self.root/'assets/panel.mtl').is_file())
        opts=[c for c in self.fake.calls if c[0]=='obj'][0][2]
        self.assertFalse(opts['bExportAvatar']);self.assertTrue(opts['bExportGarment'])

    def test_obj_companion_collision_is_not_overwritten(self):
        self.dispatch(self.polygon())
        (self.root/'panel.mtl').write_text('keep')
        r=self.dispatch({'kind':'export.obj','path':'panel.obj'})
        self.assertEqual(r['status'],'partial')
        self.assertEqual((self.root/'panel.mtl').read_text(),'keep')
        self.assertFalse((self.root/'panel.obj').exists())

    def test_invalid_hash_schema_host_expiry(self):
        for extra,code in [({'arguments_hash':'bad'},'hash_mismatch'),({'schema_version':'2'},'invalid_schema'),
                           ({'expected_host':{'major':2025}},'host_mismatch'),({'expires_at':0},'expired')]:
            r=self.dispatch({'kind':'state.get'},**extra)
            self.assertEqual(r['status'],'failed');self.assertEqual(r['error']['code'],code)
        self.assertEqual(len(self.fake.calls),0)

    def test_wrong_native_host_is_rejected(self):
        self.fake.version['patch']=1
        r=self.dispatch(self.polygon())
        self.assertEqual(r['error']['code'],'host_mismatch')
        self.assertEqual(len(self.fake.patterns),0)

    def test_closed_catalog_rejects_code_and_extra_fields(self):
        for command in [{'kind':'exec','code':'pass'},{'kind':'state.get','code':'pass'},
                        {'kind':'pattern.set','index':False,'name':'bad'},
                        {'kind':'sewing.create','pattern_a':0,'line_a':0,'pattern_b':0,'line_b':1,'direction_a':1}]:
            self.assertEqual(self.dispatch(command)['status'],'failed')

    def test_paths_cannot_escape_allowed_root(self):
        for path in ['../evil.zprj','/tmp/evil.zprj','.git/evil.zprj','.GIT/evil.zprj','BRIDGE/evil.zprj','Runtime/evil.zprj','output.txt']:
            r=self.dispatch({'kind':'document.save','path':path})
            self.assertEqual(r['status'],'failed')
        self.assertEqual(len(self.fake.calls),0)

    def test_symlink_artifact_escape_rejected(self):
        external=tempfile.TemporaryDirectory()
        try:
            (self.root/'escape').symlink_to(external.name,target_is_directory=True)
            r=self.dispatch({'kind':'document.save','path':'escape/a.zprj'})
            self.assertEqual(r['error']['code'],'unsafe_path')
        finally:external.cleanup()

    def test_invalid_allowed_roots(self):
        r=self.dispatch({'kind':'state.get'},allowed_roots=['/'])
        self.assertEqual(r['error']['code'],'unsafe_path')

    def test_observation_guards(self):
        state=self.dispatch({'kind':'state.get'})['result']
        r=self.dispatch(self.polygon(),expected_observation=state['observation_id'],document_id=state['document_id'])
        self.assertEqual(r['status'],'succeeded')
        r=self.dispatch(self.polygon('Other',400),expected_observation=state['observation_id'])
        self.assertEqual(r['error']['code'],'stale_observation')
        self.assertEqual(len(self.fake.patterns),1)

    def test_worker_thread_cannot_touch_native_api(self):
        errors=[]
        def worker():
            try:self.dispatch({'kind':'sys.info'})
            except bridge.BridgeError as e:errors.append(e.code)
        t=threading.Thread(target=worker);t.start();t.join()
        self.assertEqual(errors,['wrong_thread'])
        self.assertEqual(len(self.fake.calls),0)

    def test_operation_id_cannot_select_output_path(self):
        for opid in ['../../evil','x/y','',None]:
            with self.assertRaises(bridge.BridgeError):self.dispatch({'kind':'state.get'},operation_id=opid)

    def test_rejects_self_intersections_repeated_and_degenerate(self):
        for pts in [[(0,0),(100,100),(0,100),(100,0)],[(0,0),(100,0),(0,0)],[(0,0),(1,0),(2,0)]]:
            cmd=self.polygon();cmd['outline']=[{'x':x,'y':y,'kind':'corner'} for x,y in pts]
            self.assertEqual(self.dispatch(cmd)['error']['code'],'invalid_polygon')
        self.assertEqual(len(self.fake.patterns),0)

    def test_objects_pagination(self):
        self.dispatch(self.polygon('A'));self.dispatch(self.polygon('B',200))
        r=self.dispatch({'kind':'objects.query','object_type':'patterns','limit':1})
        self.assertEqual(r['result']['total'],2)
        self.assertEqual(r['result']['next_offset'],1)
        self.assertEqual(len(r['result']['objects']),1)

    def test_atomic_journal_response_completed(self):
        r=self.dispatch({'kind':'state.get'})
        j=json.loads((self.root/'runtime/dispatcher-journal'/f"{r['operation_id']}.json").read_text())
        self.assertEqual(j['state'],'completed');self.assertEqual(j['response'],r)
        self.assertEqual(list((self.root/'runtime/dispatcher-journal').glob('*.tmp')),[])

    def test_command_hash_unicode_and_exponent_is_python_contract(self):
        value={'z':1e-7,'ä':'Jäckchen','a':1.5}
        self.assertEqual(bridge.canonical_hash(value),hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False).encode()).hexdigest())


if __name__=='__main__':unittest.main()
