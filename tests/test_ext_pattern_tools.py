"""bridge/ext/pattern_tools.py: inspection, 2D edits, properties, files, partial sewing, UV placement
and arrangement/pin tools.

The fakes model documented contracts and the research inferences named in the extension
(research/md-2026.1.219-new-api.md); they prove no MD host behaviour.
"""
import copy
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

import test_construction_commands as construction
import test_extended_commands as extended

bridge = extended.bridge


class FakePoint(SimpleNamespace):
    def __init__(self):
        super().__init__(x=0.0, y=0.0)


class FakeLine(SimpleNamespace):
    def __init__(self):
        super().__init__(start=None, end=None, lineNumber=0)


class SnapEnum:
    """pybind-like enum value (name/value attributes, members on the class)."""
    def __init__(self, name, value):
        self.name, self.value = name, value

    def __eq__(self, other):
        return isinstance(other, SnapEnum) and other.value == self.value

    def __hash__(self):
        return self.value


SnapEnum.DefualtLine = SnapEnum("DefualtLine", 0)
SnapEnum.DashedLine = SnapEnum("DashedLine", 1)


def intersect(a, b, c, d):
    den = (b[0] - a[0]) * (d[1] - c[1]) - (b[1] - a[1]) * (d[0] - c[0])
    if abs(den) < 1e-12:
        return None
    t = ((c[0] - a[0]) * (d[1] - c[1]) - (c[1] - a[1]) * (d[0] - c[0])) / den
    u = ((c[0] - a[0]) * (b[1] - a[1]) - (c[1] - a[1]) * (b[0] - a[0])) / den
    return (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])) if 0 <= t <= 1 and 0 <= u <= 1 else None


