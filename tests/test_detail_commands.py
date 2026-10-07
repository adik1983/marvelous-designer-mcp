"""P1 construction-detail command contracts (curves, internal lines, edits, sewing, trims, avatar/animation/import).

Fakes model MD conventions measured by the community (lines run corner to
corner, PointList lists straight points only); they prove no host behaviour.
"""
import json
import math
from pathlib import Path
from types import SimpleNamespace
import unittest

import test_extended_commands as extended

bridge = extended.bridge


class DetailNative(extended.FullNative):
    # Fabrics through a pattern-JSON import (live MD 2026.1.219): the list is replaced by a default "FABRIC 1" plus one
    # look-less copy per used fabric, assigned to the patterns; a .zfab carries a fabric's look (textures, physics).
    def look(self, i):
        return self.looks.get(i, "original:" + self.fabrics[i])

    def fabric_names_in_use(self):
        return [self.fabrics[pattern["fabric"]] for pattern in self.patterns]

    def replace_fabric_list(self, used):
        copies = list(dict.fromkeys(used))
        self.fabrics, self.looks = ["FABRIC 1"] + copies, {0: "default", **{1 + n: "copy" for n in range(len(copies))}}
        for pattern, name in zip(self.patterns, used):
            pattern["fabric"] = 1 + copies.index(name)

    def replace_fabric(self, i, path):
        self.fabrics[i], self.looks[i] = Path(path).stem, json.loads(Path(path).read_text())["look"]
        return True

    def add_fabric_file(self, path):
        self.fabrics.append(Path(path).stem)
        self.looks[len(self.fabrics) - 1] = json.loads(Path(path).read_text())["look"]
        return len(self.fabrics) - 1

    def delete_fabric(self, i):
        looks = [self.look(n) for n in range(len(self.fabrics))]
        self.fabrics.pop(i), looks.pop(i)
        self.looks = dict(enumerate(looks))
        for pattern in self.patterns:
            pattern["fabric"] -= pattern["fabric"] > i
        return True

    def __init__(self):
        super().__init__()
        self.uuid_counter = 0
        self.shapes = {}
        self.topstitches = {}
        self.buttons = {}
        self.buttonholes = {}
        self.json_import_names = None
        self.frames = {"start": 0.0, "end": 30.0, "current": 0.0}
        p, u, i = self.modules["pattern_api"], self.modules["utility_api"], self.modules["import_api"]
        p.GetPatternInputInformation = self.input_information
        p.GetPatternLineInfo = lambda index: json.dumps({"status": "success", "lines": [{"lineIndex": n} for n in range(len(self.corners(index)))]})
        p.GetLineLength = self.line_length
        p.CreateInternalShapeWithPoints = self.create_shape
        p.OffsetAsInternalLine = self.offset_line
        u.GetInternalShapeInformation = lambda index: [SimpleNamespace(name="shape", lines=[], intersections=[]) for _ in self.shapes.get(index, [])]
        p.MovePatternPoint = self.move_point
        p.DeletePatternPiece = self.delete_pattern
        p.SymmetryPatternPiece = self.symmetry
        p.CopyPatternPieceMove = self.copy_move
        p.ExportPatternJSON = self.export_json
        p.ImportPatternJSON = self.import_json
        f = self.modules["fabric_api"]
        self.looks = {}
        f.ExportZFab = lambda path, i: Path(path).write_text(json.dumps({"look": self.look(i)})) and path
        f.ReplaceFabric = self.replace_fabric
        f.AddFabric = self.add_fabric_file
        f.DeleteFabric = self.delete_fabric
        p.AddSeamlinePairGroup = self.sew_any
        p.GetTopstitchStyleList = lambda: [{"TopstitchStyleIndex": "0", "TopstitchStyleName": "Default Topstitch"}]
        p.AddSegmentTopstitch = self.segment_topstitch
        p.AddSeamlineTopstitch = self.seamline_topstitch
        p.GetPatternAssignedTopstitchCount = lambda index: self.topstitches.get(index, 0)
        p.AddButtonToPattern = lambda index, x, y, angle: self.add_trim(self.buttons, index, x, y, angle)
        p.AddButtonHoleToPattern = lambda index, x, y, angle: self.add_trim(self.buttonholes, index, x, y, angle)
        i.ImportPose = lambda path, translation, ground: self.calls.append(("pose", path, translation, ground)) or True
        u.RunAnimationRecording = self.record
        u.GetStartAnimationFrame = lambda: self.frames["start"]
        u.GetEndAnimationFrame = lambda: self.frames["end"]
        u.GetTotalEndAnimationFrame = lambda: self.frames["end"]
        u.GetCurrentAnimationFrame = lambda: self.frames["current"]
        i.ImportOBJ = lambda path, options: self.import_mesh("obj", path, options)
        i.ImportFBX = lambda path, options: self.import_mesh("fbx", path, options)

    def create(self, points):
        index = super().create(points)
        self.uuid_counter += 1
        self.patterns[index]["uuid"] = "uuid-" + str(self.uuid_counter)
        return index

    def corners(self, index):
        return [n for n, point in enumerate(self.patterns[index]["points"]) if len(point) < 3 or point[2] == 0]

    def input_information(self, index):
        points = self.patterns[index]["points"]
        rows = [{"Point index": str(k), "Point positionX": points[n][0], "Point positionY": points[n][1]} for k, n in enumerate(self.corners(index))]
        return json.dumps({"Pattern InputInformation": [{"PointList": [{"Point count": str(len(rows))}] + rows}]})

    @staticmethod
    def polyline_length(points, kinds, closed=True):
        corners = [n for n, kind in enumerate(kinds) if kind == 0]
        lengths = []
        count = len(points)
        pairs = list(zip(corners, corners[1:] + [corners[0] + count])) if closed else list(zip(corners, corners[1:]))
        for start, end in pairs:
            span = [points[k % count] for k in range(start, end + 1)]
            chord = sum(math.dist(span[k][:2], span[k + 1][:2]) for k in range(len(span) - 1))
            curved = any(kinds[k % count] != 0 for k in range(start + 1, end))
            lengths.append(chord * (1.012 if curved else 1.0))
        return lengths

    def line_length(self, index, *args):
        if len(args) == 1:
            points = self.patterns[index]["points"]
            lengths = self.polyline_length(points, [p[2] if len(p) > 2 else 0 for p in points])
            return lengths[args[0]] if args[0] < len(lengths) else -1
        child, line = args
        shapes = self.shapes.get(index, [])
        if child >= len(shapes):
            return 0.0
        points, closed = shapes[child]
        lengths = self.polyline_length(points, [p[2] for p in points], closed)
        return lengths[line] if line < len(lengths) else 0.0

    def create_shape(self, index, points, closed):
        self.calls.append(("shape", index, list(points), closed))
        self.shapes.setdefault(index, []).append((list(points), closed))
        return len(self.shapes[index]) - 1

    def offset_line(self, index, line, count, distance, reverse, extend):
        self.calls.append(("offset", index, line, count, distance, reverse, extend))
        for _ in range(count):
            self.shapes.setdefault(index, []).append(([(0.0, 0.0, 0), (10.0, 0.0, 0)], False))

    def pseudo_frame(self, index):
        """Model of MD's pseudo-bounding-box frame: origin = centroid - half extents, Y down."""
        corners = [self.patterns[index]["points"][n][:2] for n in self.corners(index)]
        cx, cy = bridge.polygon_centroid(corners)
        xs, ys = [p[0] for p in corners], [p[1] for p in corners]
        return cx - (max(xs) - min(xs)) / 2, cy + (max(ys) - min(ys)) / 2

    def move_point(self, index, point, x, y):
        self.calls.append(("move_point", index, point, x, y))
        n = self.corners(index)[point]
        # Live MD 2026.1.149: MovePatternPoint takes the absolute pattern_2d frame (mm, Y up).
        self.patterns[index]["points"][n] = (x, y, 0)

    def delete_pattern(self, index):
        self.calls.append(("delete", index))
        self.patterns.pop(index)

    def symmetry(self, index, with_sewing):
        self.calls.append(("symmetry", index, with_sewing))
        source = self.patterns[index]
        self.uuid_counter += 1
        self.patterns.append({**source, "points": [(-x, y, *rest) for x, y, *rest in source["points"]], "uuid": "uuid-" + str(self.uuid_counter)})

    def copy_move(self, index, dx, dy):
        self.calls.append(("copy", index, dx, dy))
        source = self.patterns[index]
        self.uuid_counter += 1
        self.patterns.append({**source, "points": [(x + dx, y + dy, *rest) for x, y, *rest in source["points"]], "uuid": "uuid-" + str(self.uuid_counter), "name": source["name"] + " copy"})
        return len(self.patterns) - 1

    def export_json(self, path):
        self.calls.append(("export_json", path))
        document = {"formatVersion": "1.0", "Unit": "mm", "generator": "fake",
                    "PatternList": [{"Name": p["name"], "ButtonHeadList": [{}] * self.buttons.get(i, 0), "ButtonHoleList": [{}] * self.buttonholes.get(i, 0),
                                     "NotchList": [], "InternalLineList": []} for i, p in enumerate(self.patterns)],
                    "SeamLinePairGroupList": [{} for _ in self.seams]}
        Path(path).write_text(json.dumps(document))
        return True

    def import_json(self, path):
        self.calls.append(("import_json", path))
        document = json.loads(Path(path).read_text())
        names = self.json_import_names or [p["Name"] for p in document["PatternList"]]
        self.patterns = []
        for name in names:
            self.create([(0.0, 0.0, 0), (100.0, 0.0, 0), (100.0, 100.0, 0)])
            self.patterns[-1]["name"] = name
        self.seams = []
        return True

    def sew_any(self, *args):
        self.calls.append(("sew", len(args), args))
        if len(args) == 6:
            a, la, b, lb, da, db = args
        elif len(args) == 7:
            a, la, b, child, lb, da, db = args
        else:
            a, ca, la, b, cb, lb, da, db = args
        self.seams.append((a, la, b, lb, da, db))
        return True

    def segment_topstitch(self, index, line, style):
        self.calls.append(("topstitch_segment", index, line, style))
        self.topstitches[index] = self.topstitches.get(index, 0) + 1
        return True

    def seamline_topstitch(self, group, start, end, style):
        self.calls.append(("topstitch_seam", group, start, end, style))
        seam = self.seams[group]
        for index in {seam[0], seam[2]}:
            self.topstitches[index] = self.topstitches.get(index, 0) + 1
        return True

    def add_trim(self, store, index, x, y, angle):
        self.calls.append(("trim", index, x, y, angle))
        store[index] = store.get(index, 0) + 1
        return True

    def record(self, start, end):
        self.calls.append(("record", start, end))
        self.frames.update(start=start, end=end, current=end)

    def import_mesh(self, kind, path, options):
        self.calls.append(("import_mesh", kind, path, vars(options).copy()))
        if options.ImportObjectType == 0:
            self.avatar_rows.append({"name": Path(path).stem, "visible": True, "properties": {}})
        return True


