"""Graphics/trims extension (bridge/ext/graphics_trims.py): graphic.style, graphic.place,
topstitch.style, topstitch.assigned, trim.style and button.pairs.

The fakes model only the documented CLO API contracts (and, for button pairs, the reply keys found
in the MD 2026.1.219 binary per research/md-2026.1.219-new-api.md); they prove no host behaviour.
Colorway model: getters without a colorway argument (GetGraphicStyleDimensions, GetGraphic*MapTexture,
the one-argument GetGraphicStylePatternPieceIndices) read the current colorway; calls that take a
colorway (GetMaterialProperties: -1 = current) address that colorway. SetGraphicBaseColorMapTexture
has only the (path, style) form bound in MD 2026.1.219.
"""
import copy
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

import test_ext_materials as materials

extended = materials.extended
ANCHORS = ("CENTER", "UP", "RIGHT_UP", "RIGHT", "RIGHT_DOWN", "DOWN", "LEFT_DOWN", "LEFT", "LEFT_UP")


def rgba(values):
    return SimpleNamespace(**dict(zip("RGBA", values)))


class Position:
    def __init__(self, x=0.0, y=0.0):
        self.x, self.y = x, y


class PlacementPoints:
    def __init__(self):
        self.center, self.corners, self.edgeCenters = Position(), [], []


class Line:
    def __init__(self):
        self.lineNumber, self.start, self.end = 0, Position(), Position()


class PairOption:
    def __init__(self):
        self.edgeOrigin, self.buttonHeadStyleIndex, self.buttonholeStyleIndex = 0, -1, -1
        self.buttonholeWidth = self.buttonholeHeight = self.buttonAngleDegree = self.buttonholeAngleDegree = 0.0


