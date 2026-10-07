"""OBJ pattern subset (bridge/obj_subset.py): groups kept, indices renumbered, curves and relative indices handled."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("obj_subset", ROOT / "bridge/obj_subset.py")
subset = importlib.util.module_from_spec(spec)
spec.loader.exec_module(subset)

OBJ = """# OBJ Exporter
mtllib j.mtl
v 0 0 0
v 1 0 0
v 1 1 0
v 5 5 5
v 6 5 5
v 6 6 5
v 9 9 9
v 9 9 8
vt 0 0
vt 1 0
vt 1 1
vt 0.5 0.5
vn 0 0 1
g Front
usemtl Fabric
f 1/1/1 2/2/1 3/3/1
g Back
usemtl Fabric
f 4/1/1 5/2/1 6/3/1
g Button_1
usemtl Trim
f -3/-4/-1 -2/-3/-1 -1/-2/-1
g Front_inner
cstype bspline
deg 1
curv 0.0 1.0 7 8
parm u 0.0 1.0
end
"""


class ObjSubsetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "j.obj"
        self.path.write_text(OBJ, encoding="utf-8")

    def lines(self, head):
        return [line for line in self.path.read_text(encoding="utf-8").splitlines() if line.split(" ", 1)[0] == head]

    def test_keeps_chosen_pattern_groups_and_renumbers(self):
        result = subset.filter_groups(self.path, ["Back"], pattern_groups=["Front", "Back"])
        self.assertEqual(result["groups_kept"], ["Back"])
        self.assertEqual((result["vertices_before"], result["vertices_after"], result["faces_after"]), (8, 3, 1))
        self.assertEqual(self.lines("v"), ["v 5 5 5", "v 6 5 5", "v 6 6 5"])
        self.assertEqual(self.lines("f"), ["f 1/1/1 2/2/1 3/3/1"])
        self.assertIn("mtllib j.mtl", self.path.read_text(encoding="utf-8"))

    def test_other_groups_resolve_relative_indices_and_curves(self):
        result = subset.filter_groups(self.path, ["Front"], keep_other_groups=True, pattern_groups=["Front", "Back"])
        self.assertEqual(result["groups_kept"], ["Front", "Button_1", "Front_inner"])
        # The button face used relative indices (v -3..-1 = 6..8, vt -4..-2 = 1..3 of the original file).
        self.assertEqual(self.lines("f"), ["f 1/1/1 2/2/1 3/3/1", "f 4/1/1 5/2/1 6/3/1"])
        self.assertEqual(self.lines("curv"), ["curv 0.0 1.0 5 6"])
        self.assertEqual(self.lines("v"), ["v 0 0 0", "v 1 0 0", "v 1 1 0", "v 6 6 5", "v 9 9 9", "v 9 9 8"])

    def test_missing_pattern_group_fails_without_rewriting(self):
        with self.assertRaises(subset.ObjSubsetError):
            subset.filter_groups(self.path, ["Sleeve"], pattern_groups=["Front", "Back", "Sleeve"])
        self.assertEqual(self.path.read_text(encoding="utf-8"), OBJ)


if __name__ == "__main__":
    unittest.main()