class DetailCase(extended.ExtendedCase):
    def setUp(self):
        super().setUp()
        self.fake = DetailNative()

    def curved(self, name="Bodice"):
        outline = [{"x": 0, "y": 0}, {"x": 400, "y": 0}, {"x": 400, "y": 500}, {"x": 300, "y": 560, "kind": "spline"},
                   {"x": 200, "y": 580, "kind": "spline"}, {"x": 100, "y": 560, "kind": "spline"}, {"x": 0, "y": 500, "kind": "corner"}]
        return {"kind": "pattern.create", "name": name, "units": "mm", "space": "pattern_2d", "outline": outline}


class CurveTests(DetailCase):
    def test_spline_outline_lines_run_corner_to_corner(self):
        response = self.ok(self.curved())
        native = self.calls("create")[0][1]
        self.assertEqual([p[2] for p in native], [0, 0, 0, 2, 2, 2, 0])
        result = response["result"]
        self.assertEqual(result["line_count"], 4)
        self.assertEqual([line["curved"] for line in result["lines"]], [False, False, True, False])
        self.assertGreater(result["edge_lengths_mm"][2], result["lines"][2]["chord_mm"])
        self.assertEqual(response["verification"]["level"], "observed")
        self.assertIn("native_curved_line_length_bounds_mm", response["verification"]["checks"])

    def test_bezier_and_leading_spline_rejected_legacy_corner_still_verified(self):
        bezier = self.curved()
        bezier["outline"][3]["kind"] = "bezier"
        self.assertEqual(self.dispatch(bezier)["status"], "failed")
        leading = self.curved()
        leading["outline"][0]["kind"] = "spline"
        self.assertEqual(self.dispatch(leading)["error"]["code"], "invalid_arguments")
        self.assertEqual(self.calls("create"), [])
        legacy = self.ok(self.polygon())
        self.assertEqual(legacy["verification"]["level"], "verified")
        self.assertNotIn("lines", legacy["result"])

    def test_curve_shorter_than_chords_is_partial(self):
        self.fake.modules["pattern_api"].GetLineLength = lambda index, line: 1.0
        self.assertEqual(self.dispatch(self.curved())["status"], "partial")