class PatternToolsNative(construction.ConstructionNative):
    def __init__(self):
        super().__init__()
        p, u, e, t = (self.modules[name] for name in ("pattern_api", "utility_api", "export_api", "ApiTypes"))
        t.CloApiLine, t.CloApiPoint = FakeLine, FakePoint
        for i, name in enumerate(("HI_RES_TOLERANCE_PARTICLE_DISTANCE", "HI_RES_TOLERANCE_COLLISION_THICKNESS", "HI_RES_TOLERANCE_SKIN_OFFSET")):
            setattr(t, name, i)
        for i, name in enumerate(("SEAMLINE_PAIR_SUCCESS", "SEAMLINE_PAIR_ERROR_NO_PATTERN_EDITOR", "SEAMLINE_PAIR_ERROR_INVALID_PATTERN",
                                  "SEAMLINE_PAIR_ERROR_INVALID_INNER_SHAPE", "SEAMLINE_PAIR_ERROR_INVALID_LINE", "SEAMLINE_PAIR_ERROR_RATIO_OUT_OF_RANGE",
                                  "SEAMLINE_PAIR_ERROR_EMPTY_SEGMENT", "SEAMLINE_PAIR_ERROR_CREATE_FAILED")):
            setattr(t, name, i)
        self.baselines, self.tolerance, self.blending, self.pins = {}, {0: [5.0, 20.0], 1: [1.0, 3.0], 2: [2.0, 4.0]}, 0, 0
        self.partial, self.seam_result, self.ignore = {}, None, set()
        self.snapshot = {("image", 0): SimpleNamespace(ShowFabricTexture=True, FabricTextureOpacity=100, ShowGraphicTexture=True, ShowPatternTexture=False),
                         ("information", 0): SimpleNamespace(ShowPatternName=True, ShowGrainLine=False),
                         ("line", 0): SimpleNamespace(ShowBaseline=True, BaselineType=SnapEnum.DefualtLine, BaselineColor=0),
                         ("size", 0): SimpleNamespace(m_width=210.0, m_height=297.0, m_resolution=300, m_unit=0, m_paperPreset=0, m_orientation=0)}
        self.non_fabric = {"status": "success", "objectIslands": 2, "movedIslands": 2}
        self.active, self.uv_dummies = {}, True
        # Read-only pattern data (CLO docs: outline = segment endpoints in mm from the bbox top-left, Y down;
        # internal shapes/baselines = 0-based list index, pseudo-bounding-box frame, Y down)
        p.GetPatternOutlinePoints = self.outline_points
        p.GetPatternInternalShapePoints = self.internal_points
        p.GetPatternBaselinePoints = self.baseline_points
        p.GetPatternPiecePos = lambda i: list(self.min_corner(i))
        for getter, key, default in (("GetPatternPieceCategory", "category", 0), ("GetPatternPieceClassification", "classification", ""),
                                     ("GetPatternPieceFabricIndex", "piece_fabric", 0)):
            setattr(p, getter, lambda i, key=key, default=default: self.patterns[i].get(key, default))
        for setter, key in (("SetPatternPieceCategory", "category"), ("SetPatternPieceClassification", "classification"), ("SetPatternPieceFabricIndex", "piece_fabric")):
            setattr(p, setter, lambda i, value, key=key: None if key in self.ignore else self.patterns[i].__setitem__(key, value))
        p.SetPatternArchiveState = lambda i, value: self.phys(i).__setitem__("archived", value)
        p.ActivateAllPatterns = self.activate_all
        p.GetLinkedPatternIndex = lambda i: list(self.patterns[i].get("links", []))
        p.GetLinkedPatternLists = lambda: json.dumps({"groups": [p_["links"] for p_ in self.patterns if p_.get("links")]}) if any(p_.get("links") for p_ in self.patterns) else ""
        p.GetSelectedPattern = lambda: [p_["name"] for p_ in self.patterns if p_.get("selected")]
        p.GetSelectedPatternViaIndex = lambda i: bool(self.patterns[i].get("selected"))
        p.SelectPatternViaIndex = lambda i, keep: self.select(lambda n, p_: n == i, keep)
        p.SelectPatternViaName = lambda name, keep: self.select(lambda n, p_: p_["name"] == name, keep)
        p.GetUnusedSinglePatterns = lambda: json.dumps({"patterns": []})
        p.GetPatternSize = lambda: len(self.patterns)
        p.GetPatternComponents = self.components
        p.GetPatternGroupsBySeamlineConnectivity = self.seam_groups
        p.GetPatternOnBodyDetails = lambda: json.dumps({"upperBody": [{"patternName": p_["name"], "patternIndex": n, "semanticLabel": "unknown"}
                                                                      for n, p_ in enumerate(self.patterns)], "lowerBody": []})
        p.GetPatternIndex = lambda name: next((i for i, p_ in enumerate(self.patterns) if p_["name"] == name), -1)
        p.GetSeamlinePairGroupIndexFromName = lambda name: int(name.split()[1]) if name.startswith("Seam ") and int(name.split()[1]) < len(self.seams) else -1
        p.GetHiResTolerance = lambda kind: list(self.tolerance[kind])
        p.SetHiResTolerance = self.set_tolerance
        u.GetNormalBlendingMethod = lambda: self.blending
        u.SetNormalBlendingMethod = lambda value: setattr(self, "blending", value if "blending" not in self.ignore else self.blending)
        u.GetIntersectionPoints = self.intersections
        u.GetObjectBrowserContext = lambda: SimpleNamespace(type=0, colorwayIndex=0, bIncludeUnusedObjects=False)
        for group in ("Image", "Information", "Line", "Size"):
            setattr(u, "GetPatternSnapShot" + group + "Option", lambda mode, g=group.lower(): copy.copy(self.snapshot[(g, mode)]))
            setattr(u, "SetPatternSnapShot" + group + "Option", lambda options, mode, g=group.lower(): None if "snapshot" in self.ignore else self.snapshot.__setitem__((g, mode), copy.copy(options)))
        # Edits
        p.DeleteLine = self.delete_line
        p.DeletePoint = self.delete_point
        p.ConvertToBaseLine = lambda i, k: self.baselines.setdefault(i, []).append(list(self.shapes[i].pop(k)[0]))
        p.ConvertToInternalLine = lambda i, k: self.shapes.setdefault(i, []).append((self.baselines[i].pop(k), False))
        p.TraceBaselineAsInternalShape = self.trace_baseline
        p.CutPatternAlongInternalShapes = self.cut
        p.MergeSewnPatterns = self.merge
        p.UnfoldPatternPiece = self.unfold
        p.UnfoldPatternPieceWithPatternName = lambda name, line, flag: self.unfold(next(i for i, p_ in enumerate(self.patterns) if p_["name"] == name), line, flag)
        p.DistribueInternalLinesbetweenSegments = lambda i, lines, count, a, b, c: self.calls.append(("distribute", i, list(lines), count, a, b, c)) or [
            self.shapes.setdefault(i, []).append(([(1.0, 1.0, 0), (2.0, 2.0, 0)], False)) for _ in range(count)] and None
        p.FlipPatternNormal = lambda indices: self.calls.append(("flip_normal", list(indices))) or True
        p.SetPatternPiecePos = lambda i, x, y: self.translate(i, x - self.min_corner(i)[0], y - self.min_corner(i)[1])
        p.SetPatternPieceMove = lambda i, dx, dy: self.translate(i, dx, dy)
        p.CopyPatternPiecePos = self.copy_pos
        p.LayerClonePatternPieceMove = lambda i, dx, dy, flag: self.copy_pattern(i, "_clone", (dx, dy)) and None
        p.LayerClonePatternPiecePos = lambda i, x, y, flag: self.copy_pattern(i, "_clone", (x - self.min_corner(i)[0], y - self.min_corner(i)[1])) and None
        p.InstancePatternPiece = self.instance
        p.InstancePatternPieceWithPatternName = lambda name: self.instance(next(i for i, p_ in enumerate(self.patterns) if p_["name"] == name))
        p.SymmetryPatternPieceWithPatternName = lambda name, sewing: self.calls.append(("symmetry_name", name, sewing)) or self.copy_pattern(
            next(i for i, p_ in enumerate(self.patterns) if p_["name"] == name), "_sym") and None
        # CLO docs: the returned index is the m_children index, not the GetPatternBaselinePoints list index.
        p.CreateBaseShapeWithPoints = lambda i, points, closed: self.baselines.setdefault(i, []).append([tuple(pt) for pt in points]) or \
            2 + len(self.shapes.get(i, [])) + len(self.baselines[i]) - 1
        # Files
        p.ExportPatternCPX = lambda path: Path(path).write_bytes(b"CPX\x00" + b"x" * 16) and True
        p.ImportPatternCPX = lambda path: self.create([(0.0, 0.0, 0), (50.0, 0.0, 0), (50.0, 50.0, 0)]) is not None
        p.ConvertPatternJSONToCPX = lambda source, target: Path(target).write_bytes(b"CPX\x00" + Path(source).read_bytes()[:8]) and True
        e.ExportSnapshot2D = lambda path, mode: Path(path).write_bytes(extended.png_bytes(800, 600)) and [path]
        # Sewing, UV, arrangement, pins
        p.AddSeamlinePairGroupPartial = self.partial_seam
        p.MovePatternToUVSpace = self.move_uv_one
        uv_space = p.GetPatternUVSpace
        p.GetPatternUVSpace = lambda i: uv_space(i) if self.uv_dummies else json.dumps({"status": "failed", "message": "No UV dummies for pattern"})
        p.MoveNonFabricObjectsToUVSpace = lambda indices, tx, ty, ox, oy, rot, scale, pad, types: self.calls.append(("non_fabric", list(indices), tx, ty, list(types))) or json.dumps(self.non_fabric)
        u.ReDrape3DArrangement = lambda options: self.calls.append(("redrape", vars(options).copy()))
        u.AlignAvatarsAndGarmentToCenter = lambda: self.calls.append(("align",))
        u.SetAPF = lambda path: self.calls.append(("apf", path))
        u.AutoHang = self.auto_hang
        p.GetPinListSize = lambda: self.pins
        p.RemovePin = lambda: setattr(self, "pins", max(0, self.pins - 1)) or True
        p.RemoveAllPins = lambda: setattr(self, "pins", 0) or True
        u.AddPinsForFabricValidation = lambda a, b, c, d: (setattr(self, "pins", self.pins + 4) if "pins" not in self.ignore else None) or True

    # Geometry helpers ------------------------------------------------------------
    def min_corner(self, i):
        points = self.patterns[i]["points"]
        return (min(p[0] for p in points), min(p[1] for p in points))

    def translate(self, i, dx, dy):
        if "move" in self.ignore:
            return
        self.patterns[i]["points"] = [(x + dx, y + dy, *rest) for x, y, *rest in self.patterns[i]["points"]]

    def copy_pattern(self, i, suffix, offset=(0.0, 0.0)):
        source = self.patterns[i]
        self.uuid_counter += 1
        self.patterns.append({**source, "name": source["name"] + suffix, "uuid": "uuid-" + str(self.uuid_counter),
                              "points": [(x + offset[0], y + offset[1], *rest) for x, y, *rest in source["points"]]})
        return len(self.patterns) - 1

    def outline_points(self, i):
        """CLO docs: segment endpoints (curve points excluded), mm from the bbox top-left, Y down, [x, y] rows."""
        points = self.patterns[i]["points"]
        x0, y_top = min(p[0] for p in points), max(p[1] for p in points)
        return [[x - x0, y_top - y] for x, y, *rest in points if not rest or rest[0] == 0]

    def internal_points(self, i, k):
        """CLO docs: 0-based internal-shape list index, pseudo-bounding-box frame (Y down), [x, y] rows."""
        shapes = self.shapes.get(i, [])
        if not 0 <= k < len(shapes):
            return []
        ox, oy = self.pseudo_frame(i)
        return [[x - ox, oy - y] for x, y, *rest in shapes[k][0]]

    def baseline_points(self, i, k):
        """CLO docs: 0-based baseline list index, pseudo-bounding-box frame (Y down); a punch mark is one [x, y]."""
        rows = self.baselines.get(i, [])
        if not 0 <= k < len(rows):
            return []
        ox, oy = self.pseudo_frame(i)
        return [[x - ox, oy - y] for x, y, *rest in rows[k]]

    def trace_baseline(self, i, k):
        """CLO docs: k = baseline list index or -1 (all); punch marks are skipped / return false."""
        self.calls.append(("trace", i, k))
        rows = self.baselines.get(i, [])
        picked = [b for b in rows if len(b) >= 2] if k == -1 else ([rows[k]] if 0 <= k < len(rows) and len(rows[k]) >= 2 else [])
        for baseline in picked:
            self.shapes.setdefault(i, []).append((list(baseline), False))
        return bool(picked)

    def cut(self, i, k, cut_and_sew):
        """CLO docs: k = internal-shape list index or -1; false when the shape does not exist."""
        self.calls.append(("cut", i, k, cut_and_sew))
        shapes = self.shapes.get(i, [])
        if not shapes or not (k == -1 or 0 <= k < len(shapes)):
            return False
        created = self.copy_pattern(i, "_cut")
        if cut_and_sew:
            self.seams.append((i, 0, created, 0, True, False))
        return True

    def activate_all(self, activate, include_sewing):
        """CLO docs: true when at least one pattern changed state; false when nothing changed or no garment."""
        self.calls.append(("activate_all", activate, include_sewing))
        changed = [n for n in range(len(self.patterns)) if self.active.get(n, True) != activate]
        for n in changed:
            self.active[n] = activate
        return bool(changed)

    def select(self, match, keep):
        """CLO docs: the boolean is keepPreviousSelection (false clears the previous selection)."""
        for n, pattern in enumerate(self.patterns):
            if match(n, pattern):
                pattern["selected"] = True
            elif not keep:
                pattern["selected"] = False

    def auto_hang(self, garment, hanger, kind, options):
        """CLO docs: garment .zprj/.zpac, hanger .obj/.avt, kind 0 = top / 1 = bottom; the garment is loaded."""
        self.calls.append(("auto_hang", garment, hanger, kind, getattr(options, "scale", None)))
        if Path(garment).suffix not in (".zprj", ".zpac") or Path(hanger).suffix not in (".obj", ".avt") or kind not in (0, 1):
            return False
        self.create([(0.0, 0.0, 0), (80.0, 0.0, 0), (80.0, 80.0, 0)])
        return True

    def components(self, index, types):
        unknown = [t for t in types if t not in ("button", "buttonhole", "graphic", "print", "zipper", "trim")]
        if unknown:
            return json.dumps({"status": "error", "message": "Unknown component type '%s'" % unknown[0]})
        rows = range(len(self.patterns)) if index == -1 else [index]
        return json.dumps({"status": "success", "patterns": [{"patternIndex": i, "components": []} for i in rows]})

    def seam_groups(self, attachments, components):
        parent = list(range(len(self.patterns)))

        def find(i):
            while parent[i] != i:
                i = parent[i]
            return i
        for seam in self.seams:
            parent[find(seam[0])] = find(seam[2])
        groups = {}
        for i in range(len(self.patterns)):
            groups.setdefault(find(i), []).append(i)
        rows = [{"groupIndex": n, "patternIndices": members, "patternNames": [self.patterns[i]["name"] for i in members]} for n, members in enumerate(groups.values())]
        return json.dumps({"groupCount": len(rows), "groups": rows})

    def set_tolerance(self, kind, low, high):
        if low > high:
            return False
        if "tolerance" not in self.ignore:
            self.tolerance[kind] = [low, high]
        return True

    def intersections(self, lines):
        found = []
        for i, a in enumerate(lines):
            for b in lines[i + 1:]:
                point = intersect((a.start.x, a.start.y), (a.end.x, a.end.y), (b.start.x, b.start.y), (b.end.x, b.end.y))
                if point:
                    found.append(SimpleNamespace(coordinate=SimpleNamespace(x=point[0], y=point[1]), lineANumber=a.lineNumber, lineBNumber=b.lineNumber))
        return SimpleNamespace(name="", lines=list(lines), intersections=found)

    def delete_line(self, i, line):
        if "delete" in self.ignore:
            return
        points = self.patterns[i]["points"]
        points.pop((line + 1) % len(points))

    def delete_point(self, i, point):
        if "delete" in self.ignore:
            return
        self.patterns[i]["points"].pop(point)

    def merge(self, a, b):
        """CLO docs: false unless exactly one sewing group connects exactly these two patterns."""
        self.calls.append(("merge", a, b))
        if len([s for s in self.seams if {s[0], s[2]} == {a, b}]) != 1:
            return False
        self.patterns.pop(b)
        self.seams = [s for s in self.seams if b not in (s[0], s[2])]
        return True

    def unfold(self, i, line, flag):
        self.calls.append(("unfold", i, line, flag))
        x0 = self.min_corner(i)[0]
        self.patterns[i]["points"] = [(x0 + 2 * (x - x0), y, *rest) for x, y, *rest in self.patterns[i]["points"]]
        return True

    def copy_pos(self, i, x, y):
        corner = self.min_corner(i)
        self.copy_pattern(i, "_copy", (x - corner[0], y - corner[1]))
        return len(self.patterns) + 3  # live 149: indices can count trims (full object list)

    def instance(self, i):
        created = self.copy_pattern(i, "_instance")
        self.patterns[i].setdefault("links", []).append(created)
        self.patterns[created]["links"] = [i]

    def partial_seam(self, *args):
        self.calls.append(("partial", len(args), args))
        if self.seam_result is not None:
            return self.seam_result
        if len(args) == 10:
            a, la, sa, ea, da, b, lb, sb, eb, db = args
        elif len(args) == 11:
            a, la, sa, ea, da, b, cb, lb, sb, eb, db = args
        else:
            a, ca, la, sa, ea, da, b, cb, lb, sb, eb, db = args
        self.seams.append((a, la, b, lb, da, db))
        self.partial[len(self.seams) - 1] = (sa, ea, da, sb, eb, db)
        return 0

    def export_json(self, path):
        result = super().export_json(path)
        document = json.loads(Path(path).read_text())
        for index, (sa, ea, da, sb, eb, db) in self.partial.items():
            document["SeamLinePairGroupList"][index] = {"PairList": [{"First": {"LengthParam": {"fStart": sa, "fEnd": ea}, "Direction": da},
                                                                      "Second": {"LengthParam": {"fStart": sb, "fEnd": eb}, "Direction": db}}]}
        Path(path).write_text(json.dumps(document))
        return result

    def move_uv_one(self, i, tx, ty, ox, oy, rotation, scale, padding):
        """CLO docs: {"status","results":[{"patternIndex","ok","fromTile","toTile","bbox"}],"message"}."""
        self.calls.append(("move_uv_one", i, tx, ty, ox, oy, rotation, scale, padding))
        if not self.uv_dummies:
            return json.dumps({"status": "failed", "results": [], "message": "No UV dummies for pattern"})
        source = self.uv.get(i, (0, 0))
        if "uv" not in self.ignore:
            self.uv[i] = (tx, ty)
        return json.dumps({"status": "success", "message": "", "results": [{"patternIndex": i, "ok": True, "fromTile": {"x": source[0], "y": source[1]},
                                                                            "toTile": {"x": tx, "y": ty}, "bbox": {}}]})


