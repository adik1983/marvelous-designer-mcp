"""bridge/ext/pattern_review.py: view.refresh, sewing.check and pattern.diagram.

The fake models only host behaviour observed live on MD 2026.1.219 (2026-10-07):
GetPatternLineInfo with start/end/length per outline line, GetPatternInputInformation children (first inner shape =
child 2), and an ExportPatternJSON document whose seam LengthParam values are arc-length fractions of the outline (or of
the inner line) in JSON line order, fStart/fEnd swapped for Direction false, spline points typed "Polyline", inner lines
ShapeType 1, the closed ShapeType 2 internal line that duplicates the outline, bIsTurned true on a seam to an inner
line, and the export rewriting long native pattern UUIDs into the short JSON IDs (jacket fixture). The fake proves no
host behaviour; test_real_md_export_* run the analysis on real MD exports.
"""
import importlib.util
import json
from pathlib import Path
import struct
from types import SimpleNamespace
import unittest
from xml.etree import ElementTree
import zlib

import test_detail_commands as detail

bridge = detail.bridge
ROOT = Path(__file__).resolve().parents[1]
# Real MD 2026.1.219 exports (scene steps from the broker journals, jacket from the jacket-v3k recipe run).
FIXTURES = Path(__file__).resolve().parent / "fixtures/pattern-review"
# Live MD 2026.1.219: arc length of the spline line (300,500)->(150,560)->(0,500) made by pattern.create.
LIVE_CURVE_LENGTH = 327.0691833496094


def load_review():
    spec = importlib.util.spec_from_file_location("pattern_review_under_test", ROOT / "bridge/ext/pattern_review.py")
    module = importlib.util.module_from_spec(spec)
    module.core = SimpleNamespace(**{key: value for key, value in vars(bridge).items() if not key.startswith("__")})
    spec.loader.exec_module(module)
    return module


review = load_review()