class InternalLineTests(DetailCase):
    def test_points_mode_creates_child_and_checks_lengths(self):
        self.ok(self.polygon())
        response = self.ok({"kind": "internal_line.create", "pattern_index": 0, "mode": "points",
                            "points": [{"x": 10, "y": 10}, {"x": 50, "y": 60, "kind": "spline"}, {"x": 90, "y": 10}]})
        result = response["result"]
        self.assertEqual(result["child_index"], 0)
        self.assertEqual(result["internal_shape_count_after"], 1)
        self.assertEqual(result["checks"]["line.0"]["status"], "matched")
        self.assertEqual(self.calls("shape")[0][2][1][2], 2)
        self.assertIn("absolute position of the internal shape inside the pattern", response["verification"]["unverified"])

    def test_imported_pattern_counts_children_from_input_information(self):
        # Live MD 2026.1.219 after ImportPatternJSON: GetInternalShapeInformation lists nothing, the first new
        # shape gets child 3 and the input information lists it as an InnerShape.
        self.ok(self.polygon())
        p, u = self.fake.modules["pattern_api"], self.fake.modules["utility_api"]
        u.GetInternalShapeInformation = lambda index: []
        base = p.GetPatternInputInformation

        def with_children(index):
            info = json.loads(base(index))
            info["Pattern InputInformation"][0]["Children Information"] = [{"Children shape count": "4"},
                {"Shape index": "0", "Shape type": "Base Line"}, {"Shape index": "1", "Shape type": "Base Line"}] + [
                {"Shape index": str(3 + n), "Shape type": "InnerShape"} for n in range(len(self.fake.shapes.get(index, [])))]
            return json.dumps(info)
        p.GetPatternInputInformation = with_children
        create, length = p.CreateInternalShapeWithPoints, p.GetLineLength
        p.CreateInternalShapeWithPoints = lambda index, points, closed: create(index, points, closed) + 3
        p.GetLineLength = lambda index, *args: length(index, args[0] - 3, args[1]) if len(args) == 2 else length(index, *args)
        response = self.ok({"kind": "internal_line.create", "pattern_index": 0, "mode": "points", "closed": True,
                            "points": [{"x": 10, "y": 10}, {"x": 60, "y": 10}, {"x": 60, "y": 60}]})
        self.assertEqual(response["result"]["child_index"], 3)
        self.assertEqual(response["result"]["internal_shape_count_after"], 1)
        self.assertTrue(response["result"]["count_method"].startswith("GetPatternInputInformation"))
        p.CreateInternalShapeWithPoints = lambda index, points, closed: create(index, points, closed) + 7
        failed = self.dispatch({"kind": "internal_line.create", "pattern_index": 0, "mode": "points", "closed": True,
                                "points": [{"x": 20, "y": 20}, {"x": 50, "y": 20}, {"x": 50, "y": 50}]})
        self.assertEqual(failed["status"], "partial")
        self.assertEqual(failed["error"]["details"]["native_child_index"], 8)

    def test_offset_mode_and_invalid_combinations(self):
        self.ok(self.polygon())
        response = self.ok({"kind": "internal_line.create", "pattern_index": 0, "mode": "offset", "line_index": 1, "count": 2, "distance_mm": 5})
        self.assertEqual(response["result"]["internal_shape_count_after"], 2)
        for command in ({"kind": "internal_line.create", "pattern_index": 0, "mode": "offset", "line_index": 9, "distance_mm": 5},
                        {"kind": "internal_line.create", "pattern_index": 0, "mode": "offset", "distance_mm": 5},
                        {"kind": "internal_line.create", "pattern_index": 0, "mode": "points", "points": [{"x": 0, "y": 0}, {"x": 5, "y": 0}], "distance_mm": 3},
                        {"kind": "internal_line.create", "pattern_index": 0, "mode": "points", "points": [{"x": 0, "y": 0}, {"x": 5, "y": 0, "kind": "spline"}]},
                        {"kind": "internal_line.create", "pattern_index": 3, "mode": "points", "points": [{"x": 0, "y": 0}, {"x": 5, "y": 0}]}):
            self.assertEqual(self.dispatch(command)["status"], "failed", command)
        self.assertEqual(len(self.calls("offset")), 1)
        self.assertEqual(self.calls("shape"), [])


