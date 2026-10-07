"""Independent ordered-mesh equality and error contracts."""
import importlib.util
import math
from pathlib import Path
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('mesh_compare',ROOT/'qa/mesh_compare.py')
mesh=importlib.util.module_from_spec(spec);spec.loader.exec_module(mesh)


class MeshCompareTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
    def tearDown(self):self.temp.cleanup()
    def obj(self,name,text):
        path=self.root/name;path.write_text(text);return path
    def basic(self,last='0 1 0',face='1 2 3'):
        return f'v 0 0 0\nv 1 0 0\nv {last}\nf {face}\n'

    def test_identical_ordered_geometry_bound_to_both_file_hashes(self):
        before=self.obj('before.obj',self.basic());after=self.obj('after.obj','# reexport\n'+self.basic())
        r=mesh.compare_meshes(before,after,0)
        self.assertTrue(r['passed']);self.assertEqual(r['metrics']['max_vertex_distance'],0)
        self.assertNotEqual(r['before']['sha256'],r['after']['sha256'])
        self.assertEqual(r['before']['face_fingerprint'],r['after']['face_fingerprint'])
        self.assertFalse(r['complete_content_roundtrip_verified'])

    def test_tolerance_is_euclidean_in_declared_units(self):
        before=self.obj('before.obj',self.basic());after=self.obj('after.obj',self.basic('0.006 1.008 0'))
        r=mesh.compare_meshes(before,after,0.009,units='native')
        self.assertFalse(r['passed']);self.assertAlmostEqual(r['metrics']['max_vertex_distance'],0.01)
        self.assertEqual(r['metrics']['vertices_outside_tolerance'],1)
        self.assertTrue(mesh.compare_meshes(before,after,0.01001)['passed'])

    def test_face_winding_or_vertex_reordering_is_not_hidden(self):
        before=self.obj('before.obj',self.basic());reversed_face=self.obj('reversed.obj',self.basic(face='3 2 1'))
        self.assertFalse(mesh.compare_meshes(before,reversed_face)['metrics']['ordered_topology_equal'])
        reorder=self.obj('reorder.obj','v 1 0 0\nv 0 0 0\nv 0 1 0\nf 2 1 3\n')
        self.assertFalse(mesh.compare_meshes(before,reorder)['passed'])

    def test_different_vertex_or_face_counts_fail(self):
        before=self.obj('before.obj',self.basic());extra=self.obj('extra.obj',self.basic()+'v 2 2 2\n')
        r=mesh.compare_meshes(before,extra)
        self.assertFalse(r['passed']);self.assertFalse(r['metrics']['vertex_count_equal'])
        self.assertIsNone(r['metrics']['max_vertex_distance'])
        extra=self.obj('extra-face.obj',self.basic()+'f 1 3 2\n')
        self.assertFalse(mesh.compare_meshes(before,extra)['metrics']['face_count_equal'])

    def test_negative_indices_are_relative_at_face_definition(self):
        a=self.obj('a.obj',self.basic()+'v 2 2 2\n')
        b=self.obj('b.obj',self.basic(face='-3 -2 -1')+'v 2 2 2\n')
        self.assertTrue(mesh.compare_meshes(a,b)['passed'])

    def test_invalid_inputs_fail_instead_of_producing_equivalence(self):
        for text in ('v nan 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n',self.basic(face='0 2 3'),
                     self.basic(face='1 2 9'),self.basic(face='-4 -2 -1'),self.basic(face='1/ 2/ 3/'),
                     'v 0 0 0\n','v 0 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n'):
            path=self.obj('bad.obj',text)
            with self.assertRaises(ValueError):mesh.read_mesh(path)
        for tolerance in (-1,math.nan,math.inf,True):
            with self.assertRaises(ValueError):mesh.compare_meshes(self.root/'a.obj',self.root/'b.obj',tolerance)

    def test_valid_uv_normal_references_checked_but_appearance_excluded(self):
        text='v 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 0 1\nvn 0 0 1\nf 1/1/1 2/2/1 3/3/1\n'
        a=self.obj('a.obj',text);b=self.obj('b.obj',text.replace('vt 1 0','vt 2 0'))
        self.assertTrue(mesh.compare_meshes(a,b)['passed'])
        self.assertIn('texture/UV/shader',mesh.compare_meshes(a,b)['scope'])
        bad=self.obj('bad.obj',text.replace('3/3/1','3/9/1'))
        with self.assertRaises(ValueError):mesh.read_mesh(bad)


if __name__=='__main__':unittest.main()