class GraphicsNative(materials.MaterialsNative):
    def __init__(self, workdir):
        super().__init__(workdir)
        t, u, p, i, e = (self.modules[name] for name in ("ApiTypes", "utility_api", "pattern_api", "import_api", "export_api"))
        for index, name in enumerate(ANCHORS):
            setattr(t, "CLOAPI_ANCHOR_" + name, index)
        t.CloApiGraphicPlacementPoints, t.CloApiGraphicPosition, t.CloApiLine, t.CloApiPoint = PlacementPoints, Position, Line, Position
        t.ButtonPairPlacementOption = PairOption
        t.BUTTON_PAIR_EDGE_ORIGIN_TOP, t.BUTTON_PAIR_EDGE_ORIGIN_BOTTOM = 0, 1
        self.gmaps, self.assigned, self.fastened, self.pair_reason = {}, {}, 0, None
        self.current_colorway, self.cw_graphic, self.cw_placements, self.sizes = 0, {}, {}, {}
        self.ts_styles = [{"name": "Default Topstitch", "color": {}, "opacity": {}, "width": {}, "distance": {}, "lines": {}, "offset": 0, "model": 1}]
        self.trims = [{"name": "Snap", "color": {}, "material": {"MaterialType": "0", "Metalness": "0.100000", "RoughnessMapInvert": "false"}}]
        self.head_colors, self.hole_colors = {}, {}
        # Graphics
        u.GetGraphicStyleDimensions = lambda style: SimpleNamespace(**dict(zip(("width", "height"), self.size(style, self.current_colorway))))
        u.GetGraphicStylePatternPieceIndices = self.style_patterns
        u.GetMaterialProperties = self.material_properties
        u.CopyGraphicStyle = self.copy_graphic
        u.OpenGraphicStyleFileByIndex = lambda path, index: self.add_graphic(path, index)
        i.ImportGraphicStyleFromImage = lambda path: self.add_graphic(path, len(self.graphics))
        i.ImportAsGraphic = lambda path: self.add_graphic(path, len(self.graphics)) and None
        u.ReplaceGraphicStyleFromImage = self.replace_graphic
        u.SetGraphicStyleDimensions = lambda *args: self.sizes.__setitem__((args[-3], args[0] if len(args) == 4 else self.current_colorway), [args[-2], args[-1]])
        u.SetGraphicStyleWidth = lambda style, width, only: self.resize(style, 0, width, only)
        u.SetGraphicStyleHeight = lambda style, height, only: self.resize(style, 1, height, only)
        u.SetGraphicStyleToGraphic = lambda style, graphic, option: self.calls.append(("style_to_graphic", style, graphic, option))
        u.SetGraphicBaseColorMapTexture = lambda path, style: self.cw_state(style, self.current_colorway).__setitem__("image_path", path)
        u.SetGraphicStyleBaseColorMapTextureDesaturation = lambda style, cw, value: self.cw_state(style, cw).__setitem__("desaturate_enabled", value)
        for name in ("Normal", "Displacement", "Opacity", "Roughness", "Metalness"):
            setattr(u, "GetGraphic%sMapTexture" % name, lambda style, name=name: self.gmaps.get((style, name, self.current_colorway), ""))
            setattr(u, "SetGraphic%sMapTexture" % name, lambda style, path, name=name: self.gmaps.__setitem__((style, name, self.current_colorway), path))
            setattr(u, "AutoGenerateGraphic%sMap" % name,
                    lambda style, cw, name=name: self.gmaps.__setitem__((style, name, cw), self.png_file("g%d%s%d.png" % (style, name, cw))))
            setattr(u, "DeleteGraphic%sMap" % name, lambda style, cw, name=name: self.gmaps.__setitem__((style, name, cw), ""))
        u.UnlinkGraphicStyleAllColorways = lambda style: True
        u.GetInternalShapeInformation = lambda pattern: [SimpleNamespace(name="Shape_%d_%d" % (pattern, k), lines=[], intersections=[])
                                                         for k in range(len(self.shapes.get(pattern, [])))]
        u.PlaceGraphicOnInternalShape = self.place_on_shape
        u.RepositionGraphicByAnchor = self.reposition
        u.DrawInternalLinesAroundGraphic = self.draw_outline
        # Topstitch
        u.GetTopStitchCount = lambda used: len(self.ts_styles)
        p.GetTopstitchStyleList = lambda: [{"TopstitchStyleIndex": str(k), "TopstitchStyleName": s["name"]} for k, s in enumerate(self.ts_styles)]
        u.GetTopStitchIndex = lambda name: next((k for k, s in enumerate(self.ts_styles) if s["name"] == name), -1)
        u.GetTopStitchName = lambda style: self.ts_styles[style]["name"]
        u.SetTopStitchName = lambda style, name: self.ts_styles[style].__setitem__("name", name)
        u.GetTopStitchColor = lambda style, line: rgba(self.ts_styles[style]["color"].get(line, [0, 0, 0, 255]))
        u.SetTopStitchColor = self.set_stitch_color
        for field in ("opacity", "width", "distance", "lines"):
            getter, setter = {"opacity": ("GetTopStitchOpacity", "SetTopStitchOpacity"), "width": ("GetTopStitchWidthValue", "SetTopStitchWidthValue"),
                              "distance": ("GetTopStitchDistanceValue", "SetTopStitchDistanceValue"), "lines": ("GetTopStitchNumberOfLines", "SetTopStitchNumberOfLines")}[field]
            setattr(u, getter, lambda style, k, field=field: self.ts_styles[style][field].get(k, 1 if field == "lines" else 0))
            setattr(u, setter, lambda style, k, value, field=field: self.ts_styles[style][field].__setitem__(k, value))
        u.GetTopStitchOffsetIndex = lambda style: self.ts_styles[style]["offset"]
        u.SetTopStitchOffsetIndex = lambda style, value: self.ts_styles[style].__setitem__("offset", value)
        u.GetTopStitchOffsetValue = lambda style: 1.5
        p.GetTopstitchStyleModelType = lambda style: self.ts_styles[style]["model"]
        p.SetTopstitchStyleModelType = lambda style, value: self.ts_styles[style].__setitem__("model", value) or True
        p.ImportTopStitchStyle = lambda path: self.ts_styles.append({**self.ts_styles[0], "name": Path(path).stem}) or True
        e.ExportTopStitchStyle = lambda path, style: (Path(path).write_bytes(b"SST"), path)[1]
        for key, (getter, setter) in {"style_index": ("GetPatternAssignedTopstitchStyleIndex", "SetPatternAssignedTopstitchStyle"),
                                      "curved": ("IsPatternAssignedTopstitchCurved", "SetPatternAssignedTopstitchCurved"),
                                      "curved_right_angled": ("IsPatternAssignedTopstitchCurvedRightAngled", "SetPatternAssignedTopstitchCurvedRightAngled"),
                                      "curved_length": ("GetPatternAssignedTopstitchCurvedLength", "SetPatternAssignedTopstitchCurvedLength"),
                                      "extend_start": ("IsPatternAssignedTopstitchExtendStart", "SetPatternAssignedTopstitchExtendStart"),
                                      "extend_end": ("IsPatternAssignedTopstitchExtendEnd", "SetPatternAssignedTopstitchExtendEnd"),
                                      "z_offset": ("GetPatternAssignedTopstitchZOffset", "SetPatternAssignedTopstitchZOffset")}.items():
            default = {"style_index": 0, "curved_length": 10, "z_offset": 0.0}.get(key, False)
            setattr(p, getter, lambda pattern, stitch, key=key, default=default: self.assigned.get((pattern, stitch, key), default))
            setattr(p, setter, lambda pattern, stitch, value, key=key: self.assigned.__setitem__((pattern, stitch, key), value))
        p.GetPatternAssignedTopstitch = lambda pattern: [{"TopstitchName": "Topstitch %d" % k, "index": str(k)} for k in range(self.topstitches.get(pattern, 0))]
        p.GetPatternAssignedTopstitchStyle = lambda pattern: [{"Topstitch style Name": "Default Topstitch", "Count": str(self.topstitches.get(pattern, 0))}]
        u.PlaceTopstitchOnInternalLine = self.place_topstitch
        # Trims
        u.GetTrimStyleCount = lambda used: len(self.trims)
        u.GetTrimStyleListWithIndex = lambda: json.dumps([{"TrimStyleIndex": str(k), "TrimStyleName": t["name"]} for k, t in enumerate(self.trims)])
        u.GetTrimStyleIndex = lambda name: next((k for k, t in enumerate(self.trims) if t["name"] == name), -1)
        u.GetTrimStyleName = lambda style: self.trims[style]["name"]
        u.GetTrimStyleColor = lambda style, mesh: rgba(self.trims[style]["color"].get(mesh, [255, 255, 255, 255]))
        u.SetTrimStyleColor = self.set_trim_color
        u.GetTrimMaterialProperties = lambda style, mesh: dict(self.trims[style]["material"])
        u.SetTrimMaterialProperties = lambda style, mesh, props: self.trims[style]["material"].update(props)
        u.OpenTrimStyleFileByIndex = lambda path, index: self.trims.insert(index, {"name": Path(path).stem, "color": {}, "material": {}}) or True
        i.ImportTrim = lambda path, origin: self.calls.append(("import_trim", path, origin)) or self.trims.append({"name": Path(path).stem, "color": {}, "material": {}})
        # Button pairs
        p.PlaceButtonPairsOnEdge = lambda bp, bl, hp, hl, offset, distances, option: self.pairs("place", bp, hp, len(distances), option, distances)
        p.DistributeButtonPairsOnEdge = lambda bp, bl, hp, hl, offset, count, start, end, option: self.pairs("distribute", bp, hp, count, option, (start, end))
        u.GetButtonPairInfoAsJson = self.pair_info
        u.FastenButtons = self.fasten
        u.UnfastenAllButtons = self.unfasten
        u.CreateButtonholesForButtonHeads = self.create_holes
        u.ConvertTrimsToButtons = lambda trim, flag: self.calls.append(("convert", trim, flag)) or (self.buttons.__setitem__(0, self.buttons.get(0, 0) + 1) or 1)
        u.GetButtonHeadStyleColor = lambda style, mesh: rgba(self.head_colors.get((style, mesh), [10, 10, 10, 255]))
        u.SetButtonHeadStyleColor = lambda style, mesh, *c: [self.head_colors.__setitem__((style, m), list(c)) for m in (() if mesh == -1 else (mesh,))]  # live 219: -1 is a no-op
        u.GetButtonHoleStyleColor = lambda style: rgba(self.hole_colors.get(style, [0, 0, 0, 255]))
        u.SetButtonHoleStyleColor = lambda style, *c: self.hole_colors.__setitem__(style, list(c))

    def graphic_map(self, style):
        return self.material_store(1, style).front.base_color.map

    def size(self, style, colorway):
        return list(self.sizes.get((style, colorway), self.graphics[style].get("size", [100.0, 50.0])))

    def cw_state(self, style, colorway):
        return self.cw_graphic.setdefault((style, colorway), {})

    def style_patterns(self, *args):
        """(style) reads the current colorway; (colorway, style) that colorway (CLO docs overloads)."""
        colorway, style = (args[0], args[1]) if len(args) == 2 else (self.current_colorway, args[0])
        if colorway == self.current_colorway:
            return sorted(self.graphics[style]["placements"])
        return sorted(self.cw_placements.get((colorway, style), ()))

    def material_properties(self, colorway, index, browser, props):
        value = copy.deepcopy(self.material_store(browser.type, index))
        if browser.type == 1:  # OB_TYPE_GRAPHIC: per-colorway base color image and desaturation (-1 = current)
            state = self.cw_graphic.get((index, self.current_colorway if colorway == -1 else colorway), {})
            for key, item in state.items():
                setattr(value.front.base_color.map, key, item)
        return value

    def copy_graphic(self, style):
        self.graphics.append({**self.graphics[style], "name": self.graphics[style]["name"] + " copy", "placements": {}})
        return len(self.graphics) - 1

    def replace_graphic(self, *args):
        self.calls.append(("replace_graphic", args))
        if len(args) == 6:  # one colorway at an explicit size; other colorways untouched (CLO docs)
            colorway, style, path = args[0], args[1], args[2]
            self.sizes[(style, colorway)] = [args[4], args[5]]
            self.cw_state(style, colorway)["image_path"] = path
            return True
        style, path = args[0], args[1]  # all colorways sharing the style
        for (s, _), state in self.cw_graphic.items():
            if s == style:
                state.pop("image_path", None)
        self.graphic_map(style).image_path = path
        return True

    def resize(self, style, axis, value, only):
        size = self.size(style, self.current_colorway)
        if not only:
            size[1 - axis] = size[1 - axis] * value / size[axis]
        size[axis] = value
        self.sizes[(style, self.current_colorway)] = size

    def placement_points(self, colorway, style, pattern, is2d):
        x, y = self.graphics[style]["placements"][pattern]["center"]
        w, h = [v / 2 for v in self.size(style, colorway)]
        corners = [Position(x + dx, y + dy) for dx, dy in ((-w, h), (w, h), (w, -h), (-w, -h))]
        edges = [Position(x, y + h), Position(x + w, y), Position(x, y - h), Position(x - w, y)]
        points = PlacementPoints()
        points.center, points.corners, points.edgeCenters = Position(x, y), corners, edges
        return points

    def place_on_shape(self, colorway, style, name, face_value, z):
        self.calls.append(("place_on_shape", style, name, face_value, z))
        pattern = int(name.split("_")[1])
        if colorway != self.current_colorway:
            self.cw_placements.setdefault((colorway, style), set()).add(pattern)
            return True
        self.graphics[style]["placements"][pattern] = {"center": [0.0, 0.0], "dims": [10.0, 10.0], "locked": False}
        return True

    def reposition(self, colorway, style, pattern, anchor, x, y):
        self.calls.append(("reposition", style, pattern, anchor, x, y))
        w, h = [v / 2 for v in self.size(style, colorway)]
        offsets = {0: (0, 0), 1: (0, h), 2: (w, h), 3: (w, 0), 4: (w, -h), 5: (0, -h), 6: (-w, -h), 7: (-w, 0), 8: (-w, h)}[anchor]
        self.graphics[style]["placements"][pattern]["center"] = [x - offsets[0], y - offsets[1]]
        return True

    def draw_outline(self, pattern, points):
        corners = [(c.x, c.y) for c in points.corners]
        self.calls.append(("draw_outline", pattern, corners))
        self.shapes.setdefault(pattern, []).append(([(x, y, 0) for x, y in corners], True))
        lines = [SimpleNamespace(lineNumber=k, start=Position(*corners[k]), end=Position(*corners[(k + 1) % len(corners)])) for k in range(len(corners))]
        return SimpleNamespace(name="Shape_%d_%d" % (pattern, len(self.shapes[pattern]) - 1), lines=lines, intersections=[])

    def set_stitch_color(self, style, line, *color):
        for k in (range(4) if line == -1 else (line,)):
            self.ts_styles[style]["color"][k] = list(color)

    def place_topstitch(self, colorway, style, pattern, line, anchor):
        self.calls.append(("place_topstitch", style, pattern, (line.start.x, line.start.y, line.end.x, line.end.y), anchor))
        self.topstitches[pattern] = self.topstitches.get(pattern, 0) + 1
        return True

    def set_trim_color(self, style, mesh, *color):
        for m in ((0, 1) if mesh == -1 else (mesh,)):
            self.trims[style]["color"][m] = list(color)

    def pairs(self, mode, bp, hp, count, option, extra):
        self.calls.append(("pairs", mode, bp, hp, count, vars(option).copy(), extra))
        if self.pair_reason:
            return json.dumps({"status": "error", "reason": self.pair_reason, "createdCount": 0, "skippedCount": 0})
        self.buttons[bp] = self.buttons.get(bp, 0) + count
        self.buttonholes[hp] = self.buttonholes.get(hp, 0) + count
        return json.dumps({"status": "success", "createdCount": count, "skippedCount": 0, "placements": []})

    def pair_info(self, max_distance, tolerance):
        heads, holes = sum(self.buttons.values()), sum(self.buttonholes.values())
        pairs = [{"fastened": k < self.fastened, "fastenable": True} for k in range(min(heads, holes))]
        return json.dumps({"maxDistance": max_distance, "misalignmentTolerance": tolerance, "buttonHeadCount": heads, "buttonHoleCount": holes, "pairs": pairs})

    def fasten(self, distance):
        before = self.fastened
        self.fastened = min(sum(self.buttons.values()), sum(self.buttonholes.values()))
        return self.fastened - before

    def unfasten(self):
        count, self.fastened = self.fastened, 0
        return count

    def create_holes(self):
        created = 0
        for pattern, heads in self.buttons.items():
            missing = max(0, heads - self.buttonholes.get(pattern, 0))
            self.buttonholes[pattern] = self.buttonholes.get(pattern, 0) + missing
            created += missing
        return created