class PatternToolsCase(construction.ConstructionCase):
    def setUp(self):
        super().setUp()
        self.fake = PatternToolsNative()

    def fails(self, command, code=None, status="failed"):
        response = self.dispatch(command)
        self.assertEqual(response["status"], status, response.get("error"))
        if code:
            self.assertEqual(response["error"]["code"], code, response["error"])
        return response


class InspectTests(PatternToolsCase):
    @extended.base.host_stubs()  # contract on a host whose binding works; MD 2026.1.219 stubs it (tests/test_host_stubs.py)
    def test_pattern_detail_probes_child_space_and_identifies_frames(self):
        self.ok(self.polygon("Offset", 300))
        self.ok({"kind": "internal_line.create", "pattern_index": 0, "mode": "points", "closed": True,
                 "points": [{"x": 320, "y": 20}, {"x": 380, "y": 20}, {"x": 380, "y": 60}, {"x": 320, "y": 60}]})
        response = self.ok({"kind": "pattern.inspect", "action": "pattern", "pattern_index": 0})
        result = response["result"]
        # Documented 0-based internal-shape list index (not the m_children index).
        self.assertEqual(result["internal_shapes"][0]["native_index"], 0)
        self.assertEqual(result["internal_shape_probe"]["indices_probed"], 4)
        # Documented outline frame: mm from the bbox top-left, Y down.
        self.assertEqual(result["outline_points"][0], [0.0, 200.0])
        self.assertEqual(result["frames"]["tests"], {"outline": "bbox_top_left", "internal_shapes": "pseudo_bounding_box"})
        self.assertEqual(result["frames"]["outline_points_abs"][0], [300.0, 0.0])
        self.assertEqual(result["internal_shapes"][0]["points_abs"][0], [320.0, 20.0])
        self.assertEqual(result["position_2d"], [300.0, 0.0])
        self.assertEqual(response["verification"]["level"], "observed")

    def test_on_body_documented_sections_and_empty_linked_lists(self):
        self.two_patterns()
        on_body = self.ok({"kind": "pattern.inspect", "action": "on_body"})
        self.assertEqual(on_body["result"]["summary"]["upper_body_count"], 2)
        self.assertEqual(on_body["result"]["summary"]["unlisted_indices"], [])
        self.assertIn("documented_sections_parsed", on_body["verification"]["checks"])
        overview = self.ok({"kind": "pattern.inspect", "action": "overview"})["result"]
        self.assertTrue(overview["linked_pattern_lists"]["empty"])
        self.assertTrue(overview["pattern_size_matches_count"])
        self.fails({"kind": "pattern.inspect", "action": "settings", "snapshot_mode": 2})

    def test_overview_lookup_components_and_seam_groups(self):
        self.two_patterns()
        self.ok(self.polygon("C", 600))
        self.ok({"kind": "sewing.create", "pattern_a": 0, "line_a": 1, "pattern_b": 1, "line_b": 3})
        self.fake.patterns[1]["selected"] = True
        overview = self.ok({"kind": "pattern.inspect", "action": "overview"})["result"]
        self.assertEqual(overview["selected_patterns"], ["B"])
        self.assertEqual(overview["patterns"][1]["selected"], True)
        self.assertEqual(overview["pattern_size"], 3)
        lookup = self.ok({"kind": "pattern.inspect", "action": "lookup", "pattern_name": "B", "seam_group_name": "Seam 0"})
        self.assertEqual(lookup["verification"]["level"], "verified")
        self.assertEqual(lookup["result"]["pattern"]["native_index"], 1)
        groups = self.ok({"kind": "pattern.inspect", "action": "seam_groups"})["result"]
        self.assertEqual(groups["native"]["groupCount"], 2)
        self.assertEqual(groups["partition_check"]["missing"], [])
        components = self.ok({"kind": "pattern.inspect", "action": "components", "pattern_index": 0, "component_types": ["button"]})["result"]
        self.assertEqual(components["components"]["patterns"][0]["patternIndex"], 0)

    def test_native_error_foreign_fields_and_missing_selectors_fail(self):
        self.ok(self.polygon())
        self.fake.modules["pattern_api"].GetPatternComponents = lambda index, types: json.dumps({"status": "error", "message": "editor"})
        self.fails({"kind": "pattern.inspect", "action": "components"}, "native_error")
        for command in ({"kind": "pattern.inspect", "action": "overview", "pattern_index": 0},
                        {"kind": "pattern.inspect", "action": "pattern"},
                        {"kind": "pattern.inspect", "action": "lookup"},
                        {"kind": "pattern.inspect", "action": "components", "component_types": ["rivet"]},
                        {"kind": "pattern.inspect", "action": "pattern", "pattern_index": 5}):
            self.fails(command)

    def test_intersections_compared_with_offline_segments(self):
        lines = [{"x1": 0, "y1": 0, "x2": 10, "y2": 10}, {"x1": 0, "y1": 10, "x2": 10, "y2": 0}, {"x1": 20, "y1": 0, "x2": 20, "y2": 5}]
        response = self.ok({"kind": "pattern.inspect", "action": "intersections", "lines": lines})
        self.assertEqual(response["verification"]["level"], "verified")
        self.assertEqual(response["result"]["native_intersections"][0]["xy"], [5.0, 5.0])
        self.fake.modules["utility_api"].GetIntersectionPoints = lambda native: SimpleNamespace(name="", lines=native, intersections=[])
        differing = self.ok({"kind": "pattern.inspect", "action": "intersections", "lines": lines})
        self.assertEqual(differing["verification"]["level"], "observed")
        self.assertFalse(differing["result"]["agrees_with_offline_segments"])

    def test_settings_reads_tolerance_blending_pins_and_snapshot_options(self):
        result = self.ok({"kind": "pattern.inspect", "action": "settings"})["result"]
        self.assertEqual(result["hi_res_tolerance"]["particle_distance"]["range_mm"], [5.0, 20.0])
        self.assertEqual(result["snapshot_options"]["line"]["BaselineType"], {"enum": "DefualtLine", "value": 0})
        self.assertEqual(result["pin_count"], 0)


