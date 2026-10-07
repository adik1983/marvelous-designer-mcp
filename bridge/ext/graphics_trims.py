"""Graphics, topstitch, trim and button-pair extension commands.

Semantics: CLO API reference (developer.clo3d.com/list.html, SDK v11) for graphics/topstitch/trim
styles (the RGBA colour getters/setters and SetGraphicStyleToGraphic are documented there without an
@ingroup tag); research/md-2026.1.219-new-api.md for the button-pair calls new in MD 2026.1.219
(undocumented; meanings inferred from binary strings and marked unverified in the results).
Live MD 2026.1.219: PlaceButtonPairsOnEdge (pattern, line, pattern, line, edge offset mm, distances mm,
option), FastenButtons and SetButtonHeadStyleColor worked on Flat-arranged patterns; the Curved
pre-check fired. Module-level helpers take the dispatcher as `self` so no helper name collides with
Dispatcher or other mixins.
"""
import math
from pathlib import Path

BridgeError = core.BridgeError  # noqa: F821  (injected by the dispatcher loader)
_native_json = core._native_json  # noqa: F821
_short = core._short  # noqa: F821
file_sha256 = core.file_sha256  # noqa: F821
parse_style_entries = core.parse_style_entries  # noqa: F821
IMAGE_EXTENSIONS = core.IMAGE_EXTENSIONS  # noqa: F821
MAX_TEXTURE_BYTES = core.MAX_TEXTURE_BYTES  # noqa: F821
_jsonable = core._jsonable  # noqa: F821

ANCHORS = {"center": "CLOAPI_ANCHOR_CENTER", "up": "CLOAPI_ANCHOR_UP", "right_up": "CLOAPI_ANCHOR_RIGHT_UP", "right": "CLOAPI_ANCHOR_RIGHT",
           "right_down": "CLOAPI_ANCHOR_RIGHT_DOWN", "down": "CLOAPI_ANCHOR_DOWN", "left_down": "CLOAPI_ANCHOR_LEFT_DOWN",
           "left": "CLOAPI_ANCHOR_LEFT", "left_up": "CLOAPI_ANCHOR_LEFT_UP"}
ANCHOR_VALUES = {name: i for i, name in enumerate(ANCHORS)}  # CLO docs: 0=Center 1=Up ... 8=LeftUp
GRAPHIC_MAPS = {"normal": ("GetGraphicNormalMapTexture", "SetGraphicNormalMapTexture", "AutoGenerateGraphicNormalMap", "DeleteGraphicNormalMap"),
                "displacement": ("GetGraphicDisplacementMapTexture", "SetGraphicDisplacementMapTexture", "AutoGenerateGraphicDisplacementMap", "DeleteGraphicDisplacementMap"),
                "opacity": ("GetGraphicOpacityMapTexture", "SetGraphicOpacityMapTexture", "AutoGenerateGraphicOpacityMap", "DeleteGraphicOpacityMap"),
                "roughness": ("GetGraphicRoughnessMapTexture", "SetGraphicRoughnessMapTexture", "AutoGenerateGraphicRoughnessMap", "DeleteGraphicRoughnessMap"),
                "metalness": ("GetGraphicMetalnessMapTexture", "SetGraphicMetalnessMapTexture", None, None)}
ASSIGN_OPTIONS = {"current_colorway": 1, "all_colorways_unlinked": 2, "all_colorways_linked": 3}
GRAPHIC_FACES = {"front": 0, "back": 1, "both": 2}
MODEL_TYPES = {"obj": 0, "texture": 1}
TRIM_MATERIAL = (("material_type", "MaterialType", "int"), ("metalness", "Metalness", "float"), ("normal_map_intensity", "NormalMapIntensity", "float"),
                 ("opacity", "Opacity", "float"), ("reflection_intensity", "ReflectionIntensity", "float"), ("roughness", "Roughness", "float"),
                 ("roughness_map_intensity", "RoughnessMapIntensity", "float"), ("roughness_map_invert", "RoughnessMapInvert", "bool"))
BUTTON_TARGETS = {"button_head": 0, "button_thread": 1, "button_all": -1, "buttonhole": None}
EDGE_ORIGINS = {"top": "BUTTON_PAIR_EDGE_ORIGIN_TOP", "bottom": "BUTTON_PAIR_EDGE_ORIGIN_BOTTOM"}
PAIR_OPTIONS = ("edge_origin", "head_style_index", "hole_style_index", "hole_width_mm", "hole_height_mm", "button_angle_deg", "hole_angle_deg")
# Failure codes of Place/DistributeButtonPairsOnEdge (binary strings, MD 2026.1.219) with remedies.
PAIR_REASONS = {
    "NOT_FINITE_ARGUMENT": "a numeric argument is NaN or infinite",
    "NO_EDITOR": "the pattern editor is not available",
    "INVALID_PATTERN": "button or buttonhole pattern index is invalid (real pattern-list order)",
    "SAME_PATTERN": "button and buttonhole pattern must differ",
    "CURVED_PATTERN_NOT_SUPPORTED": "a pattern uses the Curved arrangement shape style. Switching it to Flat (md_arrangement_set shape_style) "
                                    "re-places the piece in 3D and loses the drape, so place buttons before draping (Flat), then switch back "
                                    "to Curved and simulate",
    "INVALID_LINE": "line index does not exist on the pattern or has no length",
    "NOT_SEAM_PAIRED": "the two patterns are not sewn together; create a seam between them first (for an open placket: a short internal "
                       "line on each piece at one button position, sewn together with sewing.create_segment child_a/child_b, is enough)",
    "INVALID_STYLE_INDEX": "head_style_index/hole_style_index is outside the style lists",
    "NO_BUTTON_STYLE": "the project has no button head or no buttonhole style",
    "INVALID_BUTTONHOLE_SIZE": "hole_width_mm and hole_height_mm must both be 0 (style size) or both > 0",
    "EDGE_OFFSET_OUT_OF_BOUNDS": "edge_offset_mm is larger than the pattern extent behind the edge",
    "INVALID_BUTTON_COUNT": "count must be at least 1",
    "MARGINS_EXCEED_EDGE": "start_margin_mm + end_margin_mm exceed an edge length",
    "EMPTY_DISTANCE_LIST": "distances_mm is empty",
    "DISTANCE_OUT_OF_RANGE": "a distance lies outside one of the two edges; nothing was created",
    "POSITION_OFF_PATTERN": "a button or hole position falls outside a pattern (concave outline?)",
}


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------
def checked_action(self, command, table):
    action = command["action"]
    required, optional = table[action]
    given = self.explicit(command, [key for key in command if key not in ("kind", "action")])
    foreign = sorted(set(given) - set(required) - set(optional))
    if foreign:
        raise BridgeError("invalid_arguments", "Properties not valid for action=" + action + ": " + ", ".join(foreign),
                          {"allowed": sorted(set(required) | set(optional))})
    missing = [key for key in required if key not in command]
    if missing:
        raise BridgeError("invalid_arguments", "action=" + action + " requires " + ", ".join(missing))
    return action


def read(self, module, name, *args):
    value, reason = self.try_api(module, name, *args)
    return (value, None) if reason is None else (None, reason)


