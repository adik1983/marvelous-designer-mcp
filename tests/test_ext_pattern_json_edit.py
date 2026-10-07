"""pattern.json.edit (bridge/ext/pattern_json_edit.py) and the shared pattern-JSON round trip.

The fake models the live MD 2026.1.219 observations of 2026-10-07 (button test and
JSON dialog runs): exports carry ShapeInfo plus one closed ShapeType-2 copy of the base line, button entries
{fOffSetX, fOffSetY, fAngle} in the ShapeInfo frame and FoldData {iAngle, iStrength}; the import re-creates each base
line from ShapeInfo and also imports exported copies, puts imported heads ahead of the patterns in the collision
thickness index space, drops graphic styles and resets physics. It proves no host behaviour.
"""
import json
from pathlib import Path
import unittest

import test_detail_commands as detail


class JsonNative(detail.DetailNative):
    def __init__(self):
        super().__init__()
        self.seam_names, self.folds, self.turned = [], [], []
        self.base_lines, self.items = {}, {}
        self.heads_first = 0
        self.graphics = 0
        self.extra_entry_key = None
        self.drop_head_on_import = False
        p, u = self.modules["pattern_api"], self.modules["utility_api"]
        p.GetSeamlinePairGroupName = lambda n: self.seam_names[n]
        p.GetAddlThicknessCollisionValue = lambda i: 0.0 if i < self.heads_first else self.phys(i - self.heads_first)["thickness"]
        u.GetButtonPairInfoAsJson = lambda distance, tolerance: json.dumps({
            "buttonHeadCount": sum(len(v["heads"]) for v in self.items.values()),
            "buttonHoleCount": sum(len(v["holes"]) for v in self.items.values()), "pairs": []})
        u.GetGraphicStyleCount = lambda: self.graphics
        u.GetGraphicStyleListWithIndex = lambda: json.dumps([{"GraphicStyleIndex": str(i), "GraphicStyleName": "g"} for i in range(self.graphics)])

    def create(self, points):
        index = super().create(points)
        self.base_lines[index] = 1  # CreatePatternWithPoints yields one "Base Line" child
        return index

    def sew_any(self, *args):
        result = super().sew_any(*args)
        self.seam_names.append("Sewing_%d" % (1000 + len(self.seam_names)))
        self.folds.append({"iAngle": 180, "iStrength": 5})
        self.turned.append(False)
        return result

    def lines(self, index, prefix):
        corners = [tuple(p[:2]) for p in self.patterns[index]["points"]]
        return [{"ID": "%s%d" % (prefix, n), "PointList": [
            {"ID": "%sp%d" % (prefix, n), "PointType": "Straight", "Position": {"x": float(a[0]), "y": float(a[1])}, "GradingRuleID": 0},
            {"ID": "%sp%d" % (prefix, (n + 1) % len(corners)), "PointType": "Straight", "Position": {"x": float(b[0]), "y": float(b[1])}, "GradingRuleID": 0}]}
            for n, (a, b) in enumerate(zip(corners, corners[1:] + corners[:1]))]

    def entry(self, values):
        entry = {"fOffSetX": values[0], "fOffSetY": values[1], "fAngle": values[2]}
        if self.extra_entry_key:
            entry[self.extra_entry_key] = 1
        return entry

    def export_json(self, path):
        self.calls.append(("export_json", path))
        patterns = []
        for i, p in enumerate(self.patterns):
            items = self.items.get(i, {"heads": [], "holes": []})
            patterns.append({"Name": p["name"], "ID": "P%d" % i, "ShapeInfo": {"IsSlashed": False, "LineList": self.lines(i, "o%d_" % i)},
                             "InternalLineList": [{"LineList": self.lines(i, "b%d_%d_" % (i, k)), "ID": "B%d_%d" % (i, k), "ShapeType": 2,
                                                   "IsClosed": True, "IsLinkable": k > 0} for k in range(self.base_lines.get(i, 0))],
                             "ButtonHeadList": [self.entry(v) for v in items["heads"]], "ButtonHoleList": [self.entry(v) for v in items["holes"]],
                             "NotchList": [], "OuterSeamAllowanceList": [], "SegmentTopStitchList": []})
        document = {"formatVersion": 1, "Unit": "mm", "PatternList": patterns,
                    "SeamLinePairGroupList": [{"Name": name, "bIsTurned": turned, "PairList": [{}], "FoldData": dict(fold)}
                                              for name, fold, turned in zip(self.seam_names, self.folds, self.turned)]}
        Path(path).write_text(json.dumps(document))
        return True

    def import_json(self, path):
        self.calls.append(("import_json", path))
        document = json.loads(Path(path).read_text())
        groups = {group["Name"]: group for group in document["SeamLinePairGroupList"]}
        rows = [(seam, name) for seam, name in zip(self.seams, self.seam_names) if name in groups]
        self.seams, self.seam_names = [row[0] for row in rows], [row[1] for row in rows]
        self.folds = [dict(groups[name]["FoldData"]) for name in self.seam_names]
        self.turned = [groups[name]["bIsTurned"] for name in self.seam_names]
        used = self.fabric_names_in_use()
        self.patterns, self.physics, self.base_lines, self.items = [], {}, {}, {}
        for entry in document["PatternList"]:
            points = [(line["PointList"][0]["Position"]["x"], line["PointList"][0]["Position"]["y"], 0) for line in entry["ShapeInfo"]["LineList"]]
            index = self.create(points)
            self.patterns[index]["name"] = entry["Name"]
            self.base_lines[index] = 1 + sum(1 for shape in entry["InternalLineList"] if shape["ShapeType"] == 2)
            heads = [(e["fOffSetX"], e["fOffSetY"], e["fAngle"]) for e in entry["ButtonHeadList"]]
            self.items[index] = {"heads": heads[1:] if self.drop_head_on_import and heads else heads,
                                 "holes": [(e["fOffSetX"], e["fOffSetY"], e["fAngle"]) for e in entry["ButtonHoleList"]]}
        self.heads_first = sum(len(v["heads"]) for v in self.items.values())
        self.graphics = 0
        self.replace_fabric_list(used)
        return True


