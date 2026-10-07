"""Closed relative UV-fit contract; fakes do not verify a native UV layout."""
import json
from pathlib import Path
import unittest

import test_dispatcher as base
import test_native_extensions as extension

bridge=base.bridge
ROOT=Path(__file__).resolve().parents[1]
COMMAND=json.loads((ROOT/'native/uv-fit-command.json').read_text())


class UVNative(extension.ExtendedNative):
    def __init__(self):
        super().__init__()
        self.uv_fit_side_effect=None
        self.modules['utility_api'].FitAllUV=self.fit_uv

    def fit_uv(self,x,y,relative,margin):
        self.calls.append(('uv_fit',x,y,relative,margin))
        if self.uv_fit_side_effect is not None:return self.uv_fit_side_effect()
        self.unexposed_uv_layout={'tile':[x,y],'relative':relative,'margin':margin}


class UVFitTests(unittest.TestCase):
    polygon=staticmethod(base.DispatcherContractTests.polygon)
    tearDown=base.DispatcherContractTests.tearDown

    def setUp(self):
        base.DispatcherContractTests.setUp(self)
        self.fake=UVNative()

    def dispatcher(self):
        dispatcher=bridge.Dispatcher(self.root,self.fake.modules)
        if COMMAND['kind'] in dispatcher.catalog:
            actual=json.loads(json.dumps(dispatcher.catalog[COMMAND['kind']]['input_schema']))
            expected=json.loads(json.dumps(COMMAND['input_schema']))
            # Descriptive errata are copied to the shared catalog by Root after
            # readiness; the accepted request/replay shape must stay identical.
            actual['properties']['margin_fraction'].pop('description',None)
            expected['properties']['margin_fraction'].pop('description',None)
            self.assertEqual(actual,expected)
        dispatcher.catalog[COMMAND['kind']]=COMMAND
        return dispatcher

    def request(self,command,guard=True,**extra):
        request=base.DispatcherContractTests.request(self,command,guard=False)
        if guard and self.dispatcher().catalog[command['kind']]['mutating']:
            state=self.dispatcher().state()
            request.update(document_id=state['document_id'],expected_observation=state['observation_id'])
        return {**request,**extra}

    def dispatch(self,command,**extra):
        return self.dispatcher().dispatch(self.request(command,**extra))

    def create(self):
        self.assertEqual(self.dispatch(self.polygon())['status'],'succeeded')

    def calls(self):
        return [call for call in self.fake.calls if call[0]=='uv_fit']

    def test_fixed_target_relative_default_and_truthful_verification(self):
        self.create()
        result=self.dispatch({'kind':'uv.fit_all'})
        self.assertEqual(result['status'],'succeeded');self.assertEqual(self.calls(),[('uv_fit',0,0,True,.01)])
        self.assertEqual(result['verification']['level'],'observed')
        self.assertTrue(result['result']['preserved_observed_core'])
        self.assertFalse(result['result']['uv_range_verified']);self.assertFalse(result['result']['uv_layout_verified'])
        self.assertFalse(result['result']['appearance_verified'])
        self.assertEqual(result['result']['margin_units'],'native relative margin; unit-tile ratio unverified')
        self.assertFalse(result['result']['margin_unit_tile_ratio_verified'])
        self.assertEqual(result['result']['margin_fraction'],.01)
        self.assertEqual(result['result']['before_core_sha256'],result['result']['after_core_sha256'])

    def test_closed_margin_bounds_and_native_absolute_mode_not_exposed(self):
        self.create()
        for bad in (-.001,.40001,True,'0.01'):
            result=self.dispatch({'kind':'uv.fit_all','margin_fraction':bad})
            self.assertEqual(result['status'],'failed')
        with self.assertRaises(ValueError):self.request({'kind':'uv.fit_all','margin_fraction':float('nan')})
        for extra in ({'is_relative':False},{'is_relative':True},{'target_coordinates':[0,0]},{'absolute_margin_mm':1}):
            self.assertEqual(self.dispatch({'kind':'uv.fit_all',**extra})['status'],'failed')
        self.assertEqual(self.calls(),[])
        for margin in (0,.4):self.assertEqual(self.dispatch({'kind':'uv.fit_all','margin_fraction':margin})['status'],'succeeded')
        self.assertEqual(self.calls(),[('uv_fit',0,0,True,0.),('uv_fit',0,0,True,.4)])

    def test_empty_scene_and_missing_identity_never_mutate(self):
        self.assertEqual(self.dispatch({'kind':'uv.fit_all'})['error']['code'],'precondition_failed')
        self.create();self.fake.patterns[0]['uuid']=None
        self.assertEqual(self.dispatch({'kind':'uv.fit_all'})['error']['code'],'precondition_failed')
        self.assertEqual(self.calls(),[])

    def test_incomplete_texture_bytes_precondition_never_mutates(self):
        self.create();self.fake.texture_paths[(0,'normal')]=str(self.root/'missing.png')
        result=self.dispatch({'kind':'uv.fit_all'})
        self.assertEqual(result['error']['code'],'precondition_failed');self.assertEqual(self.calls(),[])

    def test_missing_or_stale_guards_block_native_fit(self):
        self.create()
        self.assertEqual(self.dispatch({'kind':'uv.fit_all'},guard=False)['error']['code'],'precondition_required')
        request=self.request({'kind':'uv.fit_all'})
        self.fake.patterns[0]['pd']=20
        self.assertEqual(self.dispatcher().dispatch(request)['error']['code'],'stale_observation')
        self.assertEqual(self.calls(),[])

    def test_geometry_identity_or_material_damage_is_partial(self):
        self.create()
        def damage():
            self.fake.patterns[0]['uuid']='replacement'
            self.fake.patterns[0]['points'][0]=(3,4,0)
        self.fake.uv_fit_side_effect=damage
        result=self.dispatch({'kind':'uv.fit_all'})
        self.assertEqual(result['status'],'partial');self.assertEqual(result['error']['code'],'verification_failed')
        self.assertIn('patterns',result['error']['details']['mismatched_sections'])

    def test_texture_byte_damage_is_partial(self):
        self.create();path=self.root/'normal.png';path.write_bytes(b'original-normal')
        self.fake.texture_paths[(0,'normal')]=str(path)
        self.fake.uv_fit_side_effect=lambda:path.write_bytes(b'changed-normal') and None
        result=self.dispatch({'kind':'uv.fit_all'})
        self.assertEqual(result['status'],'partial')
        self.assertIn('native_scene',result['error']['details']['mismatched_sections'])

    def test_known_and_unknown_outcome_replays_never_refit(self):
        self.create();request=self.request({'kind':'uv.fit_all'})
        first=self.dispatcher().dispatch(request);self.assertEqual(first,self.dispatcher().dispatch(request))
        self.assertEqual(len(self.calls()),1)
        def interrupted():raise RuntimeError('native interruption after call')
        self.fake.uv_fit_side_effect=interrupted
        request=self.request({'kind':'uv.fit_all','margin_fraction':.02})
        first=self.dispatcher().dispatch(request);self.assertEqual(first['status'],'unknown')
        self.assertEqual(first,self.dispatcher().dispatch(request));self.assertEqual(len(self.calls()),2)

    def test_unexpected_native_return_never_claims_fit(self):
        self.create();self.fake.uv_fit_side_effect=lambda:True
        result=self.dispatch({'kind':'uv.fit_all'})
        self.assertEqual(result['status'],'partial');self.assertEqual(result['error']['code'],'verification_failed')


if __name__=='__main__':unittest.main()