class EditTests(PatternToolsCase):
    def test_delete_point_verified_and_guarded(self):
        self.ok(self.polygon())
        self.fake.patterns[0]["points"].insert(1, (50.0, 0.0, 0))
        response = self.ok({"kind": "pattern.edit", "action": "delete_point", "pattern_index": 0, "point_index": 1})
        self.assertEqual(response["verification"]["level"], "verified")
        self.assertEqual(response["result"]["point_count_after"], 4)
        self.fake.ignore.add("delete")
        self.fake.patterns[0]["points"].insert(1, (50.0, 0.0, 0))
        self.fails({"kind": "pattern.edit", "action": "delete_point", "pattern_index": 0, "point_index": 1}, "verification_failed", "partial")
        self.fake.ignore.clear()
        self.fake.patterns[0]["points"] = [(0.0, 0.0, 0), (100.0, 0.0, 0), (100.0, 100.0, 0)]
        self.fails({"kind": "pattern.edit", "action": "delete_point", "pattern_index": 0, "point_index": 1}, "precondition_failed")
        self.fails({"kind": "pattern.edit", "action": "delete_point", "pattern_index": 0, "point_index": 9}, "object_not_found")

    @extended.base.host_stubs()  # contract on a host whose binding works; MD 2026.1.219 stubs it (tests/test_host_stubs.py)
    def test_delete_line_and_shape_conversions_count_based(self):
        self.ok(self.polygon())
        self.fake.patterns[0]["points"].insert(1, (50.0, 0.0, 0))
        line = self.ok({"kind": "pattern.edit", "action": "delete_line", "pattern_index": 0, "line_index": 0, "recovery_path": "artifacts/r-line.zprj"})
        self.assertEqual(line["verification"]["level"], "verified")
        self.assertTrue((self.root / "artifacts/r-line.zprj").is_file())
        self.ok({"kind": "internal_line.create", "pattern_index": 0, "mode": "points", "points": [{"x": 10, "y": 10}, {"x": 60, "y": 10}]})
        to_base = self.ok({"kind": "pattern.edit", "action": "to_base_line", "pattern_index": 0, "shape_index": 0})
        self.assertEqual(to_base["result"]["after"]["internal_shape_count"], 0)
        traced = self.ok({"kind": "pattern.edit", "action": "trace_baseline", "pattern_index": 0, "shape_index": 0})
        self.assertEqual(traced["result"]["after"]["internal_shape_count"], 1)
        back = self.ok({"kind": "pattern.edit", "action": "to_internal_line", "pattern_index": 0, "shape_index": 0})
        self.assertEqual(back["result"]["after"]["internal_shape_count"], 2)
        self.fails({"kind": "pattern.edit", "action": "to_base_line", "pattern_index": 0, "shape_index": -1}, "invalid_arguments")

    @extended.base.host_stubs()  # contract on a host whose binding works; MD 2026.1.219 stubs it (tests/test_host_stubs.py)
    def test_trace_baseline_uses_baseline_list_index_and_refuses_punch_marks(self):
        self.ok(self.polygon())
        self.fake.baselines[0] = [[(10.0, 10.0, 0), (60.0, 10.0, 0)], [(20.0, 20.0, 0)], [(10.0, 50.0, 0), (60.0, 50.0, 0)]]
        traced = self.ok({"kind": "pattern.edit", "action": "trace_baseline", "pattern_index": 0, "shape_index": 2})
        self.assertEqual((traced["result"]["internal_shapes_added"], traced["verification"]["level"]), (1, "verified"))
        self.assertEqual(self.calls("trace")[-1][1:], (0, 2))
        before = len(self.calls("trace"))
        # A punch mark (one point) returns false and MD shows a modal on trace failure: refused before the call.
        self.fails({"kind": "pattern.edit", "action": "trace_baseline", "pattern_index": 0, "shape_index": 1}, "precondition_failed")
        self.fails({"kind": "pattern.edit", "action": "trace_baseline", "pattern_index": 0, "shape_index": 7}, "object_not_found")
        self.assertEqual(len(self.calls("trace")), before)
        every = self.ok({"kind": "pattern.edit", "action": "trace_baseline", "pattern_index": 0, "shape_index": -1})
        self.assertEqual(every["result"]["internal_shapes_added"], 2)
        self.fake.modules["pattern_api"].TraceBaselineAsInternalShape = lambda i, k: False
        self.fails({"kind": "pattern.edit", "action": "trace_baseline", "pattern_index": 0, "shape_index": 0}, "verification_failed", "partial")

    @extended.base.host_stubs()  # contract on a host whose binding works; MD 2026.1.219 stubs it (tests/test_host_stubs.py)
    def test_cut_and_merge_require_recovery_and_report_patterns(self):
        self.two_patterns()
        self.fails({"kind": "pattern.edit", "action": "cut", "pattern_index": 0, "shape_index": 0}, "invalid_arguments")
        # Documented: the index is the internal-shape list index; a missing shape is refused before the native call.
        self.fails({"kind": "pattern.edit", "action": "cut", "pattern_index": 0, "shape_index": 0, "recovery_path": "artifacts/r-cut0.zprj"}, "object_not_found")
        self.assertEqual(self.calls("cut"), [])
        self.ok({"kind": "internal_line.create", "pattern_index": 0, "mode": "points", "points": [{"x": 50, "y": 0}, {"x": 50, "y": 200}]})
        cut = self.ok({"kind": "pattern.edit", "action": "cut", "pattern_index": 0, "shape_index": 0, "flag": True, "recovery_path": "artifacts/r-cut.zprj"})
        self.assertEqual([p["name"] for p in cut["result"]["patterns_after"]], ["A", "B", "A_cut"])
        self.assertEqual(self.calls("cut")[0][1:], (0, 0, True))
        self.assertIn("sewing_count_increase", cut["verification"]["checks"])
        self.fails({"kind": "pattern.edit", "action": "merge", "pattern_index": 0, "other_pattern_index": 1, "recovery_path": "artifacts/r-m0.zprj"}, "precondition_failed")
        self.assertFalse((self.root / "artifacts/r-m0.zprj").exists())
        self.ok({"kind": "sewing.create", "pattern_a": 0, "line_a": 1, "pattern_b": 1, "line_b": 3})
        merged = self.ok({"kind": "pattern.edit", "action": "merge", "pattern_index": 0, "other_pattern_index": 1, "recovery_path": "artifacts/r-m1.zprj"})
        self.assertEqual(merged["result"]["pattern_count_after"], 2)
        self.assertEqual(merged["result"]["base_pattern_name"], "A")
        self.assertEqual(merged["verification"]["level"], "verified")

    @extended.base.host_stubs()  # contract on a host whose binding works; MD 2026.1.219 stubs it (tests/test_host_stubs.py)
    def test_merge_refuses_ambiguous_sewing_before_native_call(self):
        self.two_patterns()
        self.ok({"kind": "sewing.create", "pattern_a": 0, "line_a": 1, "pattern_b": 1, "line_b": 3})
        self.ok({"kind": "sewing.create", "pattern_a": 0, "line_a": 2, "pattern_b": 1, "line_b": 0})
        self.fails({"kind": "pattern.edit", "action": "merge", "pattern_index": 0, "other_pattern_index": 1, "recovery_path": "artifacts/r-m2.zprj"}, "precondition_failed")
        self.assertEqual(self.calls("merge"), [])

    def test_unfold_distribute_flip(self):
        self.ok(self.polygon("Half"))
        unfold = self.ok({"kind": "pattern.edit", "action": "unfold", "pattern_name": "Half", "line_index": 1, "flag": True})
        self.assertEqual(unfold["result"]["area_ratio"], 2.0)
        self.assertEqual(unfold["verification"]["level"], "verified")
        self.fails({"kind": "pattern.edit", "action": "unfold", "pattern_index": 0, "pattern_name": "Half", "line_index": 1}, "invalid_arguments")
        distributed = self.ok({"kind": "pattern.edit", "action": "distribute_lines", "pattern_index": 0, "line_indices": [0, 2], "count": 3})
        self.assertEqual(distributed["result"]["internal_shapes_added"], 3)
        self.assertEqual(self.calls("distribute")[0][3:], (3, False, False, False))
        self.fails({"kind": "pattern.edit", "action": "distribute_lines", "pattern_index": 0, "line_indices": [1, 1], "count": 3}, "invalid_arguments")
        flipped = self.ok({"kind": "pattern.edit", "action": "flip_normal", "indices": [0]})
        self.assertEqual(flipped["verification"]["level"], "observed")
        self.fake.modules["pattern_api"].FlipPatternNormal = lambda indices: False
        self.fails({"kind": "pattern.edit", "action": "flip_normal", "indices": [0]}, "verification_failed", "partial")

    def test_positions_copies_instances(self):
        self.ok(self.polygon("P"))
        moved = self.ok({"kind": "pattern.edit", "action": "move", "pattern_index": 0, "x_mm": 15, "y_mm": -5})
        self.assertEqual(moved["result"]["position_after"], [15.0, -5.0])
        placed = self.ok({"kind": "pattern.edit", "action": "set_position", "pattern_index": 0, "x_mm": 500, "y_mm": 40})
        self.assertEqual(placed["verification"]["level"], "verified")
        copied = self.ok({"kind": "pattern.edit", "action": "copy_to", "pattern_index": 0, "x_mm": 900, "y_mm": 0})
        self.assertEqual((copied["result"]["new_index"], copied["result"]["native_returned"]), (1, 5))
        self.assertEqual(copied["verification"]["level"], "verified")
        clone = self.ok({"kind": "pattern.edit", "action": "layer_clone", "pattern_index": 0, "x_mm": 10, "y_mm": 10})
        self.assertTrue(clone["result"]["position_matches"])
        instance = self.ok({"kind": "pattern.edit", "action": "instance", "pattern_index": 0})
        self.assertEqual(instance["verification"]["level"], "verified")
        sym = self.ok({"kind": "pattern.edit", "action": "symmetry", "pattern_name": "P", "with_sewing": False})
        self.assertEqual(self.calls("symmetry_name")[0][1:], ("P", False))
        self.assertEqual(sym["result"]["pattern_count_after"], 5)
        self.fake.ignore.add("move")
        self.fails({"kind": "pattern.edit", "action": "move", "pattern_index": 0, "x_mm": 1, "y_mm": 1}, "verification_failed", "partial")
        self.fails({"kind": "pattern.edit", "action": "move", "pattern_index": 0, "x_mm": 1}, "invalid_arguments")
        self.fails({"kind": "pattern.edit", "action": "symmetry", "pattern_name": "missing"}, "object_not_found")

    @extended.base.host_stubs()  # contract on a host whose binding works; MD 2026.1.219 stubs it (tests/test_host_stubs.py)
    def test_create_base_shape_readback_and_prevalidation(self):
        self.ok(self.polygon())
        response = self.ok({"kind": "pattern.edit", "action": "create_base_shape", "pattern_index": 0,
                            "points": [{"x": 10, "y": 10}, {"x": 90, "y": 150}]})
        # The native return is an m_children index (2 here); the new baseline is found in the list instead.
        self.assertEqual((response["result"]["native_returned"], response["result"]["baseline_list_index"]), (2, 0))
        self.assertEqual(response["result"]["readback_frame_match"], "pseudo_bounding_box")
        self.assertEqual(response["verification"]["level"], "verified")
        self.fails({"kind": "pattern.edit", "action": "create_base_shape", "pattern_index": 0, "points": [{"x": 10, "y": 10}, {"x": 400, "y": 10}]}, "invalid_geometry")