class PatternJsonEditTests(detail.DetailCase):
    def setUp(self):
        super().setUp()
        self.fake = JsonNative()
        self.ok(self.polygon("Left"))  # x 0..100, y 0..200
        self.ok(self.polygon("Right", 300))
        self.ok({"kind": "sewing.create", "pattern_a": 0, "line_a": 1, "pattern_b": 1, "line_b": 3, "direction_a": True, "direction_b": False})

    def edit(self, operations, name="edit", **args):
        return self.dispatch({"kind": "pattern.json.edit", "recovery_path": str(self.root / ("artifacts/json/%s.zprj" % name)),
                              "operations": operations, **args})

    def assertRefusedBeforeMutation(self, response, code):
        self.assertEqual(response["status"], "failed", response)
        self.assertEqual(response["error"]["code"], code, response["error"])
        self.assertFalse(self.calls("import_json"))
        self.assertFalse(self.calls("save"))

    def test_single_button_and_hole_are_imported_and_read_back(self):
        response = self.edit([{"op": "button_add", "pattern": 0, "x_mm": 50, "y_mm": 100},
                              {"op": "buttonhole_add", "pattern": 1, "x_mm": 350, "y_mm": 100, "angle_deg": 90}], accept_button_index_shift=True)
        self.assertEqual(response["status"], "succeeded", response.get("error"))
        result = response["result"]
        self.assertEqual(self.fake.items[0]["heads"], [(50.0, 100.0, 0.0)])
        self.assertEqual(self.fake.items[1]["holes"], [(350.0, 100.0, 90.0)])
        self.assertEqual(result["button_counts"], {"json": {"heads": 1, "holes": 1}, "native": {"heads": 1, "holes": 1}})
        self.assertEqual(result["trim_index_shift"]["button_heads_ahead_of_patterns"], 1)
        self.assertTrue(result["physics_not_restored"])
        self.assertFalse(result["physics_restored"])
        self.assertEqual(response["verification"]["level"], "verified")
        self.assertIn("json_readback_button_lists", response["verification"]["checks"])
        self.assertNotIn("json_readback_fold_data", response["verification"]["checks"])
        self.assertTrue((self.root / "artifacts/json/edit.zprj").is_file())
        edited = json.loads(Path(result["edited_json"]["path"]).read_text())
        self.assertEqual(edited["PatternList"][0]["ButtonHeadList"], [{"fOffSetX": 50.0, "fOffSetY": 100.0, "fAngle": 0.0}])

    def test_contour_base_line_is_not_duplicated(self):
        # Regression for live 2026-10-07: importing the unedited export doubled the closed contour (1 -> 2 per pattern).
        response = self.edit([{"op": "buttonhole_add", "pattern": 0, "x_mm": 50, "y_mm": 50}])
        self.assertEqual(response["status"], "succeeded", response.get("error"))
        self.assertEqual(self.fake.base_lines, {0: 1, 1: 1})
        base = response["result"]["base_lines"]
        self.assertEqual([row["removed"] for row in base["dropped_copies"]], [1, 1])
        self.assertEqual(base["readback"]["status"], "matched")
        self.assertIn("base_line_not_duplicated", response["verification"]["checks"])
        # Live 2026-10-07: the import swapped every fabric for a look-less copy; the original fabric list is restored.
        self.assertEqual((self.fake.fabrics, self.fake.look(0)), (["Default"], "original:Default"))
        self.assertEqual(response["result"]["fabrics"]["status"], "matched")
        self.assertIn("original_fabrics_restored", response["verification"]["checks"])

    def test_legacy_duplicated_contour_is_healed(self):
        self.fake.base_lines = {0: 2, 1: 2}
        response = self.edit([{"op": "buttonhole_add", "pattern": 0, "x_mm": 50, "y_mm": 50}])
        self.assertEqual(response["status"], "succeeded", response.get("error"))
        self.assertEqual(self.fake.base_lines, {0: 1, 1: 1})

    def test_position_outside_or_on_the_edge_is_refused_before_any_mutation(self):
        for x, y in ((150, 100), (0.5, 100), (50, -10)):
            response = self.edit([{"op": "buttonhole_add", "pattern": 0, "x_mm": x, "y_mm": y}], name="out%d" % x)
            self.assertRefusedBeforeMutation(response, "invalid_geometry")
            self.assertIn("distance_to_outline_mm", response["error"]["details"])

    def test_button_heads_need_the_index_shift_acknowledgement(self):
        response = self.edit([{"op": "button_add", "pattern": 0, "x_mm": 50, "y_mm": 100}])
        self.assertRefusedBeforeMutation(response, "precondition_failed")
        self.assertIn("trim-inclusive", response["error"]["message"])

    def test_holes_only_keep_index_space_and_restore_physics(self):
        self.fake.physics[1] = dict(self.fake.phys(1), layer=2)
        response = self.edit([{"op": "buttonhole_add", "pattern": 1, "x_mm": 350, "y_mm": 150}])
        self.assertEqual(response["status"], "succeeded", response.get("error"))
        self.assertIsNone(response["result"]["trim_index_shift"])
        self.assertEqual(self.fake.phys(1)["layer"], 2)
        self.assertEqual([(row["index"], row["field"]) for row in response["result"]["physics_restored"]], [(1, "layer")])

    def test_fold_angle_and_strength_are_set_and_read_back(self):
        response = self.edit([{"op": "fold_set", "seam_group": 0, "fold_angle_deg": 90, "fold_strength": 10}])
        self.assertEqual(response["status"], "succeeded", response.get("error"))
        self.assertEqual(self.fake.folds, [{"iAngle": 90, "iStrength": 10}])
        self.assertEqual(response["result"]["fold"], [{"seam_group": 0, "name": "Sewing_1000", "angle_deg": 90, "strength": 10}])
        self.assertEqual(response["result"]["operations_applied"][0]["before"], {"angle_deg": 180, "strength": 5})
        self.assertIn("json_readback_fold_data", response["verification"]["checks"])

    def test_fold_range_turned_seams_and_missing_groups_are_refused(self):
        self.assertRefusedBeforeMutation(self.edit([{"op": "fold_set", "seam_group": 0, "fold_strength": 21}]), "invalid_arguments")
        self.assertRefusedBeforeMutation(self.edit([{"op": "fold_set", "seam_group": 0, "fold_angle_deg": 90.5}]), "invalid_arguments")
        self.assertRefusedBeforeMutation(self.edit([{"op": "fold_set", "seam_group": 3, "fold_angle_deg": 90}]), "object_not_found")
        self.fake.turned[0] = True
        self.assertRefusedBeforeMutation(self.edit([{"op": "fold_set", "seam_group": 0, "fold_angle_deg": 90}]), "precondition_failed")

    def test_move_and_remove_existing_items(self):
        self.fake.items[0] = {"heads": [(20.0, 20.0, 0.0), (20.0, 180.0, 0.0)], "holes": []}
        response = self.edit([{"op": "button_move", "pattern": 0, "item": 1, "y_mm": 150}, {"op": "button_remove", "pattern": 0, "item": 0}],
                             accept_button_index_shift=True)
        self.assertEqual(response["status"], "succeeded", response.get("error"))
        self.assertEqual(self.fake.items[0]["heads"], [(20.0, 150.0, 0.0)])
        self.assertEqual(response["result"]["operations_applied"][1]["removed"], [20.0, 20.0, 0.0])
        self.fake.calls.clear()
        self.assertRefusedBeforeMutation(self.edit([{"op": "button_remove", "pattern": 0, "item": 5}], name="again"), "object_not_found")

    def test_invalid_operation_shapes_are_refused(self):
        for operations in ([{"op": "button_add", "pattern": 0, "x_mm": 1}], [{"op": "button_add", "pattern": 0, "x_mm": 50, "y_mm": 50, "item": 0}],
                           [{"op": "button_move", "pattern": 0, "item": 0}], [{"op": "fold_set", "seam_group": 0}],
                           [{"op": "notch_add", "pattern": 0}], [{"op": "button_add", "pattern": 0, "x_mm": 50, "y_mm": 50, "fOffSetX": 1}]):
            self.assertRefusedBeforeMutation(self.edit(operations), "invalid_arguments")
        self.assertRefusedBeforeMutation(self.edit([{"op": "buttonhole_add", "pattern": 7, "x_mm": 1, "y_mm": 1}]), "object_not_found")

    def test_coinciding_items_and_unknown_entry_structures_are_refused(self):
        self.assertRefusedBeforeMutation(self.edit([{"op": "buttonhole_add", "pattern": 0, "x_mm": 50, "y_mm": 50},
                                                    {"op": "buttonhole_add", "pattern": 0, "x_mm": 50.2, "y_mm": 50}]), "invalid_geometry")
        self.fake.items[0] = {"heads": [], "holes": [(20.0, 20.0, 0.0)]}
        self.fake.extra_entry_key = "fScale"
        self.assertRefusedBeforeMutation(self.edit([{"op": "buttonhole_add", "pattern": 0, "x_mm": 50, "y_mm": 50}]), "precondition_failed")

    def test_scenes_with_graphics_are_refused(self):
        self.fake.graphics = 1
        response = self.edit([{"op": "buttonhole_add", "pattern": 0, "x_mm": 50, "y_mm": 50}])
        self.assertRefusedBeforeMutation(response, "precondition_failed")
        self.assertEqual(response["error"]["details"], {"graphic_styles": 1})

    def test_readback_mismatch_fails_with_recovery(self):
        self.fake.drop_head_on_import = True
        response = self.edit([{"op": "button_add", "pattern": 0, "x_mm": 50, "y_mm": 100}], accept_button_index_shift=True)
        self.assertEqual(response["error"]["code"], "verification_failed")
        self.assertIn("Left.ButtonHeadList", response["error"]["details"]["mismatched"])
        self.assertIn("recovery", response["error"]["details"])