def as_count(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 100000 else None


def check(checks, key, expected, actual, matched, reason=None):
    if actual is None and reason is not None:
        checks[key] = {"status": "readback_unavailable", "expected": expected, "reason": reason}
    else:
        checks[key] = {"status": "matched" if matched else "mismatch", "expected": expected, "actual": actual}


def rgba_list(color, alpha_default=255):
    return [int(color["r"]), int(color["g"]), int(color["b"]), int(color.get("a", alpha_default))]


def color_check(self, checks, key, expected, raw, reason):
    actual, scale = self.native_rgba(raw) if reason is None else (None, None)
    if actual is None:
        checks[key] = {"status": "readback_unavailable", "expected": expected, "reason": reason or "unexpected color type"}
        return
    checks[key] = {"status": "matched" if all(abs(a - e) <= 1.0 for a, e in zip(actual, expected)) else "mismatch",
                   "expected": expected, "actual": actual, "readback_scale": scale}


def color_value(self, raw, reason):
    if reason is not None:
        return None
    values, _ = self.native_rgba(raw)
    return values


def anchor_value(self, name):
    try:
        return self.native_enum(ANCHORS[name], "CloApiAnchorPoint")
    except BridgeError:
        return ANCHOR_VALUES[name]  # CLO docs: plain integers are accepted too


def image_input(self, value, extensions=IMAGE_EXTENSIONS):
    path = self.path(value, extensions, True)
    if path.stat().st_size > MAX_TEXTURE_BYTES:
        raise BridgeError("invalid_arguments", "Image exceeds 256 MiB")
    if path.suffix.lower() in IMAGE_EXTENSIONS:
        readable, reason = self.try_api("utility_api", "IsReadableImageFormat", str(path))
        if reason is None and readable is not True:
            raise BridgeError("invalid_arguments", "Host does not recognize this file as a readable image")
    return path


def xy(value):
    if value is None:
        return None
    x, y = getattr(value, "x", None), getattr(value, "y", None)
    return [float(x), float(y)] if isinstance(x, (int, float)) and isinstance(y, (int, float)) and not isinstance(x, bool) else None


def internal_shapes(self, pattern):
    shapes, reason = read(self, "utility_api", "GetInternalShapeInformation", pattern)
    if reason is not None or not isinstance(shapes, (list, tuple)):
        return None, reason or "unexpected return type"
    return list(shapes), None


def shape_record(shape):
    lines = []
    for line in list(getattr(shape, "lines", None) or [])[:200]:
        lines.append({"line_number": getattr(line, "lineNumber", None), "start": xy(getattr(line, "start", None)), "end": xy(getattr(line, "end", None))})
    intersections = [{"point": xy(getattr(item, "coordinate", None)), "line_a": getattr(item, "lineANumber", None), "line_b": getattr(item, "lineBNumber", None)}
                     for item in list(getattr(shape, "intersections", None) or [])[:200]]
    return {"name": getattr(shape, "name", None), "lines": lines, "intersections": intersections}


def style_placements(self, style, colorway=None):
    """Pattern indices carrying the style; CLO docs: (style) or (colorway, style) for one colorway."""
    args = (style,) if colorway is None else (colorway, style)
    placed, reason = read(self, "utility_api", "GetGraphicStylePatternPieceIndices", *args)
    return ([int(i) for i in placed], None) if reason is None and isinstance(placed, (list, tuple)) else (None, reason or "unexpected return type")


def graphic_material(self, style, colorway=-1):
    """Graphic material via GetMaterialProperties (CLO docs: colorway 0..n-1, -1 = current colorway); the
    Object Browser index is assumed equal to the style index and counts as confirmed only when the
    Object Browser name equals GetGraphicStyleName."""
    try:
        names, reason = self.object_browser_names("OB_TYPE_GRAPHIC", True)
        name = self.api("utility_api", "GetGraphicStyleName", style)
        confirmed = names is not None and style < len(names) and names[style] == name
        browser = self.native_object("ObjectBrowserContextOptions")
        self.set_option(browser, "type", self.native_enum("OB_TYPE_GRAPHIC", "ObjectBrowserType"))
        self.set_option(browser, "bIncludeUnusedObjects", True)
        properties = self.native_object("MaterialPropertyOptions")
        context = self.native_object("MaterialContextOptions")
        context.targetComponent = self.native_enum("COMPONENT_NONE", "MaterialTargetComponent")
        properties.contextOptions = context
        native = self.api("utility_api", "GetMaterialProperties", colorway, style, browser, properties)
        base = getattr(getattr(getattr(native, "front", None), "base_color", None), "map", None)
        return {"mapping_confirmed": confirmed, "image_path": getattr(base, "image_path", None),
                "desaturate_enabled": getattr(base, "desaturate_enabled", None), "reason": None if base is not None else "no base color map in readback"}
    except BridgeError as exc:
        return {"mapping_confirmed": False, "reason": exc.code + ": " + str(exc)}
    except Exception as exc:
        return {"mapping_confirmed": False, "reason": type(exc).__name__ + ": " + str(exc)[:200]}


def base_map_observation(self, result, checks, unverified, style, source, colorway=-1):
    material = graphic_material(self, style, colorway)
    texture = self.texture_file(material["image_path"]) if isinstance(material.get("image_path"), str) else None
    result["base_color_readback"] = {"material": material, "texture": texture}
    if material.get("mapping_confirmed") and texture and texture.get("content_available"):
        check(checks, "base_color_map_sha256", source, texture.get("sha256"), texture.get("sha256") == source)
    else:
        unverified.append("base color image bytes (graphic material readback unconfirmed: " + str(material.get("reason") or "no image file") + ")")


def topstitch_total(self):
    count, _ = read(self, "utility_api", "GetTopStitchCount", False)
    count = as_count(count)
    try:
        listed = len(self.topstitch_styles())
    except BridgeError:
        listed = None
    values = [value for value in (count, listed) if value is not None]
    return max(values) if values else None


def topstitch_index(self, value):
    total = topstitch_total(self)
    if total is not None and not 0 <= value < total:
        raise BridgeError("object_not_found", "Invalid topstitch style index", {"index": value, "topstitch_style_count": total})
    return int(value)


def assigned_count(self, pattern):
    """GetPatternAssignedTopstitchCount, or None: CLO docs return -1 on error (not a count)."""
    count = self.topstitch_count(pattern)
    return count if count is not None and count >= 0 else None


def trim_total(self):
    count, _ = read(self, "utility_api", "GetTrimStyleCount", False)
    count = as_count(count)
    raw, reason = read(self, "utility_api", "GetTrimStyleListWithIndex")
    entries = parse_style_entries(raw) if reason is None and raw is not None else None
    values = [value for value in (count, len(entries) if isinstance(entries, list) else None) if value is not None]
    return (max(values) if values else None), entries


def trim_index(self, value):
    total, _ = trim_total(self)
    if total is not None and not 0 <= value < total:
        raise BridgeError("object_not_found", "Invalid trim style index", {"index": value, "trim_style_count": total})
    return int(value)


def pair_info(self, max_distance=50.0, tolerance=5.0):
    raw, reason = read(self, "utility_api", "GetButtonPairInfoAsJson", float(max_distance), float(tolerance))
    if reason is not None:
        return None, reason
    data = _native_json(raw)
    return (data, None) if isinstance(data, dict) and "raw" not in data else (None, "unparseable GetButtonPairInfoAsJson return")


def pair_counts(self):
    """(heads, holes, fastened) from GetButtonPairInfoAsJson, or None when unreadable."""
    data, _ = pair_info(self)
    if data is None:
        return None
    heads, holes = as_count(data.get("buttonHeadCount")), as_count(data.get("buttonHoleCount"))
    pairs = data.get("pairs") if isinstance(data.get("pairs"), list) else []
    if heads is None or holes is None:
        return None
    return {"heads": heads, "holes": holes, "fastened": sum(1 for pair in pairs if isinstance(pair, dict) and pair.get("fastened") is True)}


def json_counts(self, tag):
    summary = self.pattern_json_probe(tag)
    return {"heads": summary["button_count"], "holes": summary["buttonhole_count"], "fastened": None} if summary else None


# ---------------------------------------------------------------------------
# Action tables
# ---------------------------------------------------------------------------
GRAPHIC_STYLE = {
    "get": (("style_index",), ()),
    "copy": (("style_index",), ()),
    "open_file": (("path",), ()),
    "replace_image": (("style_index", "path"), ("anchor", "colorway_index", "width_mm", "height_mm")),
    "set_dimensions": (("style_index",), ("width_mm", "height_mm", "keep_ratio", "colorway_index")),
    "assign_to_graphic": (("style_index", "graphic_index", "assign_option"), ()),
    # MD 2026.1.219 binds only SetGraphicBaseColorMapTexture(path, style); the documented colorway overload is absent.
    "set_base_color_map": (("style_index", "path"), ()),
    "desaturate": (("style_index", "enabled"), ("colorway_index",)),
    "set_map": (("style_index", "map", "path"), ()),
    "generate_map": (("style_index", "map"), ("colorway_index",)),
    "delete_map": (("style_index", "map"), ("colorway_index",)),
    "unlink_colorways": (("style_index",), ()),
    "import_image": (("path",), ("import_mode",)),
}
GRAPHIC_PLACE = {
    "on_internal_shape": (("style_index", "shape_name"), ("face", "z_offset", "colorway_index")),
    "reposition": (("style_index", "pattern_index", "x_mm", "y_mm"), ("anchor", "colorway_index")),
    "draw_outline": (("pattern_index",), ("style_index", "corners", "colorway_index")),
}
TOPSTITCH_STYLE = {
    "get": (("style_index",), ()),
    "find": (("name",), ()),
    "set": (("style_index",), ("name", "offset_index", "model_type", "stitch_count_index", "number_of_lines", "width", "distance",
                               "color_line_index", "color", "opacity")),
    "import": (("path",), ()),
    "export": (("style_index", "path"), ("overwrite",)),
}
TOPSTITCH_ASSIGNED = {
    "list": (("pattern_index",), ()),
    "set": (("pattern_index", "stitch_index"), ("style_index", "curved", "curved_right_angled", "curved_length", "extend_start", "extend_end", "z_offset")),
    "place_on_internal_line": (("pattern_index", "style_index", "line"), ("anchor", "colorway_index")),
}
TRIM_STYLE = {
    "get": ((), ("style_index", "mesh_index")),
    "find": (("name",), ()),
    "set": (("style_index",), ("mesh_index", "color", "material")),
    "open_file": (("path",), ()),
    "import": (("path",), ("translate_to_origin",)),
}
BUTTON_PAIRS = {
    "info": ((), ("max_distance_mm", "misalignment_tolerance_mm", "style_index")),
    "place": (("button_pattern", "button_line", "hole_pattern", "hole_line", "edge_offset_mm", "distances_mm"), PAIR_OPTIONS),
    "distribute": (("button_pattern", "button_line", "hole_pattern", "hole_line", "edge_offset_mm", "count"), ("start_margin_mm", "end_margin_mm") + PAIR_OPTIONS),
    "fasten": ((), ("max_distance_mm",)),
    "unfasten_all": ((), ()),
    "create_buttonholes": ((), ()),
    "convert_trims": (("trim_style_index", "recovery_path"), ("convert_flag",)),
    "set_style_color": (("style_target", "style_index", "color"), ()),
}


class Commands:
    # ------------------------------------------------------------------ graphic.style
    def gt_graphic_style(self, command):
        action = checked_action(self, command, GRAPHIC_STYLE)
        u = "utility_api"
        if action in ("open_file", "import_image"):
            total, _ = self.graphic_style_total()
            if action == "open_file":
                path = self.path(command["path"], (".grp",), True)
                ok = self.mutate(u, "OpenGraphicStyleFileByIndex", str(path), total)
                self.verify(ok is True, "Native OpenGraphicStyleFileByIndex returned false")
                native, items_before = "OpenGraphicStyleFileByIndex", None
            else:
                path = image_input(self, command["path"])
                items_before, _ = read(self, u, "GetTotalGraphicItemQuantity")
                if command.get("import_mode", "style") == "style":
                    ok = self.mutate("import_api", "ImportGraphicStyleFromImage", str(path))
                    self.verify(ok is True, "Native ImportGraphicStyleFromImage returned false")
                    native = "ImportGraphicStyleFromImage"
                else:
                    self.mutate("import_api", "ImportAsGraphic", str(path))
                    native = "ImportAsGraphic"
            after, entries = self.graphic_style_total()
            items_after, _ = read(self, u, "GetTotalGraphicItemQuantity")
            result = {"native_call": native, "source_path": str(path), "source_sha256": file_sha256(path), "graphic_style_count_before": total,
                      "graphic_style_count_after": after, "graphic_items_before": items_before, "graphic_items_after": items_after,
                      "new_style_index": total if after == total + 1 else None}
            grew = after == total + 1 or (native == "ImportAsGraphic" and isinstance(items_before, int) and isinstance(items_after, int) and items_after > items_before)
            if not grew:
                raise BridgeError("verification_failed", "No new graphic style or graphic item was observed after " + native, None, result)
            return result, self.verification("verified", ["graphic_inventory_increment"], "native_readback",
                                             ["style content", "OpenGraphicStyleFileByIndex index = insert position (assumed: appended)"] if native == "OpenGraphicStyleFileByIndex" else ["style content"])
        style, total = self.graphic_index(command["style_index"])
        if action == "get":
            result = {"style_index": style, "unavailable": {}, "maps": {}}
            result["name"], reason = read(self, u, "GetGraphicStyleName", style)
            dims, reason = read(self, u, "GetGraphicStyleDimensions", style)
            result["dimensions_mm"] = self.native_dims(dims) if reason is None else None
            for name, symbols in GRAPHIC_MAPS.items():
                value, reason = read(self, u, symbols[0], style)
                result["maps"][name] = self.texture_file(value) if reason is None and isinstance(value, str) else {"available": False, "reason": reason}
            result["base_color_material"] = graphic_material(self, style)
            result["pattern_indices"], _ = style_placements(self, style)
            return result, self.verification("observed", ["native_graphic_getters"], "native_readback",
                                             ["Object Browser graphic index equals style index (base_color_material)"])
        if action == "copy":
            new = self.mutate(u, "CopyGraphicStyle", style)
            after, _ = self.graphic_style_total()
            result = {"style_index": style, "new_style_index": new, "graphic_style_count_before": total, "graphic_style_count_after": after}
            if not isinstance(new, int) or isinstance(new, bool) or new < 0:
                raise BridgeError("verification_failed", "Native CopyGraphicStyle returned " + repr(new) + " (CLO docs: -1 on failure)", None, result)
            self.verify(after == total + 1 and new < after, "Graphic style count did not grow by one or the new index is out of range")
            result["new_style_name"], _ = read(self, u, "GetGraphicStyleName", new)
            return result, self.verification("verified", ["native_returned_new_index", "graphic_style_count_increment"], "native_readback")
        if action == "replace_image":
            path = image_input(self, command["path"])
            anchor = command.get("anchor", "center")
            sized = [key for key in ("colorway_index", "width_mm", "height_mm") if key in command]
            if sized and len(sized) != 3:
                raise BridgeError("invalid_arguments", "colorway_index, width_mm and height_mm go together (per-colorway replacement with explicit size)")
            if sized:
                args = (int(command["colorway_index"]), style, str(path), ANCHOR_VALUES[anchor], float(command["width_mm"]), float(command["height_mm"]))
            else:
                args = (style, str(path), ANCHOR_VALUES[anchor])
            ok = self.mutate(u, "ReplaceGraphicStyleFromImage", *args)
            self.verify(ok is True, "Native ReplaceGraphicStyleFromImage returned false")
            checks, unverified = {}, []
            result = {"style_index": style, "source_sha256": file_sha256(path), "anchor": anchor, "per_colorway": bool(sized)}
            if sized:
                # GetGraphicStyleDimensions has no colorway argument (reads the current colorway): a differing
                # value is not a mismatch when colorway_index is not the current colorway.
                dims, reason = read(self, u, "GetGraphicStyleDimensions", style)
                actual = self.native_dims(dims) if reason is None else None
                expected = [float(command["width_mm"]), float(command["height_mm"])]
                if actual is not None and all(abs(a - e) <= 0.05 for a, e in zip(actual, expected)):
                    check(checks, "dimensions_mm", expected, actual, True)
                else:
                    result["dimensions_current_colorway_mm"] = actual
                    unverified.append("dimensions for colorway " + str(command["colorway_index"]) + " (getter reads the current colorway)")
            # GetMaterialProperties takes the colorway (CLO docs; -1 = current, used for the all-colorway overload).
            base_map_observation(self, result, checks, unverified, style, result["source_sha256"], int(command["colorway_index"]) if sized else -1)
            result["checks"] = checks
            level = self.settle_checks(checks, result, "Graphic replacement readback mismatch")
            return result, self.verification(level, ["native_returned_true"] + sorted(checks), "native_readback", unverified + ["anchor point held fixed in world space"])
        if action == "set_dimensions":
            width, height = command.get("width_mm"), command.get("height_mm")
            if width is None and height is None:
                raise BridgeError("invalid_arguments", "Provide width_mm and/or height_mm")
            keep = command.get("keep_ratio", False)
            if keep and width is not None and height is not None:
                raise BridgeError("invalid_arguments", "keep_ratio applies when only one dimension is given")
            if "colorway_index" in command and (width is None or height is None):
                raise BridgeError("invalid_arguments", "colorway_index needs both width_mm and height_mm (4-argument overload)")
            before, _ = read(self, u, "GetGraphicStyleDimensions", style)
            before = self.native_dims(before) if before is not None else None
            if width is not None and height is not None:
                args = ((int(command["colorway_index"]),) if "colorway_index" in command else ()) + (style, float(width), float(height))
                self.mutate(u, "SetGraphicStyleDimensions", *args)
            elif width is not None:
                # CLO docs: _bOnly=true ignores the ratio, false scales the other side by the ratio.
                self.mutate(u, "SetGraphicStyleWidth", style, float(width), not keep)
            else:
                self.mutate(u, "SetGraphicStyleHeight", style, float(height), not keep)
            dims, reason = read(self, u, "GetGraphicStyleDimensions", style)
            actual = self.native_dims(dims) if reason is None else None
            checks, unverified = {}, []
            hard = "colorway_index" not in command
            for i, (field, value) in enumerate((("width_mm", width), ("height_mm", height))):
                if value is None:
                    continue
                matched = actual is not None and abs(actual[i] - float(value)) <= 0.05
                if hard:
                    check(checks, field, float(value), actual[i] if actual else None, matched, reason)
                elif not matched:
                    unverified.append(field + " readback (current colorway) differs from the requested colorway value")
            if keep and before and actual and before[0] > 0 and before[1] > 0:
                ratio_ok = abs(actual[0] / actual[1] - before[0] / before[1]) <= 0.01 * before[0] / before[1]
                check(checks, "aspect_ratio_kept", True, ratio_ok, ratio_ok)
            result = {"style_index": style, "dimensions_before_mm": before, "dimensions_after_mm": actual, "checks": checks}
            level = self.settle_checks(checks, result, "Graphic dimension readback mismatch")
            return result, self.verification(level if not unverified else "observed", ["graphic_style_dimensions_readback"], "native_readback", unverified)
        if action == "assign_to_graphic":
            graphic = int(command["graphic_index"])
            items, _ = read(self, u, "GetTotalGraphicItemQuantity")
            if as_count(items) is not None and not 0 <= graphic < items:
                raise BridgeError("object_not_found", "graphic_index is outside the placed graphic items", {"graphic_items": items})
            before, _ = style_placements(self, style)
            self.mutate(u, "SetGraphicStyleToGraphic", style, graphic, ASSIGN_OPTIONS[command["assign_option"]])
            after, _ = style_placements(self, style)
            return {"style_index": style, "graphic_index": graphic, "assign_option": command["assign_option"],
                    "style_pattern_indices_before": before, "style_pattern_indices_after": after}, \
                self.verification("observed", ["native_call_returned"], "native_return_only", ["graphic now uses the style (no per-graphic style getter)"])
        if action in ("set_base_color_map", "desaturate"):
            colorway = command.get("colorway_index")
            checks, unverified = {}, []
            if action == "set_base_color_map":
                path = image_input(self, command["path"])
                self.mutate(u, "SetGraphicBaseColorMapTexture", str(path), style)
                result = {"style_index": style, "colorway_scope": "current", "source_sha256": file_sha256(path)}
                base_map_observation(self, result, checks, unverified, style, result["source_sha256"])
            else:
                colorway = int(colorway or 0)
                self.mutate(u, "SetGraphicStyleBaseColorMapTextureDesaturation", style, colorway, bool(command["enabled"]))
                material = graphic_material(self, style, colorway)  # read the colorway that was changed, not the current one
                result = {"style_index": style, "colorway_index": colorway, "enabled": command["enabled"], "material_readback": material}
                if material.get("mapping_confirmed") and isinstance(material.get("desaturate_enabled"), bool):
                    check(checks, "desaturate_enabled", command["enabled"], material["desaturate_enabled"], material["desaturate_enabled"] is command["enabled"])
                else:
                    unverified.append("desaturation state (graphic material readback unconfirmed: " + str(material.get("reason")) + ")")
            result["checks"] = checks
            level = self.settle_checks(checks, result, "Graphic base color readback mismatch")
            return result, self.verification(level if checks else "observed", ["native_call_returned"] + sorted(checks),
                                             "native_readback" if checks else "native_return_only", unverified)
        if action in ("set_map", "generate_map", "delete_map"):
            name = command["map"]
            getter, setter, generate, delete = GRAPHIC_MAPS[name]
            checks, unverified = {}, ["map getter reads the current colorway"]
            if action == "set_map":
                path = image_input(self, command["path"])
                source = file_sha256(path)
                self.mutate(u, setter, style, str(path))
                texture = self.texture_file(self.api(u, getter, style))
                check(checks, name + "_map_sha256", source, texture.get("sha256"), texture.get("sha256") == source,
                      None if texture.get("content_available") else "texture bytes unavailable")
                result = {"style_index": style, "map": name, "source_sha256": source, "map_after": texture}
            else:
                native = generate if action == "generate_map" else delete
                if native is None:
                    raise BridgeError("invalid_arguments", "map=" + name + " cannot be auto-generated or deleted")
                colorway = int(command.get("colorway_index", 0))
                before = self.texture_file(self.api(u, getter, style))
                self.mutate(u, native, style, colorway)
                texture = self.texture_file(self.api(u, getter, style))
                expected = action == "generate_map"
                # Auto-generate/delete take a colorway, the getter does not (current colorway): with an explicit
                # colorway_index a differing readback is reported, not treated as a mismatch.
                if "colorway_index" not in command or texture["assigned"] is expected:
                    check(checks, name + "_map_assigned", expected, texture["assigned"], texture["assigned"] is expected)
                else:
                    unverified.append(name + " map of colorway " + str(colorway) + " (current-colorway getter shows assigned=" + str(texture["assigned"]) + ")")
                result = {"style_index": style, "map": name, "colorway_index": colorway, "map_before": before, "map_after": texture}
            result["checks"] = checks
            level = self.settle_checks(checks, result, "Graphic " + name + " map readback mismatch")
            return result, self.verification(level, ["graphic_map_texture_readback"], "native_readback", unverified)
        # unlink_colorways
        ok = self.mutate(u, "UnlinkGraphicStyleAllColorways", style)
        self.verify(ok is True, "Native UnlinkGraphicStyleAllColorways returned false")
        return {"style_index": style, "unlinked": True}, self.verification("observed", ["native_returned_true"], "native_return_only",
                                                                            ["colorway linkage (no native getter)"])

    # ------------------------------------------------------------------ graphic.place
    def gt_graphic_place(self, command):
        action = checked_action(self, command, GRAPHIC_PLACE)
        u = "utility_api"
        colorway = int(command.get("colorway_index", 0))
        # Placement membership for an explicit colorway via the (colorway, style) overload (CLO docs).
        scope = colorway if "colorway_index" in command else None
        if action == "on_internal_shape":
            style, _ = self.graphic_index(command["style_index"])
            name = command["shape_name"]
            owners = []
            for pattern in range(self.before["pattern_count"]):
                self.check_deadline("internal shape scan")
                shapes, _ = internal_shapes(self, pattern)
                if shapes and any(getattr(shape, "name", None) == name for shape in shapes):
                    owners.append(pattern)
            if not owners:
                raise BridgeError("object_not_found", "No pattern has an internal shape with this name (GetInternalShapeInformation)")
            before, _ = style_placements(self, style, scope)
            ok = self.mutate(u, "PlaceGraphicOnInternalShape", colorway, style, name, GRAPHIC_FACES[command.get("face", "front")],
                             float(command.get("z_offset", 0.0)))
            self.verify(ok is True, "Native PlaceGraphicOnInternalShape returned false")
            after, reason = style_placements(self, style, scope)
            checks = {}
            check(checks, "placed_on_pattern", owners[0], after, after is not None and owners[0] in after, reason)
            result = {"style_index": style, "shape_name": name, "patterns_with_shape": owners, "pattern_indices_before": before,
                      "pattern_indices_after": after, "checks": checks}
            if len(owners) > 1:
                result["warning"] = "Several patterns have this shape name; MD uses the first (CLO docs)."
            level = self.settle_checks(checks, result, "Graphic was not placed on the shape's pattern")
            return result, self.verification(level, ["native_returned_true", "graphic_pattern_membership_readback"], "native_readback",
                                             ["graphic fills the shape exactly (aspect ratio not preserved, CLO docs)"])
        pattern = self.index(command["pattern_index"])
        if action == "reposition":
            style, _ = self.graphic_index(command["style_index"])
            placed, _ = style_placements(self, style, scope)
            if placed is not None and pattern not in placed:
                raise BridgeError("object_not_found", "The graphic style is not placed on this pattern", {"pattern_indices": placed})
            anchor = command.get("anchor", "center")
            x, y = float(command["x_mm"]), float(command["y_mm"])
            ok = self.mutate(u, "RepositionGraphicByAnchor", colorway, style, pattern, anchor_value(self, anchor), x, y)
            self.verify(ok is True, "Native RepositionGraphicByAnchor returned false")
            points, reason = read(self, u, "GetGraphicStylePlacementPoints", colorway, style, pattern, True)
            checks, candidates = {}, []
            if reason is None:
                center = xy(getattr(points, "center", None))
                candidates = ([center] if anchor == "center" else
                              [p for p in [xy(item) for item in list(getattr(points, "corners", None) or []) + list(getattr(points, "edgeCenters", None) or [])] if p])
            best = min((math.dist(p, (x, y)) for p in candidates if p), default=None)
            check(checks, "anchor_point_at_target", [x, y], best, best is not None and best <= 0.1, reason or (None if candidates else "no placement points"))
            result = {"style_index": style, "pattern_index": pattern, "anchor": anchor, "target_2d": [x, y], "closest_placement_point_distance_mm": best,
                      "placement_points": {"center": xy(getattr(points, "center", None)) if points is not None else None,
                                           "corners": [xy(p) for p in list(getattr(points, "corners", None) or [])][:8],
                                           "edge_centers": [xy(p) for p in list(getattr(points, "edgeCenters", None) or [])][:8]}, "checks": checks}
            level = self.settle_checks(checks, result, "Graphic anchor point is not at the target position")
            return result, self.verification(level, ["native_returned_true", "placement_point_readback"], "native_readback",
                                             ["2D pattern-local frame (Y up per CLO docs) vs pattern.create frame"])
        # draw_outline
        if ("corners" in command) == ("style_index" in command):
            raise BridgeError("invalid_arguments", "Provide exactly one of corners or style_index")
        if "corners" in command:
            corners = command["corners"]
            points = self.native_object("CloApiGraphicPlacementPoints")
            natives = []
            for corner in corners:
                position = self.native_object("CloApiGraphicPosition")
                self.set_option(position, "x", float(corner["x"]))
                self.set_option(position, "y", float(corner["y"]))
                natives.append(position)
            self.set_option(points, "corners", natives)
            source = {"corners": corners}
        else:
            style, _ = self.graphic_index(command["style_index"])
            placed, _ = style_placements(self, style, scope)
            if placed is not None and pattern not in placed:
                raise BridgeError("object_not_found", "The graphic style is not placed on this pattern", {"pattern_indices": placed})
            points = self.api(u, "GetGraphicStylePlacementPoints", colorway, style, pattern, True)
            source = {"style_index": style, "corners": [xy(p) for p in list(getattr(points, "corners", None) or [])][:64]}
            if len(source["corners"]) < 3:
                raise BridgeError("precondition_failed", "The graphic placement has fewer than three corners")
        before, _ = internal_shapes(self, pattern)
        shape = self.mutate(u, "DrawInternalLinesAroundGraphic", pattern, points)
        record = shape_record(shape)
        result = {"pattern_index": pattern, "source": source, "shape": record, "internal_shape_count_before": len(before) if before is not None else None}
        if not record["name"] or not record["lines"]:
            raise BridgeError("verification_failed", "DrawInternalLinesAroundGraphic returned an empty shape (CLO docs: failure)", None, result)
        after, reason = internal_shapes(self, pattern)
        names = [getattr(item, "name", None) for item in after] if after is not None else None
        checks = {}
        check(checks, "shape_listed_on_pattern", record["name"], names, names is not None and record["name"] in names, reason)
        result.update(internal_shape_count_after=len(after) if after is not None else None, checks=checks)
        level = self.settle_checks(checks, result, "Returned internal shape is not listed on the pattern")
        return result, self.verification(level, ["non_empty_shape_returned", "internal_shape_listed"], "native_readback",
                                         ["boundary may be grouped with touching internal lines (CLO docs)"])

    # ------------------------------------------------------------------ topstitch.style
    def gt_topstitch_style(self, command):
        action = checked_action(self, command, TOPSTITCH_STYLE)
        u, p = "utility_api", "pattern_api"
        if action == "find":
            index = self.api(u, "GetTopStitchIndex", command["name"])
            result = {"name": command["name"], "style_index": index if isinstance(index, int) and index >= 0 else None}
            if result["style_index"] is None:
                return result, self.verification("observed", ["native_returned_not_found"], "native_readback")
            actual = self.api(u, "GetTopStitchName", index)
            self.verify(actual == command["name"], "GetTopStitchIndex returned an index whose name differs")
            return result, self.verification("verified", ["name_readback_at_index"], "native_readback")
        if action == "import":
            path = self.path(command["path"], (".sst",), True)
            before = topstitch_total(self)
            ok = self.mutate(p, "ImportTopStitchStyle", str(path))
            self.verify(ok is True, "Native ImportTopStitchStyle returned false")
            after = topstitch_total(self)
            result = {"source_path": str(path), "source_sha256": file_sha256(path), "topstitch_style_count_before": before, "topstitch_style_count_after": after}
            if before is None or after is None:
                return result, self.verification("observed", ["native_returned_true"], "native_return_only", ["topstitch style count"])
            self.verify(after == before + 1, "Topstitch style count did not grow by one")
            result["new_style_index"] = before
            return result, self.verification("verified", ["native_returned_true", "topstitch_style_count_increment"], "native_readback", ["new style index = previous count (assumed)"])
        style = topstitch_index(self, command["style_index"])
        if action == "get":
            return topstitch_style_row(self, style), self.verification("observed", ["native_topstitch_getters"], "native_readback",
                                                                       ["width unit (undocumented; distance is in the CLO display unit mm/inch)",
                                                                        "opacity range (undocumented int, 0..100 assumed)"])
        if action == "export":
            target = self.artifact_path(command["path"], (".sst",))
            overwrite = command.get("overwrite", False)
            staged = self.stage_path(target, overwrite)
            returned = self.ui_call("export_api", "ExportTopStitchStyle", str(staged), style)
            if not staged.is_file():
                source = Path(returned) if isinstance(returned, str) and returned else None
                if source is None or not source.is_file() or source.is_symlink():
                    raise BridgeError("verification_failed", "Native ExportTopStitchStyle wrote no file", {"native_return": repr(returned)[:300]})
                staged.write_bytes(source.read_bytes())
            artifact = self.promote(staged, target, overwrite)
            return {"style_index": style, "artifact": artifact, "native_return": returned if isinstance(returned, str) else repr(returned)[:300]}, \
                self.verification("observed", ["native_wrote_file", "artifact_size_and_sha256"], "file_verified", ["topstitch style file content"])
        # set
        fields = [key for key in ("name", "offset_index", "model_type", "number_of_lines", "width", "distance", "color", "opacity") if key in command]
        if not fields:
            raise BridgeError("invalid_arguments", "Provide at least one topstitch style property")
        count_index = int(command.get("stitch_count_index", 1))
        line = int(command.get("color_line_index", -1))
        if "opacity" in command and line < 0:
            raise BridgeError("invalid_arguments", "opacity needs color_line_index >= 0 (CLO docs list no 'all' value for opacity)")
        calls = []
        if "model_type" in command:
            ok = self.mutate(p, "SetTopstitchStyleModelType", style, MODEL_TYPES[command["model_type"]])
            self.verify(ok is True, "Native SetTopstitchStyleModelType returned false")
            calls.append("SetTopstitchStyleModelType")
        simple = (("name", "SetTopStitchName", (style,)), ("offset_index", "SetTopStitchOffsetIndex", (style,)),
                  ("number_of_lines", "SetTopStitchNumberOfLines", (style, count_index)), ("width", "SetTopStitchWidthValue", (style, count_index)),
                  ("distance", "SetTopStitchDistanceValue", (style, count_index)), ("opacity", "SetTopStitchOpacity", (style, line)))
        for field, setter, args in simple:
            if field in command:
                value = command[field] if field == "name" else (float(command[field]) if field in ("width", "distance") else int(command[field]))
                self.mutate(u, setter, *args, value)
                calls.append(setter)
        if "color" in command:
            self.mutate(u, "SetTopStitchColor", style, line, *rgba_list(command["color"]))
            calls.append("SetTopStitchColor")
        checks = {}
        readers = (("name", "GetTopStitchName", (style,), "str"), ("offset_index", "GetTopStitchOffsetIndex", (style,), "int"),
                   ("number_of_lines", "GetTopStitchNumberOfLines", (style, count_index), "int"),
                   ("width", "GetTopStitchWidthValue", (style, count_index), "float"),
                   ("distance", "GetTopStitchDistanceValue", (style, count_index), "float"),
                   ("opacity", "GetTopStitchOpacity", (style, line), "int"))
        for field, getter, args, kind in readers:
            if field in command:
                value, reason = read(self, u, getter, *args)
                self.record_check(checks, field, command[field], value, kind, reason)
        if "model_type" in command:
            value, reason = read(self, p, "GetTopstitchStyleModelType", style)
            self.record_check(checks, "model_type", MODEL_TYPES[command["model_type"]], value, "int", reason)
        if "color" in command:
            raw, reason = read(self, u, "GetTopStitchColor", style, max(line, 0))
            color_check(self, checks, "color", rgba_list(command["color"]), raw, reason)
        result = {"style_index": style, "stitch_count_index": count_index, "color_line_index": line, "native_calls": calls, "checks": checks}
        level = self.settle_checks(checks, result, "Topstitch style readback mismatch")
        return result, self.verification(level, ["topstitch_style_getter_readback"], "native_readback",
                                         ["rendered stitch appearance"] + (["color applied to every line (line -1 read back on line 0)"] if "color" in command and line < 0 else [])
                                         + (["opacity range (undocumented int, 0..100 assumed)"] if "opacity" in command else []))

    # ------------------------------------------------------------------ topstitch.assigned
    def gt_topstitch_assigned(self, command):
        action = checked_action(self, command, TOPSTITCH_ASSIGNED)
        p = "pattern_api"
        pattern = self.index(command["pattern_index"])
        count = assigned_count(self, pattern)
        if action == "list":
            result = {"pattern_index": pattern, "assigned_count": count, "unavailable": {}}
            if count is None:
                result["unavailable"]["assigned_count"] = "GetPatternAssignedTopstitchCount unreadable or -1 (CLO docs: error)"
            for field, name in (("assigned", "GetPatternAssignedTopstitch"), ("styles", "GetPatternAssignedTopstitchStyle")):
                value, reason = read(self, p, name, pattern)
                result[field] = [dict(item) for item in value][:200] if isinstance(value, (list, tuple)) and all(isinstance(i, dict) for i in value) else value
                if reason:
                    result["unavailable"][field] = reason
            result["stitches"] = [assigned_row(self, pattern, i) for i in range(min(count or 0, 200))]
            return result, self.verification("observed", ["native_assigned_topstitch_getters"], "native_readback",
                                             ["curved_length and z_offset units (not documented)"])
        if action == "set":
            stitch = int(command["stitch_index"])
            if count is not None and not 0 <= stitch < count:
                raise BridgeError("object_not_found", "stitch_index is outside the pattern's assigned topstitches", {"assigned_count": count})
            if "style_index" in command:
                topstitch_index(self, command["style_index"])
            fields = [(key, setter, getter, kind) for key, setter, getter, kind in ASSIGNED_FIELDS if key in command]
            if not fields:
                raise BridgeError("invalid_arguments", "Provide at least one assigned topstitch property")
            for key, setter, _, kind in fields:
                value = command[key]
                self.mutate(p, setter, pattern, stitch, bool(value) if kind == "bool" else int(value) if kind == "int" else float(value))
            checks = {}
            for key, _, getter, kind in fields:
                value, reason = read(self, p, getter, pattern, stitch)
                self.record_check(checks, key, command[key], value, kind, reason)
            result = {"pattern_index": pattern, "stitch_index": stitch, "checks": checks}
            level = self.settle_checks(checks, result, "Assigned topstitch readback mismatch")
            unverified = ["curved_length and z_offset units (not documented)", "rendered stitch geometry"]
            if command.get("style_index") == 0:
                unverified.append("style_index 0 readback (GetPatternAssignedTopstitchStyleIndex also returns 0 on error, CLO docs)")
            return result, self.verification(level, ["assigned_topstitch_getter_readback"], "native_readback", unverified)
        # place_on_internal_line
        style = topstitch_index(self, command["style_index"])
        shapes, reason = internal_shapes(self, pattern)
        if shapes is not None and not shapes:
            raise BridgeError("precondition_failed", "The pattern has no internal lines (internal_line.create first)")
        line_spec = command["line"]
        line = self.native_object("CloApiLine")
        for end in ("start", "end"):
            point = self.native_object("CloApiPoint")
            self.set_option(point, "x", float(line_spec[end]["x"]))
            self.set_option(point, "y", float(line_spec[end]["y"]))
            self.set_option(line, end, point)
        if "line_number" in line_spec:
            self.set_option(line, "lineNumber", int(line_spec["line_number"]))
        anchor = command.get("anchor", "center")
        colorway = int(command.get("colorway_index", 0))
        ok = self.mutate("utility_api", "PlaceTopstitchOnInternalLine", colorway, style, pattern, line, anchor_value(self, anchor))
        self.verify(ok is True, "Native PlaceTopstitchOnInternalLine returned false")
        after = assigned_count(self, pattern)
        result = {"pattern_index": pattern, "style_index": style, "line": line_spec, "anchor": anchor, "colorway_index": colorway,
                  "assigned_count_before": count, "assigned_count_after": after}
        increased = count is not None and after is not None and after > count
        unverified = ["internal-line topstitch geometry"]
        if not increased:
            unverified.append("GetPatternAssignedTopstitchCount did not increase (internal-line topstitches may not be counted)")
        return result, self.verification("verified" if increased else "observed", ["native_returned_true"] + (["assigned_topstitch_count_increment"] if increased else []),
                                         "native_readback" if increased else "native_return_only", unverified)

    # ------------------------------------------------------------------ trim.style
    def gt_trim_style(self, command):
        action = checked_action(self, command, TRIM_STYLE)
        u = "utility_api"
        if action == "find":
            index = self.api(u, "GetTrimStyleIndex", command["name"])
            result = {"name": command["name"], "style_index": index if isinstance(index, int) and index >= 0 else None}
            if result["style_index"] is None:
                return result, self.verification("observed", ["native_returned_not_found"], "native_readback")
            actual = self.api(u, "GetTrimStyleName", index)
            self.verify(actual == command["name"], "GetTrimStyleIndex returned an index whose name differs")
            return result, self.verification("verified", ["name_readback_at_index"], "native_readback")
        if action in ("open_file", "import"):
            path = self.path(command["path"], (".trm",), True)
            before, _ = trim_total(self)
            if action == "open_file":
                if before is None:
                    # _index designates a style slot (CLO docs); without a count, index 0 could hit an existing style.
                    raise BridgeError("precondition_failed", "Trim style count is unreadable, so the append index for OpenTrimStyleFileByIndex is unknown")
                ok = self.mutate(u, "OpenTrimStyleFileByIndex", str(path), before)
                self.verify(ok is True, "Native OpenTrimStyleFileByIndex returned false")
            else:
                self.mutate("import_api", "ImportTrim", str(path), bool(command.get("translate_to_origin", False)))
            after, _ = trim_total(self)
            result = {"source_path": str(path), "source_sha256": file_sha256(path), "trim_style_count_before": before, "trim_style_count_after": after}
            if before is not None and after == before + 1:
                return result, self.verification("verified", ["trim_style_count_increment"], "native_readback", ["trim placement in 3D"])
            if action == "open_file":
                raise BridgeError("verification_failed", "Trim style count did not grow by one", None, result)
            return result, self.verification("observed", ["native_call_returned"], "native_return_only",
                                             ["trim style count did not grow (style may be shared or count unreadable)"])
        if action == "get":
            total, entries = trim_total(self)
            used, _ = read(self, u, "GetTrimStyleCount", True)
            result = {"trim_style_count": total, "used_trim_style_count": as_count(used), "styles": entries[:200] if isinstance(entries, list) else None}
            if "style_index" in command:
                style = trim_index(self, command["style_index"])
                mesh = int(command.get("mesh_index", 0))
                if mesh < 0:
                    raise BridgeError("invalid_arguments", "get needs mesh_index >= 0")
                row = {"style_index": style, "mesh_index": mesh, "unavailable": {}}
                row["name"], _ = read(self, u, "GetTrimStyleName", style)
                raw, reason = read(self, u, "GetTrimStyleColor", style, mesh)
                row["color_rgba_255"] = color_value(self, raw, reason)
                material, reason = read(self, u, "GetTrimMaterialProperties", style, mesh)
                row["material"] = dict(material) if isinstance(material, dict) else None
                if reason:
                    row["unavailable"]["material"] = reason
                result["style"] = row
            return result, self.verification("observed", ["native_trim_getters"], "native_readback", ["object browser order equals style index (assumed)"])
        # set
        style = trim_index(self, command["style_index"])
        mesh = int(command.get("mesh_index", 0))
        if "color" not in command and "material" not in command:
            raise BridgeError("invalid_arguments", "Provide color and/or material")
        if "material" in command and mesh < 0:
            raise BridgeError("invalid_arguments", "material needs mesh_index >= 0")
        if "material" in command and not command["material"]:
            raise BridgeError("invalid_arguments", "material needs at least one field")
        calls = []
        if "color" in command:
            self.mutate(u, "SetTrimStyleColor", style, mesh, *rgba_list(command["color"]))
            calls.append("SetTrimStyleColor")
        native_props = {}
        if "material" in command:
            for field, key, kind in TRIM_MATERIAL:
                if field in command["material"]:
                    value = command["material"][field]
                    native_props[key] = ("true" if value else "false") if kind == "bool" else str(int(value)) if kind == "int" else "%.6f" % float(value)
            self.mutate(u, "SetTrimMaterialProperties", style, mesh, native_props)
            calls.append("SetTrimMaterialProperties")
        checks = {}
        if "color" in command:
            raw, reason = read(self, u, "GetTrimStyleColor", style, max(mesh, 0))
            color_check(self, checks, "color", rgba_list(command["color"]), raw, reason)
        if native_props:
            material, reason = read(self, u, "GetTrimMaterialProperties", style, mesh)
            material = dict(material) if isinstance(material, dict) else None
            for field, key, kind in TRIM_MATERIAL:
                if field not in command["material"]:
                    continue
                actual = material.get(key) if material is not None else None
                expected = command["material"][field]
                if kind == "bool":
                    parsed = {"true": True, "false": False, "1": True, "0": False}.get(str(actual).strip().lower()) if actual is not None else None
                    self.record_check(checks, "material." + field, expected, parsed, "bool", reason or ("key missing in readback" if actual is None else None))
                else:
                    try:
                        parsed = float(actual) if actual is not None else None
                    except (TypeError, ValueError):
                        parsed = None
                    self.record_check(checks, "material." + field, expected, parsed, "int" if kind == "int" else "float",
                                      reason or ("key missing or not numeric in readback" if parsed is None else None))
        result = {"style_index": style, "mesh_index": mesh, "native_calls": calls, "native_material": native_props, "checks": checks}
        level = self.settle_checks(checks, result, "Trim style readback mismatch")
        return result, self.verification(level, ["trim_style_getter_readback"], "native_readback",
                                         ["rendered trim appearance"] + (["color applied to all meshes (read back on mesh 0)"] if "color" in command and mesh < 0 else []))

    # ------------------------------------------------------------------ button.pairs
    def gt_button_pairs(self, command):
        action = checked_action(self, command, BUTTON_PAIRS)
        u = "utility_api"
        if action == "info":
            data, reason = pair_info(self, command.get("max_distance_mm", 50.0), command.get("misalignment_tolerance_mm", 5.0))
            result = {"pair_info": data, "pair_info_reason": reason, "button_head_styles": self.trim_style_inventory("button"),
                      "buttonhole_styles": self.trim_style_inventory("buttonhole")}
            if "style_index" in command:
                style = int(command["style_index"])
                colors = {}
                for label, args, getter in (("button_head", (style, 0), "GetButtonHeadStyleColor"), ("button_thread", (style, 1), "GetButtonHeadStyleColor"),
                                            ("buttonhole", (style,), "GetButtonHoleStyleColor")):
                    raw, why = read(self, u, getter, *args)
                    colors[label] = color_value(self, raw, why) if why is None else {"available": False, "reason": why}
                result["style_colors_rgba_255"] = colors
            return result, self.verification("observed" if data is not None else "not_verified", ["native_button_pair_info"], "native_readback",
                                             ["argument order (max distance, misalignment tolerance) inferred from JSON keys"])
        if action in ("place", "distribute"):
            return button_pairs_place(self, command, action)
        if action == "set_style_color":
            target = command["style_target"]
            style = int(command["style_index"])
            inventory = self.trim_style_inventory("buttonhole" if target == "buttonhole" else "button")
            if inventory["count"] is not None and not 0 <= style < inventory["count"]:
                raise BridgeError("object_not_found", "style_index is outside the " + ("buttonhole" if target == "buttonhole" else "button head") + " styles",
                                  {"style_inventory": inventory})
            color = rgba_list(command["color"])
            if target == "buttonhole":
                self.mutate(u, "SetButtonHoleStyleColor", style, *color)
                reads = [("buttonhole", "GetButtonHoleStyleColor", (style,))]
            else:
                mesh = BUTTON_TARGETS[target]
                # Live MD 2026.1.219: mesh index -1 ("all") is accepted but changes nothing; set head and thread separately.
                for part in ((0, 1) if mesh == -1 else (mesh,)):
                    self.mutate(u, "SetButtonHeadStyleColor", style, part, *color)
                reads = [(name, "GetButtonHeadStyleColor", (style, m)) for name, m in (("button_head", 0), ("button_thread", 1)) if mesh in (-1, m)]
            checks = {}
            for name, getter, args in reads:
                raw, reason = read(self, u, getter, *args)
                color_check(self, checks, name, color, raw, reason)
            result = {"style_target": target, "style_index": style, "color_rgba_255": color, "checks": checks}
            level = self.settle_checks(checks, result, "Button style color readback mismatch")
            return result, self.verification(level, ["button_style_color_readback"], "native_readback")
        before = pair_counts(self)
        if action == "fasten":
            distance = float(command.get("max_distance_mm", 50.0))
            returned = self.mutate(u, "FastenButtons", distance)
            native, field = "FastenButtons", "fastened"
        elif action == "unfasten_all":
            returned = self.mutate(u, "UnfastenAllButtons")
            native, field = "UnfastenAllButtons", "fastened"
        elif action == "create_buttonholes":
            if before is not None and before["heads"] == 0:
                raise BridgeError("precondition_failed", "The scene has no button heads")
            holes = self.trim_style_inventory("buttonhole")
            if holes["count"] == 0:
                raise BridgeError("no_button_style", "No buttonhole style exists in the scene (the API has no buttonhole style loader; create one buttonhole "
                                  "with MD's 2D Buttonhole tool once)", {"style_inventory": holes})
            returned = self.mutate(u, "CreateButtonholesForButtonHeads")
            native, field = "CreateButtonholesForButtonHeads", "holes"
        else:  # convert_trims
            trim = trim_index(self, command["trim_style_index"])
            backup = self.save({"path": command["recovery_path"]})
            returned = self.mutate(u, "ConvertTrimsToButtons", trim, bool(command.get("convert_flag", False)))
            native, field = "ConvertTrimsToButtons", "heads"
        if not isinstance(returned, int) or isinstance(returned, bool) or returned < 0:
            raise BridgeError("verification_failed", "Native " + native + " returned " + repr(returned)[:100] + " (expected a non-negative count)")
        after = pair_counts(self)
        result = {"native_call": native, "native_count": returned, "counts_before": before, "counts_after": after}
        if action == "fasten" and after is not None and after["fastened"] < min(after["heads"], after["holes"]):
            # Live MD 2026.1.219: FastenButtons returns 0 without error when the pair sides are apart in 3D (reason TOO_FAR).
            data, _ = pair_info(self, distance, 5.0)
            reasons = {}
            for pair in (data or {}).get("pairs") or []:
                if isinstance(pair, dict) and pair.get("fastened") is not True:
                    reasons[str(pair.get("reason") or "unknown")] = reasons.get(str(pair.get("reason") or "unknown"), 0) + 1
            result["not_fastened"] = {"reasons": reasons, "hint": "TOO_FAR: drape until the button side and the hole side overlap in 3D "
                                                                  "(or raise max_distance_mm), then fasten again"}
        if action == "convert_trims":
            result.update(trim_style_index=trim, convert_flag=bool(command.get("convert_flag", False)), recovery=backup["artifact"])
        # Live MD 2026.1.219: FastenButtons returned the number of pairs it fastened.
        checks, unverified = {}, (["max_distance_mm = head-to-hole fastening radius (inferred)"] if action == "fasten" else ["return value is a count (inferred)"])
        if action == "convert_trims":
            unverified.append("ConvertTrimsToButtons arguments: trim style index and flag meaning are inferred")
        if before is None or after is None:
            unverified.append("button/buttonhole counts (GetButtonPairInfoAsJson unreadable)")
        elif action == "unfasten_all":
            check(checks, "no_fastened_pairs", 0, after["fastened"], after["fastened"] == 0)
        else:
            delta = after[field] - before[field]
            result[field + "_delta"] = delta
            if action == "create_buttonholes" or delta == returned:
                check(checks, field + "_delta_equals_native_count", returned, delta, delta == returned)
            else:
                unverified.append(field + " delta " + str(delta) + " differs from the native count " + str(returned) + " (argument semantics unverified)")
        level = self.settle_checks(checks, result, native + " readback mismatch")
        return result, self.verification(level, ["native_count_returned"] + sorted(checks),
                                         "native_readback" if checks else "native_return_only", unverified)


ASSIGNED_FIELDS = (("style_index", "SetPatternAssignedTopstitchStyle", "GetPatternAssignedTopstitchStyleIndex", "int"),
                   ("curved", "SetPatternAssignedTopstitchCurved", "IsPatternAssignedTopstitchCurved", "bool"),
                   ("curved_right_angled", "SetPatternAssignedTopstitchCurvedRightAngled", "IsPatternAssignedTopstitchCurvedRightAngled", "bool"),
                   ("curved_length", "SetPatternAssignedTopstitchCurvedLength", "GetPatternAssignedTopstitchCurvedLength", "int"),
                   ("extend_start", "SetPatternAssignedTopstitchExtendStart", "IsPatternAssignedTopstitchExtendStart", "bool"),
                   ("extend_end", "SetPatternAssignedTopstitchExtendEnd", "IsPatternAssignedTopstitchExtendEnd", "bool"),
                   ("z_offset", "SetPatternAssignedTopstitchZOffset", "GetPatternAssignedTopstitchZOffset", "float"))


def assigned_row(self, pattern, stitch):
    row = {"stitch_index": stitch, "unavailable": {}}
    for key, _, getter, _ in ASSIGNED_FIELDS:
        row[key], reason = read(self, "pattern_api", getter, pattern, stitch)
        if reason:
            row["unavailable"][key] = reason
    return row


def topstitch_style_row(self, style):
    u = "utility_api"
    row = {"style_index": style, "unavailable": {}}
    for field, module, getter in (("name", u, "GetTopStitchName"), ("offset_index", u, "GetTopStitchOffsetIndex"),
                                  ("offset_value", u, "GetTopStitchOffsetValue"), ("model_type", "pattern_api", "GetTopstitchStyleModelType")):
        row[field], reason = read(self, module, getter, style)
        if reason:
            row["unavailable"][field] = reason
    row["model_type_name"] = {0: "obj", 1: "texture", -1: "fail"}.get(row.get("model_type"))
    lines, _ = read(self, u, "GetTopStitchNumberOfLines", style, 1)
    count = lines if isinstance(lines, int) and not isinstance(lines, bool) and 1 <= lines <= 8 else 1
    row["stitch_lines"] = []
    for k in range(1, count + 1):
        entry = {"stitch_count_index": k}
        for field, getter in (("number_of_lines", "GetTopStitchNumberOfLines"), ("width", "GetTopStitchWidthValue"), ("distance", "GetTopStitchDistanceValue")):
            entry[field], reason = read(self, u, getter, style, k)
            if reason:
                entry.setdefault("unavailable", {})[field] = reason
        raw, reason = read(self, u, "GetTopStitchColor", style, k - 1)
        entry["color_line_index"] = k - 1
        entry["color_rgba_255"] = color_value(self, raw, reason)
        entry["opacity"], reason = read(self, u, "GetTopStitchOpacity", style, k - 1)
        row["stitch_lines"].append(entry)
    return row


def arrangement_style(self, pattern):
    native, _ = read(self, "pattern_api", "GetArrangementOfPattern", pattern)
    native = _native_json(native)
    if not isinstance(native, dict):
        return None
    value = self.native_map_field(native, ("arrangementtype", "shapestyle", "type"))
    return str(value) if value is not None else None


def button_pairs_place(self, command, action):
    p = "pattern_api"
    bp, hp = self.index(command["button_pattern"]), self.index(command["hole_pattern"])
    bl, hl = int(command["button_line"]), int(command["hole_line"])
    if bp == hp:
        raise BridgeError("invalid_arguments", "button_pattern and hole_pattern must differ (SAME_PATTERN)")
    lengths = {}
    for label, pattern, line in (("button", bp, bl), ("hole", hp, hl)):
        if not self.line_exists(pattern, None, line):
            raise BridgeError("object_not_found", label + " line index does not exist on the pattern outline", {"pattern": pattern, "line": line})
        length, _ = read(self, p, "GetLineLength", pattern, line)
        lengths[label] = float(length) if isinstance(length, (int, float)) and not isinstance(length, bool) and math.isfinite(length) else None
    shortest = min(value for value in lengths.values() if value is not None) if any(value is not None for value in lengths.values()) else None
    offset = float(command["edge_offset_mm"])
    if action == "place":
        distances = [float(value) for value in command["distances_mm"]]
        if shortest is not None and any(value > shortest for value in distances):
            raise BridgeError("invalid_arguments", "A distance exceeds the shorter edge (DISTANCE_OUT_OF_RANGE)", {"edge_lengths_mm": lengths})
    else:
        start, end = float(command.get("start_margin_mm", 0.0)), float(command.get("end_margin_mm", 0.0))
        if shortest is not None and start + end >= shortest:
            raise BridgeError("invalid_arguments", "start_margin_mm + end_margin_mm reach the shorter edge (MARGINS_EXCEED_EDGE)", {"edge_lengths_mm": lengths})
    shared = set(self.api(p, "GetSeamlinePairGroupListInPattern", bp)) & set(self.api(p, "GetSeamlinePairGroupListInPattern", hp))
    if not shared:
        raise BridgeError("precondition_failed", "The two patterns are not sewn together (NOT_SEAM_PAIRED); " + PAIR_REASONS["NOT_SEAM_PAIRED"])
    styles = {pattern: arrangement_style(self, pattern) for pattern in (bp, hp)}
    curved = [pattern for pattern, style in styles.items() if style is not None and style.strip().lower() == "curved"]
    if curved:
        raise BridgeError("precondition_failed", "Button pairs refuse pattern(s) " + ", ".join(map(str, curved)) + " (CURVED_PATTERN_NOT_SUPPORTED): "
                          + PAIR_REASONS["CURVED_PATTERN_NOT_SUPPORTED"], {"arrangement_styles": styles})
    heads, holes = self.trim_style_inventory("button"), self.trim_style_inventory("buttonhole")
    for label, inventory in (("button head", heads), ("buttonhole", holes)):
        if inventory["count"] == 0:
            raise BridgeError("no_button_style", "No " + label + " style exists in the scene (NO_BUTTON_STYLE). Load a head style with button.add "
                              "(bundled Basic_Button.btn); buttonhole styles have no API loader: create one buttonhole once in MD.", {"style_inventory": inventory})
    option = self.native_object("ButtonPairPlacementOption")
    defaults = {prop: _jsonable(getattr(option, prop, None), {}) for prop in ("edgeOrigin", "buttonHeadStyleIndex", "buttonholeStyleIndex",
                                                                                  "buttonholeWidth", "buttonholeHeight", "buttonAngleDegree", "buttonholeAngleDegree")}
    sent = {}
    if "edge_origin" in command:
        self.set_option(option, "edgeOrigin", self.native_enum(EDGE_ORIGINS[command["edge_origin"]], "ButtonPairEdgeOrigin"))
        sent["edgeOrigin"] = command["edge_origin"]
    for field, prop, inventory in (("head_style_index", "buttonHeadStyleIndex", heads), ("hole_style_index", "buttonholeStyleIndex", holes)):
        native_default = getattr(option, prop, None)
        if field in command:
            value = int(command[field])
            if inventory["count"] is not None and value >= inventory["count"]:
                raise BridgeError("invalid_arguments", field + " is outside the style list (INVALID_STYLE_INDEX)", {"style_inventory": inventory})
        elif isinstance(native_default, int) and not isinstance(native_default, bool) and native_default >= 0:
            continue
        else:
            value = 0
        self.set_option(option, prop, value)
        sent[prop] = value
    sized = [key for key in ("hole_width_mm", "hole_height_mm") if key in command]
    if len(sized) == 1:
        raise BridgeError("invalid_arguments", "hole_width_mm and hole_height_mm go together (INVALID_BUTTONHOLE_SIZE)")
    for field, prop in (("hole_width_mm", "buttonholeWidth"), ("hole_height_mm", "buttonholeHeight"), ("button_angle_deg", "buttonAngleDegree"),
                        ("hole_angle_deg", "buttonholeAngleDegree")):
        if field in command:
            self.set_option(option, prop, float(command[field]))
            sent[prop] = float(command[field])
    before = pair_counts(self)
    json_mode = before is None
    if json_mode:
        before = json_counts(self, "pairs-before")
    if action == "place":
        raw = self.mutate(p, "PlaceButtonPairsOnEdge", bp, bl, hp, hl, offset, distances, option)
        native = "PlaceButtonPairsOnEdge"
    else:
        raw = self.mutate(p, "DistributeButtonPairsOnEdge", bp, bl, hp, hl, offset, int(command["count"]), start, end, option)
        native = "DistributeButtonPairsOnEdge"
    data = _native_json(raw)
    after = json_counts(self, "pairs-after") if json_mode else pair_counts(self)
    reason = str(data.get("reason") or "") if isinstance(data, dict) else ""
    status = self.native_status(data)
    created = data.get("createdCount") if isinstance(data, dict) else None
    skipped = data.get("skippedCount") if isinstance(data, dict) else None
    result = {"native_call": native, "native": _short(data, 4000), "created_count": created, "skipped_count": skipped,
              "counts_before": before, "counts_after": after, "option_sent": sent, "option_defaults": defaults,
              "edge_lengths_mm": lengths, "arrangement_styles": styles, "shared_seam_groups": sorted(shared),
              "note": "Pattern indices of later CreatePatternWithPoints calls can shift once trims exist; re-read pattern counts."}
    code = reason.strip().upper() if reason.strip().upper() in PAIR_REASONS else None
    counted = isinstance(created, int) and not isinstance(created, bool) and created >= 0
    failure = code is not None or not counted or (status in ("error", "failure", "failed") and not created)
    if failure:
        changed = before is not None and after is not None and (before["heads"], before["holes"]) != (after["heads"], after["holes"])
        result["scene_changed"] = changed
        raise BridgeError("verification_failed", "Native " + native + " refused" + (" (" + code + "): " + PAIR_REASONS[code] if code else ": unparseable or unsuccessful reply"),
                          {"native": _short(data, 2000), "reason": reason or None, "hint": PAIR_REASONS.get(code), "scene_changed": changed}, result)
    # Live MD 2026.1.219 (place): argument order (pattern, line, pattern, line, offset mm, distances mm, option) confirmed.
    checks, unverified = {}, ["which edge end edge_origin top/bottom denotes (inferred)", "button/hole placement accuracy"]
    if action == "distribute":
        unverified.append("count, start_margin_mm, end_margin_mm argument order (inferred; not probed live)")
    if before is not None and after is not None:
        check(checks, "button_head_delta", created, after["heads"] - before["heads"], after["heads"] - before["heads"] == created)
        check(checks, "buttonhole_delta", created, after["holes"] - before["holes"], after["holes"] - before["holes"] == created)
    else:
        unverified.append("button/buttonhole counts unreadable")
    level = self.settle_checks(checks, result, native + " created count does not match the button/buttonhole count change")
    return result, self.verification(level, ["native_created_count", "button_pair_info_counts" if not json_mode else "pattern_json_trim_counts"],
                                     "native_readback" if checks else "native_return_only", unverified)


HANDLERS = {"graphic.style": "gt_graphic_style", "graphic.place": "gt_graphic_place", "topstitch.style": "gt_topstitch_style",
            "topstitch.assigned": "gt_topstitch_assigned", "trim.style": "gt_trim_style", "button.pairs": "gt_button_pairs"}
