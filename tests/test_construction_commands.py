"""P2 construction commands and live-found fixes (edges, graphics, zippers, trims,
frames, outline pre-validation, uuid instability, reload comparison, imports).

The fakes model only documented call/readback contracts and the live MD
2026.1.149 findings named in each test; they prove no host behaviour.
"""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

import test_detail_commands as detail
import test_extended_commands as extended

bridge = extended.bridge
ROOT = Path(__file__).resolve().parents[1]
OB_TYPES = ("OB_TYPE_FABRIC", "OB_TYPE_GRAPHIC", "OB_TYPE_TRIM", "OB_TYPE_BUTTON", "OB_TYPE_BUTTON_HOLE", "OB_TYPE_PUCKERING",
            "OB_TYPE_ZIPPER", "OB_TYPE_POM", "OB_TYPE_GRADING", "OB_TYPE_PATTERN", "OB_TYPE_TOPSTITCH")
EDGE_SETTERS = ("SetPatternPieceElastic", "SetPatternPieceElasticStrength", "SetPatternPieceElasticStrengthRatio", "SetPatternPieceElasticTotalLength",
                "SetPatternPieceElasticSegmentLength", "SetPatternPieceShirring", "SetPatternPieceShirringHeight", "SetPatternPieceShirringInterval",
                "SetPatternPieceShirringExtend", "SetPatternPieceSeamtaping", "SetPatternPieceSametapingWidth")