class GraphicsCase(materials.MaterialsCase):
    def setUp(self):
        super().setUp()
        self.fake = GraphicsNative(self.root / "native-out")

    def placed_graphic(self):
        self.ok(self.polygon())
        self.png()
        self.ok({"kind": "graphic.add", "path": "logo.png", "pattern_index": 0, "x_mm": 50, "y_mm": 50, "width_mm": 20, "height_mm": 10})


class GraphicStyleTests(GraphicsCase):
    def test_copy_import_and_open(self):
        self.placed_graphic()
        copied = self.ok({"kind": "graphic.style", "action": "copy", "style_index": 0})
        self.assertEqual((copied["result"]["new_style_index"], copied["verification"]["level"]), (1, "verified"))
        imported = self.ok({"kind": "graphic.style", "action": "import_image", "path": "logo.png"})
        self.assertEqual(imported["result"]["new_style_index"], 2)
        (self.root / "style.grp").write_bytes(b"grp")
        self.assertEqual(self.ok({"kind": "graphic.style", "action": "open_file", "path": "style.grp"})["result"]["graphic_style_count_after"], 4)
        self.fake.modules["utility_api"].CopyGraphicStyle = lambda style: -1
        self.assertEqual(self.dispatch({"kind": "graphic.style", "action": "copy", "style_index": 0})["status"], "partial")
        self.failed({"kind": "graphic.style", "action": "copy", "style_index": 9}, "object_not_found")

    def test_dimensions_width_with_ratio_and_rejections(self):
        self.placed_graphic()
        both = self.ok({"kind": "graphic.style", "action": "set_dimensions", "style_index": 0, "width_mm": 40, "height_mm": 30})
        self.assertEqual(both["verification"]["level"], "verified")
        ratio = self.ok({"kind": "graphic.style", "action": "set_dimensions", "style_index": 0, "width_mm": 80, "keep_ratio": True})
        self.assertEqual(ratio["result"]["dimensions_after_mm"], [80.0, 60.0])
        self.assertEqual(ratio["result"]["checks"]["aspect_ratio_kept"]["status"], "matched")
        self.failed({"kind": "graphic.style", "action": "set_dimensions", "style_index": 0, "width_mm": 5, "height_mm": 5, "keep_ratio": True}, "invalid_arguments")
        self.failed({"kind": "graphic.style", "action": "set_dimensions", "style_index": 0, "width_mm": 5, "colorway_index": 0}, "invalid_arguments")
        self.fake.modules["utility_api"].SetGraphicStyleDimensions = lambda *args: None
        self.assertEqual(self.dispatch({"kind": "graphic.style", "action": "set_dimensions", "style_index": 0, "width_mm": 41, "height_mm": 31})["status"], "partial")

    def test_replace_base_color_and_desaturation_readback(self):
        self.placed_graphic()
        self.png("new.png")
        replaced = self.ok({"kind": "graphic.style", "action": "replace_image", "style_index": 0, "path": "new.png", "anchor": "left_up",
                            "colorway_index": 0, "width_mm": 60, "height_mm": 30})
        self.assertEqual(self.calls("replace_graphic")[0][1][3], 8)
        self.assertEqual(replaced["verification"]["level"], "verified")
        self.assertEqual(replaced["result"]["checks"]["base_color_map_sha256"]["status"], "matched")
        self.failed({"kind": "graphic.style", "action": "replace_image", "style_index": 0, "path": "new.png", "width_mm": 60}, "invalid_arguments")
        desat = self.ok({"kind": "graphic.style", "action": "desaturate", "style_index": 0, "enabled": True})
        self.assertEqual(desat["verification"]["level"], "verified")
        self.fake.modules["utility_api"].SetGraphicStyleBaseColorMapTextureDesaturation = lambda *args: None
        self.assertEqual(self.dispatch({"kind": "graphic.style", "action": "desaturate", "style_index": 0, "enabled": False})["status"], "partial")

    def test_pbr_maps_set_generate_delete(self):
        self.placed_graphic()
        self.png("n.png")
        self.assertEqual(self.ok({"kind": "graphic.style", "action": "set_map", "style_index": 0, "map": "normal", "path": "n.png"})["verification"]["level"], "verified")
        generated = self.ok({"kind": "graphic.style", "action": "generate_map", "style_index": 0, "map": "roughness"})
        self.assertTrue(generated["result"]["map_after"]["assigned"])
        self.assertFalse(self.ok({"kind": "graphic.style", "action": "delete_map", "style_index": 0, "map": "roughness"})["result"]["map_after"]["assigned"])
        self.failed({"kind": "graphic.style", "action": "generate_map", "style_index": 0, "map": "metalness"}, "invalid_arguments")
        got = self.ok({"kind": "graphic.style", "action": "get", "style_index": 0})
        self.assertTrue(got["result"]["maps"]["normal"]["assigned"])
        self.assertEqual(self.ok({"kind": "graphic.style", "action": "assign_to_graphic", "style_index": 0, "graphic_index": 0,
                                  "assign_option": "all_colorways_linked"})["verification"]["level"], "observed")
        self.assertEqual(self.calls("style_to_graphic")[0][3], 3)

    def test_base_color_map_has_no_colorway_overload_in_219(self):
        self.placed_graphic()
        (self.root / "new.png").write_bytes(extended.png_bytes(16, 16, b"new"))
        # MD 2026.1.219 binds only SetGraphicBaseColorMapTexture(path, style): refused before any native call.
        self.failed({"kind": "graphic.style", "action": "set_base_color_map", "style_index": 0, "path": "new.png", "colorway_index": 1}, "invalid_arguments")
        done = self.ok({"kind": "graphic.style", "action": "set_base_color_map", "style_index": 0, "path": "new.png"})
        self.assertEqual((done["verification"]["level"], done["result"]["checks"]["base_color_map_sha256"]["status"]), ("verified", "matched"))

    def test_desaturation_reads_back_the_changed_colorway(self):
        self.placed_graphic()
        # Read back through GetMaterialProperties for the changed colorway, not the current one (-1).
        desat = self.ok({"kind": "graphic.style", "action": "desaturate", "style_index": 0, "enabled": True, "colorway_index": 1})
        self.assertEqual(desat["verification"]["level"], "verified")
        self.assertNotIn("desaturate_enabled", self.fake.cw_graphic.get((0, 0), {}))

    def test_per_colorway_replace_readback(self):
        self.placed_graphic()
        # Per-colorway replacement: base image read for that colorway; size getter (current colorway) only reported.
        (self.root / "cw1.png").write_bytes(extended.png_bytes(16, 16, b"cw1"))
        replaced = self.ok({"kind": "graphic.style", "action": "replace_image", "style_index": 0, "path": "cw1.png", "colorway_index": 1,
                            "width_mm": 60, "height_mm": 30})
        self.assertEqual(self.calls("replace_graphic")[0][1][:2], (1, 0))
        self.assertEqual(replaced["result"]["checks"]["base_color_map_sha256"]["status"], "matched")
        self.assertNotIn("dimensions_mm", replaced["result"]["checks"])
        self.assertNotEqual(replaced["result"]["dimensions_current_colorway_mm"], [60.0, 30.0])

    def test_generate_map_for_another_colorway_is_reported_not_enforced(self):
        self.placed_graphic()
        # Auto-generate takes the colorway, the map getter does not (current colorway).
        other = self.ok({"kind": "graphic.style", "action": "generate_map", "style_index": 0, "map": "normal", "colorway_index": 1})
        self.assertEqual(other["verification"]["level"], "observed")
        self.assertTrue(any("colorway 1" in item for item in other["verification"]["unverified"]))
        current = self.ok({"kind": "graphic.style", "action": "generate_map", "style_index": 0, "map": "normal", "colorway_index": 0})
        self.assertEqual(current["verification"]["level"], "verified")