class SewingRemoveRoundTripTests(detail.DetailCase):
    def test_plain_import_reports_base_line_copies(self):
        self.fake = JsonNative()
        self.ok(self.polygon("A"))
        self.ok({"kind": "pattern.json.export", "path": str(self.root / "artifacts/p.json")})
        response = self.ok({"kind": "pattern.json.import", "path": str(self.root / "artifacts/p.json"), "recovery_path": str(self.root / "artifacts/r.zprj")})
        self.assertEqual(response["result"]["base_line_copies"]["count"], 1)
        self.assertEqual(self.fake.base_lines, {0: 2})  # the plain import keeps MD's duplication; it imports the source unchanged


    def test_sewing_remove_does_not_duplicate_the_contour(self):
        self.fake = JsonNative()
        self.ok(self.polygon("A"))
        self.ok(self.polygon("B", 300))
        self.ok({"kind": "sewing.create", "pattern_a": 0, "line_a": 1, "pattern_b": 1, "line_b": 3, "direction_a": True, "direction_b": False})
        response = self.dispatch({"kind": "sewing.remove", "recovery_path": str(self.root / "artifacts/seam/r.zprj"), "group_indices": [0]})
        self.assertEqual(response["status"], "succeeded", response.get("error"))
        self.assertEqual(self.fake.base_lines, {0: 1, 1: 1})
        self.assertIn("base_line_not_duplicated", response["verification"]["checks"])


if __name__ == "__main__":
    unittest.main()