class ConstructionNative(detail.DetailNative):
    def __init__(self):
        super().__init__()
        t, u, p = self.modules["ApiTypes"], self.modules["utility_api"], self.modules["pattern_api"]
        for i, name in enumerate(OB_TYPES):
            setattr(t, name, i)
        t.ObjRegisterOptions = SimpleNamespace
        for i, name in enumerate(("ZIPPER_OBJECT_SLIDER", "ZIPPER_OBJECT_PULLER", "ZIPPER_OBJECT_SLIDER_PULLER", "ZIPPER_OBJECT_TEETH",
                                  "ZIPPER_OBJECT_TOP_STOPPER", "ZIPPER_OBJECT_BOTTOM_OPEN_STOPPER", "ZIPPER_OBJECT_BOTTOM_CLOSED_STOPPER")):
            setattr(t, name, i)
        for i, name in enumerate(("ZIPPER_SCALE_MM", "ZIPPER_SCALE_CM", "ZIPPER_SCALE_INCH", "ZIPPER_SCALE_FEET", "ZIPPER_SCALE_M",
                                  "ZIPPER_SCALE_8_FEET", "ZIPPER_SCALE_8_6_FEET", "ZIPPER_SCALE_AUTO")):
            setattr(t, name, i)
        self.edges = []
        for setter in EDGE_SETTERS:
            setattr(p, setter, lambda i, line, value, setter=setter: self.edges.append((setter, i, line, value)))
        self.button_styles = [{"ButtonHeadStyleIndex": "0", "ButtonHeadStyleName": "Default Button"}]
        self.buttonhole_styles = ["Default Buttonhole"]
        self.zippers = [{"name": "Zipper 1", "function": 0, "asset": 1, "teeth": 0, "width": 5.0, "weight": 10.0, "tape": 0.5}]
        self.graphics = []
        self.material_json_honours_flag = True
        u.GetObjectBrowserItems = self.browser_items
        u.GetButtonHeadStyleListWithIndex = lambda: json.dumps(self.button_styles)
        u.OpenButtonHeadStyleFileByIndex = self.open_button_style
        u.GetTrimStyleListWithIndex = lambda: json.dumps([])
        p.ExportObjectBrowserMaterialsList = lambda: "Fabrics\n1:Default\nTrims\n1:Default Button\n"
        u.GetMaterialPropertiesAsJson = self.material_json
        # Graphics
        u.GetGraphicStyleCount = lambda: len(self.graphics)
        u.GetGraphicStyleListWithIndex = lambda: json.dumps([{"GraphicStyleIndex": str(i), "GraphicStyleName": g["name"]} for i, g in enumerate(self.graphics)])
        u.GetTotalGraphicItemQuantity = lambda: sum(len(g["placements"]) for g in self.graphics)
        u.AddGraphicStyleFromImageFile = self.add_graphic
        u.AddGraphicStyleToPatternV2 = self.place_graphic
        u.GetGraphicStylePatternPieceIndices = lambda style: sorted(self.graphics[style]["placements"])
        u.GetGraphicStyleName = lambda style: self.graphics[style]["name"]
        u.SetGraphicStyleName = lambda style, name: self.graphics[style].__setitem__("name", name)
        u.GetGraphicStyleColor = lambda style: SimpleNamespace(**dict(zip("RGBA", self.graphics[style]["color"])))
        u.SetGraphicStyleColor = self.set_graphic_color
        u.GetGraphicStyleDimensions = lambda style: SimpleNamespace(width=100.0, height=50.0)
        u.GetGraphicStyleDimensionsOnPattern = lambda colorway, style, pattern: SimpleNamespace(**dict(zip(("width", "height"), self.graphics[style]["placements"][pattern]["dims"])))
        u.SetGraphicStyleDimensionsOnPattern = self.set_graphic_dims
        u.GetGraphicStylePlacementPoints = self.placement_points
        u.SetGraphicStylePositionOnPattern = self.set_graphic_position
        u.IsGraphicStyleLocked = lambda style: self.graphics[style]["locked"]
        u.SetGraphicStyleLocked = self.set_style_lock
        u.IsGraphicInstanceLocked = lambda pattern, style: self.graphics[style]["placements"][pattern]["locked"]
        u.SetGraphicInstanceLocked = self.set_instance_lock
        u.GetGraphicStylePosition = lambda style, is2d: {p: [v["center"]] for p, v in self.graphics[style]["placements"].items()}
        u.RemoveGraphicStyle = self.remove_graphic
        # Zippers
        for getter, key in (("GetZipperStyleName", "name"), ("GetZipperStyleFunctionType", "function"), ("GetZipperStyleAssetType", "asset"),
                            ("GetZipperStyleTeethType", "teeth"), ("GetZipperStyleTeethWidth", "width"), ("GetZipperStyleWeight", "weight"),
                            ("GetZipperStyleTapeThickness", "tape")):
            setattr(u, getter, lambda i, key=key: self.zippers[i][key])
        for setter, key in (("SetZipperStyleName", "name"), ("SetZipperStyleFunctionType", "function"), ("SetZipperStyleAssetType", "asset"),
                            ("SetZipperStyleTeethType", "teeth"), ("SetZipperStyleTeethWidth", "width"), ("SetZipperStyleWeight", "weight"),
                            ("SetZipperStyleTapeThickness", "tape"), ("SetZipperSliderStyle", "slider"), ("SetZipperPullerStyle", "puller"),
                            ("SetZipperTopStopperStyle", "top"), ("SetZipperBottomStopperStyle", "bottom")):
            setattr(u, setter, lambda i, value, key=key, setter=setter: self.calls.append(("zipper", setter, i, value)) or self.zippers[i].__setitem__(key, value))
        u.GenerateZippersFromObj = self.generate_zipper
        self.zipper_return = True
        self.plain_line_info = p.GetPatternLineInfo
        p.GetPatternLineInfo = self.line_info
        self.line_coordinates = False

    def line_info(self, index):
        """GetPatternLineInfo with MD's documented start/end/mid/length/boundingBox when enabled."""
        if not self.line_coordinates:
            return self.plain_line_info(index)
        corners = [self.patterns[index]["points"][n][:2] for n in self.corners(index)]
        lines = []
        for n, start in enumerate(corners):
            end = corners[(n + 1) % len(corners)]
            lines.append({"lineIndex": n, "length": ((end[0] - start[0]) ** 2 + (end[1] - start[1]) ** 2) ** 0.5,
                          "start": {"x": start[0], "y": start[1]}, "end": {"x": end[0], "y": end[1]},
                          "mid": {"x": (start[0] + end[0]) / 2, "y": (start[1] + end[1]) / 2}})
        xs, ys = [c[0] for c in corners], [c[1] for c in corners]
        return json.dumps({"status": "success", "lineCount": len(lines), "lines": lines,
                           "boundingBox": {"minX": min(xs), "maxX": max(xs), "minY": min(ys), "maxY": max(ys)}})

    # Object Browser ---------------------------------------------------------
    def used_fabrics(self):
        return [name for i, name in enumerate(self.fabrics) if any(p["fabric"] == i for p in self.patterns)]

    def browser_items(self, options):
        include = getattr(options, "bIncludeUnusedObjects", False)
        kind = OB_TYPES[options.type]
        names = {"OB_TYPE_FABRIC": list(self.fabrics) if include else self.used_fabrics(),
                 "OB_TYPE_BUTTON": [s["ButtonHeadStyleName"] for s in self.button_styles], "OB_TYPE_BUTTON_HOLE": list(self.buttonhole_styles),
                 "OB_TYPE_ZIPPER": [z["name"] for z in self.zippers], "OB_TYPE_GRAPHIC": [g["name"] for g in self.graphics],
                 "OB_TYPE_TRIM": [], "OB_TYPE_TOPSTITCH": ["Default Topstitch"]}.get(kind, [])
        return json.dumps({"ObjectType": kind, "ObjectNameList": names})

    def material_json(self, colorway, index, browser, properties):
        self.calls.append(("material_json", index, getattr(browser, "bIncludeUnusedObjects", None)))
        names = list(self.fabrics) if self.material_json_honours_flag and getattr(browser, "bIncludeUnusedObjects", False) else self.used_fabrics()
        if not 0 <= index < len(names):
            return json.dumps({"status": "error", "message": "No fabric at object index %d in colorway 0" % index})
        return json.dumps({"status": "success", "properties": {"fabric": names[index]}})

    def open_button_style(self, path, index):
        self.calls.append(("open_button_style", path, index))
        if Path(path).is_file() and path.endswith(".btn"):
            self.button_styles.append({"ButtonHeadStyleIndex": str(index), "ButtonHeadStyleName": Path(path).stem})
            return True
        return False

    # Graphics -----------------------------------------------------------------
    def add_graphic(self, path, index):
        self.calls.append(("add_graphic", path, index))
        self.graphics.insert(index, {"name": Path(path).stem, "color": [255, 255, 255, 255], "locked": False, "placements": {}})
        return True

    def place_graphic(self, pattern, style, x, y, width, height, face, z, angle):
        self.calls.append(("place_graphic", pattern, style, x, y, width, height, face, z, angle))
        self.graphics[style]["placements"][pattern] = {"center": [x, y], "dims": [width, height], "locked": False}
        return json.dumps({"status": "success", "message": "placed"})

    def set_graphic_color(self, style, *args):
        self.calls.append(("graphic_color", style, args))
        if len(args) == 4 and all(isinstance(a, int) for a in args):
            self.graphics[style]["color"] = list(args)

    def set_graphic_dims(self, colorway, style, pattern, width, height):
        if self.graphics[style]["placements"][pattern]["locked"]:
            return False
        self.graphics[style]["placements"][pattern]["dims"] = [width, height]
        return True

    def set_graphic_position(self, colorway, style, pattern, x, y):
        self.calls.append(("graphic_position", colorway, style, pattern, x, y))
        if self.graphics[style]["placements"][pattern]["locked"]:
            return False
        self.graphics[style]["placements"][pattern]["center"] = [x, y]
        return True

    def placement_points(self, colorway, style, pattern, is2d):
        x, y = self.graphics[style]["placements"][pattern]["center"]
        return SimpleNamespace(center=SimpleNamespace(x=x, y=y), corners=[SimpleNamespace(x=x - 1, y=y - 1)], edgeCenters=[])

    def set_style_lock(self, style, locked):
        self.calls.append(("style_lock", style, locked))
        self.graphics[style]["locked"] = locked

    def set_instance_lock(self, pattern, style, locked):
        self.calls.append(("instance_lock", pattern, style, locked))
        self.graphics[style]["placements"][pattern]["locked"] = locked

    def remove_graphic(self, colorway, style, chip, mode):
        self.calls.append(("remove_graphic", colorway, style, chip, mode))
        graphic = self.graphics[style]
        if mode == 0:
            if graphic["placements"]:
                return json.dumps({"status": "Failed", "message": "applied to a pattern"})
            self.graphics.pop(style)
        elif mode == 1:
            graphic["placements"].clear()
        else:
            self.graphics.pop(style)
        return json.dumps({"status": "Success", "message": "removed"})

    # Zippers ----------------------------------------------------------------
    def generate_zipper(self, path, options, index):
        self.calls.append(("generate_zipper", path, vars(options).copy(), index))
        if self.zipper_return:
            Path(path).write_bytes(b"ZIPPER-PART")
        return self.zipper_return

    # Pattern JSON exposes edge flags so the observation diff has something to find.
    def export_json(self, path):
        result = super().export_json(path)
        document = json.loads(Path(path).read_text())
        for setter, index, line, value in self.edges:
            if index < len(document["PatternList"]):
                document["PatternList"][index].setdefault("EdgeProperties", {})[setter.replace("SetPatternPiece", "") + "@" + str(line)] = value
        Path(path).write_text(json.dumps(document))
        return result

    def import_mesh(self, kind, path, options):
        self.calls.append(("import_mesh", kind, path, vars(options).copy()))
        if options.ImportObjectType == 2:
            # Live MD 2026.1.219: one pattern per UV island when tracing, nothing without; the call returns False either way.
            if getattr(options, "bTrace2DPatternsUVMap", False):
                self.create([(0.0, 0.0, 0), (300.0, 0.0, 0), (300.0, 400.0, 0), (0.0, 400.0, 0)])
            return False
        if options.ImportObjectType == 0:
            row = {"name": Path(path).stem, "visible": True, "properties": {}}
            # Live MD 2026.1.149: without bAdd the import replaced the avatar.
            self.avatar_rows = self.avatar_rows + [row] if options.bAdd else [row]
        return True


class ConstructionCase(detail.DetailCase):
    def setUp(self):
        super().setUp()
        self.fake = ConstructionNative()

    def dispatcher(self, preset_roots=None):
        dispatcher = bridge.Dispatcher(self.root, self.fake.modules)
        if preset_roots is not None:
            dispatcher.preset_roots = preset_roots
        return dispatcher

    def png(self, name="logo.png"):
        (self.root / name).write_bytes(extended.png_bytes(16, 16))
        return name