class GraphicPlaceTests(GraphicsCase):
    def test_reposition_anchor_lands_on_target(self):
        self.placed_graphic()
        response = self.ok({"kind": "graphic.place", "action": "reposition", "style_index": 0, "pattern_index": 0, "anchor": "left_up", "x_mm": 10, "y_mm": 90})
        self.assertEqual(response["verification"]["level"], "verified")
        self.assertEqual(self.calls("reposition")[0][3], 8)
        self.fake.modules["utility_api"].RepositionGraphicByAnchor = lambda *args: True
        self.assertEqual(self.dispatch({"kind": "graphic.place", "action": "reposition", "style_index": 0, "pattern_index": 0, "x_mm": 1, "y_mm": 2})["status"], "partial")

    def test_draw_outline_then_fill_shape(self):
        self.placed_graphic()
        drawn = self.ok({"kind": "graphic.place", "action": "draw_outline", "pattern_index": 0, "style_index": 0})
        self.assertEqual(drawn["result"]["shape"]["name"], "Shape_0_0")
        self.assertEqual(len(drawn["result"]["shape"]["lines"]), 4)
        explicit = self.ok({"kind": "graphic.place", "action": "draw_outline", "pattern_index": 0, "corners": [{"x": 1, "y": 1}, {"x": 9, "y": 1}, {"x": 5, "y": 8}]})
        self.assertEqual(explicit["verification"]["level"], "verified")
        self.failed({"kind": "graphic.place", "action": "draw_outline", "pattern_index": 0}, "invalid_arguments")
        filled = self.ok({"kind": "graphic.place", "action": "on_internal_shape", "style_index": 0, "shape_name": "Shape_0_1", "face": "both"})
        self.assertEqual(filled["verification"]["level"], "verified")
        self.assertEqual(self.calls("place_on_shape")[0][3], 2)
        self.failed({"kind": "graphic.place", "action": "on_internal_shape", "style_index": 0, "shape_name": "Nope"}, "object_not_found")
        self.fake.modules["utility_api"].DrawInternalLinesAroundGraphic = lambda pattern, points: SimpleNamespace(name="", lines=[], intersections=[])
        self.assertEqual(self.dispatch({"kind": "graphic.place", "action": "draw_outline", "pattern_index": 0, "style_index": 0})["status"], "partial")

    def test_shape_fill_in_another_colorway_reads_that_colorway(self):
        self.placed_graphic()
        self.ok({"kind": "graphic.style", "action": "copy", "style_index": 0})
        self.ok({"kind": "graphic.place", "action": "draw_outline", "pattern_index": 0, "corners": [{"x": 1, "y": 1}, {"x": 9, "y": 1}, {"x": 5, "y": 8}]})
        filled = self.ok({"kind": "graphic.place", "action": "on_internal_shape", "style_index": 1, "shape_name": "Shape_0_0", "colorway_index": 1})
        self.assertEqual((filled["result"]["pattern_indices_after"], filled["verification"]["level"]), ([0], "verified"))
        self.assertEqual(self.fake.graphics[1]["placements"], {})