class PropsTests(PatternToolsCase):
    def test_piece_properties_and_selection_verified(self):
        self.two_patterns()
        for command, key in (({"kind": "pattern.props", "action": "category", "indices": [0, 1], "category": 3}, "category"),
                             ({"kind": "pattern.props", "action": "classification", "index": 1, "classification": "Sleeve"}, "classification"),
                             ({"kind": "pattern.props", "action": "archive", "all_patterns": True, "archived": True}, None),
                             ({"kind": "pattern.props", "action": "piece_fabric_index", "index": 0, "fabric_index": 0}, None),
                             ({"kind": "pattern.props", "action": "select", "pattern_name": "B", "selected": True}, None)):
            response = self.ok(command)
            self.assertEqual(response["verification"]["level"], "verified", command)
        self.assertEqual(self.fake.patterns[1]["category"], 3)
        self.assertTrue(self.fake.patterns[1]["selected"])
        self.fake.ignore.add("category")
        self.fails({"kind": "pattern.props", "action": "category", "index": 0, "category": 7}, "verification_failed", "partial")
        self.fails({"kind": "pattern.props", "action": "piece_fabric_index", "index": 0, "fabric_index": 9}, "object_not_found")
        self.fails({"kind": "pattern.props", "action": "select", "index": 0, "pattern_name": "B", "selected": True}, "invalid_arguments")
        self.fails({"kind": "pattern.props", "action": "archive", "archived": True}, "invalid_arguments")

    def test_hi_res_tolerance_blending_and_activation(self):
        response = self.ok({"kind": "pattern.props", "action": "hi_res_tolerance", "tolerance_type": "collision_thickness", "range_mm": [0.5, 2.5]})
        self.assertEqual(response["verification"]["level"], "verified")
        self.assertEqual(self.fake.tolerance[1], [0.5, 2.5])
        self.fails({"kind": "pattern.props", "action": "hi_res_tolerance", "tolerance_type": "skin_offset", "range_mm": [5, 1]}, "invalid_arguments")
        self.fake.ignore.add("tolerance")
        self.fails({"kind": "pattern.props", "action": "hi_res_tolerance", "tolerance_type": "skin_offset", "range_mm": [1, 5]}, "verification_failed", "partial")
        self.assertEqual(self.ok({"kind": "pattern.props", "action": "normal_blending", "method": 2})["verification"]["level"], "verified")

    @extended.base.host_stubs()  # contract on a host whose binding works; MD 2026.1.219 stubs it (tests/test_host_stubs.py)
    def test_activate_all_models_both_directions_and_documented_false(self):
        self.fails({"kind": "pattern.props", "action": "activate_all", "activate": True}, "precondition_failed")
        self.two_patterns()
        # Documented: false = nothing changed (already active). Reported, not raised.
        already = self.ok({"kind": "pattern.props", "action": "activate_all", "activate": True})
        self.assertEqual((already["result"]["native_returned"], already["result"]["state_changed"]), (False, False))
        self.assertIn("native_returned_false_documented_no_change", already["verification"]["checks"])
        off = self.ok({"kind": "pattern.props", "action": "activate_all", "activate": False, "include_sewing": True})
        self.assertTrue(off["result"]["state_changed"])
        self.assertEqual(self.calls("activate_all")[-1][1:], (False, True))
        self.assertFalse(self.ok({"kind": "pattern.props", "action": "activate_all", "activate": False})["result"]["state_changed"])
        self.assertTrue(self.ok({"kind": "pattern.props", "action": "activate_all", "activate": True})["result"]["state_changed"])
        self.fails({"kind": "pattern.props", "action": "activate_all", "activate": True, "flag": True}, "invalid_arguments")
        self.fake.modules["pattern_api"].ActivateAllPatterns = lambda a, b: None
        self.fails({"kind": "pattern.props", "action": "activate_all", "activate": True}, "verification_failed", "partial")

    def test_select_boolean_is_keep_previous_selection(self):
        self.ok(self.polygon("A"))
        self.ok(self.polygon("B", 300))
        self.ok(self.polygon("C", 600))
        self.fake.patterns[2]["selected"] = True
        replaced = self.ok({"kind": "pattern.props", "action": "select", "indices": [0, 1]})
        self.assertEqual([p.get("selected") for p in self.fake.patterns], [True, True, False])
        self.assertEqual(replaced["verification"]["level"], "verified")
        self.fake.patterns[2]["selected"] = True
        kept = self.ok({"kind": "pattern.props", "action": "select", "index": 0, "keep_previous_selection": True})
        self.assertEqual([p.get("selected") for p in self.fake.patterns], [True, True, True])
        self.assertEqual(kept["result"]["other_patterns_matched"], 2)
        self.ok({"kind": "pattern.props", "action": "select", "pattern_name": "C", "selected": True})
        self.assertEqual([p.get("selected") for p in self.fake.patterns], [False, False, True])
        self.fails({"kind": "pattern.props", "action": "select", "index": 0, "selected": False}, "invalid_arguments")
        self.fake.modules["pattern_api"].SelectPatternViaIndex = lambda i, keep: None
        self.fails({"kind": "pattern.props", "action": "select", "index": 0}, "verification_failed", "partial")