class EdgeTests(ConstructionCase):
    @extended.base.host_stubs()  # contract on a host whose binding works; MD 2026.1.219 stubs it (tests/test_host_stubs.py)
    def test_elastic_shirring_taping_order_and_write_only_observation(self):
        self.ok(self.polygon())
        response = self.ok({"kind": "pattern.edge.set", "pattern_index": 0, "line_index": 2,
                            "elastic": {"enabled": True, "strength": 30, "strength_ratio": 80, "segment_length_mm": 15},
                            "shirring": {"enabled": True, "height_mm": 4, "interval_mm": 8, "extend": True},
                            "seam_taping": {"enabled": True, "width_mm": 12}})
        names = [call[0] for call in self.fake.edges]
        self.assertEqual(names[:4], ["SetPatternPieceElastic", "SetPatternPieceElasticStrength", "SetPatternPieceElasticStrengthRatio",
                                     "SetPatternPieceElasticSegmentLength"])
        self.assertIn(("SetPatternPieceSametapingWidth", 0, 2, 12.0), self.fake.edges)
        self.assertIn(("SetPatternPieceElasticStrengthRatio", 0, 2, 80), self.fake.edges)
        self.assertTrue(all(call[2] == 2 for call in self.fake.edges))
        self.assertEqual(response["verification"]["level"], "observed")
        self.assertIn("elastic.strength (write-only: no native getter)", response["verification"]["unverified"])
        observation = response["result"]["pattern_json_observation"]
        self.assertTrue(observation["document_changed"])
        self.assertTrue(any("Elastic" in key["path"] for key in observation["edge_property_keys_after"]))
        self.assertEqual(response["verification"]["basis"], "native_return_and_pattern_json_diff")

    def test_all_lines_maps_to_minus_one_and_disable_order(self):
        self.ok(self.polygon())
        response = self.ok({"kind": "pattern.edge.set", "pattern_index": 0, "all_lines": True, "seam_taping": {"enabled": False},
                            "verify_with_pattern_json": False})
        self.assertEqual(self.fake.edges, [("SetPatternPieceSeamtaping", 0, -1, False)])
        self.assertTrue(response["result"]["all_lines"])
        self.assertEqual(response["verification"]["basis"], "native_return_only")

    def test_invalid_requests_never_call_setters(self):
        self.ok(self.polygon())
        for command in ({"kind": "pattern.edge.set", "pattern_index": 0, "elastic": {"enabled": True}},
                        {"kind": "pattern.edge.set", "pattern_index": 0, "line_index": 1, "all_lines": True, "elastic": {"enabled": True}},
                        {"kind": "pattern.edge.set", "pattern_index": 0, "all_lines": False, "elastic": {"enabled": True}},
                        {"kind": "pattern.edge.set", "pattern_index": 0, "line_index": -1, "elastic": {"enabled": True}},
                        {"kind": "pattern.edge.set", "pattern_index": 0, "line_index": 9, "elastic": {"enabled": True}},
                        {"kind": "pattern.edge.set", "pattern_index": 0, "line_index": 1},
                        {"kind": "pattern.edge.set", "pattern_index": 0, "line_index": 1, "elastic": {}},
                        {"kind": "pattern.edge.set", "pattern_index": 0, "line_index": 1, "elastic": {"enabled": False, "strength": 3}},
                        {"kind": "pattern.edge.set", "pattern_index": 0, "line_index": 1, "elastic": {"strength_ratio": 80, "total_length_mm": 300}},
                        {"kind": "pattern.edge.set", "pattern_index": 0, "line_index": 1, "shirring": {"height": 3}},
                        {"kind": "pattern.edge.set", "pattern_index": 4, "line_index": 1, "elastic": {"enabled": True}}):
            self.assertEqual(self.dispatch(command)["status"], "failed", command)
        self.assertEqual(self.fake.edges, [])