class TopstitchTests(GraphicsCase):
    def test_style_set_get_find_and_mismatch(self):
        response = self.ok({"kind": "topstitch.style", "action": "set", "style_index": 0, "name": "Jeans", "width": 1.2, "distance": 6,
                            "number_of_lines": 2, "color": {"r": 200, "g": 120, "b": 20}, "model_type": "obj", "offset_index": 2})
        self.assertEqual(response["verification"]["level"], "verified")
        self.assertEqual(self.fake.ts_styles[0]["color"][3], [200, 120, 20, 255])
        got = self.ok({"kind": "topstitch.style", "action": "get", "style_index": 0})
        self.assertEqual((got["result"]["name"], got["result"]["model_type_name"]), ("Jeans", "obj"))
        self.assertEqual([row["number_of_lines"] for row in got["result"]["stitch_lines"]], [2, 1])
        self.assertEqual(self.ok({"kind": "topstitch.style", "action": "find", "name": "Jeans"})["result"]["style_index"], 0)
        self.failed({"kind": "topstitch.style", "action": "set", "style_index": 0, "opacity": 50}, "invalid_arguments")
        self.failed({"kind": "topstitch.style", "action": "set", "style_index": 3, "name": "x"}, "object_not_found")
        self.fake.modules["utility_api"].SetTopStitchWidthValue = lambda *args: None
        self.assertEqual(self.dispatch({"kind": "topstitch.style", "action": "set", "style_index": 0, "width": 3})["status"], "partial")

    def test_import_export(self):
        (self.root / "jeans.sst").write_bytes(b"SST")
        imported = self.ok({"kind": "topstitch.style", "action": "import", "path": "jeans.sst"})
        self.assertEqual((imported["result"]["new_style_index"], imported["verification"]["level"]), (1, "verified"))
        exported = self.ok({"kind": "topstitch.style", "action": "export", "style_index": 1, "path": "artifacts/ts/jeans.sst"})
        self.assertTrue(Path(exported["result"]["artifact"]["path"]).is_file())
        self.failed({"kind": "topstitch.style", "action": "export", "style_index": 1, "path": "artifacts/ts/jeans.png"}, "invalid_path")

    def test_assigned_list_set_and_internal_line(self):
        self.ok(self.polygon())
        self.ok({"kind": "topstitch.add", "mode": "segment", "style_index": 0, "pattern_index": 0, "line_index": 1})
        listed = self.ok({"kind": "topstitch.assigned", "action": "list", "pattern_index": 0})
        self.assertEqual(listed["result"]["assigned_count"], 1)
        self.assertEqual(listed["result"]["stitches"][0]["curved_length"], 10)
        changed = self.ok({"kind": "topstitch.assigned", "action": "set", "pattern_index": 0, "stitch_index": 0, "curved": True, "z_offset": 0.5, "extend_end": True})
        self.assertEqual(changed["verification"]["level"], "verified")
        self.failed({"kind": "topstitch.assigned", "action": "set", "pattern_index": 0, "stitch_index": 4, "curved": True}, "object_not_found")
        self.failed({"kind": "topstitch.assigned", "action": "place_on_internal_line", "pattern_index": 0, "style_index": 0,
                     "line": {"start": {"x": 10, "y": 10}, "end": {"x": 50, "y": 10}}}, "precondition_failed")
        self.ok({"kind": "internal_line.create", "pattern_index": 0, "mode": "points", "points": [{"x": 10, "y": 10}, {"x": 50, "y": 10}]})
        placed = self.ok({"kind": "topstitch.assigned", "action": "place_on_internal_line", "pattern_index": 0, "style_index": 0, "anchor": "left",
                          "line": {"start": {"x": 10, "y": 10}, "end": {"x": 50, "y": 10}}})
        self.assertEqual(placed["verification"]["level"], "verified")
        self.assertEqual(self.calls("place_topstitch")[0][3:], ((10.0, 10.0, 50.0, 10.0), 7))
        self.fake.modules["pattern_api"].SetPatternAssignedTopstitchZOffset = lambda *args: None
        self.assertEqual(self.dispatch({"kind": "topstitch.assigned", "action": "set", "pattern_index": 0, "stitch_index": 0, "z_offset": 2})["status"], "partial")

    def test_assigned_count_error_value_is_not_a_count(self):
        self.ok(self.polygon())
        self.ok({"kind": "topstitch.add", "mode": "segment", "style_index": 0, "pattern_index": 0, "line_index": 1})
        self.fake.modules["pattern_api"].GetPatternAssignedTopstitchCount = lambda pattern: -1  # CLO docs: -1 on error
        listed = self.ok({"kind": "topstitch.assigned", "action": "list", "pattern_index": 0})
        self.assertIsNone(listed["result"]["assigned_count"])
        self.assertIn("assigned_count", listed["result"]["unavailable"])
        changed = self.ok({"kind": "topstitch.assigned", "action": "set", "pattern_index": 0, "stitch_index": 0, "curved": True})
        self.assertEqual(changed["verification"]["level"], "verified")

    def test_opacity_per_line_with_range_note(self):
        response = self.ok({"kind": "topstitch.style", "action": "set", "style_index": 0, "opacity": 40, "color_line_index": 1})
        self.assertEqual((response["verification"]["level"], self.fake.ts_styles[0]["opacity"][1]), ("verified", 40))
        self.assertTrue(any("opacity range" in item for item in response["verification"]["unverified"]))


