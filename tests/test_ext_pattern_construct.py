"""Construction details (bridge/ext/pattern_construct.py): pattern.dart, pattern.pleats and internal_line.fold.

The fake extends the pattern-JSON fake: after an import, the next export returns the imported document (as MD did live for
outline lines, internal lines and fold data) plus MD's re-created base line, seams carry LineID references. It proves the adapter's geometry and checks,
not MD's simulation of darts or pleats.
"""
import copy
import json
import math
from pathlib import Path
import unittest

import test_ext_pattern_json_edit as base


def densified(points):
    """MD exports a base-line copy's curves as dense polylines: same end points, more points in between."""
    a, b = points[0]["Position"], points[-1]["Position"]
    middle = {"ID": points[0]["ID"] + "m", "PointType": "Straight", "Position": {"x": (a["x"] + b["x"]) / 2 + 0.5, "y": (a["y"] + b["y"]) / 2}}
    return [points[0], middle, points[-1]]


class RoundTripNative(base.JsonNative):
    def __init__(self):
        super().__init__()
        self.imported = None
        self.extra_pair = None
        self.modules["pattern_api"].GetPatternLineInfo = self.line_info

    def outline_lengths(self, index):
        corners = [tuple(p[:2]) for p in self.patterns[index]["points"]]
        return [math.dist(a, b) for a, b in zip(corners, corners[1:] + corners[:1])]

    def line_info(self, index):
        return json.dumps({"status": "success", "lines": [{"lineIndex": n, "length": v} for n, v in enumerate(self.outline_lengths(index))]})

    def side(self, pattern, line, forward):
        """A seam side as MD exports it: ShapeID + LengthParam (fractions of the whole outline from the start of line 0)."""
        lengths = self.outline_lengths(pattern)
        start, end = sum(lengths[:line]) / sum(lengths), sum(lengths[:line + 1]) / sum(lengths)
        return {"ShapeID": "P%d" % pattern, "LengthParam": {"fStart": start if forward else end, "fEnd": end if forward else start},
                "Direction": forward, "LineID": "o%d_%d" % (pattern, line)}

    def export_json(self, path):
        if self.imported is None:
            super().export_json(path)
            document = json.loads(Path(path).read_text())
            for pattern in document["PatternList"]:
                for shape in pattern["InternalLineList"]:
                    shape["LineList"] = [{**line, "PointList": densified(line["PointList"])} for line in shape["LineList"]]
            for group, seam in zip(document["SeamLinePairGroupList"], self.seams):
                a, la, b, lb, da, db = seam[:6]
                group["PairList"] = [{"First": self.side(a, la, da), "Second": self.side(b, lb, db)}]
            if self.extra_pair:
                document["SeamLinePairGroupList"][0]["PairList"].append(self.extra_pair)
        else:
            # MD re-creates each pattern's base line from ShapeInfo on import and exports it as a closed ShapeType-2 copy.
            document = copy.deepcopy(self.imported)
            for n, pattern in enumerate(document["PatternList"]):
                own = [{**line, "ID": "own%d_%s" % (n, line["ID"]), "PointList": densified(line["PointList"])}
                       for line in copy.deepcopy(pattern["ShapeInfo"]["LineList"])]
                pattern["InternalLineList"].insert(0, {"LineList": own, "ID": "own%d" % n, "ShapeType": 2, "IsClosed": True, "IsLinkable": False})
        Path(path).write_text(json.dumps(document))
        return True

    def import_json(self, path):
        result = super().import_json(path)
        self.imported = json.loads(Path(path).read_text())
        return result