class GraphicTests(ConstructionCase):
    def test_add_in_native_frame_verified_and_listed(self):
        self.ok(self.polygon())
        response = self.ok({"kind": "graphic.add", "path": self.png(), "pattern_index": 0, "x_mm": 50, "y_mm": 40, "width_mm": 60,
                            "height_mm": 30, "angle_deg": 15, "face": "both", "name": "Logo"})
        result = response["result"]
        self.assertEqual(result["graphic_style_index"], 0)
        self.assertEqual(self.calls("place_graphic")[0][1:], (0, 0, 50.0, 40.0, 60.0, 30.0, 2, 0.0, 15.0))
        self.assertEqual(response["verification"]["level"], "verified")
        self.assertEqual(result["landing"]["point_abs"], [50.0, 160.0])
        listed = self.ok({"kind": "graphic.list"})["result"]
        self.assertEqual(listed["graphic_style_count"], 1)
        self.assertEqual(listed["styles"][0]["name"], "Logo")
        self.assertEqual(listed["styles"][0]["placements"][0]["dimensions_mm"], [60.0, 30.0])

    def test_absolute_frame_is_converted_and_off_pattern_rejected_before_native_calls(self):
        self.ok(self.polygon())
        response = self.ok({"kind": "graphic.add", "path": self.png(), "pattern_index": 0, "frame": "absolute", "x_mm": 30, "y_mm": 150,
                            "width_mm": 20, "height_mm": 20})
        self.assertEqual(response["result"]["native_arguments"]["x_mm"], 30.0)
        self.assertEqual(response["result"]["native_arguments"]["y_mm"], 50.0)
        before = len(self.calls("add_graphic"))
        for command in ({"kind": "graphic.add", "path": self.png(), "pattern_index": 0, "frame": "absolute", "x_mm": 500, "y_mm": 150, "width_mm": 20, "height_mm": 20},
                        {"kind": "graphic.add", "path": self.png(), "pattern_index": 0, "x_mm": 50, "y_mm": 400, "width_mm": 20, "height_mm": 20},
                        {"kind": "graphic.add", "path": "missing.png", "pattern_index": 0, "x_mm": 5, "y_mm": 5, "width_mm": 2, "height_mm": 2},
                        {"kind": "graphic.add", "path": "doc.txt", "pattern_index": 0, "x_mm": 5, "y_mm": 5, "width_mm": 2, "height_mm": 2},
                        {"kind": "graphic.add", "path": self.png(), "pattern_index": 0, "x_mm": 5, "y_mm": 5, "width_mm": 2, "height_mm": 2, "face": "inside"}):
            self.assertEqual(self.dispatch(command)["status"], "failed", command)
        self.assertEqual(len(self.calls("add_graphic")), before)

    def test_placement_failure_is_partial_and_reports_style_index(self):
        self.ok(self.polygon())
        self.fake.modules["utility_api"].AddGraphicStyleToPatternV2 = lambda *args: json.dumps({"status": "failure", "message": "outside"})
        response = self.dispatch({"kind": "graphic.add", "path": self.png(), "pattern_index": 0, "x_mm": 50, "y_mm": 40, "width_mm": 60, "height_mm": 30})
        self.assertEqual(response["status"], "partial")
        self.assertEqual(response["result"]["graphic_style_index"], 0)
        self.assertEqual(response["error"]["details"]["native"]["status"], "failure")

    def test_set_position_dimensions_color_locks_with_readback(self):
        self.ok(self.polygon())
        self.ok({"kind": "graphic.add", "path": self.png(), "pattern_index": 0, "x_mm": 50, "y_mm": 40, "width_mm": 60, "height_mm": 30})
        self.ok({"kind": "graphic.set", "style_index": 0, "pattern_index": 0, "instance_locked": True})
        response = self.ok({"kind": "graphic.set", "style_index": 0, "pattern_index": 0, "position": {"x_mm": 40, "y_mm": 120}, "frame": "absolute",
                            "dimensions": {"width_mm": 40, "height_mm": 20}, "color": {"r": 200, "g": 10, "b": 30}, "name": "Chest logo",
                            "instance_locked": False, "style_locked": True})
        self.assertEqual(response["verification"]["level"], "verified")
        self.assertEqual(response["result"]["native_position"], [40.0, 80.0])
        order = [call[0] for call in self.fake.calls if call[0] in ("instance_lock", "graphic_position", "style_lock")]
        self.assertEqual(order[-3:], ["instance_lock", "graphic_position", "style_lock"])
        self.assertEqual(self.fake.graphics[0]["color"], [200, 10, 30, 255])
        self.assertTrue(all(isinstance(value, int) for value in self.calls("graphic_color")[-1][2]))

    def test_set_mismatch_partial_and_validation(self):
        self.two_patterns()
        self.ok({"kind": "graphic.add", "path": self.png(), "pattern_index": 0, "x_mm": 50, "y_mm": 40, "width_mm": 60, "height_mm": 30})
        self.fake.modules["utility_api"].SetGraphicStyleName = lambda style, name: None
        self.assertEqual(self.dispatch({"kind": "graphic.set", "style_index": 0, "name": "X"})["status"], "partial")
        for command in ({"kind": "graphic.set", "style_index": 0},
                        {"kind": "graphic.set", "style_index": 0, "position": {"x_mm": 1, "y_mm": 1}},
                        {"kind": "graphic.set", "style_index": 0, "pattern_index": 1, "position": {"x_mm": 1, "y_mm": 1}},
                        {"kind": "graphic.set", "style_index": 0, "pattern_index": 0, "name": "Y"},
                        {"kind": "graphic.set", "style_index": 0, "frame": "absolute", "name": "Y"},
                        {"kind": "graphic.set", "style_index": 3, "name": "Y"},
                        {"kind": "graphic.set", "style_index": 0, "expected_name": "wrong", "name": "Y"},
                        {"kind": "graphic.set", "style_index": 0, "color": {"r": 300, "g": 0, "b": 0}}):
            self.assertEqual(self.dispatch(command)["status"], "failed", command)

    def test_remove_modes(self):
        self.ok(self.polygon())
        for _ in range(2):
            self.ok({"kind": "graphic.add", "path": self.png(), "pattern_index": 0, "x_mm": 50, "y_mm": 40, "width_mm": 60, "height_mm": 30})
        self.assertEqual(self.dispatch({"kind": "graphic.remove", "style_index": 0, "mode": "browser_only"})["error"]["code"], "precondition_failed")
        only = self.ok({"kind": "graphic.remove", "style_index": 0, "mode": "pattern_only"})
        self.assertEqual(only["result"]["pattern_indices_after"], [])
        self.assertEqual(self.calls("remove_graphic")[-1][1:], (0, 0, -1, 1))
        self.ok({"kind": "graphic.remove", "style_index": 0, "mode": "browser_only"})
        both = self.ok({"kind": "graphic.remove", "style_index": 0, "expected_name": "logo"})
        self.assertEqual(both["result"]["graphic_style_count_after"], 0)
        self.assertEqual(both["verification"]["level"], "verified")


class ZipperTests(ConstructionCase):
    def test_styles_get_and_set_with_readback(self):
        listed = self.ok({"kind": "zipper.styles.get"})["result"]
        self.assertEqual(listed["total"], 1)
        self.assertEqual(listed["zippers"][0]["asset_type_name"], "plastic_01")
        self.assertIn("no API that creates a zipper", listed["capability_note"])
        (self.root / "slider.zsl").write_bytes(b"slider")
        response = self.ok({"kind": "zipper.style.set", "index": 0, "asset_type": "metal", "function_type": "two_way_head_to_head",
                            "teeth_width_mm": 6.5, "weight_g": 12, "name": "YKK metal", "slider_file": "slider.zsl"})
        self.assertEqual(response["verification"]["level"], "observed")
        self.assertEqual(response["result"]["checks"]["slider_file"]["status"], "readback_unavailable")
        self.assertEqual(self.fake.zippers[0]["asset"], 3)
        setters = [call[1] for call in self.fake.calls if call[0] == "zipper"]
        self.assertEqual(setters[0], "SetZipperStyleAssetType")
        self.assertEqual(setters[-1], "SetZipperStyleName")
        verified = self.ok({"kind": "zipper.style.set", "index": 0, "tape_thickness_mm": 0.8})
        self.assertEqual(verified["verification"]["level"], "verified")

    def test_set_validation_and_mismatch(self):
        (self.root / "slider.txt").write_text("x")
        for command in ({"kind": "zipper.style.set", "index": 0}, {"kind": "zipper.style.set", "index": 4, "name": "A"},
                        {"kind": "zipper.style.set", "index": 0, "slider_file": "slider.txt"},
                        {"kind": "zipper.style.set", "index": 0, "asset_type": "gold"}):
            self.assertEqual(self.dispatch(command)["status"], "failed", command)
        self.fake.modules["utility_api"].SetZipperStyleWeight = lambda i, value: None
        self.assertEqual(self.dispatch({"kind": "zipper.style.set", "index": 0, "weight_g": 99})["status"], "partial")

    def test_part_register_staged_or_in_place(self):
        (self.root / "part.obj").write_text("v 0 0 0\n")
        (self.root / "part2.obj").write_text("v 0 0 0\n")
        staged = self.ok({"kind": "zipper.part.register", "object_type": "slider", "obj_path": "part.obj", "path": "artifacts/zippers/slider.zsl",
                          "scale_unit": "cm", "axis_x": 0, "axis_y": 2, "axis_z": 1})
        call = self.calls("generate_zipper")[0]
        self.assertIn("runtime/staging", call[1])
        self.assertEqual((call[2]["objectType"], call[2]["scaleUnit"], call[2]["axisY"], call[3]), (0, 1, 2, -1))
        self.assertTrue((self.root / "artifacts/zippers/slider.zsl").is_file())
        self.assertFalse(staged["result"]["written_in_place"])
        assigned = self.ok({"kind": "zipper.part.register", "object_type": "top_stopper", "obj_path": "part.obj", "second_obj_path": "part2.obj",
                            "path": "artifacts/zippers/top.zst", "assign_to_zipper_index": 0})
        self.assertTrue(assigned["result"]["written_in_place"])
        self.assertEqual(self.calls("generate_zipper")[-1][1], str((self.root / "artifacts/zippers/top.zst").resolve()))
        self.assertEqual(self.calls("generate_zipper")[-1][3], 0)

    def test_part_register_validation_and_false_return(self):
        (self.root / "part.obj").write_text("v 0 0 0\n")
        for command, code in (({"kind": "zipper.part.register", "object_type": "top_stopper", "obj_path": "part.obj", "path": "artifacts/t.zst"}, "invalid_arguments"),
                              ({"kind": "zipper.part.register", "object_type": "slider", "obj_path": "part.obj", "second_obj_path": "part.obj", "path": "artifacts/s.zsl"}, "invalid_arguments"),
                              ({"kind": "zipper.part.register", "object_type": "teeth", "obj_path": "part.obj", "path": "artifacts/t.zth", "axis_x": 0, "axis_y": 1, "axis_z": 2}, "invalid_arguments"),
                              ({"kind": "zipper.part.register", "object_type": "slider", "obj_path": "part.obj", "path": "artifacts/s.zpu"}, "invalid_path"),
                              ({"kind": "zipper.part.register", "object_type": "slider", "obj_path": "part.obj", "path": "s.zsl"}, "unsafe_path"),
                              ({"kind": "zipper.part.register", "object_type": "puller", "obj_path": "part.obj", "path": "artifacts/p.zpu", "slider_mesh_names": ["a"]}, "invalid_arguments"),
                              ({"kind": "zipper.part.register", "object_type": "slider", "obj_path": "part.obj", "path": "artifacts/s.zsl", "assign_to_zipper_index": 5}, "object_not_found")):
            response = self.dispatch(command)
            self.assertEqual((response["status"], response["error"]["code"]), ("failed", code), command)
        self.assertEqual(self.calls("generate_zipper"), [])
        self.fake.zipper_return = False
        self.assertEqual(self.dispatch({"kind": "zipper.part.register", "object_type": "slider", "obj_path": "part.obj", "path": "artifacts/s.zsl"})["status"], "partial")