class FilesTests(PatternToolsCase):
    def test_cpx_export_convert_import(self):
        self.ok(self.polygon())
        exported = self.ok({"kind": "pattern.files", "action": "export_cpx", "path": "artifacts/cpx/a.cpx"})
        self.assertTrue((self.root / "artifacts/cpx/a.cpx").is_file())
        self.assertEqual(exported["result"]["magic_hex"][:8], "43505800")
        self.ok({"kind": "pattern.json.export", "path": "artifacts/p.json"})
        converted = self.ok({"kind": "pattern.files", "action": "convert_json_to_cpx", "source_path": "artifacts/p.json", "path": "artifacts/p.cpx"})
        self.assertEqual(converted["result"]["artifacts"][0]["path"], str((self.root / "artifacts/p.cpx").resolve()))
        (self.root / "artifacts/other.json").write_text(json.dumps({"x": 1}))
        self.fails({"kind": "pattern.files", "action": "convert_json_to_cpx", "source_path": "artifacts/other.json", "path": "artifacts/o.cpx"}, "invalid_pattern_json")
        self.fails({"kind": "pattern.files", "action": "export_cpx", "path": "a.cpx"}, "unsafe_path")
        imported = self.ok({"kind": "pattern.files", "action": "import_cpx", "path": "artifacts/cpx/a.cpx", "recovery_path": "artifacts/r-cpx.zprj"})
        self.assertEqual(len(imported["result"]["patterns_after"]), 2)
        self.fake.modules["pattern_api"].ImportPatternCPX = lambda path: True
        self.fails({"kind": "pattern.files", "action": "import_cpx", "path": "artifacts/cpx/a.cpx", "recovery_path": "artifacts/r-cpx2.zprj"}, "verification_failed", "partial")

    def test_snapshot_2d_and_options(self):
        self.ok(self.polygon())
        shot = self.ok({"kind": "pattern.files", "action": "snapshot_2d", "path": "artifacts/shots/pattern.png", "snapshot_mode": 0})
        self.assertEqual(shot["result"]["artifacts"][0]["image"], "png")
        self.assertEqual(shot["result"]["artifacts"][0]["width"], 800)
        self.assertEqual(shot["result"]["snapshot_mode_meaning"], "2D pattern window (simulation mode)")
        # Documented modes are 0 (pattern window) and 1 (print layout) only.
        self.fails({"kind": "pattern.files", "action": "snapshot_2d", "path": "artifacts/shots/p2.png", "snapshot_mode": 3})
        options = self.ok({"kind": "pattern.files", "action": "snapshot_options", "option_group": "line",
                           "values": [{"field": "ShowBaseline", "bool": False}, {"field": "BaselineType", "text": "DashedLine"}, {"field": "BaselineColor", "number": 255}]})
        self.assertEqual(options["verification"]["level"], "verified")
        self.assertEqual(self.fake.snapshot[("line", 0)].BaselineType, SnapEnum.DashedLine)
        for values, code in (([{"field": "ShowBaseline", "number": 1}], "invalid_arguments"), ([{"field": "Nope", "bool": True}], "invalid_arguments"),
                             ([{"field": "BaselineType", "text": "Zigzag"}], "invalid_arguments"), ([{"field": "ShowBaseline"}], "invalid_arguments"),
                             ([{"field": "ShowBaseline", "bool": True}, {"field": "ShowBaseline", "bool": False}], "invalid_arguments")):
            self.fails({"kind": "pattern.files", "action": "snapshot_options", "option_group": "line", "values": values}, code)
        self.fake.ignore.add("snapshot")
        self.fails({"kind": "pattern.files", "action": "snapshot_options", "option_group": "image", "values": [{"field": "FabricTextureOpacity", "number": 50}]},
                   "verification_failed", "partial")