class PatternEditTests(DetailCase):
    def test_point_move_verified_and_unknown_point_rejected(self):
        self.ok(self.polygon())
        response = self.ok({"kind": "pattern.point.move", "pattern_index": 0, "point_index": 2, "x_mm": 120, "y_mm": 210})
        self.assertEqual(response["verification"]["level"], "verified")
        self.assertEqual(response["result"]["points_after_mm"]["2"], [120, 210])
        self.assertEqual(self.dispatch({"kind": "pattern.point.move", "pattern_index": 0, "point_index": 7, "x_mm": 1, "y_mm": 1})["error"]["code"], "object_not_found")
        self.fake.modules["pattern_api"].MovePatternPoint = lambda index, point, x, y: None
        self.assertEqual(self.dispatch({"kind": "pattern.point.move", "pattern_index": 0, "point_index": 1, "x_mm": 5, "y_mm": 5})["status"], "partial")

    def test_delete_requires_matching_uuid_and_reports_index_shift(self):
        self.two_patterns()
        self.ok(self.polygon("C", 600))
        wrong = self.dispatch({"kind": "pattern.delete", "index": 1, "expected_native_uuid": "uuid-1"})
        self.assertEqual(wrong["error"]["code"], "precondition_failed")
        self.assertEqual(self.calls("delete"), [])
        response = self.ok({"kind": "pattern.delete", "index": 1, "expected_native_uuid": "uuid-2"})
        self.assertEqual(response["result"]["index_map"], {"0": 0, "2": 1})
        self.assertEqual([p["name"] for p in self.fake.patterns], ["A", "C"])

    def test_copy_and_flip_and_linked_symmetry(self):
        self.ok(self.polygon())
        response = self.ok({"kind": "pattern.symmetry", "index": 0, "offset_x_mm": 300})
        self.assertEqual(response["result"]["new_index"], 1)
        self.assertEqual(response["verification"]["level"], "verified")
        self.assertIn(("flip", 1, True, True), self.fake.calls)
        linked = self.ok({"kind": "pattern.symmetry", "index": 0, "mode": "symmetry_linked", "with_sewing": False})
        self.assertEqual(linked["result"]["new_indices"], [2])
        self.assertEqual(self.dispatch({"kind": "pattern.symmetry", "index": 0, "mode": "symmetry_linked", "offset_x_mm": 4})["status"], "failed")
        self.fake.modules["pattern_api"].SymmetryPatternPiece = lambda index, sewing: None
        self.assertEqual(self.dispatch({"kind": "pattern.symmetry", "index": 0, "mode": "symmetry_linked"})["status"], "partial")