class TrimStyleTests(ConstructionCase):
    def test_trim_styles_list_reports_empty_categories(self):
        self.fake.buttonhole_styles = []
        result = self.ok({"kind": "trim.styles.list"})["result"]
        self.assertEqual(result["buttons"]["count"], 1)
        self.assertEqual(result["buttons"]["entries"][0]["name"], "Default Button")
        self.assertEqual(result["topstitch"]["count"], 1)
        self.assertIn("buttonholes", result["empty_categories"])
        self.assertIn("Default Button", result["object_browser_materials_list"])
        only = self.ok({"kind": "trim.styles.list", "categories": ["zippers"]})["result"]
        self.assertEqual(only["zippers"]["entries"][0]["name"], "Zipper 1")
        self.assertNotIn("buttons", only)

    @extended.base.host_stubs()  # contract on a host whose binding works; MD 2026.1.219 stubs it (tests/test_host_stubs.py)
    def test_button_frames_and_no_style_paths(self):
        self.ok(self.polygon())
        absolute = self.ok({"kind": "button.add", "pattern_index": 0, "frame": "absolute", "x_mm": 50, "y_mm": 160})
        self.assertEqual(absolute["result"]["native_arguments"]["x_mm"], 50.0)
        self.assertEqual(absolute["result"]["native_arguments"]["y_mm"], 40.0)
        self.assertEqual(self.dispatch({"kind": "button.add", "pattern_index": 0, "x_mm": 300, "y_mm": 40})["error"]["code"], "invalid_arguments")
        self.fake.button_styles = []
        with tempfile.TemporaryDirectory() as bundle:
            preset = Path(bundle) / "MD.app/Contents/Resources/Preset/Button/Basic_Button.btn"
            preset.parent.mkdir(parents=True)
            preset.write_bytes(b"btn")
            loaded = self.dispatcher([Path(bundle) / "MD.app"]).dispatch(self.request({"kind": "button.add", "pattern_index": 0, "x_mm": 50, "y_mm": 40}))
            self.assertEqual(loaded["status"], "succeeded", loaded.get("error"))
            self.assertEqual(loaded["result"]["default_style_load"]["index"], 0)
            self.assertEqual(self.calls("open_button_style")[0][1], str(preset.resolve()))
        self.fake.button_styles = []
        missing = self.dispatcher([Path(self.root) / "nowhere.app"]).dispatch(self.request({"kind": "button.add", "pattern_index": 0, "x_mm": 50, "y_mm": 40}))
        self.assertEqual((missing["status"], missing["error"]["code"]), ("failed", "no_button_style"))
        self.fake.buttonhole_styles = []
        hole = self.dispatch({"kind": "buttonhole.add", "pattern_index": 0, "x_mm": 50, "y_mm": 40})
        self.assertEqual((hole["status"], hole["error"]["code"]), ("failed", "no_button_style"))
        self.assertIn("no buttonhole style loader", hole["error"]["message"])

    @extended.base.host_stubs()  # contract on a host whose binding works; MD 2026.1.219 stubs it (tests/test_host_stubs.py)
    def test_false_return_lists_documented_causes_and_converted_arguments(self):
        self.ok(self.polygon())
        self.fake.modules["pattern_api"].AddButtonToPattern = lambda index, x, y, angle: False
        response = self.dispatch({"kind": "button.add", "pattern_index": 0, "frame": "absolute", "x_mm": 20, "y_mm": 30, "verify_with_pattern_json": False})
        self.assertEqual(response["status"], "partial")
        details = response["error"]["details"]
        self.assertEqual(len(details["documented_causes"]), 3)
        self.assertEqual((details["native_arguments"]["x_mm"], details["native_arguments"]["y_mm"]), (20.0, 170.0))
        self.assertEqual(details["style_inventory"]["count"], 1)


class FabricMaterialIndexTests(ConstructionCase):
    def live_scene(self):
        # Live: fabrics FABRIC 1 (unused) + V2_Woven_Poplin_1 used by every pattern.
        self.fake.fabrics = ["FABRIC 1", "V2_Woven_Poplin_1"]
        self.ok(self.polygon())
        self.fake.patterns[0]["fabric"] = 1

    def test_unused_fabric_shift_resolved_by_name(self):
        self.live_scene()
        result = self.ok({"kind": "fabric.material.get", "index": 1})["result"]
        self.assertTrue(result["material_properties_json"]["front"]["available"])
        self.assertEqual(result["object_index_resolution"]["resolved"]["object_index"], 1)
        self.assertTrue(result["object_index_resolution"]["resolved"]["include_unused"])

    def test_flag_ignored_falls_back_to_used_only_index_for_reads_and_writes(self):
        self.live_scene()
        self.fake.material_json_honours_flag = False
        result = self.ok({"kind": "fabric.material.get", "index": 1})["result"]
        resolution = result["object_index_resolution"]
        self.assertEqual(resolution["resolved"], {"object_index": 0, "include_unused": False, "basis": "unique fabric name in the used_only Object Browser list"})
        self.assertFalse(resolution["attempts"][0]["ok"])
        self.ok({"kind": "fabric.material.set", "index": 1, "texture_transform": {"map": "base_color", "angle_deg": 30}})
        self.assertEqual(self.calls("transform")[-1][1], 0)

    def test_unresolvable_fabric_skips_native_material_calls(self):
        self.live_scene()
        self.fake.modules["utility_api"].GetObjectBrowserItems = lambda options: json.dumps({"ObjectType": "Fabric", "ObjectNameList": ["Other"]})
        result = self.ok({"kind": "fabric.material.get", "index": 1})["result"]
        self.assertFalse(result["material_properties_json"]["front"]["available"])
        self.assertEqual(self.calls("material_json"), [])
        refused = self.dispatch({"kind": "fabric.material.set", "index": 1, "texture_transform": {"map": "base_color", "angle_deg": 30}})
        self.assertEqual((refused["status"], refused["error"]["code"]), ("failed", "precondition_failed"))
        self.assertEqual(self.calls("transform"), [])