class PatternConstructTests(base.PatternJsonEditTests.__bases__[0]):
    def setUp(self):
        super().setUp()
        self.fake = RoundTripNative()
        self.ok(self.polygon("Left"))  # x 0..100, y 0..200
        self.ok(self.polygon("Right", 300))
        self.ok({"kind": "sewing.create", "pattern_a": 0, "line_a": 1, "pattern_b": 1, "line_b": 3, "direction_a": True, "direction_b": False})

    def run_command(self, command, name):
        return self.dispatch({**command, "recovery_path": str(self.root / ("artifacts/construct/%s.zprj" % name))})

    def test_dart_splits_the_line_and_sews_its_legs(self):
        response = self.run_command({"kind": "pattern.dart", "pattern": 0, "line": 0, "position": 0.5, "width_mm": 20, "depth_mm": 60}, "dart")
        self.assertEqual(response["status"], "succeeded", response.get("error"))
        result = response["result"]
        self.assertEqual(result["dart_lines"], [1, 2])
        self.assertEqual(result["points_mm"], {"p1": [40.0, 0.0], "apex": [50.0, 60.0], "p2": [60.0, 0.0]})
        self.assertEqual(self.fake.seams[-1], (0, 1, 0, 2, True, False))
        self.assertEqual(len(self.fake.patterns[0]["points"]), 7)
        lines = self.fake.imported["PatternList"][0]["ShapeInfo"]["LineList"]
        self.assertEqual(lines[0]["ID"], "o0_0")  # the first part keeps the line ID, the others are new
        self.assertEqual(len({line["ID"] for line in lines}), 7)
        self.assertEqual(lines[1]["PointList"][1]["ID"], lines[2]["PointList"][0]["ID"])  # shared apex point
        # The exported copy of the old contour is dropped although it no longer matches the edited outline (live regression).
        self.assertEqual(self.fake.base_lines, {0: 1, 1: 1})
        self.assertEqual([shape["ShapeType"] for shape in self.fake.imported["PatternList"][0]["InternalLineList"]], [])
        self.assertIn("base_line_not_duplicated", response["verification"]["checks"])
        # The seam on line 1 (arc 100..300 of 600 mm) moves by the added length: 2 x 40 + 2 x leg - 100 = 101.66 mm.
        delta = 80 + 2 * math.dist((40, 0), (50, 60)) - 100
        pair = self.fake.imported["SeamLinePairGroupList"][0]["PairList"][0]["First"]
        self.assertAlmostEqual(pair["LengthParam"]["fStart"], (100 + delta) / (600 + delta), places=9)
        self.assertAlmostEqual(pair["LengthParam"]["fEnd"], (300 + delta) / (600 + delta), places=9)
        self.assertEqual(self.fake.imported["SeamLinePairGroupList"][0]["PairList"][0]["Second"]["LengthParam"],
                         self.fake.side(1, 3, False)["LengthParam"], "sides on other patterns are untouched")
        self.assertEqual(result["seam_positions"]["remapped_sides"], 1)
        self.assertIn("seam_positions_remapped", response["verification"]["checks"])
        # The import replaced the fabric list with look-less copies; the original fabric is back, assigned, nothing extra.
        self.assertEqual(self.fake.fabrics, ["Default"])
        self.assertEqual(self.fake.look(0), "original:Default")
        self.assertEqual([pattern["fabric"] for pattern in self.fake.patterns], [0, 0])
        self.assertEqual(result["fabrics"]["removed_import_fabrics"], ["FABRIC 1"])
        self.assertIn("original_fabrics_restored", response["verification"]["checks"])

    def test_fabric_named_like_the_import_default_is_restored_onto_the_used_copy(self):
        # Review finding: patterns on an original "FABRIC 1" must get it back, not the import's unused default "FABRIC 1".
        self.fake.fabrics = ["FABRIC 1", "Denim"]
        self.fake.looks = {}
        response = self.run_command({"kind": "pattern.dart", "pattern": 0, "line": 0, "position": 0.5, "width_mm": 20, "depth_mm": 60}, "dart-fabric1")
        self.assertEqual(response["status"], "succeeded", response.get("error"))
        self.assertEqual(self.fake.fabrics, ["FABRIC 1", "Denim"])
        self.assertEqual([self.fake.look(i) for i in range(2)], ["original:FABRIC 1", "original:Denim"])
        self.assertEqual([pattern["fabric"] for pattern in self.fake.patterns], [0, 0])
        self.assertEqual(response["result"]["fabrics"]["matched_by"], "pattern_assignment")
        self.assertIn("original_fabrics_restored", response["verification"]["checks"])

    def test_dart_refusals_happen_before_any_mutation(self):
        cases = [({"line": 1}, "precondition_failed"),                                   # sewn line
                 ({"line": 0, "width_mm": 95}, "invalid_geometry"),                     # too wide for the corner margins
                 ({"line": 0, "depth_mm": 250}, "invalid_geometry"),                    # apex outside
                 ({"line": 9}, "object_not_found")]
        for change, code in cases:
            command = {"kind": "pattern.dart", "pattern": 0, "line": 0, "width_mm": 20, "depth_mm": 60, **change}
            response = self.run_command(command, "refused-%s" % code)
            self.assertEqual(response["status"], "failed", response)
            self.assertEqual(response["error"]["code"], code, response["error"])
        self.assertFalse(self.calls("import_json"))
        # A seam that reaches into the line by its LengthParam (wrapping from the last line) counts, whatever its LineID.
        self.fake.extra_pair = {"First": {"ShapeID": "P0", "LengthParam": {"fStart": 0.9, "fEnd": 0.1}, "Direction": True, "LineID": "o0_3"},
                                "Second": self.fake.side(1, 3, False)}
        response = self.run_command({"kind": "pattern.dart", "pattern": 0, "line": 0, "width_mm": 20, "depth_mm": 60}, "refused-wrap")
        self.assertEqual(response["error"]["code"], "precondition_failed", response["error"])
        self.fake.extra_pair = None
        self.fake.graphics = 1
        self.assertEqual(self.run_command({"kind": "pattern.dart", "pattern": 0, "line": 0, "width_mm": 20, "depth_mm": 60}, "graphics")["error"]["code"],
                         "precondition_failed")

    def test_knife_pleats_add_fold_lines_and_folds_can_be_changed(self):
        response = self.run_command({"kind": "pattern.pleats", "pattern": 1, "positions_mm": [320, 340, 360]}, "pleats")
        self.assertEqual(response["status"], "succeeded", response.get("error"))
        lines = response["result"]["fold_lines"]
        self.assertEqual([line["fold_angle_deg"] for line in lines], [20, 340, 20])
        self.assertEqual(lines[0]["from_mm"], [320.0, 1.0])
        self.assertEqual(lines[0]["to_mm"], [320.0, 199.0])
        shapes = [s for s in self.fake.imported["PatternList"][1]["InternalLineList"] if s["ShapeType"] == 1]
        self.assertEqual(len(shapes), 3)
        changed = self.run_command({"kind": "internal_line.fold", "pattern": 1, "lines": [{"near_mm": {"x": 340.5, "y": 100}}],
                                    "fold_angle_deg": 180, "fold_strength": 0}, "fold")
        self.assertEqual(changed["status"], "succeeded", changed.get("error"))
        self.assertEqual(changed["result"]["changed"][0]["after"]["iAngle"], 180)
        middle = [s for s in self.fake.imported["PatternList"][1]["InternalLineList"] if s["ShapeType"] == 1][1]
        self.assertEqual(middle["FoldData"]["iAngle"], 180)
        self.assertEqual(middle["FoldData"]["iStrength"], 0)

    def test_pleat_and_fold_refusals(self):
        for command, code in (({"positions_mm": [360, 320]}, "invalid_arguments"),
                              ({"positions_mm": [500]}, "invalid_geometry"),
                              ({"positions_mm": [320], "type": "custom"}, "invalid_arguments"),
                              ({"positions_mm": [320], "fold_angles_deg": [10]}, "invalid_arguments")):
            response = self.run_command({"kind": "pattern.pleats", "pattern": 1, **command}, "pleat-" + code)
            self.assertEqual(response["error"]["code"], code, response)
        response = self.run_command({"kind": "internal_line.fold", "pattern": 1, "lines": [{"index": 0}], "fold_angle_deg": 90}, "fold-none")
        self.assertEqual(response["error"]["code"], "object_not_found")
        self.assertFalse(self.calls("import_json"))


if __name__ == "__main__":
    unittest.main()