class PatternJsonTests(DetailCase):
    def test_export_summary_and_import_with_recovery(self):
        self.two_patterns()
        exported = self.ok({"kind": "pattern.json.export", "path": "artifacts/patterns/doc.json"})
        self.assertEqual(exported["result"]["summary"]["pattern_count"], 2)
        self.assertEqual(exported["verification"]["level"], "verified")
        document = self.root / "artifacts/patterns/doc.json"
        self.assertTrue(document.is_file())
        imported = self.ok({"kind": "pattern.json.import", "path": "artifacts/patterns/doc.json", "recovery_path": "artifacts/recovery-1.zprj"})
        self.assertEqual(imported["verification"]["level"], "verified")
        self.assertTrue((self.root / "artifacts/recovery-1.zprj").is_file())
        self.assertEqual(imported["result"]["pattern_names_after"], ["A", "B"])

    def test_import_mismatch_partial_and_invalid_documents_rejected(self):
        self.two_patterns()
        self.ok({"kind": "pattern.json.export", "path": "artifacts/doc.json"})
        self.fake.json_import_names = ["only"]
        self.assertEqual(self.dispatch({"kind": "pattern.json.import", "path": "artifacts/doc.json", "recovery_path": "artifacts/r1.zprj"})["status"], "partial")
        (self.root / "artifacts/bad.json").write_text("{not json")
        (self.root / "artifacts/empty.json").write_text(json.dumps({"Unit": "mm"}))
        for path in ("artifacts/bad.json", "artifacts/empty.json"):
            self.assertEqual(self.dispatch({"kind": "pattern.json.import", "path": path, "recovery_path": "artifacts/r2.zprj"})["status"], "failed")
        self.assertFalse((self.root / "artifacts/r2.zprj").exists())
        self.assertEqual(self.dispatch({"kind": "pattern.json.export", "path": "doc.json"})["error"]["code"], "unsafe_path")