class PartialSewingTests(PatternToolsCase):
    def test_outline_partial_seam_verified_with_json_length_params(self):
        self.two_patterns()
        response = self.ok({"kind": "sewing.create_partial", "pattern_a": 0, "line_a": 1, "start_a": 0.25, "end_a": 0.75,
                            "pattern_b": 1, "line_b": 3, "start_b": 0.25, "end_b": 0.75, "direction_b": False})
        result = response["result"]
        self.assertEqual((result["overload"], result["native_result_name"], result["group_index"]), (1, "SEAMLINE_PAIR_SUCCESS", 0))
        self.assertEqual(self.calls("partial")[0][2], (0, 1, 0.25, 0.75, True, 1, 3, 0.25, 0.75, False))
        self.assertTrue(result["pattern_json"]["ratios_match_line_fractions"])
        self.assertIn("native_result_success", response["verification"]["checks"])

    def test_inner_shape_overloads_and_swap(self):
        self.two_patterns()
        self.ok({"kind": "internal_line.create", "pattern_index": 1, "mode": "points", "points": [{"x": 310, "y": 20}, {"x": 360, "y": 20}]})
        swapped = self.ok({"kind": "sewing.create_partial", "pattern_a": 1, "child_a": 0, "line_a": 0, "start_a": 0, "end_a": 1,
                           "pattern_b": 0, "line_b": 1, "start_b": 0.1, "end_b": 0.4, "verify_with_pattern_json": False})
        self.assertEqual(swapped["result"]["overload"], 2)
        self.assertEqual(self.calls("partial")[-1][2], (0, 1, 0.1, 0.4, True, 1, 0, 0, 0.0, 1.0, True))
        self.ok({"kind": "internal_line.create", "pattern_index": 0, "mode": "points", "points": [{"x": 10, "y": 20}, {"x": 60, "y": 20}]})
        both = self.ok({"kind": "sewing.create_partial", "pattern_a": 0, "child_a": 0, "line_a": 0, "start_a": 0, "end_a": 0.5,
                        "pattern_b": 1, "child_b": 0, "line_b": 0, "start_b": 0.5, "end_b": 1})
        self.assertEqual(both["result"]["overload"], 3)

    def test_error_codes_and_prevalidation(self):
        self.two_patterns()
        self.fake.seam_result = 5
        response = self.fails({"kind": "sewing.create_partial", "pattern_a": 0, "line_a": 1, "start_a": 0.2, "end_a": 0.8,
                               "pattern_b": 1, "line_b": 3, "start_b": 0.2, "end_b": 0.8}, "verification_failed", "partial")
        self.assertEqual(response["error"]["details"]["native_result_name"], "SEAMLINE_PAIR_ERROR_RATIO_OUT_OF_RANGE")
        before = len(self.calls("partial"))
        for command in ({"kind": "sewing.create_partial", "pattern_a": 0, "line_a": 1, "start_a": 0.8, "end_a": 0.2, "pattern_b": 1, "line_b": 3, "start_b": 0, "end_b": 1},
                        {"kind": "sewing.create_partial", "pattern_a": 0, "line_a": 1, "start_a": 0, "end_a": 0.5, "pattern_b": 0, "line_b": 1, "start_b": 0.5, "end_b": 1},
                        {"kind": "sewing.create_partial", "pattern_a": 0, "line_a": 1, "start_a": 0, "end_a": 0.5, "pattern_b": 1, "child_b": 3, "line_b": 0, "start_b": 0, "end_b": 1},
                        {"kind": "sewing.create_partial", "pattern_a": 0, "line_a": 9, "start_a": 0, "end_a": 0.5, "pattern_b": 1, "line_b": 3, "start_b": 0, "end_b": 1}):
            self.fails(command)
        self.assertEqual(len(self.calls("partial")), before)