class TrimStyleTests(GraphicsCase):
    def test_get_set_material_color_and_mismatch(self):
        got = self.ok({"kind": "trim.style", "action": "get", "style_index": 0})
        self.assertEqual(got["result"]["styles"][0]["name"], "Snap")
        response = self.ok({"kind": "trim.style", "action": "set", "style_index": 0, "mesh_index": 0, "color": {"r": 1, "g": 2, "b": 3},
                            "material": {"metalness": 0.8, "roughness_map_invert": True, "material_type": 4}})
        self.assertEqual(response["verification"]["level"], "verified")
        self.assertEqual(self.fake.trims[0]["material"]["Metalness"], "0.800000")
        self.failed({"kind": "trim.style", "action": "set", "style_index": 0, "mesh_index": -1, "material": {"metalness": 0.1}}, "invalid_arguments")
        self.fake.modules["utility_api"].SetTrimMaterialProperties = lambda *args: None
        self.assertEqual(self.dispatch({"kind": "trim.style", "action": "set", "style_index": 0, "material": {"metalness": 0.3}})["status"], "partial")

    def test_open_import_find(self):
        (self.root / "zip.trm").write_bytes(b"TRM")
        self.assertEqual(self.ok({"kind": "trim.style", "action": "open_file", "path": "zip.trm"})["verification"]["level"], "verified")
        imported = self.ok({"kind": "trim.style", "action": "import", "path": "zip.trm", "translate_to_origin": True})
        self.assertEqual(self.calls("import_trim")[0][2], True)
        self.assertEqual(imported["result"]["trim_style_count_after"], 3)
        self.assertEqual(self.ok({"kind": "trim.style", "action": "find", "name": "Snap"})["result"]["style_index"], 0)
        self.failed({"kind": "trim.style", "action": "import", "path": "zip.obj"}, "invalid_path")

    def test_open_file_refuses_unknown_append_index(self):
        (self.root / "zip.trm").write_bytes(b"TRM")

        def broken(*args):
            raise RuntimeError("unavailable")
        u, opened = self.fake.modules["utility_api"], []
        u.GetTrimStyleCount = u.GetTrimStyleListWithIndex = broken
        u.OpenTrimStyleFileByIndex = lambda path, index: opened.append(index) or True
        self.failed({"kind": "trim.style", "action": "open_file", "path": "zip.trm"}, "precondition_failed")
        self.assertEqual(opened, [])