class SimulationProbeTests(ConstructionCase):
    def test_probe_every_n_chunks_reuses_one_cheap_staging_path(self):
        self.ok(self.polygon())
        self.fake.decay = True
        self.fake.populate_cloth = False
        exports = []
        original = self.fake.obj

        def obj(path, options):
            exports.append((path, vars(options).copy()))
            return original(path, options)
        self.fake.modules["export_api"].ExportOBJ = obj
        result = self.ok({"kind": "simulation.run", "total_steps": 3000, "chunk_steps": 100, "settle_threshold_mm": 1.0, "probe_every_chunks": 3})["result"]
        self.assertTrue(result["converged"])
        self.assertEqual(result["probe_every_chunks"], 3)
        self.assertEqual(result["probes_run"], len(exports))
        self.assertLess(len(exports), result["chunk_count"])
        self.assertEqual(len({path for path, _ in exports}), 1)
        options = exports[0][1]
        self.assertFalse(options["bIncludeHiddenObject"] or options["bClothUnifiedUVCoordinates"] or options["bCreateCamera"] or options["bExportFabric"])
        probed = [chunk for chunk in result["chunks"] if chunk.get("probed")]
        self.assertTrue(all(chunk["probe_interval_chunks"] <= 3 for chunk in probed))
        self.assertIn("GetClothPositions", result["probe_unavailable_reasons"]["cloth_positions"])

    def test_probe_every_requires_probe(self):
        self.ok(self.polygon())
        self.assertEqual(self.dispatch({"kind": "simulation.run", "total_steps": 100, "probe_every_chunks": 2})["error"]["code"], "invalid_arguments")
        self.assertEqual(self.dispatch({"kind": "simulation.run", "total_steps": 100, "settle_threshold_mm": 1, "probe_every_chunks": 11})["status"], "failed")
        self.assertEqual(self.calls("simulate"), [])


class OutlineValidationTests(ConstructionCase):
    def test_point_move_rejects_invalid_outlines_before_native_call(self):
        self.ok(self.polygon())
        for command in ({"kind": "pattern.point.move", "pattern_index": 0, "point_index": 1, "x_mm": -50, "y_mm": 100},
                        {"kind": "pattern.point.move", "pattern_index": 0, "point_index": 2, "x_mm": 400, "y_mm": 200},
                        {"kind": "pattern.point.move", "pattern_index": 0, "point_index": 1, "x_mm": 3000, "y_mm": 2, "allow_far": True},
                        {"kind": "pattern.point.move", "pattern_index": 0, "point_index": 1, "x_mm": 0, "y_mm": 200}):
            response = self.dispatch(command)
            self.assertEqual((response["status"], response["error"]["code"]), ("failed", "invalid_geometry"), command)
            self.assertTrue(response["error"]["details"]["problems"])
        self.assertEqual(self.calls("move_point"), [])
        far = self.ok({"kind": "pattern.point.move", "pattern_index": 0, "point_index": 2, "x_mm": 400, "y_mm": 200, "allow_far": True})
        self.assertEqual(far["result"]["points_after_mm"]["2"], [400.0, 200.0])

    def test_point_move_frames_and_revert_is_partial(self):
        self.ok(self.polygon())
        # Both frames pass absolute coordinates through unchanged (live-verified MovePatternPoint frame).
        native = self.ok({"kind": "pattern.point.move", "pattern_index": 0, "point_index": 2, "frame": "native", "x_mm": 110, "y_mm": 210})
        self.assertEqual(native["result"]["target_abs_mm"], [110.0, 210.0])
        self.assertEqual(self.calls("move_point")[-1][3:], (110.0, 210.0))
        absolute = self.ok({"kind": "pattern.point.move", "pattern_index": 0, "point_index": 2, "x_mm": 105, "y_mm": 205})
        self.assertEqual(absolute["result"]["native_arguments"], [105.0, 205.0])
        self.fake.modules["pattern_api"].MovePatternPoint = lambda index, point, x, y: None
        reverted = self.dispatch({"kind": "pattern.point.move", "pattern_index": 0, "point_index": 1, "x_mm": 120, "y_mm": 10})
        self.assertEqual(reverted["status"], "partial")
        self.assertIn("reverted", reverted["result"]["note"])

    @extended.base.host_stubs()  # contract on a host whose binding works; MD 2026.1.219 stubs it (tests/test_host_stubs.py)
    def test_offset_lines_must_stay_inside_and_line_info_frame_is_used(self):
        self.fake.line_coordinates = True
        self.ok(self.polygon())
        rejected = self.dispatch({"kind": "internal_line.create", "pattern_index": 0, "mode": "offset", "line_index": 0, "distance_mm": 120, "count": 2})
        self.assertEqual((rejected["status"], rejected["error"]["code"]), ("failed", "invalid_geometry"))
        self.assertEqual(rejected["error"]["details"]["perpendicular_extent_mm"], 200.0)
        self.assertEqual(self.calls("offset"), [])
        self.ok({"kind": "internal_line.create", "pattern_index": 0, "mode": "offset", "line_index": 0, "distance_mm": 50})
        button = self.ok({"kind": "button.add", "pattern_index": 0, "frame": "absolute", "x_mm": 50, "y_mm": 160})
        self.assertEqual(button["result"]["frame_conversion"]["outline_basis"], "GetPatternLineInfo start/mid points")
        self.assertEqual(button["result"]["native_arguments"]["y_mm"], 40.0)

    def test_internal_points_must_lie_on_pattern_and_not_cross(self):
        self.ok(self.polygon())
        for points in ([{"x": 10, "y": 10}, {"x": 150, "y": 10}], [{"x": 10, "y": 10}, {"x": 90, "y": 90}, {"x": 90, "y": 10}, {"x": 10, "y": 90}]):
            response = self.dispatch({"kind": "internal_line.create", "pattern_index": 0, "mode": "points", "points": points})
            self.assertEqual((response["status"], response["error"]["code"]), ("failed", "invalid_geometry"), points)
        self.assertEqual(self.calls("shape"), [])
        edge = self.ok({"kind": "internal_line.create", "pattern_index": 0, "mode": "points", "points": [{"x": 0, "y": 100}, {"x": 100, "y": 100}]})
        self.assertTrue(edge["result"]["pre_validation"]["points_on_pattern"])