class SewingAndTrimTests(DetailCase):
    def test_segment_to_inner_shape_overloads(self):
        self.two_patterns()
        self.ok({"kind": "internal_line.create", "pattern_index": 1, "mode": "points", "points": [{"x": 310, "y": 20}, {"x": 360, "y": 20}]})
        seven = self.ok({"kind": "sewing.create_segment", "pattern_a": 0, "line_a": 1, "pattern_b": 1, "child_b": 0, "line_b": 0, "direction_b": False})
        self.assertEqual(seven["result"]["overload_arguments"], 7)
        self.assertEqual(self.calls("sew")[-1][2], (0, 1, 1, 0, 0, True, False))
        swapped = self.ok({"kind": "sewing.create_segment", "pattern_a": 1, "child_a": 0, "line_a": 0, "pattern_b": 0, "line_b": 3})
        self.assertEqual(swapped["result"]["pattern_a"], 0)
        self.ok({"kind": "internal_line.create", "pattern_index": 0, "mode": "points", "points": [{"x": 10, "y": 20}, {"x": 60, "y": 20}]})
        eight = self.ok({"kind": "sewing.create_segment", "pattern_a": 0, "child_a": 0, "line_a": 0, "pattern_b": 1, "child_b": 0, "line_b": 0})
        self.assertEqual(eight["result"]["overload_arguments"], 8)

    def test_self_sewing_and_missing_lines_rejected_before_native_call(self):
        self.two_patterns()
        for command in ({"kind": "sewing.create_segment", "pattern_a": 0, "line_a": 1, "pattern_b": 0, "line_b": 1},
                        {"kind": "sewing.create_segment", "pattern_a": 0, "line_a": 1, "pattern_b": 1, "child_b": 4, "line_b": 0},
                        {"kind": "sewing.create_segment", "pattern_a": 0, "line_a": 9, "pattern_b": 1, "line_b": 0}):
            self.assertEqual(self.dispatch(command)["status"], "failed", command)
        self.assertEqual(self.calls("sew"), [])

    def test_topstitch_styles_segment_and_seamline(self):
        self.two_patterns()
        styles = self.ok({"kind": "topstitch.styles.list"})["result"]["styles"]
        self.assertEqual(styles[0]["index"], 0)
        segment = self.ok({"kind": "topstitch.add", "mode": "segment", "style_index": 0, "pattern_index": 0, "line_index": 2})
        self.assertEqual(segment["verification"]["level"], "verified")
        self.ok({"kind": "sewing.create", "pattern_a": 0, "line_a": 1, "pattern_b": 1, "line_b": 3})
        seam = self.ok({"kind": "topstitch.add", "mode": "seamline", "style_index": 0, "seam_group_index": 0, "start_ratio": 0.1, "end_ratio": 0.9})
        self.assertEqual(seam["result"]["patterns"], [0, 1])
        for command in ({"kind": "topstitch.add", "mode": "segment", "style_index": 5, "pattern_index": 0, "line_index": 0},
                        {"kind": "topstitch.add", "mode": "seamline", "style_index": 0, "seam_group_index": 0, "start_ratio": 0.8, "end_ratio": 0.2},
                        {"kind": "topstitch.add", "mode": "segment", "style_index": 0, "pattern_index": 0},
                        {"kind": "topstitch.add", "mode": "segment", "style_index": 0, "pattern_index": 0, "line_index": 1, "seam_group_index": 0}):
            self.assertEqual(self.dispatch(command)["status"], "failed", command)

    @extended.base.host_stubs()  # contract on a host whose binding works; MD 2026.1.219 stubs it (tests/test_host_stubs.py)
    def test_buttons_verified_by_pattern_json_counts(self):
        self.ok(self.polygon())
        button = self.ok({"kind": "button.add", "pattern_index": 0, "x_mm": 50, "y_mm": 40})
        self.assertEqual((button["result"]["pattern_json_count_before"], button["result"]["pattern_json_count_after"]), (0, 1))
        self.assertEqual(button["verification"]["level"], "verified")
        hole = self.ok({"kind": "buttonhole.add", "pattern_index": 0, "x_mm": 50, "y_mm": 40, "angle_deg": 90, "verify_with_pattern_json": False})
        self.assertEqual(hole["verification"]["level"], "observed")
        self.fake.modules["pattern_api"].AddButtonToPattern = lambda index, x, y, angle: False
        self.assertEqual(self.dispatch({"kind": "button.add", "pattern_index": 0, "x_mm": 5, "y_mm": 5})["status"], "partial")