class ButtonPairTests(GraphicsCase):
    def sewn(self):
        self.two_patterns()
        self.ok({"kind": "sewing.create", "pattern_a": 0, "line_a": 1, "pattern_b": 1, "line_b": 3})

    def test_place_verified_by_count_deltas(self):
        self.sewn()
        response = self.ok({"kind": "button.pairs", "action": "place", "button_pattern": 0, "button_line": 1, "hole_pattern": 1, "hole_line": 3,
                            "edge_offset_mm": 15, "distances_mm": [20, 50, 80], "edge_origin": "bottom"})
        self.assertEqual((response["result"]["created_count"], response["verification"]["level"]), (3, "verified"))
        sent = self.calls("pairs")[0][5]
        self.assertEqual((sent["edgeOrigin"], sent["buttonHeadStyleIndex"], sent["buttonholeStyleIndex"]), (1, 0, 0))
        self.assertFalse(any("argument order" in item for item in response["verification"]["unverified"]))  # live-verified for place
        distributed = self.ok({"kind": "button.pairs", "action": "distribute", "button_pattern": 0, "button_line": 1, "hole_pattern": 1, "hole_line": 3,
                               "edge_offset_mm": 15, "count": 2, "start_margin_mm": 10, "end_margin_mm": 10})
        self.assertEqual(distributed["result"]["counts_after"]["heads"], 5)
        self.assertEqual(self.calls("pairs")[1][4:], (2, self.calls("pairs")[1][5], (10.0, 10.0)))
        self.assertTrue(any("margin" in item for item in distributed["verification"]["unverified"]))

    def test_preconditions_refused_before_native_call(self):
        self.two_patterns()
        base = {"kind": "button.pairs", "action": "place", "button_pattern": 0, "button_line": 1, "hole_pattern": 1, "hole_line": 3, "edge_offset_mm": 15, "distances_mm": [20]}
        self.failed(base, "precondition_failed")  # not sewn
        self.ok({"kind": "sewing.create", "pattern_a": 0, "line_a": 1, "pattern_b": 1, "line_b": 3})
        self.fake.patterns[1]["arrangement"] = {"Type": "Curved"}
        curved = self.failed(base, "precondition_failed")
        self.assertIn("Curved", curved["error"]["message"])
        self.assertIn("drape", curved["error"]["message"])  # Flat re-places the piece: place before draping
        self.fake.patterns[1]["arrangement"] = {"Type": "Flat"}
        self.failed({**base, "distances_mm": [5000]}, "invalid_arguments")
        self.failed({**base, "hole_pattern": 0}, "invalid_arguments")
        self.failed({**base, "hole_width_mm": 10}, "invalid_arguments")
        self.failed({**base, "count": 3}, "invalid_arguments")
        self.fake.buttonhole_styles = []
        self.failed(base, "no_button_style")
        self.assertEqual(self.calls("pairs"), [])

    def test_native_refusal_reports_reason_and_hint(self):
        self.sewn()
        self.fake.pair_reason = "POSITION_OFF_PATTERN"
        response = self.dispatch({"kind": "button.pairs", "action": "place", "button_pattern": 0, "button_line": 1, "hole_pattern": 1, "hole_line": 3,
                                  "edge_offset_mm": 15, "distances_mm": [20]})
        self.assertEqual(response["status"], "partial")
        self.assertEqual(response["error"]["details"]["reason"], "POSITION_OFF_PATTERN")
        self.assertFalse(response["error"]["details"]["scene_changed"])

    def test_fasten_unfasten_holes_convert_and_colors(self):
        self.sewn()
        self.fake.buttons[0] = 2
        holes = self.ok({"kind": "button.pairs", "action": "create_buttonholes"})
        self.assertEqual((holes["result"]["native_count"], holes["verification"]["level"]), (2, "verified"))
        fastened = self.ok({"kind": "button.pairs", "action": "fasten", "max_distance_mm": 80})
        self.assertEqual((fastened["result"]["native_count"], fastened["verification"]["level"]), (2, "verified"))
        self.assertEqual(self.ok({"kind": "button.pairs", "action": "unfasten_all"})["result"]["counts_after"]["fastened"], 0)
        self.failed({"kind": "button.pairs", "action": "convert_trims", "trim_style_index": 0}, "invalid_arguments")
        converted = self.ok({"kind": "button.pairs", "action": "convert_trims", "trim_style_index": 0, "recovery_path": "artifacts/conv.zprj"})
        self.assertTrue((self.root / "artifacts/conv.zprj").is_file())
        self.assertEqual(converted["result"]["heads_delta"], 1)
        colored = self.ok({"kind": "button.pairs", "action": "set_style_color", "style_target": "button_all", "style_index": 0, "color": {"r": 9, "g": 8, "b": 7}})
        self.assertEqual(set(colored["result"]["checks"]), {"button_head", "button_thread"})
        info = self.ok({"kind": "button.pairs", "action": "info", "style_index": 0})
        self.assertEqual(info["result"]["style_colors_rgba_255"]["button_thread"], [9.0, 8.0, 7.0, 255.0])
        self.fake.modules["utility_api"].FastenButtons = lambda distance: "two"
        self.assertEqual(self.dispatch({"kind": "button.pairs", "action": "fasten"})["status"], "partial")


if __name__ == "__main__":
    unittest.main()