class IdentityTests(ConstructionCase):
    def short_ids_after(self, method):
        original = getattr(self.fake, method)

        def wrapped(*args):
            result = original(*args)
            for n, pattern in enumerate(self.fake.patterns):
                pattern["uuid"] = "qF2z8" + str(n)
            return result
        return wrapped

    def test_delete_reports_rewritten_uuids_and_chains(self):
        self.two_patterns()
        self.ok(self.polygon("C", 600))
        self.fake.modules["pattern_api"].DeletePatternPiece = self.short_ids_after("delete_pattern")
        response = self.ok({"kind": "pattern.delete", "index": 0, "expected_native_uuid": "uuid-1"})
        result = response["result"]
        self.assertTrue(result["native_uuid_format_changed"])
        self.assertEqual([row["native_uuid_after"] for row in result["survivors"]], ["qF2z80", "qF2z81"])
        self.assertEqual([row["continuity"] for row in result["survivors"]], ["name_and_geometry_matched"] * 2)
        self.assertEqual(response["verification"]["level"], "verified")
        stale = self.dispatch({"kind": "pattern.delete", "index": 0, "expected_native_uuid": "uuid-2"})
        self.assertEqual(stale["error"]["code"], "precondition_failed")
        self.ok({"kind": "pattern.delete", "index": 0, "expected_native_uuid": "qF2z80"})
        self.assertEqual([p["name"] for p in self.fake.patterns], ["C"])

    def test_delete_geometry_discontinuity_is_partial(self):
        self.two_patterns()

        def delete_and_move(index):
            self.fake.patterns.pop(index)
            self.fake.patterns[0]["points"] = [(x + 1, y, *rest) for x, y, *rest in self.fake.patterns[0]["points"]]
        self.fake.modules["pattern_api"].DeletePatternPiece = delete_and_move
        response = self.dispatch({"kind": "pattern.delete", "index": 0, "expected_native_uuid": "uuid-1"})
        self.assertEqual(response["status"], "partial")
        self.assertEqual(response["error"]["details"]["mismatched"][0]["continuity"], "mismatch")

    def test_linked_symmetry_and_identity_guard_fall_back_to_name_and_geometry(self):
        self.ok(self.polygon())
        self.fake.modules["pattern_api"].SymmetryPatternPiece = self.short_ids_after("symmetry")
        linked = self.ok({"kind": "pattern.symmetry", "index": 0, "mode": "symmetry_linked"})
        self.assertEqual(linked["result"]["new_indices"], [1])
        self.assertEqual(linked["result"]["new_pattern_identified_by"], "name and geometry (native uuids changed)")
        self.fake.modules["pattern_api"].SetPatternLayer = self.short_ids_after_layer()
        physics = self.ok({"kind": "pattern.physics.set", "index": 0, "layer": 1})
        self.assertIn("native_uuids_changed", physics["result"]["identity_note"])

    def short_ids_after_layer(self):
        def set_layer(index, value):
            self.fake.set_phys(index, "layer", value, "SetPatternLayer")
            for n, pattern in enumerate(self.fake.patterns):
                pattern["uuid"] = "zz" + str(n)
        return set_layer

    def test_copy_and_flip_accepts_with_sewing_false_only(self):
        self.ok(self.polygon())
        self.ok({"kind": "pattern.symmetry", "index": 0, "with_sewing": False})
        self.assertEqual(self.dispatch({"kind": "pattern.symmetry", "index": 0, "with_sewing": True})["error"]["code"], "invalid_arguments")
        # Clients may echo schema defaults; an explicit zero offset is not a copy_and_flip-only request.
        self.ok({"kind": "pattern.symmetry", "index": 0, "mode": "symmetry_linked", "offset_x_mm": 0.0, "with_sewing": True})
        catalog = {c["kind"]: c for c in json.loads((bridge.ROOT / "bridge/commands.json").read_text())["commands"]}
        self.assertNotIn("default", catalog["pattern.symmetry"]["input_schema"]["properties"]["with_sewing"])


class ReloadComparisonTests(ConstructionCase):
    def saved_live_scene(self):
        self.fake.fabrics = ["FABRIC 1", "V2_Woven_Poplin_1"]
        self.two_patterns()
        for pattern in self.fake.patterns:
            pattern["fabric"] = 1
        self.ok({"kind": "checkpoint.create", "path": "artifacts/live.zprj"})
        return self.fake.modules["import_api"].ImportZprj

    def test_pruned_unused_fabric_after_reload_is_reported_not_failed(self):
        original = self.saved_live_scene()

        def prune(path, options):
            result = original(path, options)
            self.fake.fabrics = ["V2_Woven_Poplin_1"]
            for pattern in self.fake.patterns:
                pattern["fabric"] = 0
            return result
        self.fake.modules["import_api"].ImportZprj = prune
        response = self.ok({"kind": "checkpoint.restore", "path": "artifacts/live.zprj", "recovery_path": "artifacts/recovery.zprj"})
        comparison = response["result"]["snapshot_comparison"]
        self.assertEqual(response["verification"]["level"], "verified")
        self.assertTrue(comparison["matched"])
        self.assertEqual(comparison["pruned_unused_fabrics"], [{"index": 0, "name": "FABRIC 1"}])
        self.assertFalse(comparison["byte_identical"])

    def test_used_fabric_swap_still_fails_with_field_diffs(self):
        original = self.saved_live_scene()

        def swap(path, options):
            result = original(path, options)
            self.fake.patterns[1]["fabric"] = 0
            return result
        self.fake.modules["import_api"].ImportZprj = swap
        response = self.dispatch({"kind": "checkpoint.restore", "path": "artifacts/live.zprj", "recovery_path": "artifacts/recovery.zprj"})
        self.assertEqual(response["status"], "partial")
        diffs = response["error"]["details"]["field_diffs"]
        self.assertTrue(any(diff["path"] == "patterns[1].fabric_index" for diff in diffs))

    def test_uuid_rewrite_tolerated_when_name_and_geometry_match(self):
        original = self.saved_live_scene()

        def new_ids(path, options):
            result = original(path, options)
            for n, pattern in enumerate(self.fake.patterns):
                pattern["uuid"] = "Adagt" + str(n)
            return result
        self.fake.modules["import_api"].ImportZprj = new_ids
        response = self.ok({"kind": "checkpoint.restore", "path": "artifacts/live.zprj", "recovery_path": "artifacts/recovery.zprj"})
        changes = response["result"]["snapshot_comparison"]["native_uuid_changes"]
        self.assertEqual([change["after"] for change in changes], ["Adagt0", "Adagt1"])

        def new_ids_and_geometry(path, options):
            result = new_ids(path, options)
            self.fake.patterns[0]["points"] = [(x, y + 5, *rest) for x, y, *rest in self.fake.patterns[0]["points"]]
            return result
        self.fake.modules["import_api"].ImportZprj = new_ids_and_geometry
        failed = self.dispatch({"kind": "checkpoint.restore", "path": "artifacts/live.zprj", "recovery_path": "artifacts/recovery-2.zprj"})
        self.assertEqual(failed["status"], "partial")
        paths = {diff["path"] for diff in failed["error"]["details"]["field_diffs"]}
        self.assertTrue(paths & {"patterns[0].geometry_sha256", "patterns[0].geometry_signature"}, paths)