class AvatarAnimationImportTests(DetailCase):
    def avatar(self):
        (self.root / "avatar.avt").write_bytes(b"fake avt")
        self.ok({"kind": "avatar.import", "path": "avatar.avt", "recovery_path": "avatar-recovery.zprj"})

    def test_pose_import_requires_avatar(self):
        (self.root / "walk.pos").write_bytes(b"pose")
        self.assertEqual(self.dispatch({"kind": "avatar.pose.import", "path": "walk.pos"})["error"]["code"], "precondition_failed")
        self.avatar()
        response = self.ok({"kind": "avatar.pose.import", "path": "walk.pos", "pose_and_translation": True, "recovery_path": "artifacts/pose-recovery.zprj"})
        self.assertEqual(self.calls("pose")[0][2:], (True, True))
        self.assertTrue((self.root / "artifacts/pose-recovery.zprj").is_file())
        self.assertFalse(response["result"]["pose_geometry_verified"])
        self.assertEqual(self.dispatch({"kind": "avatar.pose.import", "path": "walk.bvh"})["status"], "failed")

    def test_animation_record_range_validation(self):
        self.ok(self.polygon())
        response = self.ok({"kind": "animation.record", "start_frame": 0, "end_frame": 60})
        self.assertEqual(response["result"]["frames_after"]["end_frame"], 60.0)
        self.assertEqual(self.dispatch({"kind": "animation.record", "start_frame": 10, "end_frame": 10})["status"], "failed")
        self.assertEqual(len(self.calls("record")), 1)

    def test_mesh_import_as_collision_and_trim(self):
        (self.root / "rod.obj").write_text("v 0 0 0\n")
        response = self.ok({"kind": "import.mesh", "path": "rod.obj", "object_type": "collision", "recovery_path": "artifacts/mesh-recovery.zprj"})
        self.assertEqual(response["result"]["avatar_count_after"], 1)
        self.assertEqual(self.calls("import_mesh")[0][3]["ImportObjectType"], 0)
        self.assertFalse(self.calls("import_mesh")[0][3]["bAutoTranslate"])
        trim = self.ok({"kind": "import.mesh", "path": "rod.obj", "object_type": "trim", "recovery_path": "artifacts/mesh-recovery-2.zprj", "scale": 10})
        self.assertEqual(trim["verification"]["basis"], "native_return_only")
        # A garment import that traces no pattern (this OBJ has no UVs) is reported after the native call, with the recovery file.
        garment = self.dispatch({"kind": "import.mesh", "path": "rod.obj", "object_type": "garment", "recovery_path": "artifacts/r3.zprj"})
        self.assertEqual((garment["status"], garment["error"]["code"]), ("partial", "verification_failed"))
        self.assertEqual(self.dispatch({"kind": "import.mesh", "path": "missing.obj", "object_type": "avatar", "recovery_path": "artifacts/r4.zprj"})["error"]["code"], "file_not_found")


if __name__ == "__main__":
    unittest.main()
