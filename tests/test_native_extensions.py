"""Extended native command contracts. Fakes do not prove MD host behavior."""
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
import zipfile

import test_dispatcher as base

bridge=base.bridge
FakeNative=base.FakeNative


class ExtendedNative(FakeNative):
    def __init__(self):
        super().__init__()
        self.avatar_rows=[]
        self.arrangement_rows=[{'Arrangement Name':'Front','Type':'Flat'},{'Arrangement Name':'Back','Type':'Flat'}]
        self.texture_paths={}
        self.cloth=[]
        self.populate_cloth=True
        self.modules['pattern_api'].GetArrangementList=lambda:self.arrangement_rows
        self.modules['pattern_api'].GetPatternInformation=lambda i:json.dumps({'name':self.patterns[i]['name'],'uuid':self.patterns[i].get('uuid','fake-pattern-'+str(i))})
        self.modules['pattern_api'].GetArrangementOfPattern=lambda i:self.patterns[i].get('arrangement',{})
        self.modules['pattern_api'].SetArrangement=self.set_arrangement
        self.modules['pattern_api'].SetArrangementShapeStyle=lambda i,v:self.set_arrangement_field(i,'Type',v)
        self.modules['pattern_api'].SetArrangementPosition=self.set_arrangement_position
        self.modules['pattern_api'].SetArrangementOrientation=lambda i,v:self.set_arrangement_field(i,'Orientation',str(v))
        self.modules['pattern_api'].FlipPatternPiece=self.flip
        self.modules['export_api'].GetAvatarCount=lambda:len(self.avatar_rows)
        self.modules['export_api'].GetAvatarNameList=lambda:[a['name'] for a in self.avatar_rows]
        u=self.modules['utility_api']
        u.GetAvatarProperties=lambda i:self.avatar_rows[i]['properties']
        u.IsShowAvatar=lambda i:self.avatar_rows[i]['visible']
        u.GetAvatarSubdivisionLevel=lambda i:0
        u.GetAvatarSoftBodyStiffness=lambda i:0.0
        u.SetAvatarProperties=self.set_avatar_properties
        u.SetShowHideAvatar=self.set_avatar_visibility
        u.GetClothPositions=self.cloth_positions
        u.ResetClothArrangement=self.reset_cloth
        u.IsReadableImageFormat=lambda path:Path(path).read_bytes().startswith(b'\x89PNG\r\n\x1a\n')
        self.modules['import_api'].ImportAvatar=self.import_avatar
        f=self.modules['fabric_api']
        for name,(getter,setter) in bridge.TEXTURE_MAPS.items():
            setattr(f,getter,lambda i,key=name:self.texture_paths.get((i,key),''))
            setattr(f,setter,lambda path,i,key=name:self.set_texture(path,i,key))

    def create(self,points):
        i=super().create(points)
        self.cloth.extend([float(n) for point in points for n in point])
        return i

    def set_arrangement(self,i,entry):
        self.calls.append(('arrangement',i,entry))
        self.patterns[i]['arrangement']={**self.arrangement_rows[entry],'Offset X':'0','Offset Y':'0','Offset Z':'0','Orientation':'0'}

    def flip(self,i,horizontal,each):
        self.calls.append(('flip',i,horizontal,each))
        axis=0 if horizontal else 1
        points=self.patterns[i]['points'];center=(min(p[axis] for p in points)+max(p[axis] for p in points))/2
        result=[]
        for point in points:
            value=list(point);value[axis]=2*center-value[axis];result.append(tuple(value))
        self.patterns[i]['points']=result

    def set_arrangement_field(self,i,key,value):
        self.calls.append(('arrangement_field',i,key,value))
        self.patterns[i].setdefault('arrangement',{})[key]=value

    def set_arrangement_position(self,i,x,y,offset):
        self.calls.append(('arrangement_position',i,x,y,offset))
        self.patterns[i].setdefault('arrangement',{}).update({'Offset X':str(x),'Offset Y':str(y),'Offset Z':str(offset)})

    def set_avatar_properties(self,i,values):
        self.calls.append(('avatar_properties',i,values.copy()))
        self.avatar_rows[i]['properties'].update(values)

    def set_avatar_visibility(self,visible,i):
        self.calls.append(('avatar_visibility',visible,i))
        self.avatar_rows[i]['visible']=visible

    def import_avatar(self,path,options):
        self.calls.append(('avatar_import',path,vars(options).copy()))
        if not options.bAdd:self.avatar_rows=[]
        self.avatar_rows.append({'name':Path(path).stem,'visible':True,'properties':{'SkinOffsetMM':'3','StaticFriction':'0.8','KineticFriction':'0.05'}})
        return True

    def set_texture(self,path,i,key):
        self.calls.append(('texture',path,i,key))
        self.texture_paths[(i,key)]=path

    def cloth_positions(self,values):
        if self.populate_cloth:values.extend(self.cloth)

    def reset_cloth(self):
        self.calls.append(('reset_cloth',))
        self.cloth=[value+10 for value in self.cloth]

    def save(self,path,thumbnail):
        result=super().save(path,thumbnail)
        with zipfile.ZipFile(path,'a') as archive:
            archive.writestr('extended.json',json.dumps({'avatars':self.avatar_rows,'cloth':self.cloth,
                'textures':[[i,k,v] for (i,k),v in self.texture_paths.items()]}))
        return result

    def open(self,path,options):
        result=super().open(path,options)
        with zipfile.ZipFile(path) as archive:
            extra=json.loads(archive.read('extended.json'))
        self.avatar_rows=extra['avatars'];self.cloth=extra['cloth']
        self.texture_paths={(i,k):v for i,k,v in extra['textures']}
        return result