class UvPlaceTests(PatternToolsCase):
    def test_pattern_tile_verified_and_mismatch_partial(self):
        self.two_patterns()
        response = self.ok({"kind": "uv.place", "action": "pattern", "pattern_index": 1, "tile_x": 2, "tile_y": 1, "padding": 0.01})
        self.assertEqual(response["verification"]["level"], "verified")
        self.assertIn("native_result_to_tile", response["verification"]["checks"])
        self.assertEqual(self.calls("move_uv_one")[0][1:], (1, 2, 1, 0.0, 0.0, False, 1.0, 0.01))
        self.fake.ignore.add("uv")
        self.fails({"kind": "uv.place", "action": "pattern", "pattern_index": 0, "tile_x": 3, "tile_y": 0}, "verification_failed", "partial")
        self.fails({"kind": "uv.place", "action": "pattern", "pattern_index": 0, "tile_x": 3, "tile_y": 0, "component_types": ["button"]}, "invalid_arguments")

    def test_tile_comes_from_the_bbox_centre_not_the_rounded_corner(self):
        # Live MD 2026.1.219: a piece placed exactly into tile (1, 0) reported tile (1, -1) because its bbox started at y = -3e-05.
        self.two_patterns()
        self.fake.modules["pattern_api"].GetPatternUVSpace = lambda i: json.dumps({"status": "success", "patternIndex": i, "uvSpace": 1,
                                                                                    "tile": {"x": 1, "y": -1}, "bbox": {"x": 1000.00006, "y": -3.0517578125e-05, "width": 358.1, "height": 1000}})
        response = self.ok({"kind": "uv.place", "action": "pattern", "pattern_index": 0, "tile_x": 1, "tile_y": 0})
        tile = response["result"]["checks"]["tile"]
        self.assertEqual((tile["status"], tile["actual"], tile["native_tile"]), ("matched", [1, 0], [1, -1]))

    def test_missing_uv_dummies_is_a_precondition_before_any_write(self):
        self.two_patterns()
        self.fake.uv_dummies = False
        response = self.fails({"kind": "uv.place", "action": "pattern", "pattern_index": 0, "tile_x": 1, "tile_y": 0}, "precondition_failed")
        self.assertIn("md_checkpoint_create", response["error"]["message"])
        self.fails({"kind": "uv.place", "action": "non_fabric", "indices": [0], "tile_x": 0, "tile_y": 1}, "precondition_failed")
        self.assertEqual(self.calls("move_uv_one"), [])
        self.assertEqual(self.calls("non_fabric"), [])
        # Only the write reports it (readback still fine): known progress with the same hint.
        self.fake.uv_dummies = True
        self.fake.modules["pattern_api"].MovePatternToUVSpace = lambda *args: json.dumps({"status": "failed", "message": "No UV dummies for pattern"})
        late = self.fails({"kind": "uv.place", "action": "pattern", "pattern_index": 0, "tile_x": 1, "tile_y": 0}, "verification_failed", "partial")
        self.assertIn("md_checkpoint_create", late["error"]["message"])
        self.fake.modules["pattern_api"].MovePatternToUVSpace = lambda i, *args: json.dumps({"status": "success", "results": [{"patternIndex": i, "ok": False}]})
        self.fails({"kind": "uv.place", "action": "pattern", "pattern_index": 0, "tile_x": 1, "tile_y": 0}, "verification_failed", "partial")

    def test_non_fabric_observed_and_native_error_partial(self):
        self.two_patterns()
        response = self.ok({"kind": "uv.place", "action": "non_fabric", "indices": [0, 1], "tile_x": 0, "tile_y": 1, "component_types": ["button", "zipper"]})
        self.assertEqual(response["verification"]["level"], "observed")
        self.assertTrue(response["result"]["fabric_uv_unchanged"])
        self.assertEqual(self.calls("non_fabric")[0][4], ["button", "zipper"])
        self.fake.non_fabric = {"status": "error", "message": "No non-fabric object UV islands found for the given patterns"}
        self.fails({"kind": "uv.place", "action": "non_fabric", "indices": [0], "tile_x": 0, "tile_y": 1}, "verification_failed", "partial")


class ArrangementToolsTests(PatternToolsCase):
    def test_redrape_align_apf_and_auto_hang(self):
        self.two_patterns()
        self.assertEqual(self.ok({"kind": "arrangement.tools", "action": "redrape"})["verification"]["level"], "observed")
        self.ok({"kind": "arrangement.tools", "action": "align_center"})
        (self.root / "points.apf").write_text("apf")
        apf = self.ok({"kind": "arrangement.tools", "action": "set_apf", "path": "points.apf"})
        self.assertFalse(apf["result"]["patterns_2d_changed"])
        self.fails({"kind": "arrangement.tools", "action": "redrape", "path": "points.apf"}, "invalid_arguments")

    def test_auto_hang_documented_argument_order_and_loaded_garment(self):
        self.two_patterns()
        (self.root / "hanger.obj").write_bytes(b"v 0 0 0\n")
        (self.root / "hanger.avt").write_bytes(b"PK")
        (self.root / "garment.zprj").write_bytes(b"PK")
        self.fails({"kind": "arrangement.tools", "action": "auto_hang", "path": "garment.zprj", "second_path": "hanger.obj"}, "invalid_arguments")
        # Documented order: garment (.zprj/.zpac) first, hanger (.obj/.avt) second; the garment is loaded into the scene.
        hung = self.ok({"kind": "arrangement.tools", "action": "auto_hang", "path": "garment.zprj", "second_path": "hanger.obj",
                        "hang_type": 1, "scale": 10, "recovery_path": "artifacts/r-hang.zprj"})
        self.assertEqual((hung["result"]["hang_type_meaning"], hung["result"]["hanger_import_scale"]), ("bottom hanger", 10.0))
        self.assertTrue(hung["result"]["pattern_list_changed"])
        self.assertEqual(self.calls("auto_hang")[0][3:], (1, 10.0))
        self.fails({"kind": "arrangement.tools", "action": "auto_hang", "path": "hanger.avt", "second_path": "garment.zprj",
                    "recovery_path": "artifacts/r-hang2.zprj"}, "invalid_path")
        self.fails({"kind": "arrangement.tools", "action": "auto_hang", "path": "garment.zprj", "second_path": "hanger.avt", "scale": 10,
                    "recovery_path": "artifacts/r-hang3.zprj"}, "invalid_arguments")
        self.fails({"kind": "arrangement.tools", "action": "auto_hang", "path": "garment.zprj", "second_path": "hanger.avt", "hang_type": 2,
                    "recovery_path": "artifacts/r-hang4.zprj"})

    def test_pins_verified_by_count(self):
        self.fails({"kind": "arrangement.tools", "action": "remove_pin"}, "precondition_failed")
        nothing = self.ok({"kind": "arrangement.tools", "action": "remove_all_pins"})
        self.assertTrue(nothing["result"]["native_call_skipped"])
        added = self.ok({"kind": "arrangement.tools", "action": "add_validation_pins", "values": [0, 0, 100, 100]})
        self.assertEqual((added["result"]["pin_count_after"], added["verification"]["level"]), (4, "verified"))
        self.assertEqual(self.ok({"kind": "arrangement.tools", "action": "remove_pin"})["result"]["pin_count_after"], 3)
        self.assertEqual(self.ok({"kind": "arrangement.tools", "action": "remove_all_pins"})["result"]["pin_count_after"], 0)
        self.fake.ignore.add("pins")
        self.fails({"kind": "arrangement.tools", "action": "add_validation_pins", "values": [0, 0, 1, 1]}, "verification_failed", "partial")
        # Documented only as 'adjust lengths and adjust pin locations': existing pins may be adjusted, not added.
        self.fake.pins = 4
        adjusted = self.ok({"kind": "arrangement.tools", "action": "add_validation_pins", "values": [0, 0, 1, 1]})
        self.assertEqual(adjusted["verification"]["level"], "observed")


if __name__ == "__main__":
    unittest.main()