class ReviewNative(detail.DetailNative):
    def __init__(self):
        super().__init__()
        self.lines, self.inner, self.groups, self.ids = {}, {}, [], 0
        self.mutate_on_refresh = False
        p, u = self.modules["pattern_api"], self.modules["utility_api"]
        p.GetPatternLineInfo = self.line_info
        p.GetPatternInputInformation = self.input_info
        p.ExportPatternJSON = self.export_review_json
        p.GetSeamlinePairGroupCount = lambda: len(self.groups)
        p.GetSeamlinePairGroupName = lambda n: self.groups[n]["name"]
        p.GetSeamlinePairGroupListInPattern = lambda i: sorted({n for n, g in enumerate(self.groups) for pair in g["pairs"] for s in pair if s["pattern"] == i})
        u.Refresh3DWindow = self.refresh
        u.UpdatePropertyWindow = lambda: self.calls.append(("property_window",))

    def refresh(self):
        self.calls.append(("refresh3d",))
        if self.mutate_on_refresh:
            self.patterns[0]["name"] = "changed"

    def new_id(self):
        self.ids += 1
        return "id%04d" % self.ids

    def piece(self, name, lines, lengths=None):
        """lines: point lists from corner to corner (inner points = spline points); lengths: observed curve lengths."""
        index = self.create([(x, y, 0) for line in lines for (x, y) in line[:1]])
        self.patterns[index]["name"] = name
        self.patterns[index]["json_id"] = self.new_id()
        self.lines[index] = [{"id": self.new_id(), "points": list(line),
                              "length": (lengths or {}).get(n) or sum(((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5 for a, b in zip(line, line[1:]))}
                             for n, line in enumerate(lines)]
        self.inner[index] = []
        return index

    def rect(self, name, x0, y0, x1, y1):
        return self.piece(name, [[(x0, y0), (x1, y0)], [(x1, y0), (x1, y1)], [(x1, y1), (x0, y1)], [(x0, y1), (x0, y0)]])

    def inner_line(self, index, points):
        child = 2 + len(self.inner[index])  # live: the first inner shape of an API pattern is child 2
        lines = [{"id": self.new_id(), "points": [a, b], "length": ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5} for a, b in zip(points, points[1:])]
        self.inner[index].append({"child": child, "id": self.new_id(), "points": list(points), "lines": lines})
        return child

    def sew(self, a, b, name=None, turned=False):
        """a/b: dict(pattern, line, start=0, end=1, direction=True, child=None) in line fractions, like the sewing tools."""
        self.groups.append({"name": name or "Sewing_%d" % (100 + len(self.groups)), "turned": turned,
                            "pairs": [tuple(dict({"start": 0.0, "end": 1.0, "direction": True, "child": None}, **side) for side in (a, b))]})

    def line_info(self, index):
        lines = self.lines[index]
        return json.dumps({"status": "success", "lineCount": len(lines), "lines": [
            {"lineIndex": n, "start": {"x": line["points"][0][0], "y": line["points"][0][1]}, "end": {"x": line["points"][-1][0], "y": line["points"][-1][1]},
             "length": line["length"], "mid": {"x": (line["points"][0][0] + line["points"][-1][0]) / 2, "y": (line["points"][0][1] + line["points"][-1][1]) / 2}}
            for n, line in enumerate(lines)]})

    def input_info(self, index):
        corners = [line["points"][0] for line in self.lines[index]]
        points = [{"Point count": str(len(corners))}] + [{"Point index": str(n), "Point positionX": x, "Point positionY": y} for n, (x, y) in enumerate(corners)]
        children = [{"Children shape count": str(2 + len(self.inner[index]))},
                    {"LineList": [], "PointList": points, "Shape index": "0", "Shape name": self.patterns[index]["name"], "Shape type": "Base Line"}]
        for entry in self.inner[index]:
            children.append({"LineList": [{"Line count": str(len(entry["lines"]))}] + [{"Line index": str(n), "Line length": line["length"], "Line type": "Straight type"}
                                                                                         for n, line in enumerate(entry["lines"])],
                             "PointList": [{"Point count": str(len(entry["points"]))}] + [{"Point index": str(n), "Point positionX": x, "Point positionY": y}
                                                                                           for n, (x, y) in enumerate(entry["points"])],
                             "Shape index": str(entry["child"]), "Shape name": self.patterns[index]["name"], "Shape type": "InnerShape"})
        return json.dumps({"Pattern InputInformation": [{"Children Information": children, "PointList": points}]})

    def side_json(self, side):
        if side["child"] is None:
            lines, shape = self.lines[side["pattern"]], self.patterns[side["pattern"]]["json_id"]
        else:
            entry = next(e for e in self.inner[side["pattern"]] if e["child"] == side["child"])
            lines, shape = entry["lines"], entry["id"]
        total = sum(line["length"] for line in lines)
        before = sum(line["length"] for line in lines[:side["line"]])
        length = lines[side["line"]]["length"]
        f0, f1 = (before + side["start"] * length) / total, (before + side["end"] * length) / total
        if not side["direction"]:
            f0, f1 = f1, f0
        return {"ShapeID": shape, "LengthParam": {"fStart": f0, "fEnd": f1}, "Direction": side["direction"], "LineID": lines[side["line"]]["id"]}

    def export_review_json(self, path):
        self.calls.append(("export_json", path))
        for pattern in self.patterns:
            pattern["uuid"] = pattern["json_id"]  # live: long UUIDs become the short JSON IDs

        def line_json(line):
            kinds = ["Straight"] + ["Polyline"] * (len(line["points"]) - 2) + ["Straight"]
            return {"ID": line["id"], "PointList": [{"ID": self.new_id(), "PointType": kind, "Position": {"x": x, "y": y}}
                                                    for kind, (x, y) in zip(kinds, line["points"])]}
        patterns = []
        for index, p in enumerate(self.patterns):
            outline = [line_json(line) for line in self.lines[index]]
            inner = [{"ID": self.new_id(), "ShapeType": 2, "IsClosed": True, "LineList": outline}]  # live: contour duplicate
            inner += [{"ID": e["id"], "ShapeType": 1, "IsClosed": False, "LineList": [line_json(line) for line in e["lines"]]} for e in self.inner[index]]
            patterns.append({"Name": p["name"], "ID": p["json_id"], "ShapeInfo": {"IsSlashed": False, "LineList": outline}, "InternalLineList": inner})
        document = {"Unit": "mm", "PatternList": patterns, "SeamLinePairGroupList": [
            {"Name": g["name"], "bIsTurned": g["turned"], "FoldData": {"iAngle": 180, "iStrength": 5},
             "PairList": [{"First": self.side_json(a), "Second": self.side_json(b)} for a, b in g["pairs"]]} for g in self.groups]}
        Path(path).write_text(json.dumps(document))
        return True


class ReviewCase(detail.DetailCase):
    def setUp(self):
        super().setUp()
        self.fake = ReviewNative()

    def check(self, **args):
        response = self.ok({"kind": "sewing.check", **args})
        return response["result"], response

    def kinds(self, result, kind=None):
        return [f for f in result["findings"] if kind is None or f["type"] == kind]

    def front_back(self, twisted=False):
        """Two side-by-side panels sewn right edge to left edge (correct: second side reversed)."""
        self.fake.rect("Front", 0, 0, 300, 500)
        self.fake.rect("Back", 400, 0, 700, 500)
        self.fake.sew({"pattern": 0, "line": 1}, {"pattern": 1, "line": 3, "direction": twisted})


class SewingCheckTests(ReviewCase):
    def test_correct_side_seam_has_no_errors_and_open_edges_are_info(self):
        self.front_back()
        result, response = self.check()
        self.assertEqual(result["summary"]["findings_by_severity"]["error"], 0, result["findings"])
        self.assertEqual(result["summary"]["findings_by_severity"]["warning"], 0, result["findings"])
        self.assertEqual(result["seam_groups"][0]["pairs"][0]["orientation"], "consistent")
        self.assertTrue(result["summary"]["data_consistent"])
        self.assertEqual(response["verification"]["level"], "verified")
        opened = {f["patterns"][0]["index"]: f for f in self.kinds(result, "open_edge")}
        self.assertEqual(sorted(opened), [0, 1])
        self.assertEqual(sorted(r["line"] for r in opened[0]["measurements"]["open_ranges"]), [0, 2, 3])
        self.assertAlmostEqual(opened[0]["measurements"]["open_mm"], 1100.0, places=3)
        front = result["patterns"][0]
        self.assertEqual((front["perimeter_mm"], front["sewn_outline_mm"]), (1600.0, 500.0))

    def test_twisted_seam_is_an_error_with_lines(self):
        self.front_back(twisted=True)
        result, _ = self.check()
        twisted = self.kinds(result, "twisted_seam")
        self.assertEqual(len(twisted), 1)
        self.assertEqual(twisted[0]["severity"], "error")
        self.assertEqual(twisted[0]["seam_group"], {"index": 0, "name": "Sewing_100"})
        self.assertEqual([(row["pattern"], row["lines"]) for row in twisted[0]["lines"]], [(0, [1]), (1, [3])])

    def test_twist_rule_does_not_depend_on_outline_winding(self):
        # Same layout, the back drawn clockwise (mirrored point order): line 1 is now its left edge (400,0)->(400,500).
        self.fake.rect("Front", 0, 0, 300, 500)
        self.fake.piece("Back", [[(700, 0), (400, 0)], [(400, 0), (400, 500)], [(400, 500), (700, 500)], [(700, 500), (700, 0)]])
        self.fake.sew({"pattern": 0, "line": 1}, {"pattern": 1, "line": 1})
        result, _ = self.check()
        self.assertEqual(self.kinds(result, "twisted_seam"), [])
        self.fake.groups.clear()
        self.fake.sew({"pattern": 0, "line": 1}, {"pattern": 1, "line": 1, "direction": False})
        self.assertEqual(len(self.kinds(self.check()[0], "twisted_seam")), 1)

    def test_dart_on_one_piece(self):
        # Dart legs: line 1 (opening -> tip) and line 2 (tip -> opening); tips meet when the second runs reversed.
        self.fake.piece("Dart", [[(0, 0), (100, 0)], [(100, 0), (150, 100)], [(150, 100), (200, 0)], [(200, 0), (300, 0)], [(300, 0), (300, 300)],
                                 [(300, 300), (0, 300)], [(0, 300), (0, 0)]])
        self.fake.sew({"pattern": 0, "line": 1}, {"pattern": 0, "line": 2, "direction": False})
        result, _ = self.check()
        self.assertEqual(result["seam_groups"][0]["pairs"][0]["orientation"], "consistent")
        self.fake.groups.clear()
        self.fake.sew({"pattern": 0, "line": 1}, {"pattern": 0, "line": 2})
        self.assertEqual(len(self.kinds(self.check()[0], "twisted_seam")), 1)

    def test_curve_length_mismatch_uses_native_arc_length(self):
        self.fake.piece("Front", [[(0, 0), (300, 0)], [(300, 0), (300, 500)], [(300, 500), (150, 560), (0, 500)], [(0, 500), (0, 0)]],
                        lengths={2: LIVE_CURVE_LENGTH})
        self.fake.rect("Back", 400, 0, 700, 500)
        self.fake.sew({"pattern": 0, "line": 2}, {"pattern": 1, "line": 2, "direction": False})
        result, _ = self.check()
        mismatch = self.kinds(result, "length_mismatch")
        self.assertEqual(len(mismatch), 1)
        self.assertEqual(mismatch[0]["severity"], "warning")
        self.assertAlmostEqual(mismatch[0]["measurements"]["difference_mm"], 27.07, places=2)
        self.assertEqual(result["seam_groups"][0]["pairs"][0]["orientation"], "consistent")
        curve = result["patterns"][0]["lines"][2]
        self.assertTrue(curve["curved"])
        self.assertTrue(curve["shape_matches_length"], curve)
        strict = self.check(length_error_ratio=0.05)[0]
        self.assertEqual(self.kinds(strict, "length_mismatch")[0]["severity"], "error")
        lenient = self.check(length_tolerance_mm=30)[0]
        self.assertEqual(self.kinds(lenient, "length_mismatch"), [])

    def test_partial_seams_open_ranges_and_double_sewing(self):
        self.fake.rect("Front", 0, 0, 300, 500)
        self.fake.rect("Back", 400, 0, 700, 500)
        self.fake.rect("Pocket", 800, 0, 1000, 200)
        self.fake.sew({"pattern": 0, "line": 3, "start": 0.0, "end": 0.5}, {"pattern": 1, "line": 1, "start": 0.5, "end": 1.0, "direction": False})
        self.fake.sew({"pattern": 0, "line": 3, "start": 0.2, "end": 0.6}, {"pattern": 2, "line": 1, "direction": False})
        result, _ = self.check()
        first = result["seam_groups"][0]["pairs"][0]["sides"]
        self.assertEqual(first[0]["line_ranges"], [{"line": 3, "from_mm": 0.0, "to_mm": 250.0, "length_mm": 250.0, "whole_line": False}])
        self.assertEqual(first[1]["line_ranges"], [{"line": 1, "from_mm": 250.0, "to_mm": 500.0, "length_mm": 250.0, "whole_line": False}])
        self.assertTrue(first[0]["line_id_consistent"] and first[1]["line_id_consistent"])
        self.assertEqual(self.kinds(result, "length_mismatch"), [])
        double = self.kinds(result, "multiply_sewn_edge")
        self.assertEqual(len(double), 1)
        self.assertAlmostEqual(double[0]["measurements"]["overlap_mm"], 150.0, places=3)
        self.assertEqual(double[0]["lines"], [{"pattern": 0, "child": None, "lines": [3]}])
        self.assertEqual(double[0]["seam_groups"], [{"index": 0, "name": "Sewing_100", "pair": 0}, {"index": 1, "name": "Sewing_101", "pair": 0}])
        back = next(f for f in self.kinds(result, "open_edge") if f["patterns"][0]["index"] == 1)
        self.assertIn({"line": 1, "from_mm": 0.0, "to_mm": 250.0, "length_mm": 250.0, "whole_line": False}, back["measurements"]["open_ranges"])

    def test_orphan_piece_is_a_warning(self):
        self.front_back()
        self.fake.rect("Lonely", 1100, 0, 1200, 100)
        result, _ = self.check()
        orphan = self.kinds(result, "orphan_pattern")
        self.assertEqual([f["patterns"] for f in orphan], [[{"index": 2, "name": "Lonely"}]])
        self.assertEqual(orphan[0]["severity"], "warning")

    def test_seam_on_inner_line_is_mapped_to_its_child(self):
        self.fake.rect("Back", 400, 0, 700, 500)
        child = self.fake.inner_line(0, [(450, 250), (650, 250)])
        self.fake.rect("Pocket", 800, 0, 1000, 200)
        self.fake.sew({"pattern": 1, "line": 0}, {"pattern": 0, "child": child, "line": 0}, turned=True)  # live: MD sets bIsTurned here
        result, response = self.check()
        sides = result["seam_groups"][0]["pairs"][0]["sides"]
        self.assertEqual((sides[1]["on"], sides[1]["child"], sides[1]["lines"]), ("inner_line", 2, [0]))
        self.assertEqual(result["seam_groups"][0]["pairs"][0]["orientation"], "not_assessable_inner_line")
        self.assertEqual(self.kinds(result, "twisted_seam") + self.kinds(result, "length_mismatch"), [])
        inner = result["patterns"][0]["inner_lines"]
        self.assertEqual([(row["child"], row["outline_duplicate"]) for row in inner], [(0, True), (2, False)])  # fresh pattern: copy is child 0
        self.assertEqual(response["verification"]["level"], "verified")

    def test_turned_group_is_not_judged(self):
        self.fake.rect("Front", 0, 0, 300, 500)
        self.fake.rect("Back", 400, 0, 700, 500)
        self.fake.sew({"pattern": 0, "line": 1}, {"pattern": 1, "line": 3}, turned=True)
        result, _ = self.check()
        self.assertEqual(result["seam_groups"][0]["pairs"][0]["orientation"], "not_assessed_turned_group")
        self.assertEqual(self.kinds(result, "twisted_seam"), [])

    def test_line_reference_that_contradicts_the_fractions_is_a_data_error(self):
        self.front_back()
        export = self.fake.export_review_json

        def shifted(path):
            export(path)
            document = json.loads(Path(path).read_text())
            document["SeamLinePairGroupList"][0]["PairList"][0]["First"]["LineID"] = self.fake.lines[0][3]["id"]
            Path(path).write_text(json.dumps(document))
            return True
        self.fake.modules["pattern_api"].ExportPatternJSON = shifted
        result, response = self.check()
        self.assertEqual([f["type"] for f in result["findings"] if f["severity"] == "error"], ["seam_data_mismatch"])
        self.assertEqual(response["verification"]["level"], "observed")

    def test_native_and_json_disagreement_is_reported_not_hidden(self):
        self.front_back()
        self.fake.modules["pattern_api"].GetSeamlinePairGroupName = lambda n: "Renamed"
        result, response = self.check()
        self.assertTrue(self.kinds(result, "seam_data_mismatch"))
        self.assertFalse(result["summary"]["data_consistent"])
        self.assertEqual(response["verification"]["level"], "observed")

    def test_first_export_uuid_rewrite_is_reported_and_after_state_is_fresh(self):
        self.front_back(twisted=True)
        before = self.dispatch({"kind": "state.get"})["result"]
        result, response = self.check()
        after = self.dispatch({"kind": "state.get"})["result"]
        self.assertNotEqual(before["observation_id"], after["observation_id"])
        self.assertEqual(response["after"]["observation_id"], after["observation_id"])
        rewritten = result["side_effects"][0]
        self.assertEqual(rewritten["kind"], "native_uuids_rewritten")
        self.assertEqual([row["index"] for row in rewritten["patterns"]], [0, 1])
        self.assertEqual([p["geometry_sha256"] for p in before["patterns"]], [p["geometry_sha256"] for p in after["patterns"]])
        # Once the IDs are short, the readback changes nothing.
        result, response = self.check()
        self.assertEqual(result["side_effects"], [])
        self.assertEqual(response["before"]["observation_id"], response["after"]["observation_id"])
        self.assertEqual(self.dispatch({"kind": "state.get"})["result"]["observation_id"], after["observation_id"])
        exported = [Path(call[1]) for call in self.calls("export_json")]
        self.assertTrue(exported)
        self.assertFalse(any(path.exists() for path in exported))
        self.assertTrue(all(self.root.resolve() / "runtime" / "staging" in path.parents for path in exported))
        self.assertFalse((self.root / "runtime" / bridge.MUTATION_EPOCH_FILE).exists())

    def test_pattern_scope_filters_findings(self):
        self.front_back()
        self.fake.rect("Lonely", 1100, 0, 1200, 100)
        result, _ = self.check(pattern_indices=[2])
        self.assertEqual([p["index"] for p in result["patterns"]], [2])
        self.assertEqual(result["seam_groups"], [])
        self.assertEqual({f["type"] for f in result["findings"]}, {"orphan_pattern"})
        response = self.dispatch({"kind": "sewing.check", "pattern_indices": [7]})
        self.assertEqual(response["status"], "failed")

    def test_real_md_export_of_two_sewn_rectangles(self):
        # fixtures/pattern-review/pairs.json: live MD 2026.1.219 export after sewing.create
        # pattern 0 line 0 <-> pattern 1 line 0, direction_a true, direction_b false.
        document = json.loads((FIXTURES / "pairs.json").read_text(encoding="utf-8-sig"))
        native = []
        for index, pattern in enumerate(document["PatternList"]):
            lines = []
            for n, line in enumerate(pattern["ShapeInfo"]["LineList"]):
                a, b = line["PointList"][0]["Position"], line["PointList"][-1]["Position"]
                lines.append({"index": n, "start": (a["x"], a["y"]), "end": (b["x"], b["y"]), "length": ((b["x"] - a["x"]) ** 2 + (b["y"] - a["y"]) ** 2) ** 0.5})
            native.append({"index": index, "name": pattern["Name"], "outline": lines, "children": []})
        model = review.build_model(native, document)
        analysis = review.analyze(model, {"names": ["Sewing_5770"], "membership": {0: [0], 1: [0]}}, {})
        pair = analysis["seam_groups"][0]["pairs"][0]
        self.assertEqual(pair["orientation"], "consistent")
        self.assertEqual([side["lines"] for side in pair["sides"]], [[0], [0]])
        self.assertEqual([side["length_mm"] for side in pair["sides"]], [200.0, 200.0])
        self.assertTrue(all(side["line_id_consistent"] for side in pair["sides"]))
        self.assertEqual([f["type"] for f in analysis["findings"] if f["severity"] != "info"], [])


    def test_real_md_export_of_the_review_scene(self):
        # fixtures/pattern-review/scene.json: live export of the scene built for the review session
        # (twisted S1, curved S2 +27.07 mm, partial S3, overlapping S4 on front line 1, S5 pocket -> inner line child 2).
        document = json.loads((FIXTURES / "scene.json").read_text(encoding="utf-8-sig"))
        native = []
        for index, pattern in enumerate(document["PatternList"]):
            lines = []
            for n, line in enumerate(pattern["ShapeInfo"]["LineList"]):
                a, b = line["PointList"][0]["Position"], line["PointList"][-1]["Position"]
                length = LIVE_CURVE_LENGTH if len(line["PointList"]) > 2 else ((b["x"] - a["x"]) ** 2 + (b["y"] - a["y"]) ** 2) ** 0.5
                lines.append({"index": n, "start": (a["x"], a["y"]), "end": (b["x"], b["y"]), "length": length})
            children = [{"child": 2, "type": "InnerShape", "points": [(450.0, 250.0), (650.0, 250.0)], "line_lengths": [200.0]}] if index == 1 else []
            native.append({"index": index, "name": pattern["Name"], "outline": lines, "children": children})
        model = review.build_model(native, document)
        names = [group["Name"] for group in document["SeamLinePairGroupList"]]
        analysis = review.analyze(model, {"names": names, "membership": {0: [0, 1, 2, 3, 4], 1: [0, 1, 2, 3, 5], 2: [], 3: [4, 5]}}, {})
        found = sorted((f["type"], (f.get("seam_group") or {}).get("index"), tuple(p["index"] for p in f.get("patterns", []))) for f in analysis["findings"])
        self.assertEqual(found, [("length_mismatch", 2, (0, 1)), ("multiply_sewn_edge", None, (0,)), ("open_edge", None, (0,)), ("open_edge", None, (1,)),
                                 ("open_edge", None, (3,)), ("orphan_pattern", None, (2,)), ("twisted_seam", 1, (0, 1))])
        self.assertEqual([pair["orientation"] for group in analysis["seam_groups"] for pair in group["pairs"]],
                         ["consistent", "twisted", "consistent", "consistent", "consistent", "not_assessable_inner_line"])
        inner_side = analysis["seam_groups"][5]["pairs"][0]["sides"][1]
        self.assertEqual((inner_side["on"], inner_side["child"], inner_side["lines"], inner_side["length_mm"]), ("inner_line", 2, [0], 200.0))
        curve = model["pieces"][0]["lines"][2]
        self.assertTrue(curve["curved"] and curve["shape_matches_length"])


    def test_real_md_export_of_the_jacket_fixture(self):
        # fixtures/pattern-review/jacket.json + jacket-native.json: live export and pattern.get readbacks of
        # the jacket-v3k master (reloaded project: inner shapes are children 0 and 1, outline copy 2).
        folder = FIXTURES
        document = json.loads((folder / "jacket.json").read_text(encoding="utf-8-sig"))
        captured = json.loads((folder / "jacket-native.json").read_text())["patterns"]
        native = [{"index": row["index"], "name": row["name"], "outline": review.native_outline(row["line_information"]),
                   "children": review.native_children(row["input_information"])} for row in captured]
        model = review.build_model(native, document)
        self.assertEqual(model["problems"], [])
        names = [group["Name"] for group in document["SeamLinePairGroupList"]]
        analysis = review.analyze(model, {"names": names, "membership": {row["index"]: row["sewing_groups"] for row in captured}}, {})
        self.assertEqual(sorted({(f["type"], f["severity"]) for f in analysis["findings"]}), [("length_mismatch", "warning"), ("open_edge", "info")])
        self.assertEqual(len([f for f in analysis["findings"] if f["type"] == "length_mismatch"]), 4)  # armhole ease
        orientations = [pair["orientation"] for group in analysis["seam_groups"] for pair in group["pairs"]]
        self.assertEqual((orientations.count("consistent"), orientations.count("not_assessable_inner_line")), (17, 7))
        tack = next(group for group in analysis["seam_groups"] if all(side["on"] == "inner_line" for side in group["pairs"][0]["sides"]))
        self.assertEqual([(side["pattern"]["index"], side["child"], side["lines"]) for side in tack["pairs"][0]["sides"]], [(0, 0, [0]), (1, 0, [0])])
        front = model["pieces"][0]
        self.assertEqual([(entry["child"], entry["outline_duplicate"]) for entry in front["inner"]], [(0, False), (1, False), (2, True)])
        self.assertTrue(all(line["shape_matches_length"] for piece in model["pieces"] for line in piece["lines"] if line["curved"]))


class ViewRefreshTests(ReviewCase):
    def test_refreshes_both_windows_without_touching_the_scene(self):
        self.front_back()
        response = self.ok({"kind": "view.refresh"})
        self.assertEqual([call[0] for call in self.fake.calls if call[0] in ("refresh3d", "property_window")], ["refresh3d", "property_window"])
        self.assertEqual([row["native_call"] for row in response["result"]["refreshed"]], ["utility_api.Refresh3DWindow", "utility_api.UpdatePropertyWindow"])
        self.assertIn("2d_pattern_window", response["result"]["not_available"])
        self.assertEqual(response["before"]["observation_id"], response["after"]["observation_id"])

    def test_single_target(self):
        self.ok({"kind": "view.refresh", "targets": ["property_window"]})
        self.assertEqual([call[0] for call in self.fake.calls if call[0] in ("refresh3d", "property_window")], ["property_window"])

    def test_scene_change_during_refresh_fails(self):
        self.front_back()
        self.fake.mutate_on_refresh = True
        response = self.dispatch({"kind": "view.refresh"})
        self.assertEqual(response["status"], "failed")
        self.assertEqual(response["error"]["code"], "verification_failed")


class PatternDiagramTests(ReviewCase):
    def diagram(self, **args):
        return self.dispatch({"kind": "pattern.diagram", "path_prefix": str(self.root / "artifacts/review/scene"), **args})

    def test_writes_png_and_svg_with_line_and_seam_labels(self):
        self.fake.piece("Front", [[(0, 0), (300, 0)], [(300, 0), (300, 500)], [(300, 500), (150, 560), (0, 500)], [(0, 500), (0, 0)]],
                        lengths={2: LIVE_CURVE_LENGTH})
        self.fake.rect("Back", 400, 0, 700, 500)
        self.fake.inner_line(1, [(450, 250), (650, 250)])
        self.fake.sew({"pattern": 0, "line": 1}, {"pattern": 1, "line": 3, "direction": False})
        self.fake.sew({"pattern": 0, "line": 0}, {"pattern": 1, "line": 0})
        response = self.diagram()
        self.assertEqual(response["status"], "succeeded", response.get("error"))
        result = response["result"]
        image = result["images"][0]
        data = Path(image["path"]).read_bytes()
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(struct.unpack(">II", data[16:24]), (image["width"], image["height"]))
        self.assertEqual(image["width"], 1600)
        svg = Path(result["svg"]["path"]).read_text()
        ElementTree.fromstring(svg)  # well-formed XML
        for text in (">0<", ">1<", ">2<", ">3<", ">S0<", ">S1!<", "P0 Front", "c2.0"):
            self.assertIn(text, svg)
        self.assertEqual([[line["index"] for line in row["lines"]] for row in result["patterns"]], [[0, 1, 2, 3], [0, 1, 2, 3]])
        self.assertEqual(result["seam_findings"]["findings_by_type"].get("twisted_seam"), 1)
        self.assertEqual(response["verification"]["level"], "verified")
        self.assertTrue(response["result"]["images"][0]["path"].startswith(str(self.root.resolve() / "artifacts")))

    def test_png_pixels_show_the_outline(self):
        self.fake.rect("Square", 0, 0, 100, 100)
        result = self.diagram(highlight_findings=False, width_px=600)["result"]
        frame = result["frame"]
        width, height, pixels = decode_png(Path(result["images"][0]["path"]).read_bytes())
        # Bottom-left outline corner region (0, 0) mm -> margin px; the left outline runs vertically there.
        x = int(frame["margin_px"])
        y = int(frame["top_px"] + 50 * frame["px_per_mm"])
        self.assertLess(sum(pixels[y][x]), 3 * 120)
        inside = pixels[y][x + 40]
        self.assertEqual(inside, review.PIECE_FILL)

    def test_refuses_overwrite_and_unknown_pattern(self):
        self.front_back()
        self.assertEqual(self.diagram()["status"], "succeeded")
        again = self.diagram()
        self.assertEqual(again["error"]["code"], "file_exists")
        self.assertEqual(self.diagram(overwrite=True)["status"], "succeeded")
        self.assertEqual(self.diagram(pattern_indices=[5], overwrite=True)["status"], "failed")

    def test_subset_only_draws_selected_pieces(self):
        self.front_back()
        result = self.diagram(pattern_indices=[1])["result"]
        self.assertEqual([row["index"] for row in result["patterns"]], [1])
        svg = Path(result["svg"]["path"]).read_text()
        self.assertNotIn("P0 Front", svg)
        self.assertIn("P1 Back", svg)

    def test_subset_lists_only_its_findings(self):
        self.front_back()
        self.fake.rect("Lonely", 1100, 0, 1200, 100)
        result = self.diagram(pattern_indices=[0, 1])["result"]
        self.assertNotIn("orphan_pattern", Path(result["svg"]["path"]).read_text())
        self.assertNotIn("orphan_pattern", result["seam_findings"]["findings_by_type"])
        self.assertIn("1 seam group(s)", Path(result["svg"]["path"]).read_text())


class PureHelperTests(unittest.TestCase):
    def test_natural_spline_matches_md_curve_length(self):
        samples = review.natural_spline([(300, 500), (150, 560), (0, 500)], per_span=64)
        self.assertAlmostEqual(review.path_length(samples), LIVE_CURVE_LENGTH, delta=0.05)
        shape, basis, ok = review.line_shape([(300, 500), (150, 560), (0, 500)], LIVE_CURVE_LENGTH)
        self.assertTrue(ok)
        self.assertEqual(basis, "natural_spline_uniform")
        self.assertFalse(review.line_shape([(300, 500), (150, 560), (0, 500)], 400.0)[2])

    def test_raster_text_transliterates(self):
        self.assertEqual(review.raster_text("Ärmel_ß é"), "AERMEL_SS E")
        self.assertEqual(review.raster_text("a€b"), "A?B")

    def test_dashes_cover_the_expected_length(self):
        pieces = review.dashed([(0, 0), (100, 0)], (10, 5))
        self.assertAlmostEqual(sum(b[0] - a[0] for a, b in pieces), 70.0)
        self.assertEqual(len(pieces), 7)

    def test_every_drawn_character_has_a_glyph(self):
        for char in review.raster_text("Sewing_5770 P12 Jacket-Front (L) #3 !? 25% +1 = <2> 'a' \"b\" * | ~ & ;:/[],."):
            self.assertIn(char, review.FONT)


def decode_png(data):
    """Tiny decoder for the filter-0 RGB PNGs the diagram writes."""
    width, height = struct.unpack(">II", data[16:24])
    offset, chunks = 8, b""
    while offset < len(data):
        length = struct.unpack(">I", data[offset:offset + 4])[0]
        tag = data[offset + 4:offset + 8]
        if tag == b"IDAT":
            chunks += data[offset + 8:offset + 8 + length]
        offset += 12 + length
    raw = zlib.decompress(chunks)
    stride = width * 3 + 1
    rows = []
    for y in range(height):
        row = raw[y * stride + 1:(y + 1) * stride]
        rows.append([tuple(row[x * 3:x * 3 + 3]) for x in range(width)])
    return width, height, rows


if __name__ == "__main__":
    unittest.main()