class ImportAppendTests(ConstructionCase):
    def setUp(self):
        super().setUp()
        self.fake.avatar_rows = [{"name": "FV2.1", "visible": True, "properties": {}}]
        (self.root / "box.obj").write_text("v 0 0 0\n")

    def test_collision_appends_by_default_and_keeps_avatar(self):
        response = self.ok({"kind": "import.mesh", "path": "box.obj", "object_type": "collision", "recovery_path": "artifacts/r1.zprj"})
        self.assertTrue(self.calls("import_mesh")[0][3]["bAdd"])
        self.assertEqual(response["result"]["avatar_names_after"], ["FV2.1", "box"])
        self.assertIn("existing_avatar_names_preserved", response["verification"]["checks"])

    def test_replace_and_trim_semantics(self):
        replaced = self.ok({"kind": "import.mesh", "path": "box.obj", "object_type": "collision", "append": False, "recovery_path": "artifacts/r2.zprj"})
        self.assertEqual(replaced["result"]["replaced_avatars"], ["FV2.1"])
        self.assertIn("warning", replaced["result"])
        self.fake.avatar_rows = [{"name": "FV2.1", "visible": True, "properties": {}}]
        avatar = self.ok({"kind": "import.mesh", "path": "box.obj", "object_type": "avatar", "recovery_path": "artifacts/r3.zprj"})
        self.assertFalse(self.calls("import_mesh")[-1][3]["bAdd"])
        self.assertEqual(avatar["result"]["avatar_names_after"], ["box"])
        trim = self.ok({"kind": "import.mesh", "path": "box.obj", "object_type": "trim", "recovery_path": "artifacts/r4.zprj"})
        self.assertIn("avatars_unchanged_by_trim_import", trim["verification"]["checks"])

    def test_obj_as_garment_traces_patterns_from_uv(self):
        before = len(self.fake.patterns)
        response = self.ok({"kind": "import.mesh", "path": "box.obj", "object_type": "garment", "recovery_path": "artifacts/r6.zprj"})
        options = self.calls("import_mesh")[-1][3]
        self.assertEqual((options["ImportObjectType"], options["bTrace2DPatternsUVMap"], options["bAdd"]), (2, True, True))
        result = response["result"]
        self.assertEqual((result["pattern_count_before"], result["pattern_count_after"]), (before, before + 1))
        self.assertEqual(result["patterns"][0]["index"], before)
        self.assertIs(result["native_returned"], False)
        self.assertIn("pattern_count_increment", response["verification"]["checks"])
        (self.root / "box.fbx").write_text("fbx")
        for path, extra in (("box.fbx", {}), ("box.obj", {"append": False})):
            refused = self.dispatch({"kind": "import.mesh", "path": path, "object_type": "garment", "recovery_path": "artifacts/r-%s.zprj" % len(extra), **extra})
            self.assertEqual(refused["error"]["code"], "invalid_arguments", refused)
        self.fake.modules["import_api"].ImportOBJ = lambda path, options: False  # e.g. an OBJ without UVs: nothing traced
        response = self.dispatch({"kind": "import.mesh", "path": "box.obj", "object_type": "garment", "recovery_path": "artifacts/r9.zprj"})
        self.assertIn(response["status"], ("partial", "failed"))
        self.assertEqual(response["error"]["code"], "verification_failed")

    def test_collision_that_replaces_despite_append_is_partial(self):
        self.fake.modules["import_api"].ImportOBJ = lambda path, options: self.fake.avatar_rows.__setitem__(slice(None), [{"name": "box", "visible": True, "properties": {}}]) or True
        response = self.dispatch({"kind": "import.mesh", "path": "box.obj", "object_type": "collision", "recovery_path": "artifacts/r5.zprj"})
        self.assertEqual(response["status"], "partial")
        self.assertIn("FV2.1", response["error"]["message"])


if __name__ == "__main__":
    unittest.main()


class EchoedDefaultsTest(unittest.TestCase):
    """Clients may echo advertised schema defaults; a default must never count as a conflicting field."""

    def test_explicit_ignores_schema_defaults(self):
        dispatcher = bridge.Dispatcher.__new__(bridge.Dispatcher)
        dispatcher.catalog = {c["kind"]: c for c in json.loads((ROOT / "bridge/commands.json").read_text())["commands"]}
        echoed = {"kind": "topstitch.add", "mode": "segment", "start_ratio": 0.0, "end_ratio": 1.0}
        self.assertEqual(dispatcher.explicit(echoed, ("seam_group_index", "start_ratio", "end_ratio")), [])
        changed = {"kind": "topstitch.add", "mode": "segment", "start_ratio": 0.2}
        self.assertEqual(dispatcher.explicit(changed, ("seam_group_index", "start_ratio", "end_ratio")), ["start_ratio"])
        offset = {"kind": "internal_line.create", "mode": "points", "count": 1, "reverse": False, "extend": False}
        self.assertEqual(dispatcher.explicit(offset, ("line_index", "count", "distance_mm", "reverse", "extend")), [])
        udim = {"kind": "uv.udim", "operation": "move_to_tile", "fill_ratio": 1.0}
        self.assertEqual(dispatcher.explicit(udim, ("udim", "fill_ratio")), [])


class GeometrySignatureTest(unittest.TestCase):
    """Reload-stable geometry identity (live: raw native JSON changed across save/reload)."""

    def test_signature_ignores_child_shape_order_after_reload(self):
        """Live MD 2026.1.219: a ZPRJ reload swaps base line and inner shape and renumbers Shape index."""
        sig = lambda v: bridge.canonical_hash(bridge._geometry_signature_value(v))
        base = {"Shape type": "Base Line", "Shape index": "1", "PointList": [{"Point positionX": 0, "Point positionY": 0}]}
        inner = {"Shape type": "InnerShape", "Shape index": "2", "PointList": [{"Point positionX": 50, "Point positionY": 50}]}
        before = {"Pattern InputInformation": [{"Children Information": [{"Children shape count": "2"}, base, inner]}]}
        after = {"Pattern InputInformation": [{"Children Information": [{"Children shape count": "2"}, {**inner, "Shape index": "0"}, {**base, "Shape index": "1"}]}]}
        self.assertEqual(sig(before), sig(after))
        moved = {"Pattern InputInformation": [{"Children Information": [{"Children shape count": "2"}, base,
                                                                         {**inner, "PointList": [{"Point positionX": 60, "Point positionY": 50}]}]}]}
        self.assertNotEqual(sig(before), sig(moved))

    def test_signature_ignores_ids_and_float_jitter_but_not_geometry(self):
        sig = lambda v: bridge.canonical_hash(bridge._geometry_signature_value(v))
        base = {"input": {"Pattern InputInformation": [{"Pattern index": "0", "uuid": "a", "PointList": [{"Point count": "2"}, {"Point positionX": "10.000000", "Point positionY": "5.0"}]}]},
                "lines": {"status": "success", "lines": [{"lineIndex": 0, "lineID": 77, "length": 120.0001, "width": 3.0}]}}
        reloaded = {"input": {"Pattern InputInformation": [{"Pattern index": "0", "uuid": "Qx9", "PointList": [{"Point count": "2"}, {"Point positionX": "10.0000004", "Point positionY": "5.0"}]}]},
                    "lines": {"status": "success", "lines": [{"lineIndex": 0, "lineID": 91, "length": 120.0, "width": 3.0}]}}
        self.assertEqual(sig(base), sig(reloaded))
        moved = json.loads(json.dumps(reloaded)); moved["lines"]["lines"][0]["length"] = 121.0
        self.assertNotEqual(sig(base), sig(moved))
        wider = json.loads(json.dumps(reloaded)); wider["lines"]["lines"][0]["width"] = 4.0
        self.assertNotEqual(sig(base), sig(wider))

    def test_comparable_scene_drops_free_text(self):
        scene = {"cloth_positions": {"available": False, "reason": "old wording"}}
        other = {"cloth_positions": {"available": False, "reason": "new wording"}}
        self.assertEqual(bridge.Dispatcher.comparable_scene(scene), bridge.Dispatcher.comparable_scene(other))