class NativeExtensionTests(unittest.TestCase):
    # Share envelope helpers without discovering or rerunning base tests.
    request=base.DispatcherContractTests.request
    dispatch=base.DispatcherContractTests.dispatch
    polygon=staticmethod(base.DispatcherContractTests.polygon)
    tearDown=base.DispatcherContractTests.tearDown
    def setUp(self):
        base.DispatcherContractTests.setUp(self)
        self.fake=ExtendedNative()

    def texture(self,name='texture.png',payload=b'rgba'):
        path=self.root/name
        path.write_bytes(b'\x89PNG\r\n\x1a\n'+payload)
        return path

    def avatar(self):
        (self.root/'avatar.avt').write_bytes(b'fake avt')
        return self.dispatch({'kind':'avatar.import','path':'avatar.avt','recovery_path':'avatar-recovery.zprj'})

    def test_arrangement_overload_and_position_parameter_order(self):
        self.dispatch(self.polygon())
        r=self.dispatch({'kind':'arrangement.set','index':0,'arrangement_index':1,'shape_style':'Curved',
            'position_native':{'x':12,'y':-8,'offset':40},'orientation_native':90})
        self.assertEqual(r['status'],'succeeded');self.assertEqual(r['verification']['level'],'verified')
        self.assertIn(('arrangement_position',0,12,-8,40),self.fake.calls)
        self.assertEqual(r['result']['native']['Arrangement Name'],'Back')
        self.assertTrue(all(v=='matched' for v in r['result']['parameter_checks'].values()))

    def test_vertical_flip_preserves_uuid_names_and_existing_sewing(self):
        a=self.polygon('Gore');a['outline']=[{'x':90,'y':0,'kind':'corner'},{'x':280,'y':0,'kind':'corner'},
            {'x':370,'y':600,'kind':'corner'},{'x':0,'y':600,'kind':'corner'}]
        self.dispatch(a);self.dispatch(self.polygon('Neighbor',500))
        self.dispatch({'kind':'sewing.create','pattern_a':0,'line_a':1,'pattern_b':1,'line_b':3})
        state=self.dispatch({'kind':'state.get'})['result'];uuid=state['patterns'][0]['native_uuid']
        r=self.dispatch({'kind':'pattern.flip','index':0,'axis':'vertical'})
        self.assertEqual(r['status'],'succeeded');self.assertIn(('flip',0,False,True),self.fake.calls)
        self.assertEqual(r['result']['native_uuid'],uuid);self.assertEqual(r['result']['name'],'Gore')
        self.assertEqual(r['result']['sewing_groups'],[0]);self.assertEqual(r['after']['sewing_count'],1)
        self.assertEqual(r['result']['points_after_mm']['0'],[90.,600.])
        self.assertEqual(r['result']['points_after_mm']['2'],[370.,0.])
        self.assertEqual(r['result']['reflection_axis_coordinate_mm'],300.)
        stale=self.dispatch({'kind':'pattern.set','index':0,'name':'Blocked'},expected_observation=state['observation_id'])
        self.assertEqual(stale['error']['code'],'stale_observation')

    def test_horizontal_flip_correct_bool_order_and_replay_never_reflips(self):
        self.dispatch(self.polygon())
        request=self.request({'kind':'pattern.flip','index':0,'axis':'horizontal'})
        first=bridge.Dispatcher(self.root,self.fake.modules).dispatch(request)
        replay=bridge.Dispatcher(self.root,self.fake.modules).dispatch(request)
        self.assertEqual(first,replay);self.assertEqual([c for c in self.fake.calls if c[0]=='flip'],[('flip',0,True,True)])
        self.assertEqual(first['result']['points_after_mm']['0'],[100.,0.])

    def test_flip_wrong_axis_no_identity_or_invalid_schema_do_not_mutate(self):
        self.dispatch(self.polygon());before=len(self.fake.calls)
        self.assertEqual(self.dispatch({'kind':'pattern.flip','index':0,'axis':'arbitrary'})['status'],'failed')
        self.assertEqual(self.dispatch({'kind':'pattern.flip','index':0,'axis':'vertical','each':False})['status'],'failed')
        self.fake.modules['pattern_api'].GetPatternInformation=lambda i:json.dumps({'name':'Panel'})
        r=self.dispatch({'kind':'pattern.flip','index':0,'axis':'vertical'})
        self.assertEqual(r['status'],'failed');self.assertEqual(r['error']['code'],'precondition_failed')
        self.assertEqual(len(self.fake.calls),before)

    def test_flip_nonreflection_or_replaced_uuid_is_partial(self):
        self.dispatch(self.polygon())
        original=self.fake.modules['pattern_api'].FlipPatternPiece
        def replace_uuid(i,horizontal,each):
            original(i,horizontal,each);self.fake.patterns[i]['uuid']='new-identity'
        self.fake.modules['pattern_api'].FlipPatternPiece=replace_uuid
        r=self.dispatch({'kind':'pattern.flip','index':0,'axis':'vertical'})
        self.assertEqual(r['status'],'partial');self.assertEqual(r['error']['code'],'verification_failed')
        self.fake.modules['pattern_api'].FlipPatternPiece=lambda i,h,e:self.fake.patterns[i]['points'].__setitem__(0,(999.,1.,0.))
        r=self.dispatch({'kind':'pattern.flip','index':0,'axis':'vertical'})
        self.assertEqual(r['status'],'partial');self.assertEqual(r['error']['code'],'verification_failed')

    def test_arrangement_invalid_index_and_unknown_units_rejected_before_mutation(self):
        self.dispatch(self.polygon())
        for fields in ({'arrangement_index':2},{'position_native':{'x':0,'y':0,'z':0}},
                       {'shape_style':'Cylinder'},{'orientation_native':2147483648}):
            before=len(self.fake.calls)
            r=self.dispatch({'kind':'arrangement.set','index':0,**fields})
            self.assertEqual(r['status'],'failed');self.assertEqual(len(self.fake.calls),before)

    def test_arrangement_unrecognized_map_stays_observed(self):
        self.dispatch(self.polygon())
        self.fake.modules['pattern_api'].GetArrangementOfPattern=lambda i:{'undocumented':'data'}
        r=self.dispatch({'kind':'arrangement.set','index':0,'orientation_native':90})
        self.assertEqual(r['status'],'succeeded');self.assertEqual(r['verification']['level'],'observed')
        self.assertEqual(r['result']['parameter_checks']['orientation_native'],'not_exposed_by_native_map')

    def test_arrangement_mismatch_reports_partial(self):
        self.dispatch(self.polygon())
        self.fake.modules['pattern_api'].SetArrangementOrientation=lambda i,v:self.fake.patterns[i].update(arrangement={'Orientation':'-1'})
        r=self.dispatch({'kind':'arrangement.set','index':0,'orientation_native':90})
        self.assertEqual(r['status'],'partial');self.assertEqual(r['error']['code'],'verification_failed')

    def test_actual_host_arrangement_property_names_are_verified(self):
        self.dispatch(self.polygon())
        self.fake.modules['pattern_api'].GetArrangementOfPattern=lambda i:{
            'ArrangementName':'Back','ArrangementType':'Curved','ArrangementOffsetX':'12',
            'ArrangementOffsetY':'-8','ArrangementOffsetZ':'40','ArrangementOrientation':'90'}
        r=self.dispatch({'kind':'arrangement.set','index':0,'arrangement_index':1,'shape_style':'Curved',
            'position_native':{'x':12,'y':-8,'offset':40},'orientation_native':90})
        self.assertEqual(r['status'],'succeeded');self.assertEqual(r['verification']['level'],'verified')
        self.assertTrue(all(v=='matched' for v in r['result']['parameter_checks'].values()))

    def setup_named_reset(self):
        self.dispatch(self.polygon('Front'))
        self.avatar()
        self.dispatch({'kind':'arrangement.set','index':0,'arrangement_index':0})

    def test_reset_requires_named_avatar_and_all_current_patterns(self):
        command={'kind':'arrangement.reset','expected_arrangement_names':['Front']}
        self.assertEqual(self.dispatch(command)['error']['code'],'precondition_failed')
        self.dispatch(self.polygon())
        self.assertEqual(self.dispatch(command)['error']['code'],'precondition_failed')
        self.avatar()
        self.assertEqual(self.dispatch(command)['error']['code'],'precondition_failed')
        self.dispatch({'kind':'arrangement.set','index':0,'arrangement_index':0})
        self.assertEqual(self.dispatch({'kind':'arrangement.reset','expected_arrangement_names':['Back']})['error']['code'],'precondition_failed')
        self.assertEqual(self.dispatch({'kind':'arrangement.reset','expected_arrangement_names':['Front','Back']})['error']['code'],'precondition_failed')
        self.assertNotIn(('reset_cloth',),self.fake.calls)

    def test_reset_preserves_identity_and_2d_with_only_observed_3d(self):
        self.setup_named_reset()
        r=self.dispatch({'kind':'arrangement.reset','expected_arrangement_names':['Front']})
        self.assertEqual(r['status'],'succeeded');self.assertEqual(r['verification']['level'],'observed')
        self.assertTrue(r['result']['preserved_2d_identity_properties_sewing'])
        self.assertTrue(r['result']['cloth_positions_changed'])
        self.assertFalse(r['result']['arrangement_3d_verified'])
        self.assertIn(('reset_cloth',),self.fake.calls)

    def test_reset_unavailable_3d_stays_explicit_and_replay_never_resets_twice(self):
        self.setup_named_reset();self.fake.populate_cloth=False
        request=self.request({'kind':'arrangement.reset','expected_arrangement_names':['Front']})
        first=bridge.Dispatcher(self.root,self.fake.modules).dispatch(request)
        second=bridge.Dispatcher(self.root,self.fake.modules).dispatch(request)
        self.assertEqual(first['status'],'succeeded');self.assertEqual(first,second)
        self.assertEqual(self.fake.calls.count(('reset_cloth',)),1)
        self.assertIsNone(first['result']['cloth_positions_changed'])
        self.assertFalse(first['result']['cloth_after']['available'])
        self.assertFalse(first['result']['arrangement_3d_verified'])

    def test_reset_native_2d_or_uuid_change_is_partial(self):
        self.setup_named_reset()
        def wrong_reset():
            self.fake.calls.append(('reset_cloth',))
            self.fake.patterns[0]['uuid']='replaced'
            self.fake.patterns[0]['points'][0]=(100,100)
        self.fake.modules['utility_api'].ResetClothArrangement=wrong_reset
        r=self.dispatch({'kind':'arrangement.reset','expected_arrangement_names':['Front']})
        self.assertEqual(r['status'],'partial');self.assertEqual(r['error']['code'],'verification_failed')

    def test_failed_fabric_import_preserves_exact_native_return_and_counts(self):
        (self.root/'fabric.zfab').write_bytes(b'fake fabric')
        self.fake.fabrics=[]
        self.fake.modules['fabric_api'].AddFabric=lambda path:-1
        r=self.dispatch({'kind':'fabric.add','path':'fabric.zfab'})
        self.assertEqual(r['status'],'partial')
        detail=r['error']['details']
        self.assertEqual(detail['returned_index'],-1)
        self.assertEqual(detail['before_current_colorway_fabric_count'],0)
        self.assertEqual(detail['after_current_colorway_fabric_count'],0)

    def test_global_fabric_indices_include_unused_materials(self):
        self.fake.fabrics=['Unused','Default']
        self.dispatch(self.polygon());self.fake.patterns[0]['fabric']=1
        self.fake.modules['fabric_api'].GetFabricCount=lambda current=True:len({p['fabric'] for p in self.fake.patterns}) if current else len(self.fake.fabrics)
        state=self.dispatch({'kind':'state.get'})['result']
        self.assertEqual(state['fabric_count'],2);self.assertEqual(state['current_colorway_fabric_count'],1)
        self.assertEqual(state['patterns'][0]['fabric_index'],1)
        self.assertEqual([p['index'] for p in state['fabrics']],[0,1])
        self.assertEqual(self.dispatch({'kind':'fabric.get','index':1})['result']['name'],'Default')
        (self.root/'fabric.zfab').write_bytes(b'fake fabric')
        imported=self.dispatch({'kind':'fabric.add','path':'fabric.zfab'})
        self.assertEqual(imported['status'],'succeeded');self.assertEqual(imported['result']['index'],2)
        self.assertEqual(imported['result']['global_fabric_count'],3)
        self.assertEqual(imported['result']['current_colorway_fabric_count'],1)
        self.assertEqual(self.dispatch({'kind':'fabric.assign','fabric_index':2,'pattern_index':0})['status'],'succeeded')

    def test_unused_global_fabric_changes_invalidate_observation(self):
        self.dispatch(self.polygon())
        self.fake.modules['fabric_api'].GetFabricCount=lambda current=True:len({p['fabric'] for p in self.fake.patterns}) if current else len(self.fake.fabrics)
        state=self.dispatch({'kind':'state.get'})['result'];self.fake.fabrics.append('New unused fabric')
        r=self.dispatch({'kind':'pattern.set','index':0,'name':'Blocked'},expected_observation=state['observation_id'])
        self.assertEqual(r['error']['code'],'stale_observation')

    def test_historical_v1_and_v2_compare_the_original_limited_fabric_view(self):
        for mode in ('core_native_snapshot_v1','core_native_snapshot_v2'):
            with self.subTest(mode=mode):
                self.fake.fabrics=['Unused','Default']
                if not self.fake.patterns:self.dispatch(self.polygon())
                self.fake.patterns[0]['fabric']=1
                self.fake.modules['fabric_api'].GetFabricCount=lambda current=True:len({p['fabric'] for p in self.fake.patterns}) if current else len(self.fake.fabrics)
                path=mode+'.zprj'
                saved=self.dispatch({'kind':'document.save','path':path})
                sidecar=Path(saved['result']['snapshot']['path']);snapshot=json.loads(sidecar.read_text())
                snapshot['mode']=mode;snapshot.pop('fabric_index_scope')
                snapshot['content']=bridge.Dispatcher(self.root,self.fake.modules).core_snapshot(extended=mode.endswith('v2'),legacy_fabrics=True)
                snapshot['content_sha256']=bridge.canonical_hash(snapshot['content']);sidecar.write_text(json.dumps(snapshot))
                r=self.dispatch({'kind':'document.open','path':path,'recovery_path':mode+'-recovery.zprj'})
                self.assertEqual(r['status'],'succeeded');self.assertTrue(r['result']['core_snapshot_verified'])
                self.assertEqual(r['result']['verified_fabric_index_scope'],'historical_current_colorway_count_view')
                self.assertEqual(r['result']['state']['fabric_count'],2)

    def test_global_v2_snapshot_tolerates_pruned_unused_but_not_changed_used_fabrics(self):
        # Live MD 2026.1.149 prunes fabrics no pattern uses when it saves a ZPRJ.
        self.dispatch(self.polygon());self.fake.fabrics.append('Unused')
        self.fake.modules['fabric_api'].GetFabricCount=lambda current=True:len({p['fabric'] for p in self.fake.patterns}) if current else len(self.fake.fabrics)
        saved=self.dispatch({'kind':'document.save','path':'all-fabrics.zprj'})
        snapshot=json.loads(Path(saved['result']['snapshot']['path']).read_text())
        self.assertEqual(snapshot['fabric_index_scope'],'global_object_browser')
        self.assertEqual(snapshot['content']['fabric_count'],2)
        original=self.fake.modules['import_api'].ImportZprj
        def lose_unused(path,options):
            result=original(path,options);self.fake.fabrics.pop();return result
        self.fake.modules['import_api'].ImportZprj=lose_unused
        r=self.dispatch({'kind':'document.open','path':'all-fabrics.zprj','recovery_path':'all-recovery.zprj'})
        self.assertEqual(r['status'],'succeeded',r.get('error'));self.assertEqual(r['verification']['level'],'verified')
        self.assertEqual(r['result']['snapshot_comparison']['pruned_unused_fabrics'],[{'index':1,'name':'Unused'}])
        def rename_used(path,options):
            result=original(path,options);self.fake.fabrics[0]='Renamed';return result
        self.fake.modules['import_api'].ImportZprj=rename_used
        r=self.dispatch({'kind':'document.open','path':'all-fabrics.zprj','recovery_path':'all-recovery-2.zprj'})
        self.assertEqual(r['status'],'partial')
        details=r['error']['details']
        self.assertIn('fabrics',details['comparison']['mismatched_sections'])
        self.assertTrue(any(diff['path']=='fabrics[0].name' and diff['expected']=='Default' and diff['actual']=='Renamed' for diff in details['field_diffs']))

    def test_historical_journal_replays_its_limited_colorway_count_view(self):
        self.fake.fabrics=['Unused','Default']
        self.dispatch(self.polygon());self.fake.patterns[0]['fabric']=1
        self.fake.modules['fabric_api'].GetFabricCount=lambda current=True:len({p['fabric'] for p in self.fake.patterns}) if current else len(self.fake.fabrics)
        saved=self.dispatch({'kind':'document.save','path':'legacy.zprj'})
        Path(saved['result']['snapshot']['path']).unlink()
        journal=self.root/'runtime/dispatcher-journal'/(saved['operation_id']+'.json')
        data=json.loads(journal.read_text())
        after=data['response']['after']
        after.update(bridge.Dispatcher(self.root,self.fake.modules).observation_snapshot(after,legacy_fabrics=True))
        after.pop('fabric_index_scope');journal.write_text(json.dumps(data))
        r=self.dispatch({'kind':'document.open','path':'legacy.zprj','recovery_path':'legacy-recovery.zprj'})
        self.assertEqual(r['status'],'succeeded');self.assertTrue(r['result']['core_snapshot_verified'])
        self.assertEqual(r['result']['snapshot_comparison']['mode'],'legacy_observation_subset')
        self.assertEqual(r['result']['verified_fabric_index_scope'],'historical_current_colorway_count_view')
        self.assertEqual(r['result']['state']['fabric_count'],2)

    def test_avatar_import_saves_recovery_and_explicit_options(self):
        r=self.avatar()
        self.assertEqual(r['status'],'succeeded');self.assertFalse(r['result']['pose_and_geometry_verified'])
        self.assertTrue((self.root/'avatar-recovery.zprj').is_file())
        call=[c for c in self.fake.calls if c[0]=='avatar_import'][0]
        self.assertEqual(call[2],{'bAdd':True,'bAutoTranslate':False,'bMoveGarment':False,'bAddArrangementPoints':True})
        self.assertEqual(self.dispatch({'kind':'avatar.list'})['result']['total'],1)

    def test_avatar_property_types_and_native_order(self):
        self.avatar()
        r=self.dispatch({'kind':'avatar.set','index':0,'visible':False,'skin_offset_mm':4.5,'static_friction':0.6,'kinetic_friction':0.08})
        self.assertEqual(r['status'],'succeeded');self.assertFalse(r['result']['visible'])
        self.assertIn(('avatar_visibility',False,0),self.fake.calls)
        self.assertEqual(r['result']['properties']['SkinOffsetMM'],'4.5')
        before=len(self.fake.calls)
        for fields in ({'visible':1},{'skin_offset_mm':-1},{'properties':{'arbitrary':'x'}},{'index':1,'visible':True}):
            self.assertEqual(self.dispatch({'kind':'avatar.set','index':0,**fields})['status'],'failed')
        self.assertEqual(len(self.fake.calls),before)

    def test_external_avatar_file_cannot_be_imported(self):
        r=self.dispatch({'kind':'avatar.import','path':'../avatar.avt','recovery_path':'recovery.zprj'})
        self.assertEqual(r['error']['code'],'unsafe_path');self.assertEqual(self.fake.avatar_rows,[])

    def test_texture_explicit_fabric_and_type_byte_readback(self):
        source=self.texture()
        r=self.dispatch({'kind':'fabric.texture.set','index':0,'path':str(source),'texture_type':'normal'})
        self.assertEqual(r['status'],'succeeded')
        self.assertIn(('texture',str(source.resolve()),0,'normal'),self.fake.calls)
        self.assertEqual(r['result']['map']['sha256'],hashlib.sha256(source.read_bytes()).hexdigest())
        all_maps=self.dispatch({'kind':'fabric.texture.get','index':0})['result']['maps']
        self.assertTrue(all_maps['normal']['assigned']);self.assertFalse(all_maps['base_color']['assigned'])

    def test_texture_unreadable_file_and_unknown_map_do_not_mutate(self):
        path=self.texture();path.write_bytes(b'not an image')
        for command in ({'kind':'fabric.texture.set','index':0,'path':str(path)},
                        {'kind':'fabric.texture.set','index':0,'path':str(path),'texture_type':'arbitrary'}):
            self.assertEqual(self.dispatch(command)['status'],'failed')
        self.assertEqual(self.fake.texture_paths,{})

    def test_texture_native_copy_mismatch_is_partial(self):
        source=self.texture();wrong=self.texture('wrong.png',b'wrong')
        self.fake.modules['fabric_api'].SetBaseTextureMapImageGivenFilePath=lambda path,i:self.fake.texture_paths.update({(i,'base_color'):str(wrong)})
        r=self.dispatch({'kind':'fabric.texture.set','index':0,'path':str(source)})
        self.assertEqual(r['status'],'partial');self.assertEqual(r['error']['code'],'verification_failed')

    def test_exact_host_none_texture_sentinel_is_unassigned(self):
        self.fake.texture_paths[(0,'base_color')]='NONE'
        result=self.dispatch({'kind':'fabric.texture.get','index':0})['result']
        self.assertEqual(result['maps']['base_color'],{'assigned':False,'content_available':True})
        self.assertTrue(self.dispatch({'kind':'scene.snapshot'})['result']['native_scene']['fabric_textures']['content_complete'])
        self.fake.texture_paths[(0,'base_color')]='missing.png'
        result=self.dispatch({'kind':'fabric.texture.get','index':0})['result']
        self.assertTrue(result['maps']['base_color']['assigned'])
        self.assertFalse(result['maps']['base_color']['content_available'])

    def test_extended_observation_invalidates_stale_guards(self):
        self.dispatch(self.polygon())
        for mutate in (lambda:self.fake.cloth.__setitem__(0,999.),
                       lambda:self.fake.patterns[0].update(arrangement={'Orientation':'30'}),
                       lambda:self.fake.avatar_rows.append({'name':'Avatar','visible':True,'properties':{}})):
            state=self.dispatch({'kind':'state.get'})['result'];mutate()
            r=self.dispatch({'kind':'pattern.set','index':0,'name':'Should not change'},
                document_id=state['document_id'],expected_observation=state['observation_id'])
            self.assertEqual(r['error']['code'],'stale_observation')
        path=self.texture()
        self.dispatch({'kind':'fabric.texture.set','index':0,'path':str(path)})
        state=self.dispatch({'kind':'state.get'})['result'];path.write_bytes(path.read_bytes()+b'changed')
        r=self.dispatch({'kind':'pattern.set','index':0,'name':'Should not change'},expected_observation=state['observation_id'])
        self.assertEqual(r['error']['code'],'stale_observation')

    def test_binding_copy_failure_never_claims_empty_mesh_verified(self):
        self.dispatch(self.polygon());self.fake.populate_cloth=False
        r=self.dispatch({'kind':'scene.snapshot'})
        cloth=r['result']['native_scene']['cloth_positions']
        self.assertFalse(cloth['available']);self.assertNotIn('vertex_count',cloth)
        self.assertNotIn('cloth_positions',r['result']['complete_observation_sections'])
        saved=self.dispatch({'kind':'document.save','path':'saved.zprj'})
        restored=self.dispatch({'kind':'document.open','path':'saved.zprj','recovery_path':'recovery.zprj'})
        self.assertEqual(saved['status'],'succeeded');self.assertEqual(restored['status'],'succeeded')
        self.assertNotIn('cloth_positions',restored['result']['native_scene_verified_sections'])
        self.assertFalse(restored['result']['content_roundtrip_verified'])

    def test_v2_snapshot_checks_3d_arrangement_avatar_and_texture_bytes(self):
        self.dispatch(self.polygon());self.avatar();source=self.texture()
        self.dispatch({'kind':'fabric.texture.set','index':0,'path':str(source)})
        self.dispatch({'kind':'arrangement.set','index':0,'arrangement_index':0})
        self.dispatch({'kind':'checkpoint.create','path':'saved.zprj'})
        original=self.fake.modules['import_api'].ImportZprj
        def broken_import(path,opts):
            result=original(path,opts);self.fake.cloth[0]=999.;self.fake.avatar_rows[0]['visible']=False
            self.fake.patterns[0]['arrangement']['Orientation']='45';return result
        self.fake.modules['import_api'].ImportZprj=broken_import
        restored=self.dispatch({'kind':'checkpoint.restore','path':'saved.zprj','recovery_path':'recovery.zprj'})
        self.assertEqual(restored['status'],'partial')
        self.assertIn('native_scene',restored['error']['details']['comparison']['mismatched_sections'])

    def test_temporary_texture_path_does_not_change_snapshot_identity(self):
        source=self.texture();copy=self.texture('extracted.png')
        self.dispatch({'kind':'fabric.texture.set','index':0,'path':str(source)})
        before=bridge.Dispatcher(self.root,self.fake.modules).core_snapshot()
        self.fake.texture_paths[(0,'base_color')]=str(copy)
        after=bridge.Dispatcher(self.root,self.fake.modules).core_snapshot()
        self.assertEqual(bridge.canonical_hash(before),bridge.canonical_hash(after))
        copy.write_bytes(copy.read_bytes()+b'changed')
        changed=bridge.Dispatcher(self.root,self.fake.modules).core_snapshot()
        self.assertNotEqual(bridge.canonical_hash(before),bridge.canonical_hash(changed))

    def test_missing_texture_content_is_excluded_from_verified_sections(self):
        self.fake.texture_paths[(0,'base_color')]=str(self.root/'missing.png')
        self.dispatch({'kind':'document.save','path':'saved.zprj'})
        r=self.dispatch({'kind':'document.open','path':'saved.zprj','recovery_path':'recovery.zprj'})
        self.assertEqual(r['status'],'succeeded')
        self.assertNotIn('fabric_textures',r['result']['native_scene_verified_sections'])

    def test_legacy_signature_snapshot_with_reordered_inner_shapes_is_observed_not_failed(self):
        """Live MD 2026.1.219 reorders base line / inner shapes on reload; v1 hashes cannot verify that."""
        self.dispatch(self.polygon())
        base={'Shape type':'Base Line','Shape index':'1','PointList':[{'Point positionX':0,'Point positionY':0}]}
        inner={'Shape type':'InnerShape','Shape index':'2','PointList':[{'Point positionX':5,'Point positionY':5}]}
        order={'children':[base,inner]}
        pattern_api=self.fake.modules['pattern_api']
        pattern_api.GetPatternInputInformation=lambda i:json.dumps({'Pattern InputInformation':[{'Children Information':order['children']}]})
        saved=self.dispatch({'kind':'document.save','path':'inner.zprj'})
        sidecar=Path(saved['result']['snapshot']['path']);snapshot=json.loads(sidecar.read_text())
        self.assertEqual(snapshot['geometry_signature_version'],2)
        # Rebuild the sidecar the way pre-v2 code wrote it: v1 signatures, no version field.
        snapshot.pop('geometry_signature_version')
        for item in snapshot['content']['patterns']:
            geometry={'input':json.loads(pattern_api.GetPatternInputInformation(item['index'])),'lines':json.loads(pattern_api.GetPatternLineInfo(item['index']))}
            item['geometry_signature']=bridge.canonical_hash(bridge._geometry_signature_value_v1(geometry))
        snapshot['content_sha256']=bridge.canonical_hash(snapshot['content']);sidecar.write_text(json.dumps(snapshot))
        original=self.fake.modules['import_api'].ImportZprj
        def reorder(path,opts):
            result=original(path,opts);order['children']=[{**inner,'Shape index':'0'},{**base,'Shape index':'1'}];return result
        self.fake.modules['import_api'].ImportZprj=reorder
        r=self.dispatch({'kind':'document.open','path':'inner.zprj','recovery_path':'inner-recovery.zprj'})
        self.assertEqual(r['status'],'succeeded',r.get('error'))
        self.assertEqual(r['verification']['level'],'observed')
        self.assertFalse(r['result']['core_snapshot_verified'])
        self.assertEqual(r['result']['snapshot_comparison']['legacy_inner_shape_patterns_unverified'],[0])
        # A v2 snapshot of the same scene verifies across the reorder.
        order['children']=[base,inner]
        self.fake.modules['import_api'].ImportZprj=original
        self.dispatch({'kind':'document.save','path':'inner-v2.zprj'})
        self.fake.modules['import_api'].ImportZprj=reorder
        r=self.dispatch({'kind':'document.open','path':'inner-v2.zprj','recovery_path':'inner-recovery-2.zprj'})
        self.assertEqual(r['status'],'succeeded',r.get('error'))
        self.assertEqual(r['verification']['level'],'verified')

    def test_snapshot_v1_still_compares_only_original_core(self):
        self.dispatch(self.polygon())
        saved=self.dispatch({'kind':'document.save','path':'saved.zprj'})
        sidecar=Path(saved['result']['snapshot']['path']);snapshot=json.loads(sidecar.read_text())
        snapshot['mode']='core_native_snapshot_v1';snapshot['content'].pop('native_scene')
        snapshot['content_sha256']=bridge.canonical_hash(snapshot['content']);sidecar.write_text(json.dumps(snapshot))
        original=self.fake.modules['import_api'].ImportZprj
        def changed_3d(path,opts):
            result=original(path,opts);self.fake.cloth[0]=999.;return result
        self.fake.modules['import_api'].ImportZprj=changed_3d
        r=self.dispatch({'kind':'document.open','path':'saved.zprj','recovery_path':'recovery.zprj'})
        self.assertEqual(r['status'],'succeeded');self.assertTrue(r['result']['core_snapshot_verified'])
        self.assertEqual(r['result']['native_scene_verified_sections'],[])


if __name__=='__main__':unittest.main()
