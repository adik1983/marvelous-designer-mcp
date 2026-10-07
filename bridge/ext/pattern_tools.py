"""Pattern tools (MD 2026.1.219): read-only inspection, 2D edits, piece properties, CPX and 2D
snapshot files, partial sewing, UV tile placement, arrangement and pin tools.

Undocumented argument meanings follow research/md-2026.1.219-new-api.md and the CLO sibling docs;
every guess is named in the tool description and returned in the verification's unverified list.
Module globals of bridge/dispatcher.py arrive as `core`.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
import re
import shutil

HANDLERS = {"pattern.inspect": "pt_inspect", "pattern.edit": "pt_edit", "pattern.props": "pt_props",
            "pattern.files": "pt_files", "sewing.create_partial": "pt_sew_partial", "uv.place": "pt_uv_place",
            "arrangement.tools": "pt_arrangement"}

P = "pattern_api"
U = "utility_api"
SHAPE_PROBE_LIMIT = 64
SHAPE_PROBE_GAP = 3
HI_RES_TYPES = {"particle_distance": "HI_RES_TOLERANCE_PARTICLE_DISTANCE",
                "collision_thickness": "HI_RES_TOLERANCE_COLLISION_THICKNESS",
                "skin_offset": "HI_RES_TOLERANCE_SKIN_OFFSET"}
SEAM_RESULTS = ("SEAMLINE_PAIR_SUCCESS", "SEAMLINE_PAIR_ERROR_NO_PATTERN_EDITOR", "SEAMLINE_PAIR_ERROR_INVALID_PATTERN",
                "SEAMLINE_PAIR_ERROR_INVALID_INNER_SHAPE", "SEAMLINE_PAIR_ERROR_INVALID_LINE",
                "SEAMLINE_PAIR_ERROR_RATIO_OUT_OF_RANGE", "SEAMLINE_PAIR_ERROR_EMPTY_SEGMENT", "SEAMLINE_PAIR_ERROR_CREATE_FAILED")
SNAPSHOT_GROUPS = {"image": "Image", "information": "Information", "line": "Line", "size": "Size"}
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg")
SNAPSHOT_MODES = {0: "2D pattern window (simulation mode)", 1: "print layout window"}
TARGETS = ("index", "indices", "all_patterns")


# ---------------------------------------------------------------------------
# Module helpers (functions, not methods: extension mixins share one class namespace)
# ---------------------------------------------------------------------------
def require_action(dispatcher, command, spec):
    """Check the action's required fields and refuse fields that belong to other actions."""
    action = command["action"]
    required, optional = spec[action]
    missing = [key for key in required if key not in command]
    if missing:
        raise core.BridgeError("invalid_arguments", "action=" + action + " requires " + ", ".join(missing))
    allowed = {"kind", "action", *required, *optional}
    foreign = dispatcher.explicit(command, [key for key in command if key not in allowed])
    if foreign:
        raise core.BridgeError("invalid_arguments", "action=" + action + " does not accept " + ", ".join(sorted(foreign)))
    return action


def enum_int(dispatcher, name, container):
    value = dispatcher.native_enum(name, container)
    try:
        return int(value)
    except (TypeError, ValueError):
        return int(getattr(value, "value"))


def plain(value, depth=0):
    """Native value -> JSON value: enums by name, structs by their public non-callable fields."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (list, tuple)):
        return [plain(item, depth + 1) for item in list(value)[:5000]]
    if isinstance(value, dict):
        return {str(key): plain(item, depth + 1) for key, item in list(value.items())[:5000]}
    name, number = getattr(value, "name", None), getattr(value, "value", None)
    if isinstance(name, str) and isinstance(number, int) and not isinstance(number, bool):
        return {"enum": name, "value": number}
    if depth > 4:
        return repr(value)[:200]
    fields = {}
    for key in sorted(item for item in dir(value) if not item.startswith("_"))[:120]:
        try:
            item = getattr(value, key)
        except Exception as exc:
            fields[key] = {"unreadable": type(exc).__name__}
            continue
        if not callable(item):
            fields[key] = plain(item, depth + 1)
    return fields


def point_rows(value):
    """Native List[List[float]] -> list of finite float rows (>= 2 values), or None."""
    if not isinstance(value, (list, tuple)):
        return None
    rows = []
    for row in value:
        if not isinstance(row, (list, tuple)) or len(row) < 2:
            return None
        try:
            values = [float(item) for item in row]
        except (TypeError, ValueError):
            return None
        if not all(math.isfinite(item) for item in values):
            return None
        rows.append(values)
    return rows


def native_failed(dispatcher, data):
    """True when a native JSON result reports an error status."""
    status = dispatcher.native_status(data)
    return status in ("error", "failed", "fail", "failure") or (isinstance(data, dict) and data.get("success") is False)


# Live MD 2026.1.219 (2026-10-07): a new pattern had no UV dummies after 1, 6 and 10 simulation steps; the first
# ExportZPrj (checkpoint.create) created them.
UV_DUMMY_HINT = ("MD has no UV data for this pattern yet: MD builds it when the project is saved. Run md_checkpoint_create "
                 "(or md_document_save; MD's current document then points to that file), then retry")


def uv_dummies_missing(data):
    """Live MD 2026.1.219: until the project is saved the UV calls answer 'No UV dummies for pattern'."""
    text = data if isinstance(data, str) else json.dumps(data, default=str)
    return re.search(r"(?i)uv\s*dumm", text) is not None


def segment_intersection(a, b, c, d):
    """Intersection point of segments ab and cd (touching counts), or None (parallel/disjoint)."""
    denominator = (b[0] - a[0]) * (d[1] - c[1]) - (b[1] - a[1]) * (d[0] - c[0])
    if abs(denominator) < 1e-12:
        return None
    t = ((c[0] - a[0]) * (d[1] - c[1]) - (c[1] - a[1]) * (d[0] - c[0])) / denominator
    u = ((c[0] - a[0]) * (b[1] - a[1]) - (c[1] - a[1]) * (b[0] - a[0])) / denominator
    if -1e-9 <= t <= 1 + 1e-9 and -1e-9 <= u <= 1 + 1e-9:
        return (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
    return None


def image_magic(path):
    head = Path(path).read_bytes()[:8]
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    return None


INSPECT = {"pattern": (("pattern_index",), ()), "overview": ((), ()),
           "components": ((), ("pattern_index", "component_types")),
           "seam_groups": ((), ("include_attachments", "include_components")),
           "on_body": ((), ()), "lookup": ((), ("pattern_name", "seam_group_name")),
           "intersections": (("lines",), ()), "settings": ((), ("snapshot_mode",))}
EDIT = {"delete_line": (("pattern_index", "line_index"), ("recovery_path",)),
        "delete_point": (("pattern_index", "point_index"), ("recovery_path",)),
        "to_base_line": (("pattern_index", "shape_index"), ("recovery_path",)),
        "to_internal_line": (("pattern_index", "shape_index"), ("recovery_path",)),
        "cut": (("pattern_index", "shape_index", "recovery_path"), ("flag",)),
        "merge": (("pattern_index", "other_pattern_index", "recovery_path"), ()),
        "unfold": (("line_index",), ("pattern_index", "pattern_name", "flag", "recovery_path")),
        "trace_baseline": (("pattern_index", "shape_index"), ("recovery_path",)),
        "distribute_lines": (("pattern_index", "line_indices", "count"), ("flags", "recovery_path")),
        "flip_normal": (("indices",), ("recovery_path",)),
        "set_position": (("pattern_index", "x_mm", "y_mm"), ()),
        "move": (("pattern_index", "x_mm", "y_mm"), ()),
        "copy_to": (("pattern_index", "x_mm", "y_mm"), ()),
        "layer_clone": (("pattern_index", "x_mm", "y_mm"), ("relative", "flag")),
        "instance": ((), ("pattern_index", "pattern_name")),
        "symmetry": (("pattern_name",), ("with_sewing",)),
        "create_base_shape": (("pattern_index", "points"), ("closed",))}
PROPS = {"archive": (("archived",), TARGETS), "category": (("category",), TARGETS),
         "classification": (("classification",), TARGETS), "piece_fabric_index": (("fabric_index",), TARGETS),
         "select": ((), TARGETS + ("pattern_name", "selected", "keep_previous_selection")),
         "activate_all": (("activate",), ("include_sewing",)),
         "hi_res_tolerance": (("tolerance_type", "range_mm"), ()), "normal_blending": (("method",), ())}
FILES = {"export_cpx": (("path",), ("overwrite",)), "import_cpx": (("path", "recovery_path"), ()),
         "convert_json_to_cpx": (("source_path", "path"), ("overwrite",)),
         "snapshot_2d": (("path",), ("snapshot_mode", "overwrite")),
         "snapshot_options": (("option_group", "values"), ("snapshot_mode",))}
UV = {"pattern": (("pattern_index", "tile_x", "tile_y"), ("offset_x", "offset_y", "allow_rotation", "scale", "padding")),
      "non_fabric": (("indices", "tile_x", "tile_y"), ("offset_x", "offset_y", "allow_rotation", "scale", "padding", "component_types"))}
ARRANGE = {"redrape": ((), ()), "align_center": ((), ()), "set_apf": (("path",), ()),
           "auto_hang": (("path", "second_path", "recovery_path"), ("hang_type", "scale")),
           "remove_pin": ((), ()), "remove_all_pins": ((), ()), "add_validation_pins": (("values",), ())}


class Commands:
    # ------------------------------------------------------------------
    # Shared helpers (pt_ prefix: one namespace with the other extensions)
    # ------------------------------------------------------------------
    def pt_backup(self, command):
        """Recovery save when recovery_path is given; returns the artifact or None."""
        if "recovery_path" not in command:
            return None
        return self.save({"path": str(self.path(command["recovery_path"], (".zprj",)))})["artifact"]

    def pt_by_name(self, name):
        count = self.api(P, "GetPatternCount")
        matches = [i for i in range(count) if self.api(P, "GetPatternPieceName", i) == name]
        if not matches:
            raise core.BridgeError("object_not_found", "No pattern has this name", {"pattern_name": name})
        if len(matches) > 1:
            raise core.BridgeError("precondition_failed", "Pattern name is not unique; use pattern_index", {"indices": matches})
        return matches[0]

    def pt_one_target(self, command):
        given = [key for key in ("pattern_index", "pattern_name") if key in command]
        if len(given) != 1:
            raise core.BridgeError("invalid_arguments", "Provide exactly one of pattern_index or pattern_name")
        if "pattern_index" in command:
            index = self.index(command["pattern_index"])
            return index, None
        return self.pt_by_name(command["pattern_name"]), command["pattern_name"]

    def pt_line_count(self, index):
        info = core._native_json(self.api(P, "GetPatternLineInfo", index))
        lines = info.get("lines") if isinstance(info, dict) else None
        return len(lines) if isinstance(lines, list) else None

    def pt_counts(self, index=None):
        counts = {"pattern_count": self.api(P, "GetPatternCount"), "sewing_count": self.api(P, "GetSeamlinePairGroupCount")}
        if index is not None:
            counts.update(outline_line_count=self.pt_line_count(index), internal_shape_count=self.internal_shape_count(index)[0],
                          area_native=self.api(P, "GetPatternPieceArea", index), geometry_sha256=self.geometry_hash(index))
        return counts

    def pt_names(self):
        return [{"index": i, "name": self.api(P, "GetPatternPieceName", i)} for i in range(self.api(P, "GetPatternCount"))]

    def pt_position(self, index):
        raw, reason = self.try_api(P, "GetPatternPiecePos", index)
        rows = [float(v) for v in raw] if reason is None and isinstance(raw, (list, tuple)) and len(raw) >= 2 \
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in raw) else None
        return (rows[:2] if rows else None), reason

    def pt_probe_shapes(self, index, getter):
        """Probe list indices until SHAPE_PROBE_GAP consecutive empty/failed reads.

        CLO docs: GetPatternInternalShapePoints / GetPatternBaselinePoints take a 0-based index into the
        pattern's internal-shape / baseline list (not the m_children index of CreateInternalShapeWithPoints,
        CreateBaseShapeWithPoints or ConvertTo*) and return an empty list when the entry is not found.
        The gap tolerance only guards hosts that skip indices.
        """
        stub = self.host_stub_reason(getter)
        if stub is not None:
            # A constant no-op stub (config/host.json) lists nothing: report the list as unreadable, not empty.
            return [], {"available": False, "reason": stub, "indices_probed": 0, "stop": "host_api_stub"}
        shapes, gap, probed, stop = [], 0, 0, "probe_limit"
        for child in range(SHAPE_PROBE_LIMIT):
            if child % 8 == 0:
                self.check_deadline(getter + " probe")
            raw, reason = self.try_api(P, getter, index, child)
            probed += 1
            rows = point_rows(raw) if reason is None else None
            if rows:
                shapes.append({"native_index": child, "point_count": len(rows), "points": rows})
                gap = 0
                continue
            gap += 1
            if gap >= SHAPE_PROBE_GAP:
                stop = "consecutive_empty_or_failed"
                break
        return shapes, {"indices_probed": probed, "stop": stop, "rule": "stops after %d consecutive empty or failed indices" % SHAPE_PROBE_GAP}

    def pt_list_entry(self, index, getter, list_index, label, min_points):
        """Pre-validate a documented 0-based internal-shape/baseline list index; -1 = every entry (CLO docs).

        An entry needs min_points points (punch marks yield one point and cannot be traced).
        """
        if list_index < -1:
            raise core.BridgeError("invalid_arguments", "shape_index must be >= 0, or -1 for every " + label)
        self.require_host_api(getter)
        # Live MD 2026.1.219: shapes from CreateBaseShapeWithPoints or ConvertToBaseLine become "Base Line" children that
        # GetPatternBaselinePoints does not list (CLO docs: it enumerates GUI Baseline-tool shapes), so they cannot be traced.
        hint = (" Baselines made through the API (create_base_shape, to_base_line) are not listed by MD 2026.1.219; only GUI "
                "Baseline-tool or imported baselines can be traced.") if label == "baseline" else ""
        if list_index == -1:
            shapes, probe = self.pt_probe_shapes(index, getter)
            if not any(shape["point_count"] >= min_points for shape in shapes):
                raise core.BridgeError("precondition_failed", "The pattern has no " + label + " for shape_index=-1." + hint, {"probe": probe})
            return shapes
        raw, reason = self.try_api(P, getter, index, list_index)
        rows = point_rows(raw) if reason is None else None
        if not rows:
            raise core.BridgeError("object_not_found", "shape_index is not in the pattern's " + label + " list (0-based list index from pattern.inspect, not a child index)." + hint,
                                   {"pattern_index": index, "shape_index": list_index, "reason": reason})
        if len(rows) < min_points:
            raise core.BridgeError("precondition_failed", "This " + label + " entry is a punch mark (one point) and cannot be traced", {"shape_index": list_index})
        return rows

    def pt_frames(self, index, outline, internal, baselines):
        """Test each native point group against its candidate frames; returns (record, converters or None).

        CLO docs: outline points = mm from the bounding-box TOP-LEFT, Y down; internal shapes and baselines =
        pseudo-bounding-box frame (mesh centroid - half extents), Y down. The absolute pattern_2d frame
        (pattern.create, Y up) stays a candidate so a host deviation is visible.
        """
        try:
            frame = self.pattern_frame(index)
        except core.BridgeError as exc:
            return {"available": False, "reason": exc.code + ": " + str(exc)}, None
        bbox = frame["bbox_abs"]
        extent = max(bbox["maxX"] - bbox["minX"], bbox["maxY"] - bbox["minY"], 1.0)
        # Not widened by the centroid offset: that offset is what separates the pseudo frame from the others.
        tolerance = max(1.0, 0.02 * extent)
        convert = {"absolute_pattern_2d": lambda p: (p[0], p[1]),
                   "bbox_top_left": lambda p: (p[0] + bbox["minX"], bbox["maxY"] - p[1]),
                   "pseudo_bounding_box": lambda p: self.to_absolute(frame, p[0], p[1])}

        def near(points):
            xs, ys = [p[0] for p in points], [p[1] for p in points]
            box = {"minX": min(xs), "maxX": max(xs), "minY": min(ys), "maxY": max(ys)}
            return all(abs(box[key] - bbox[key]) <= tolerance for key in box)

        def pick(matches, documented):
            if len(matches) == 1:
                return matches[0]
            if not matches:
                return "undetermined"
            # The documented frame wins when the Y-down frames coincide (centroid within tolerance of the bbox centre).
            return documented if documented in matches and "absolute_pattern_2d" not in matches else "ambiguous"
        tests = {}
        if outline:
            tests["outline"] = pick([name for name, fn in convert.items() if near([fn(p) for p in outline])], "bbox_top_left")
        for name, shapes in (("internal_shapes", internal), ("baselines", baselines)):
            points = [p for shape in shapes for p in shape["points"]]
            if points:
                tests[name] = pick([key for key in ("absolute_pattern_2d", "pseudo_bounding_box")
                                    if all(self.landing(frame, convert[key](p))["on_pattern"] for p in points)], "pseudo_bounding_box")
        return {"available": True, "tests": tests, "documented": {"outline": "bbox_top_left", "internal_shapes": "pseudo_bounding_box",
                                                                  "baselines": "pseudo_bounding_box"},
                "bbox_tolerance_mm": tolerance, "frame_conversion": self.frame_record(frame),
                "method": "outline: bbox match; inner groups: every point lands on the pattern; ambiguous/undetermined groups get no points_abs"}, convert

    # ------------------------------------------------------------------
    # pattern.inspect (read-only)
    # ------------------------------------------------------------------
    def pt_inspect(self, command):
        action = require_action(self, command, INSPECT)
        return getattr(self, "pt_inspect_" + action)(command)

    def pt_inspect_pattern(self, command):
        index = self.index(command["pattern_index"])
        errors = {}

        def read(key, name, *args, module=P):
            value, reason = self.try_api(module, name, *args)
            if reason is not None:
                errors[key] = reason
            return value
        outline = point_rows(read("outline", "GetPatternOutlinePoints", index))
        internal, internal_probe = self.pt_probe_shapes(index, "GetPatternInternalShapePoints")
        baselines, baseline_probe = self.pt_probe_shapes(index, "GetPatternBaselinePoints")
        frames, convert = self.pt_frames(index, outline, internal, baselines)
        if convert is not None:
            tests = frames["tests"]
            if tests.get("outline") in ("bbox_top_left", "pseudo_bounding_box"):
                frames["outline_points_abs"] = [list(convert[tests["outline"]](p)) for p in outline]
            for name, shapes in (("internal_shapes", internal), ("baselines", baselines)):
                if tests.get(name) == "pseudo_bounding_box":
                    for shape in shapes:
                        shape["points_abs"] = [list(convert["pseudo_bounding_box"](p)) for p in shape["points"]]
        position, reason = self.pt_position(index)
        if reason is not None:
            errors["position"] = reason
        for key, probe in (("internal_shapes", internal_probe), ("baselines", baseline_probe)):
            if probe.get("available") is False:
                errors[key] = probe["reason"]
        result = {"pattern_index": index, "name": self.api(P, "GetPatternPieceName", index),
                  "outline_points": outline, "internal_shapes": internal if internal_probe.get("available", True) else None,
                  "internal_shape_probe": internal_probe, "internal_shape_count": self.internal_shape_count(index)[0],
                  "baselines": baselines if baseline_probe.get("available", True) else None, "baseline_probe": baseline_probe,
                  "frames": frames, "position_2d": position,
                  "category": plain(read("category", "GetPatternPieceCategory", index)),
                  "classification": plain(read("classification", "GetPatternPieceClassification", index)),
                  "piece_fabric_index": plain(read("piece_fabric_index", "GetPatternPieceFabricIndex", index)),
                  "linked_pattern_indices": plain(read("linked", "GetLinkedPatternIndex", index)),
                  "selected": plain(read("selected", "GetSelectedPatternViaIndex", index)), "read_errors": errors,
                  "frame_note": ("pattern.create/internal_line.create use the absolute frame (mm, Y up). CLO docs: outline points = mm from the "
                                 "bbox top-left, Y down, segment endpoints only; internal shapes/baselines = pseudo-bounding-box frame, Y down. "
                                 "native_index = 0-based internal-shape/baseline list index (cut / trace_baseline), not the child index. "
                                 "Raw native rows are returned unchanged.")}
        unverified = ["host frame of each point group beyond the frame test"]
        return result, self.verification("observed", ["native_point_reads", "frame_hypothesis_test"], "native_readback", unverified)

    def pt_inspect_overview(self, command):
        count = self.before["pattern_count"]
        rows = []
        for i in range(count):
            if i % 25 == 0:
                self.check_deadline("pattern overview read")
            row = {"index": i, "name": self.api(P, "GetPatternPieceName", i)}
            row["position_2d"], reason = self.pt_position(i)
            if reason is not None:
                row["position_2d"] = {"unavailable": reason}
            for key, getter in (("category", "GetPatternPieceCategory"), ("classification", "GetPatternPieceClassification"),
                                ("piece_fabric_index", "GetPatternPieceFabricIndex"), ("selected", "GetSelectedPatternViaIndex"),
                                ("linked_pattern_indices", "GetLinkedPatternIndex")):
                value, reason = self.try_api(P, getter, i)
                row[key] = plain(value) if reason is None else {"unavailable": reason}
            rows.append(row)
        scene = {}
        for key, module, getter, parse in (("pattern_size", P, "GetPatternSize", False), ("selected_patterns", P, "GetSelectedPattern", False),
                                           ("linked_pattern_lists", P, "GetLinkedPatternLists", True),
                                           ("unused_single_patterns", P, "GetUnusedSinglePatterns", True),
                                           ("object_browser_context", U, "GetObjectBrowserContext", False)):
            value, reason = self.try_api(module, getter)
            if reason is not None:
                scene[key] = {"unavailable": reason}
            elif key == "linked_pattern_lists" and value == "":
                # CLO docs: empty string = no linked patterns (or a native error).
                scene[key] = {"empty": True, "meaning": "no linked patterns or native error"}
            else:
                scene[key] = core._native_json(value) if parse else plain(value)
        result = {"pattern_count": count, "patterns": rows, **scene, "pattern_size_matches_count": scene.get("pattern_size") == count,
                  "notes": "GetPatternSize is documented like GetPatternCount (patterns in the pattern editor and avatar window); "
                           "position_2d is GetPatternPiecePos (undocumented frame)."}
        return result, self.verification("observed", ["native_reads"], "native_readback", ["position_2d reference point"])

    def pt_inspect_components(self, command):
        index = command.get("pattern_index", -1)
        if index != -1:
            index = self.index(index)
        types = list(command.get("component_types", []))
        data = core._native_json(self.api(P, "GetPatternComponents", index, types))
        if native_failed(self, data):
            raise core.BridgeError("native_error", "GetPatternComponents reported an error", {"native": data})
        return {"pattern_index": index, "component_types": types, "components": data}, \
            self.verification("observed", ["native_json_read"], "native_readback", ["completeness of the component inventory"])

    def pt_inspect_seam_groups(self, command):
        attachments, components = bool(command.get("include_attachments", False)), bool(command.get("include_components", False))
        data = core._native_json(self.api(P, "GetPatternGroupsBySeamlineConnectivity", attachments, components))
        if native_failed(self, data):
            raise core.BridgeError("native_error", "GetPatternGroupsBySeamlineConnectivity reported an error", {"native": data})
        count = self.before["pattern_count"]
        groups = data.get("groups") if isinstance(data, dict) else None
        partition = None
        if isinstance(groups, list):
            seen = [i for group in groups if isinstance(group, dict) for i in (group.get("patternIndices") or []) if isinstance(i, int)]
            partition = {"group_count_matches": data.get("groupCount") in (None, len(groups)),
                         "covered": sorted(set(seen)), "missing": sorted(set(range(count)) - set(seen)),
                         "duplicated": sorted({i for i in seen if seen.count(i) > 1}), "out_of_range": sorted({i for i in seen if not 0 <= i < count})}
        result = {"include_attachments": attachments, "include_components": components, "native": data, "partition_check": partition,
                  "note": "Each group is one sewn-together assembly (inferred); a pattern in its own group is not sewn to the rest."}
        return result, self.verification("observed", ["native_json_read"] + (["partition_consistency_computed"] if partition else []),
                                         "native_readback", ["include_attachments semantics", "group membership semantics"])

    def pt_inspect_on_body(self, command):
        """CLO docs: JSON with "upperBody"/"lowerBody" arrays of {patternName, patternIndex, arrangementPosition,
        semanticLabel, bodyRegion, patternPosition}; sewn pieces are classified by majority vote."""
        data = core._native_json(self.api(P, "GetPatternOnBodyDetails"))
        count, summary = self.before["pattern_count"], None
        sections = {key: data.get(key) for key in ("upperBody", "lowerBody")} if isinstance(data, dict) else {}
        if any(isinstance(value, list) for value in sections.values()):
            seen = [row.get("patternIndex") for value in sections.values() if isinstance(value, list) for row in value if isinstance(row, dict)]
            ints = [i for i in seen if isinstance(i, int) and not isinstance(i, bool)]
            summary = {"upper_body_count": len(sections["upperBody"] or []), "lower_body_count": len(sections["lowerBody"] or []),
                       "unlisted_indices": sorted(set(range(count)) - set(ints)), "out_of_range": sorted({i for i in ints if not 0 <= i < count}),
                       "duplicated": sorted({i for i in ints if ints.count(i) > 1})}
        unverified = ["label accuracy (heuristic classification)"] + ([] if summary else ["documented upperBody/lowerBody arrays missing"])
        return {"native": data, "summary": summary}, \
            self.verification("observed", ["native_json_read"] + (["documented_sections_parsed"] if summary else []), "native_readback", unverified)

    def pt_inspect_lookup(self, command):
        if "pattern_name" not in command and "seam_group_name" not in command:
            raise core.BridgeError("invalid_arguments", "action=lookup requires pattern_name and/or seam_group_name")
        result, consistent = {}, True
        if "pattern_name" in command:
            name = command["pattern_name"]
            found = self.api(P, "GetPatternIndex", name)
            count = self.api(P, "GetPatternCount")
            scanned = [i for i in range(count) if self.api(P, "GetPatternPieceName", i) == name]
            in_range = isinstance(found, int) and not isinstance(found, bool) and 0 <= found < count
            ok = (in_range and found in scanned) or (not in_range and not scanned)
            consistent &= ok
            result["pattern"] = {"name": name, "native_index": found, "found": in_range, "scanned_indices": scanned,
                                 "consistent_with_name_scan": ok}
        if "seam_group_name" in command:
            name = command["seam_group_name"]
            found = self.api(P, "GetSeamlinePairGroupIndexFromName", name)
            count = self.api(P, "GetSeamlinePairGroupCount")
            in_range = isinstance(found, int) and not isinstance(found, bool) and 0 <= found < count
            actual = self.api(P, "GetSeamlinePairGroupName", found) if in_range else None
            ok = actual == name if in_range else True
            consistent &= ok
            result["seam_group"] = {"name": name, "native_index": found, "found": in_range, "name_at_index": actual, "consistent": ok}
        return result, self.verification("verified" if consistent else "observed", ["native_index_lookup", "name_cross_check"], "native_readback",
                                         [] if consistent else ["lookup disagrees with the name scan (index space differs?)"])

    def pt_inspect_intersections(self, command):
        segments = [((float(line["x1"]), float(line["y1"])), (float(line["x2"]), float(line["y2"]))) for line in command["lines"]]
        if any(math.dist(a, b) < 1e-6 for a, b in segments):
            raise core.BridgeError("invalid_arguments", "Lines must have nonzero length")
        native_lines = []
        for number, (a, b) in enumerate(segments):
            line = self.native_object("CloApiLine")
            for end, (x, y) in (("start", a), ("end", b)):
                point = self.native_object("CloApiPoint")
                self.set_option(point, "x", x)
                self.set_option(point, "y", y)
                self.set_option(line, end, point)
            self.set_option(line, "lineNumber", number)
            native_lines.append(line)
        shape = self.api(U, "GetIntersectionPoints", native_lines)
        found = []
        for item in list(getattr(shape, "intersections", None) or []):
            xy = self.native_xy(getattr(item, "coordinate", None))
            found.append({"line_a": getattr(item, "lineANumber", None), "line_b": getattr(item, "lineBNumber", None), "xy": xy})
        expected = []
        for i in range(len(segments)):
            for j in range(i + 1, len(segments)):
                point = segment_intersection(*segments[i], *segments[j])
                if point is not None:
                    expected.append({"line_a": i, "line_b": j, "xy": list(point)})
        scale = max(1.0, max(abs(v) for a, b in segments for v in (*a, *b)))

        def same(e, f):
            return {e["line_a"], e["line_b"]} == {f["line_a"], f["line_b"]} and f["xy"] is not None and math.dist(e["xy"], f["xy"]) <= 1e-4 * scale
        unmatched_native = [f for f in found if not any(same(e, f) for e in expected)]
        missing = [e for e in expected if not any(same(e, f) for f in found)]
        agrees = not unmatched_native and not missing
        result = {"native_intersections": found, "offline_intersections": expected, "agrees_with_offline_segments": agrees,
                  "unmatched_native": unmatched_native, "missing_in_native": missing, "native_shape_name": getattr(shape, "name", None),
                  "native_line_count": len(list(getattr(shape, "lines", None) or [])),
                  "note": "Documented and modelled: finite segments; parallel/collinear/zero-length give none; touching endpoints count once. "
                          "A disagreement is reported, not raised."}
        return result, self.verification("verified" if agrees else "observed", ["native_utility_call", "offline_segment_comparison"],
                                         "offline_recomputation", [] if agrees else ["host deviates from the documented segment semantics"])

    def pt_inspect_settings(self, command):
        tolerances = {}
        for key, member in HI_RES_TYPES.items():
            try:
                value = enum_int(self, member, "HI_RES_TOLERANCE_TYPE")
            except core.BridgeError as exc:
                tolerances[key] = {"available": False, "reason": str(exc)}
                continue
            raw, reason = self.try_api(P, "GetHiResTolerance", value)
            tolerances[key] = {"native_type": value, "range_mm": plain(raw)} if reason is None else {"available": False, "reason": reason}
        mode = int(command.get("snapshot_mode", 0))
        snapshot = {}
        for group, label in SNAPSHOT_GROUPS.items():
            raw, reason = self.try_api(U, "GetPatternSnapShot" + label + "Option", mode)
            snapshot[group] = plain(raw) if reason is None else {"unavailable": reason}
        blending, blending_reason = self.try_api(U, "GetNormalBlendingMethod")
        pins, pins_reason = self.try_api(P, "GetPinListSize")
        result = {"hi_res_tolerance": tolerances, "normal_blending_method": blending if blending_reason is None else {"unavailable": blending_reason},
                  "pin_count": pins if pins_reason is None else {"unavailable": pins_reason}, "snapshot_mode": mode, "snapshot_options": snapshot,
                  "notes": "Hi-res tolerance = [min, max] mm range of the Hi-Res Garment dialog (user preference; research inference). "
                           "snapshot_mode: 0 = 2D pattern window, 1 = print layout window (CLO docs)."}
        return result, self.verification("observed", ["native_reads"], "native_readback", ["normal blending method value meanings"])

    # ------------------------------------------------------------------
    # pattern.edit
    # ------------------------------------------------------------------
    def pt_edit(self, command):
        action = require_action(self, command, EDIT)
        return getattr(self, "pt_edit_" + action)(command)

    def pt_changed(self, before, after, result, label):
        self.verify(after["pattern_count"] == before["pattern_count"], label + " changed the pattern count")
        if after["geometry_sha256"] == before["geometry_sha256"] and after["internal_shape_count"] == before["internal_shape_count"]:
            raise core.BridgeError("verification_failed", label + " produced no observable 2D change", None, result)

    def pt_edit_delete_line(self, command):
        index, line = self.index(command["pattern_index"]), int(command["line_index"])
        if not self.line_exists(index, None, line):
            raise core.BridgeError("object_not_found", "line_index is not in the native outline", {"pattern_index": index, "line_index": line})
        before = self.pt_counts(index)
        if (before["outline_line_count"] or 0) < 4:
            raise core.BridgeError("precondition_failed", "Deleting an outline line needs at least four outline lines")
        backup = self.pt_backup(command)
        self.verify(self.mutate(P, "DeleteLine", index, line) is None, "Native DeleteLine returned an unexpected value")
        after = self.pt_counts(index)
        result = {"pattern_index": index, "line_index": line, "before": before, "after": after, "recovery": backup}
        self.pt_changed(before, after, result, "DeleteLine")
        decrement = before["outline_line_count"] is not None and after["outline_line_count"] == before["outline_line_count"] - 1
        return result, self.verification("verified" if decrement else "observed", ["pattern_count_unchanged", "2d_geometry_changed"] + (["outline_line_count_decrement"] if decrement else []),
                                         "native_readback", ["which line was removed", "whether DeleteLine also addresses internal lines"])

    def pt_edit_delete_point(self, command):
        index, point = self.index(command["pattern_index"]), int(command["point_index"])
        points = self.indexed_pattern_points(self.pattern(index))
        if point not in points:
            raise core.BridgeError("object_not_found", "point_index is not a native straight outline point", {"available": sorted(points)})
        if len(points) < 4:
            raise core.BridgeError("precondition_failed", "Deleting a point needs at least four outline points")
        remaining = [points[i] for i in sorted(points) if i != point]
        problems = core.outline_problems(remaining)
        if problems:
            raise core.BridgeError("invalid_geometry", "The outline without this point would be invalid (MD would show a blocking dialog)", {"problems": problems})
        backup = self.pt_backup(command)
        self.verify(self.mutate(P, "DeletePoint", index, point) is None, "Native DeletePoint returned an unexpected value")
        after_points = self.indexed_pattern_points(self.pattern(index))
        actual = [after_points[i] for i in sorted(after_points)]
        result = {"pattern_index": index, "point_index": point, "point_count_before": len(points), "point_count_after": len(actual),
                  "points_after_mm": [list(p) for p in actual], "recovery": backup,
                  "note": "Point indices above the deleted point shift down by one."}
        matched = len(actual) == len(remaining) and all(math.isclose(a[0], b[0], abs_tol=.01) and math.isclose(a[1], b[1], abs_tol=.01) for a, b in zip(actual, remaining))
        if not matched:
            raise core.BridgeError("verification_failed", "Outline points after DeletePoint do not equal the old outline minus the point", {"expected_mm": [list(p) for p in remaining]}, result)
        return result, self.verification("verified", ["native_point_list_readback"], "native_readback", ["curve points between corners"])

    def pt_shape_count_edit(self, command, native, delta, label):
        """ConvertToBaseLine / ConvertToInternalLine (void): CLO docs name the second argument the children index."""
        index, shape = self.index(command["pattern_index"]), int(command["shape_index"])
        if shape < 0:
            raise core.BridgeError("invalid_arguments", "shape_index must be a child index >= 0 for this action")
        before = self.pt_counts(index)
        backup = self.pt_backup(command)
        returned = self.mutate(P, native, index, shape)
        result = {"pattern_index": index, "shape_index": shape, "index_space": "m_children (child) index", "native_call": native,
                  "native_returned": returned, "before": before, "recovery": backup}
        self.verify(returned is None, "Native " + native + " returned an unexpected value")
        after = self.pt_counts(index)
        result["after"] = after
        self.pt_changed(before, after, result, native)
        exact = after["internal_shape_count"] == before["internal_shape_count"] + delta
        if not exact:
            raise core.BridgeError("verification_failed", label + ": internal shape count did not change by %+d" % delta, None, result)
        return result, self.verification("verified", ["internal_shape_count_%s" % ("increment" if delta > 0 else "decrement")], "native_readback",
                                         ["which child was converted", "baseline readback"])

    def pt_edit_to_base_line(self, command):
        return self.pt_shape_count_edit(command, "ConvertToBaseLine", -1, "Convert to base line")

    def pt_edit_to_internal_line(self, command):
        return self.pt_shape_count_edit(command, "ConvertToInternalLine", 1, "Convert to internal line")

    def pt_edit_trace_baseline(self, command):
        """TraceBaselineAsInternalShape(pattern, baseline list index or -1) -> bool (true = at least one shape created).

        CLO docs: the index is the GetPatternBaselinePoints list index; punch marks return false; a failed trace
        shows a modal message box, so the entry is pre-validated; the receiving pattern is chosen by geometric
        containment, so overlapping patterns can receive the shape.
        """
        # Refuse a host stub before the recovery save (a Save As that already changes the document path).
        self.require_host_api("TraceBaselineAsInternalShape")
        index, baseline = self.index(command["pattern_index"]), int(command["shape_index"])
        self.pt_list_entry(index, "GetPatternBaselinePoints", baseline, "baseline", 2)
        before = self.pt_counts(index)
        backup = self.pt_backup(command)
        returned = self.mutate(P, "TraceBaselineAsInternalShape", index, baseline)
        result = {"pattern_index": index, "shape_index": baseline, "index_space": "baseline list (GetPatternBaselinePoints)",
                  "native_returned": returned, "before": before, "recovery": backup}
        self.verify(returned is True, "Native TraceBaselineAsInternalShape returned " + repr(returned))
        after = self.pt_counts(index)
        result["after"] = after
        added = after["internal_shape_count"] - before["internal_shape_count"]
        result["internal_shapes_added"] = added
        if added < 1:
            raise core.BridgeError("verification_failed", "Trace returned true but this pattern gained no internal shape "
                                   "(MD assigns traced lines by geometric containment; an overlapping pattern may have received them)", None, result)
        exact = baseline == -1 or added == 1
        return result, self.verification("verified" if exact else "observed", ["native_returned_true", "internal_shape_count_increment"],
                                         "native_readback", [] if exact else ["traced shapes merged or split by connectivity"])

    def pt_structural(self, label, call, result, expected_delta, returns):
        """Pattern-count-changing edit: result lists every pattern afterwards (indices may shift).

        returns: "true" (documented bool), "none" (void) or "int" (an index; recorded only).
        """
        before = self.api(P, "GetPatternCount")
        returned = call()
        result.update(native_returned=returned, pattern_count_before=before)
        valid = {"true": returned is True, "none": returned is None,
                 "int": isinstance(returned, int) and not isinstance(returned, bool)}[returns]
        if not valid:
            raise core.BridgeError("verification_failed", label + " returned " + repr(returned), None, result)
        after = self.api(P, "GetPatternCount")
        result.update(pattern_count_after=after, patterns_after=self.pt_names(),
                      note="Pattern indices and native uuids may change; re-read state.get before index-based calls.")
        ok = after - before == expected_delta if expected_delta is not None else after > before
        if not ok:
            raise core.BridgeError("verification_failed", label + " did not change the pattern count as expected", None, result)
        return result

    def pt_edit_cut(self, command):
        """CutPatternAlongInternalShapes(pattern, internal-shape list index or -1, bCutAndSew) -> bool (CLO docs).

        The index is the GetPatternInternalShapePoints list index, not a child index; flag = 'Cut & Sew'.
        """
        self.require_host_api("CutPatternAlongInternalShapes")  # before the recovery save
        index, shape = self.index(command["pattern_index"]), int(command["shape_index"])
        cut_and_sew = bool(command.get("flag", False))
        self.pt_list_entry(index, "GetPatternInternalShapePoints", shape, "internal shape", 1)
        sewing_before = self.api(P, "GetSeamlinePairGroupCount")
        result = {"pattern_index": index, "shape_index": shape, "index_space": "internal shape list (GetPatternInternalShapePoints)",
                  "cut_and_sew": cut_and_sew}
        result["recovery"] = self.pt_backup(command)
        self.pt_structural("CutPatternAlongInternalShapes", lambda: self.mutate(P, "CutPatternAlongInternalShapes", index, shape, cut_and_sew), result, None, "true")
        result.update(sewing_count_before=sewing_before, sewing_count_after=self.api(P, "GetSeamlinePairGroupCount"))
        sewn = cut_and_sew and result["sewing_count_after"] > sewing_before
        unverified = ["cut follows the intended internal shape"] + (["Cut & Sew seam (sewing count did not increase)"] if cut_and_sew and not sewn else [])
        return result, self.verification("verified", ["recovery_archive_saved", "native_returned_true", "pattern_count_increase"] + (["sewing_count_increase"] if sewn else []),
                                         "native_readback", unverified)

    def pt_edit_merge(self, command):
        """MergeSewnPatterns(A, B) -> bool: exactly one 1:1 sewing group may connect only these two patterns; A is the base (CLO docs)."""
        self.require_host_api("MergeSewnPatterns")  # before the recovery save
        a, b = self.index(command["pattern_index"]), self.index(command["other_pattern_index"])
        if a == b:
            raise core.BridgeError("invalid_arguments", "Merging needs two different patterns")
        shared = set(self.api(P, "GetSeamlinePairGroupListInPattern", a)) & set(self.api(P, "GetSeamlinePairGroupListInPattern", b))
        if not shared:
            raise core.BridgeError("precondition_failed", "The two patterns share no sewing group (MergeSewnPatterns merges sewn patterns)")
        if len(shared) > 1:
            raise core.BridgeError("precondition_failed", "More than one sewing group connects the two patterns; MergeSewnPatterns refuses ambiguous pairs "
                                   "(remove the extra sewing first)", {"shared_sewing_groups": sorted(shared)})
        group = next(iter(shared))
        others = []
        for i in range(self.api(P, "GetPatternCount")):
            if i % 50 == 0:
                self.check_deadline("merge sewing scan")
            if i not in (a, b) and group in set(self.api(P, "GetSeamlinePairGroupListInPattern", i)):
                others.append(i)
        if others:
            raise core.BridgeError("precondition_failed", "The shared sewing group also involves other patterns; only a 1:1 sewing of exactly these two patterns can be merged",
                                   {"sewing_group": group, "other_patterns": others[:50]})
        result = {"pattern_index": a, "other_pattern_index": b, "shared_sewing_groups": [group],
                  "base_pattern_name": self.api(P, "GetPatternPieceName", a), "base_note": "pattern_index is the base; the merged pattern keeps its placement"}
        result["recovery"] = self.pt_backup(command)
        self.pt_structural("MergeSewnPatterns", lambda: self.mutate(P, "MergeSewnPatterns", a, b), result, -1, "true")
        return result, self.verification("verified", ["recovery_archive_saved", "native_returned_true", "pattern_count_decrement"], "native_readback",
                                         ["merged outline shape"])

    def pt_edit_unfold(self, command):
        index, name = self.pt_one_target(command)
        line = int(command["line_index"])
        if not self.line_exists(index, None, line):
            raise core.BridgeError("object_not_found", "line_index is not in the native outline", {"pattern_index": index, "line_index": line})
        flag = bool(command.get("flag", False))
        before = self.pt_counts(index)
        backup = self.pt_backup(command)
        if name is None:
            returned = self.mutate(P, "UnfoldPatternPiece", index, line, flag)
        else:
            returned = self.mutate(P, "UnfoldPatternPieceWithPatternName", name, line, flag)
        result = {"pattern_index": index, "pattern_name": name, "line_index": line, "half_symmetry": flag, "native_returned": returned,
                  "before": before, "recovery": backup}
        self.verify(returned is True, "Native unfold returned " + repr(returned))
        after = self.pt_counts(index)
        result["after"] = after
        self.verify(after["pattern_count"] == before["pattern_count"], "Unfold changed the pattern count")
        try:
            ratio = float(after["area_native"]) / float(before["area_native"])
        except (TypeError, ValueError, ZeroDivisionError):
            ratio = None
        result["area_ratio"] = ratio
        if ratio is None or ratio < 1.2:
            raise core.BridgeError("verification_failed", "Unfold did not enlarge the pattern area", None, result)
        doubled = 1.8 <= ratio <= 2.2
        return result, self.verification("verified" if doubled else "observed", ["native_returned_true", "area_increase"] + (["area_doubled"] if doubled else []),
                                         "native_readback", ["area effect of half_symmetry (flag = _bHalfSymmetry)", "unfold axis"])

    def pt_edit_distribute_lines(self, command):
        index = self.index(command["pattern_index"])
        lines = [int(v) for v in command["line_indices"]]
        if lines[0] == lines[1]:
            raise core.BridgeError("invalid_arguments", "line_indices must name two different lines")
        for line in lines:
            if not self.line_exists(index, None, line):
                raise core.BridgeError("object_not_found", "line index is not in the native outline", {"line_index": line})
        count, flags = int(command["count"]), [bool(v) for v in command.get("flags", [False, False, False])]
        before = self.pt_counts(index)
        backup = self.pt_backup(command)
        returned = self.mutate(P, "DistribueInternalLinesbetweenSegments", index, lines, count, *flags)
        result = {"pattern_index": index, "line_indices": lines, "count": count, "before": before, "recovery": backup,
                  "flags": dict(zip(("straight_line", "perpendicular_direction", "graduate_segment_lengths"), flags))}
        self.verify(returned is None, "Native DistribueInternalLinesbetweenSegments returned an unexpected value")
        after = self.pt_counts(index)
        result["after"] = after
        added = after["internal_shape_count"] - before["internal_shape_count"]
        result["internal_shapes_added"] = added
        if added <= 0:
            raise core.BridgeError("verification_failed", "No internal lines were added", None, result)
        return result, self.verification("verified" if added == count else "observed",
                                         ["internal_shape_count_increment"] + (["increment_equals_count"] if added == count else []),
                                         "native_readback", ["line placement"])

    def pt_edit_flip_normal(self, command):
        indices = [self.index(v) for v in command["indices"]]
        if len(set(indices)) != len(indices):
            raise core.BridgeError("invalid_arguments", "indices must be unique")
        before = {i: self.geometry_hash(i) for i in indices}
        backup = self.pt_backup(command)
        returned = self.mutate(P, "FlipPatternNormal", indices)
        result = {"indices": indices, "native_returned": returned, "recovery": backup,
                  "note": "Toggle (UI Flip Normal semantics): a second call restores the original side."}
        self.verify(returned is True, "Native FlipPatternNormal returned " + repr(returned))
        self.verify(self.api(P, "GetPatternCount") == self.before["pattern_count"], "FlipPatternNormal changed the pattern count")
        result["geometry_2d_unchanged"] = all(self.geometry_hash(i) == before[i] for i in indices)
        return result, self.verification("observed", ["native_returned_true", "pattern_count_unchanged"], "native_return_only",
                                         ["face side after the flip (no native getter)", "toggle semantics"])

    def pt_position_edit(self, command, native, relative):
        index = self.index(command["pattern_index"])
        x, y = float(command["x_mm"]), float(command["y_mm"])
        before, reason = self.pt_position(index)
        if before is None:
            raise core.BridgeError("precondition_failed", "GetPatternPiecePos is unreadable; the move could not be verified", {"reason": reason})
        bounds_before = self.api(P, "GetBoundingBoxOfPattern", index)
        self.verify(self.mutate(P, native, index, x, y) is None, "Native " + native + " returned an unexpected value")
        after, _ = self.pt_position(index)
        expected = [before[0] + x, before[1] + y] if relative else [x, y]
        checks = {}
        for axis, key in ((0, "x_mm"), (1, "y_mm")):
            self.record_check(checks, key, expected[axis], after[axis] if after else None, "float")
            if checks[key]["status"] == "mismatch" and abs(after[axis] - expected[axis]) <= 0.5:
                checks[key]["status"] = "matched"
        result = {"pattern_index": index, "requested_mm": [x, y], "relative": relative, "position_before": before, "position_after": after,
                  "bounds_before": bounds_before, "bounds_after": self.api(P, "GetBoundingBoxOfPattern", index), "checks": checks}
        level = self.settle_checks(checks, result, native + " position readback mismatch")
        self.require_identity_preserved(result)
        return result, self.verification(level, ["native_position_readback"], "native_readback", ["reference point of GetPatternPiecePos"])

    def pt_edit_set_position(self, command):
        return self.pt_position_edit(command, "SetPatternPiecePos", False)

    def pt_edit_move(self, command):
        return self.pt_position_edit(command, "SetPatternPieceMove", True)

    def pt_new_copy(self, command, label, call, expected_xy, relative_to, returns):
        """Copy-like edit appending one pattern; checks count and (when expected) the copy's position."""
        result = {"source_index": self.index(command["pattern_index"])} if "pattern_index" in command else {}
        self.pt_structural(label, call, result, 1, returns)
        created = result["pattern_count_after"] - 1
        position, _ = self.pt_position(created)
        result.update(new_index=created, new_name=self.api(P, "GetPatternPieceName", created), new_position_2d=position,
                      index_note="New pieces are appended; native returned indices may count trims (live 149)")
        checks = ["pattern_count_increment"]
        if expected_xy is not None and position is not None:
            target = [relative_to[0] + expected_xy[0], relative_to[1] + expected_xy[1]] if relative_to else list(expected_xy)
            result["expected_position_2d"] = target
            result["position_matches"] = all(abs(a - b) <= 0.5 for a, b in zip(position, target))
            if result["position_matches"]:
                checks.append("new_position_readback")
        return result, checks

    def pt_edit_copy_to(self, command):
        index = self.index(command["pattern_index"])
        x, y = float(command["x_mm"]), float(command["y_mm"])
        result, checks = self.pt_new_copy(command, "CopyPatternPiecePos", lambda: self.mutate(P, "CopyPatternPiecePos", index, x, y), (x, y), None, "int")
        level = "verified" if "new_position_readback" in checks else "observed"
        return result, self.verification(level, checks, "native_readback", ["reference point of the target position"])

    def pt_edit_layer_clone(self, command):
        index = self.index(command["pattern_index"])
        x, y = float(command["x_mm"]), float(command["y_mm"])
        relative, flag = bool(command.get("relative", True)), bool(command.get("flag", False))
        source, _ = self.pt_position(index)
        native = "LayerClonePatternPieceMove" if relative else "LayerClonePatternPiecePos"
        result, checks = self.pt_new_copy(command, native, lambda: self.mutate(P, native, index, x, y, flag), (x, y), source if relative else None, "none")
        result.update(relative=relative, under=flag, native_call=native)
        return result, self.verification("observed", checks, "native_readback",
                                         ["3D layer of the clone (flag = _bUnder, no getter)"])

    def pt_edit_instance(self, command):
        index, name = self.pt_one_target(command)
        if name is None:
            call = lambda: self.mutate(P, "InstancePatternPiece", index)
        else:
            call = lambda: self.mutate(P, "InstancePatternPieceWithPatternName", name)
        result = {"source_index": index, "pattern_name": name}
        self.pt_structural("InstancePatternPiece", call, result, 1, "none")
        created = result["pattern_count_after"] - 1
        linked, reason = self.try_api(P, "GetLinkedPatternIndex", created)
        result.update(new_index=created, linked_pattern_indices=plain(linked) if reason is None else {"unavailable": reason})
        is_linked = reason is None and isinstance(linked, (list, tuple)) and index in list(linked)
        return result, self.verification("verified" if is_linked else "observed", ["pattern_count_increment"] + (["new_pattern_linked_to_source"] if is_linked else []),
                                         "native_readback", ["linked-edit behaviour"])

    def pt_edit_symmetry(self, command):
        name = command["pattern_name"]
        index = self.pt_by_name(name)
        with_sewing = bool(command.get("with_sewing", True))
        result = {"source_index": index, "pattern_name": name, "with_sewing": with_sewing}
        self.pt_structural("SymmetryPatternPieceWithPatternName", lambda: self.mutate(P, "SymmetryPatternPieceWithPatternName", name, with_sewing), result, 1, "none")
        return result, self.verification("observed", ["pattern_count_increment"], "native_readback", ["mirror geometry", "sewing copied"])

    def pt_edit_create_base_shape(self, command):
        index = self.index(command["pattern_index"])
        raw = command["points"]
        closed = bool(command.get("closed", False))
        kinds = [p.get("kind", "corner") for p in raw]
        if kinds[0] != "corner" or (not closed and kinds[-1] != "corner"):
            raise core.BridgeError("invalid_arguments", "Base shapes must start (and, when open, end) with a corner point")
        if closed and len(raw) < 3:
            raise core.BridgeError("invalid_arguments", "Closed base shapes need at least three points")
        points = [(float(p["x"]), float(p["y"])) for p in raw]
        placement = self.validate_internal_points(index, points, closed)
        # CLO docs: the returned index is the m_children index and does NOT index GetPatternBaselinePoints, so the
        # new baseline is found as the list entry that was not there before.
        before, _ = self.pt_probe_shapes(index, "GetPatternBaselinePoints")
        returned = self.mutate(P, "CreateBaseShapeWithPoints", index, [(x, y, core.POINT_KINDS[k]) for (x, y), k in zip(points, kinds)], closed)
        result = {"pattern_index": index, "native_returned": returned, "native_returned_index_space": "m_children (child index)", "closed": closed,
                  "pre_validation": placement, "coordinate_frame": "absolute pattern_2d (mm, Y up), as internal_line.create (assumed for base shapes)"}
        self.verify(isinstance(returned, int) and not isinstance(returned, bool) and returned >= 0, "Native CreateBaseShapeWithPoints returned an invalid index")
        after, probe = self.pt_probe_shapes(index, "GetPatternBaselinePoints")
        old = [shape["points"] for shape in before]
        new = [shape for shape in after if shape["points"] not in old]
        corners = [p for p, k in zip(points, kinds) if k == "corner"]
        frame = None
        try:
            frame = self.pattern_frame(index)
        except core.BridgeError:
            pass

        def match(candidate, tolerance):
            return len(candidate) >= len(corners) and all(any(math.dist(c, q) <= tolerance for q in candidate) for c in corners)
        frame_match, list_index = None, None
        for shape in new:
            rows = shape["points"]
            if frame is not None:
                bbox = frame["bbox_abs"]
                # The pseudo frame's centroid is approximated from the outline (pattern_frame), hence the wider tolerance.
                tolerance = max(0.5, 0.01 * max(bbox["maxX"] - bbox["minX"], bbox["maxY"] - bbox["minY"]))
                if match([self.to_absolute(frame, r[0], r[1]) for r in rows], tolerance):
                    frame_match = "pseudo_bounding_box"
            if frame_match is None and match([(r[0], r[1]) for r in rows], 0.5):
                frame_match = "absolute_pattern_2d"
            if frame_match:
                list_index = shape["native_index"]
                break
        listed = probe.get("available", True)  # False: GetPatternBaselinePoints is a host no-op stub
        count_ok = listed and len(after) == len(before) + 1
        result.update(baseline_count_before=len(before) if listed else None, baseline_count_after=len(after) if listed else None,
                      baseline_probe=probe, new_baselines=new if listed else None, baseline_list_index=list_index, readback_frame_match=frame_match)
        checks = ["pre_validated_on_pattern", "native_index_returned"] + (["baseline_list_count_increment"] if count_ok else []) + \
            (["baseline_points_readback_match"] if frame_match else [])
        return result, self.verification("verified" if count_ok and frame_match else "observed", checks, "native_readback",
                                         [] if count_ok and frame_match else ["new baseline not identified in the GetPatternBaselinePoints list"
                                                                              + ("" if listed else " (" + probe["reason"] + ")")])

    # ------------------------------------------------------------------
    # pattern.props
    # ------------------------------------------------------------------
    def pt_props(self, command):
        action = require_action(self, command, PROPS)
        if action == "activate_all":
            return self.pt_activate_all(command)
        if action == "select":
            return self.pt_select(command)
        if action == "hi_res_tolerance":
            low, high = (float(v) for v in command["range_mm"])
            if low > high:
                raise core.BridgeError("invalid_arguments", "range_mm must be [min, max] with min <= max")
            native = enum_int(self, HI_RES_TYPES[command["tolerance_type"]], "HI_RES_TOLERANCE_TYPE")
            before, _ = self.try_api(P, "GetHiResTolerance", native)
            returned = self.mutate(P, "SetHiResTolerance", native, low, high)
            result = {"tolerance_type": command["tolerance_type"], "native_type": native, "range_before_mm": plain(before),
                      "native_returned": returned, "scope": "global Hi-Res Garment dialog preference, not stored in the project (inferred)"}
            self.verify(returned is True, "Native SetHiResTolerance returned " + repr(returned))
            after, reason = self.try_api(P, "GetHiResTolerance", native)
            rows = list(after) if reason is None and isinstance(after, (list, tuple)) and len(after) == 2 else None
            checks = {}
            self.record_check(checks, "min_mm", low, rows[0] if rows else None, "float", reason)
            self.record_check(checks, "max_mm", high, rows[1] if rows else None, "float", reason)
            result.update(range_after_mm=plain(after), checks=checks)
            level = self.settle_checks(checks, result, "Hi-res tolerance readback mismatch")
            return result, self.verification(level, ["native_getter_readback"], "native_readback", ["effect on Apply Hi-Res Garment"])
        if action == "normal_blending":
            method = int(command["method"])
            before, _ = self.try_api(U, "GetNormalBlendingMethod")
            self.verify(self.mutate(U, "SetNormalBlendingMethod", method) is None, "Native SetNormalBlendingMethod returned an unexpected value")
            after, reason = self.try_api(U, "GetNormalBlendingMethod")
            checks = {}
            self.record_check(checks, "method", method, after if reason is None else None, "int", reason)
            result = {"method_before": before, "method_after": after, "checks": checks}
            level = self.settle_checks(checks, result, "Normal blending method readback mismatch")
            return result, self.verification(level, ["native_getter_readback"], "native_readback", ["meaning of method values"])
        targets = self.pattern_targets(command)
        spec = {"archive": ("archived", "SetPatternArchiveState", "GetPatternArchiveState", "bool"),
                "category": ("category", "SetPatternPieceCategory", "GetPatternPieceCategory", "int"),
                "classification": ("classification", "SetPatternPieceClassification", "GetPatternPieceClassification", "str"),
                "piece_fabric_index": ("fabric_index", "SetPatternPieceFabricIndex", "GetPatternPieceFabricIndex", "int")}[action]
        field, setter, getter, kind = spec
        value = command[field]
        if action == "piece_fabric_index":
            value = self.fabric_index(value)
        for index in targets:
            self.mutate(P, setter, index, value, journal=len(targets) <= 20)
        checks = {}
        for index in targets:
            actual, reason = self.try_api(P, getter, index)
            self.record_check(checks, str(index) + "." + field, value, actual if reason is None else None, kind, reason)
        result = {"action": action, "targets": targets, "requested": {field: value}, "checks": checks}
        level = self.settle_checks(checks, result, field + " readback mismatch")
        self.require_identity_preserved(result)
        return result, self.verification(level, ["native_getter_readback", "native_uuid_order_preserved"], "native_readback", ["simulation effect"])

    def pt_selection_states(self):
        states = []
        for i in range(self.api(P, "GetPatternCount")):
            if i % 50 == 0:
                self.check_deadline("selection readback")
            value, reason = self.try_api(P, "GetSelectedPatternViaIndex", i)
            states.append(value if reason is None and isinstance(value, bool) else None)
        return states

    def pt_select(self, command):
        """SelectPatternViaIndex/Name(target, keepPreviousSelection) (CLO docs): the boolean keeps or clears the
        previous selection; the API cannot deselect. Readback covers every pattern."""
        if command.get("selected", True) is not True:
            raise core.BridgeError("invalid_arguments", "The select API cannot deselect (its boolean is keepPreviousSelection); "
                                   "select only the patterns to keep with keep_previous_selection=false")
        keep = bool(command.get("keep_previous_selection", False))
        name = command.get("pattern_name")
        if name is not None:
            if any(key in command for key in TARGETS):
                raise core.BridgeError("invalid_arguments", "Give pattern_name or index/indices/all_patterns, not both")
            targets = [self.pt_by_name(name)]
        else:
            targets = self.pattern_targets(command)
        before = self.pt_selection_states()
        if name is not None:
            self.mutate(P, "SelectPatternViaName", name, keep)
        else:
            for n, index in enumerate(targets):
                # The first call keeps or clears the previous selection; later calls add to it.
                self.mutate(P, "SelectPatternViaIndex", index, keep if n == 0 else True, journal=len(targets) <= 20)
        after = self.pt_selection_states()
        checks, others = {}, 0
        for i, actual in enumerate(after):
            expected = True if i in targets else (before[i] if keep and i < len(before) else False)
            if expected is None:
                continue
            if i in targets or actual is not expected:
                self.record_check(checks, str(i) + ".selected", expected, actual, "bool")
            else:
                others += 1
        selected, reason = self.try_api(P, "GetSelectedPattern")
        result = {"action": "select", "targets": targets, "keep_previous_selection": keep, "checks": checks,
                  "other_patterns_matched": others, "selected_names_after": plain(selected) if reason is None else {"unavailable": reason}}
        level = self.settle_checks(checks, result, "Selection readback mismatch")
        self.require_identity_preserved(result)
        return result, self.verification(level, ["native_getter_readback_all_patterns", "native_uuid_order_preserved"], "native_readback", [])

    def pt_activate_all(self, command):
        """ActivateAllPatterns(bActivate, bIncludeSewing) -> bool (CLO docs: GUI 'Deactivate (Pattern & Sewing)' / 'Activate').

        true = at least one pattern or sewing group changed state; false = nothing changed (already in the requested
        state) or no garment loaded. Live MD 2026.1.219 returned false with and without an archived pattern (archive is
        a different state). MD 2026.1.219 has no per-pattern activation getter, so false with patterns loaded is
        reported as 'already in the requested state' (documented meaning), not as a failure.
        """
        activate, include_sewing = bool(command["activate"]), bool(command.get("include_sewing", False))
        count = self.before["pattern_count"]
        if not count:
            raise core.BridgeError("precondition_failed", "No garment is loaded (ActivateAllPatterns needs patterns)")
        returned = self.mutate(P, "ActivateAllPatterns", activate, include_sewing)
        result = {"activate": activate, "include_sewing": include_sewing, "native_returned": returned,
                  "readback": {"available": False, "reason": "MD 2026.1.219 exposes no per-pattern activation getter"}}
        if not isinstance(returned, bool):
            raise core.BridgeError("verification_failed", "Native ActivateAllPatterns returned " + repr(returned), None, result)
        self.verify(self.api(P, "GetPatternCount") == count, "ActivateAllPatterns changed the pattern count")
        result["state_changed"] = returned
        result["meaning"] = ("at least one pattern or sewing group changed state" if returned else
                             "nothing changed: every pattern%s already %s (documented meaning of false)" % (
                                 " and its sewing" if include_sewing else "", "active" if activate else "deactivated"))
        check = "native_returned_true_state_changed" if returned else "native_returned_false_documented_no_change"
        return result, self.verification("observed", [check, "pattern_count_unchanged"], "native_return_only",
                                         ["per-pattern activation state (no native getter)"])

    # ------------------------------------------------------------------
    # pattern.files (CPX, 2D snapshot)
    # ------------------------------------------------------------------
    def pt_files(self, command):
        action = require_action(self, command, FILES)
        return getattr(self, "pt_files_" + action)(command)

    def pt_stage_outputs(self, staged, reported):
        """Native outputs written outside the staging directory are copied in (as view.capture3d does)."""
        relocated = []
        if not any(staged.parent.iterdir()):
            for item in reported:
                source = Path(item)
                if source.is_file() and not source.is_symlink():
                    shutil.copyfile(source, staged.parent / source.name)
                    relocated.append(str(source))
        return relocated

    def pt_files_export_cpx(self, command):
        overwrite = bool(command.get("overwrite", False))
        target = self.artifact_path(command["path"], (".cpx",))
        staged = self.stage_path(target, overwrite)
        ok = self.mutate(P, "ExportPatternCPX", str(staged))
        self.verify(ok is True, "Native ExportPatternCPX returned " + repr(ok) + " (documented: false on hosts without CPX support)")
        self.verify(staged.is_file() and staged.stat().st_size > 0, "CPX file was not written")
        magic = staged.read_bytes()[:8].hex()
        artifacts = self.promote_tree(staged.parent, target, overwrite)
        return {"artifacts": artifacts, "magic_hex": magic, "pattern_count": self.before["pattern_count"]}, \
            self.verification("observed", ["native_returned_true", "artifact_size_and_sha256"], "file_verified", ["CPX content fidelity (format undocumented)"])

    def pt_files_import_cpx(self, command):
        path = self.path(command["path"], (".cpx",), True)
        before = self.pt_names()
        backup = self.pt_backup(command)
        ok = self.mutate(P, "ImportPatternCPX", str(path))
        result = {"source_path": str(path), "source_sha256": core.file_sha256(path), "recovery": backup, "native_returned": ok,
                  "patterns_before": before}
        self.verify(ok is True, "Native ImportPatternCPX returned " + repr(ok) + " (documented: false on hosts without CPX support)")
        result["patterns_after"] = self.pt_names()
        changed = result["patterns_after"] != before
        result["scene_changed"] = changed
        if not changed:
            raise core.BridgeError("verification_failed", "ImportPatternCPX returned True but the pattern list is unchanged", None, result)
        return result, self.verification("observed", ["recovery_archive_saved", "native_returned_true", "pattern_list_changed"], "native_readback",
                                         ["append vs. replace semantics", "imported geometry fidelity"])

    def pt_files_convert_json_to_cpx(self, command):
        source = self.path(command["source_path"], (".json",), True)
        if self.pattern_json_summary(self.read_pattern_json(source)) is None:
            raise core.BridgeError("invalid_pattern_json", "source_path must be a pattern JSON document with a PatternList")
        overwrite = bool(command.get("overwrite", False))
        target = self.artifact_path(command["path"], (".cpx",))
        source_hash = core.file_sha256(source)
        staged = self.stage_path(target, overwrite)
        ok = self.mutate(P, "ConvertPatternJSONToCPX", str(source), str(staged))
        self.verify(ok is True, "Native ConvertPatternJSONToCPX returned " + repr(ok) + " (documented: false on hosts without CPX support)")
        self.verify(staged.is_file() and staged.stat().st_size > 0, "CPX file was not written")
        self.verify(core.file_sha256(source) == source_hash, "ConvertPatternJSONToCPX modified its source document")
        self.verify(self.api(P, "GetPatternCount") == self.before["pattern_count"], "Conversion changed the scene's pattern count")
        artifacts = self.promote_tree(staged.parent, target, overwrite)
        return {"source_path": str(source), "source_sha256": source_hash, "artifacts": artifacts, "argument_order": "(json source, cpx output) per CLO docs"}, \
            self.verification("observed", ["native_returned_true", "source_unchanged", "scene_pattern_count_unchanged", "artifact_size_and_sha256"],
                              "file_verified", ["CPX content fidelity"])

    def pt_files_snapshot_2d(self, command):
        overwrite = bool(command.get("overwrite", False))
        target = self.artifact_path(command["path"], IMAGE_SUFFIXES)
        mode = int(command.get("snapshot_mode", 0))
        staged = self.stage_path(target, overwrite)
        returned = self.mutate("export_api", "ExportSnapshot2D", str(staged), mode)
        reported = [item for item in returned if isinstance(item, str) and item] if isinstance(returned, (list, tuple)) else []
        relocated = self.pt_stage_outputs(staged, reported)
        files = sorted(item for item in staged.parent.iterdir() if item.is_file())
        if not files:
            # verification_failed (not capture_failed): the native call completed, so progress is known.
            raise core.BridgeError("verification_failed", "ExportSnapshot2D produced no file (an empty returned list is the documented error)", {"native_return": repr(returned)[:500]})
        kinds = {item.name: image_magic(item) for item in files}
        self.verify(any(kinds.values()), "ExportSnapshot2D produced no PNG/JPEG image")
        artifacts = self.promote_tree(staged.parent, target, overwrite)
        images = [dict(a, image=kinds.get(Path(a["path"]).name), **(core.png_info(a["path"]) or {})) for a in artifacts]
        return {"artifacts": images, "snapshot_mode": mode, "snapshot_mode_meaning": SNAPSHOT_MODES.get(mode), "native_return": reported, "relocated_from": relocated}, \
            self.verification("observed", ["native_returned", "image_magic", "artifact_size_and_sha256"], "file_verified",
                              ["image content", "dialog-free behaviour"])

    def pt_files_snapshot_options(self, command):
        group = command["option_group"]
        label = SNAPSHOT_GROUPS[group]
        mode = int(command.get("snapshot_mode", 0))
        getter, setter = "GetPatternSnapShot" + label + "Option", "SetPatternSnapShot" + label + "Option"
        options = self.api(U, getter, mode)
        before = plain(options)
        fields = [entry["field"] for entry in command["values"]]
        if len(set(fields)) != len(fields):
            raise core.BridgeError("invalid_arguments", "values must name each field once")
        requested = {}
        for entry in command["values"]:
            field = entry["field"]
            given = [key for key in ("bool", "number", "text") if key in entry]
            if len(given) != 1:
                raise core.BridgeError("invalid_arguments", "Each value needs exactly one of bool, number or text", {"field": field})
            if not hasattr(options, field) or field.startswith("_"):
                raise core.BridgeError("invalid_arguments", "The native option object has no field " + field, {"fields": sorted(before) if isinstance(before, dict) else None})
            current, value = getattr(options, field), entry[given[0]]
            enum_name = getattr(current, "name", None)
            if isinstance(current, bool):
                ok = given[0] == "bool"
            elif isinstance(enum_name, str) and not isinstance(current, (int, float, str)):
                member = getattr(type(current), value, None) if given[0] == "text" else None
                ok = member is not None
                value = member
            elif isinstance(current, int):
                ok = given[0] == "number" and float(value).is_integer()
                value = int(value) if ok else value
            elif isinstance(current, float):
                ok, value = given[0] == "number", float(value)
            elif isinstance(current, str):
                ok = given[0] == "text"
            else:
                ok = False
            if not ok:
                raise core.BridgeError("invalid_arguments", "Value type does not match the native field type", {"field": field, "native_value": plain(current)})
            self.set_option(options, field, value)
            requested[field] = plain(value)
        self.verify(self.mutate(U, setter, options, mode) is None, "Native " + setter + " returned an unexpected value")
        after = plain(self.api(U, getter, mode))
        checks = {}
        for field, value in requested.items():
            actual = after.get(field) if isinstance(after, dict) else None
            checks[field] = {"status": "matched" if actual == value or (isinstance(value, float) and isinstance(actual, (int, float)) and math.isclose(actual, value, abs_tol=1e-6)) else "mismatch",
                             "expected": value, "actual": actual}
        result = {"option_group": group, "snapshot_mode": mode, "before": before, "after": after, "checks": checks}
        level = self.settle_checks(checks, result, "2D snapshot option readback mismatch")
        return result, self.verification(level, ["native_getter_readback"], "native_readback", ["effect on ExportSnapshot2D"])

    # ------------------------------------------------------------------
    # sewing.create_partial
    # ------------------------------------------------------------------
    def pt_seam_codes(self):
        codes = {}
        for name in SEAM_RESULTS:
            try:
                codes[enum_int(self, name, "SeamlinePairGroupResult")] = name
            except core.BridgeError:
                continue
        return codes

    def pt_sew_partial(self, command):
        side = {}
        for key in ("a", "b"):
            start, end = float(command["start_" + key]), float(command["end_" + key])
            if not end - start >= 0.01:
                raise core.BridgeError("invalid_arguments", "start_%s must be at least 0.01 below end_%s (reversal via start > end is unverified; use direction_%s)" % (key, key, key))
            side[key] = {"pattern": self.index(command["pattern_" + key]), "child": command.get("child_" + key), "line": int(command["line_" + key]),
                         "start": start, "end": end, "direction": bool(command.get("direction_" + key, True))}
        a, b = side["a"], side["b"]
        if a["child"] is not None and b["child"] is None:
            # Overload 2 is outline(A) <-> inner shape(B); swap sides.
            a, b = b, a
        if a["pattern"] == b["pattern"] and a["child"] == b["child"] and a["line"] == b["line"]:
            raise core.BridgeError("invalid_arguments", "Cannot sew a line onto itself (MD raises a modal dialog)")
        for item in (a, b):
            if not self.line_exists(item["pattern"], item["child"], item["line"]):
                raise core.BridgeError("object_not_found", "Sewing line does not exist", {"pattern": item["pattern"], "child": item["child"], "line": item["line"]})
        codes = self.pt_seam_codes()
        prev_a = set(self.api(P, "GetSeamlinePairGroupListInPattern", a["pattern"]))
        prev_b = set(self.api(P, "GetSeamlinePairGroupListInPattern", b["pattern"]))
        probe = command.get("verify_with_pattern_json", True)
        json_before = self.pattern_json_probe("partial-before", full=True) if probe else None

        def tail(item):
            return [item["line"], item["start"], item["end"], item["direction"]]
        if a["child"] is None and b["child"] is None:
            overload, args = 1, [a["pattern"], *tail(a), b["pattern"], *tail(b)]
        elif a["child"] is None:
            overload, args = 2, [a["pattern"], *tail(a), b["pattern"], int(b["child"]), *tail(b)]
        else:
            overload, args = 3, [a["pattern"], int(a["child"]), *tail(a), b["pattern"], int(b["child"]), *tail(b)]
        returned = self.mutate(P, "AddSeamlinePairGroupPartial", *args)
        code_name = codes.get(returned) if isinstance(returned, int) and not isinstance(returned, bool) else None
        groups_a = set(self.api(P, "GetSeamlinePairGroupListInPattern", a["pattern"]))
        groups_b = set(self.api(P, "GetSeamlinePairGroupListInPattern", b["pattern"]))
        new = (groups_a - prev_a) & (groups_b - prev_b) if a["pattern"] != b["pattern"] else (groups_a - prev_a)
        count = self.api(P, "GetSeamlinePairGroupCount")
        created = count == self.before["sewing_count"] + 1 and len(new) == 1
        result = {"overload": overload, "native_arguments": args, "native_returned": returned, "native_result_name": code_name,
                  "result_codes": {str(k): v for k, v in sorted(codes.items())}, "side_a": a, "side_b": b,
                  "sewing_count_before": self.before["sewing_count"], "sewing_count_after": count}
        if not created:
            message = "AddSeamlinePairGroupPartial created no sewing group" + (" (" + code_name + ")" if code_name else "")
            raise core.BridgeError("verification_failed", message, {"native_returned": returned, "native_result_name": code_name}, result)
        group = next(iter(new))
        result["group_index"] = group
        if code_name not in (None, "SEAMLINE_PAIR_SUCCESS"):
            result["return_note"] = "native return equals " + code_name + " but a new group was observed; the return may be a group index"
        elif code_name is None:
            result["return_note"] = "native return is not a SeamlinePairGroupResult value"
        checks = ["native_group_count_increment", "native_group_membership_both_patterns"] + (["native_result_success"] if code_name == "SEAMLINE_PAIR_SUCCESS" else [])
        if probe:
            json_after = self.pattern_json_probe("partial-after", full=True)
            result["pattern_json"] = self.pt_partial_json(json_before, json_after, group, a, b)
            if result["pattern_json"].get("ratios_match_line_fractions"):
                checks.append("pattern_json_length_params_match")
        return result, self.verification("verified", checks, "native_readback",
                                         ["ratios are fractions of the line (pattern JSON LengthParam may be outline fractions)", "seam direction/twist"])

    @staticmethod
    def pt_partial_json(before, after, group, a, b):
        """New seam group's PairList LengthParams from staged pattern JSON (an observation)."""
        lists = [doc.get("SeamLinePairGroupList") if isinstance(doc, dict) else None for doc in (before, after)]
        if not all(isinstance(item, list) for item in lists):
            return {"available": False}
        entry = lists[1][group] if group < len(lists[1]) else (lists[1][-1] if lists[1] else None)
        pairs = entry.get("PairList") if isinstance(entry, dict) else None
        params = []
        for pair in pairs if isinstance(pairs, list) else []:
            row = {}
            for side in ("First", "Second"):
                value = pair.get(side) if isinstance(pair, dict) else None
                length = value.get("LengthParam") if isinstance(value, dict) else None
                row[side.lower()] = {"fStart": length.get("fStart"), "fEnd": length.get("fEnd"), "Direction": value.get("Direction")} if isinstance(length, dict) else None
            params.append(row)

        def close(param, item):
            try:
                values = sorted((float(param["fStart"]), float(param["fEnd"])))
            except (TypeError, KeyError, ValueError):
                return False
            return abs(values[0] - item["start"]) <= 1e-3 and abs(values[1] - item["end"]) <= 1e-3
        matched = bool(params) and close(params[0].get("first"), a) and close(params[0].get("second"), b)
        return {"available": True, "group_count_before": len(lists[0]), "group_count_after": len(lists[1]), "length_params": params,
                "ratios_match_line_fractions": matched,
                "note": "LengthParam is reported as an outline fraction by the community; a mismatch with the line ratios is expected then."}

    # ------------------------------------------------------------------
    # uv.place
    # ------------------------------------------------------------------
    def pt_uv_precondition(self, indices):
        """UV rows before the call; a 'No UV dummies' readback is refused before any native write."""
        rows = self.uv_rows(indices)
        missing = [row["index"] for row in rows if not row["uv_space"].get("available") and uv_dummies_missing(row["uv_space"])]
        if missing:
            raise core.BridgeError("precondition_failed", UV_DUMMY_HINT, {"patterns_without_uv_dummies": missing[:50]})
        return rows

    def pt_uv_native_error(self, native, label, result):
        """Native JSON error after the write: verification_failed (known progress), with the UV-dummy hint when it applies."""
        if not native_failed(self, native):
            return
        if uv_dummies_missing(native):
            raise core.BridgeError("verification_failed", UV_DUMMY_HINT + " (reported by " + label + ")",
                                   {"native": native, "precondition": "simulation_required"}, result)
        raise core.BridgeError("verification_failed", label + " reported an error", {"native": native}, result)

    def pt_uv_place(self, command):
        action = require_action(self, command, UV)
        tile = [int(command["tile_x"]), int(command["tile_y"])]
        extra = [float(command.get("offset_x", 0.0)), float(command.get("offset_y", 0.0)), bool(command.get("allow_rotation", False)),
                 float(command.get("scale", 1.0)), float(command.get("padding", 0.0))]
        before_core = self.core_snapshot(self.before)
        if action == "pattern":
            index = self.index(command["pattern_index"])
            before = self.pt_uv_precondition([index])[0]
            native = core._native_json(self.mutate(P, "MovePatternToUVSpace", index, tile[0], tile[1], *extra))
            result = {"action": action, "pattern_index": index, "expected_tile": tile, "native": native, "uv_before": before}
            self.pt_uv_native_error(native, "MovePatternToUVSpace", result)
            # CLO docs: {"status","results":[{"patternIndex","ok","fromTile","toTile","bbox"}],"message"}.
            items = [item for item in native.get("results") or [] if isinstance(item, dict)] if isinstance(native, dict) and isinstance(native.get("results"), list) else []
            entry = next((item for item in items if str(item.get("patternIndex")) == str(index)), items[0] if len(items) == 1 else None)
            if entry is not None and entry.get("ok") is False:
                raise core.BridgeError("verification_failed", UV_DUMMY_HINT if uv_dummies_missing(entry) else "MovePatternToUVSpace reported ok=false for the pattern",
                                       {"native_result": entry}, result)
            checks = {}
            to_tile = entry.get("toTile") if entry is not None else None
            if isinstance(to_tile, dict):
                try:
                    actual = [int(float(to_tile["x"])), int(float(to_tile["y"]))]
                except (KeyError, TypeError, ValueError):
                    actual = None
                checks["native_to_tile"] = {"status": "matched" if actual == tile else "mismatch", "expected": tile, "actual": actual}
            row = self.uv_rows([index])[0]
            space = row["uv_space"]
            actual_tile = space.get("tile")
            box = space.get("bbox") or {}
            # MD floors the bbox corner: a corner a float error below a tile edge reads as the neighbour tile (live: y = -3e-05
            # -> tile y -1). Then the bbox centre decides.
            on_edge = any(abs(box[key] - round(box[key] / core.UV_TILE_UNITS) * core.UV_TILE_UNITS) < 0.01 for key in ("x", "y") if key in box)  # noqa: F821
            if actual_tile != tile and on_edge and space.get("center_tile") == tile:
                actual_tile = space["center_tile"]
            checks["tile"] = {"status": "matched" if actual_tile == tile else "mismatch", "expected": tile, "actual": actual_tile,
                              "native_tile": space.get("tile")} \
                if space.get("available") and actual_tile is not None else {"status": "readback_unavailable", "expected": tile}
            result.update(uv=row, checks=checks)
            level = self.settle_checks(checks, result, "UV tile readback does not match the requested tile")
            result["preserved_core_sha256"] = self.preserved_core(before_core, result, "UV placement changed observed 2D identity/material/sewing content")
            return result, self.verification(level, ["native_uv_tile_readback", "observed_core_preserved"] + (["native_result_to_tile"] if "native_to_tile" in checks else []),
                                             "native_readback", ["placement within the tile"])
        indices = list(command["indices"])
        if len(set(indices)) != len(indices):
            raise core.BridgeError("invalid_arguments", "indices must be unique")
        indices = [self.index(v) for v in indices]
        types = list(command.get("component_types", []))
        fabric_before = self.pt_uv_precondition(indices)
        native = core._native_json(self.mutate(P, "MoveNonFabricObjectsToUVSpace", indices, tile[0], tile[1], *extra, types))
        result = {"action": action, "indices": indices, "expected_tile": tile, "component_types": types, "native": native}
        self.pt_uv_native_error(native, "MoveNonFabricObjectsToUVSpace", result)
        fabric_after = self.uv_rows(indices)
        result["fabric_uv_unchanged"] = [row["uv_space"] for row in fabric_before] == [row["uv_space"] for row in fabric_after]
        result["preserved_core_sha256"] = self.preserved_core(before_core, result, "Non-fabric UV placement changed observed 2D identity/material/sewing content")
        moved = self.map_number(native, ("movedislands",)) if isinstance(native, dict) else None
        result["moved_islands"] = moved
        return result, self.verification("observed", ["native_json_status", "observed_core_preserved", "fabric_uv_readback_compared"], "native_return_and_readback",
                                         ["trim/button/zipper UV positions (no native getter; verify with an OBJ export)"])

    # ------------------------------------------------------------------
    # arrangement.tools (3D arrangement and pins)
    # ------------------------------------------------------------------
    def pt_arrangement(self, command):
        action = require_action(self, command, ARRANGE)
        if action in ("remove_pin", "remove_all_pins", "add_validation_pins"):
            return self.pt_pins(command, action)
        if action == "auto_hang":
            return self.pt_auto_hang(command)
        count = self.before["pattern_count"]
        hashes = [self.geometry_hash(i) for i in range(count)]
        cloth_before = self.before["native_scene"]["cloth_positions"]
        result = {"action": action}
        if action == "redrape":
            options = self.native_object("ImportExportOption")
            self.verify(self.mutate(U, "ReDrape3DArrangement", options) is None, "Native ReDrape3DArrangement returned an unexpected value")
            result["options"] = "ImportExportOption constructor defaults"
        elif action == "align_center":
            self.verify(self.mutate(U, "AlignAvatarsAndGarmentToCenter") is None, "Native AlignAvatarsAndGarmentToCenter returned an unexpected value")
        elif action == "set_apf":
            path = self.path(command["path"], (".apf",), True)
            arrangements_before, _ = self.try_api(P, "GetArrangementList")
            self.verify(self.mutate(U, "SetAPF", str(path)) is None, "Native SetAPF returned an unexpected value")
            arrangements_after, _ = self.try_api(P, "GetArrangementList")
            result.update(source_path=str(path), source_sha256=core.file_sha256(path), arrangement_list_changed=arrangements_before != arrangements_after,
                          arrangement_count_after=len(arrangements_after) if isinstance(arrangements_after, list) else None)
        self.verify(self.api(P, "GetPatternCount") == count, action + " changed the pattern count")
        changed_2d = [i for i in range(count) if self.geometry_hash(i) != hashes[i]]
        try:
            cloth_after = self.cloth_positions(count)
        except Exception as exc:
            cloth_after = {"available": False, "reason": getattr(exc, "code", type(exc).__name__)}
        observable = cloth_before.get("available") and cloth_after.get("available")
        result.update(patterns_2d_changed=changed_2d, cloth_positions_changed=(cloth_before.get("positions_sha256") != cloth_after.get("positions_sha256")) if observable else None,
                      cloth_before=cloth_before, cloth_after=cloth_after)
        if changed_2d:
            raise core.BridgeError("verification_failed", action + " changed 2D pattern geometry", {"patterns": changed_2d}, result)
        unverified = {"redrape": ["which ImportExportOption fields ReDrape3DArrangement reads"], "align_center": ["avatar and garment centring"],
                      "set_apf": ["APF semantics (arrangement points file assumed)"]}[action]
        return result, self.verification("observed", ["native_returned", "pattern_count_and_2d_geometry_preserved"] + (["cloth_positions_compared"] if observable else []),
                                         "native_return_and_readback", unverified + ["3D result (needs a capture)"])

    def pt_auto_hang(self, command):
        """AutoHang(garmentPath, hangerPath, hangerType, hangerImportOption) -> bool (CLO docs).

        garment: .zprj (only the garment is loaded) or .zpac; hanger: .obj or .avt; hangerType 0 = top hanger,
        1 = bottom hanger; for an .obj hanger the option's scale converts its units (file in cm -> 10). The garment is
        loaded into the scene, so the pattern list may change; recovery_path is required.
        """
        garment = self.path(command["path"], (".zprj", ".zpac"), True)
        hanger = self.path(command["second_path"], (".obj", ".avt"), True)
        hang = int(command.get("hang_type", 0))
        if hang not in (0, 1):
            raise core.BridgeError("invalid_arguments", "hang_type must be 0 (top hanger) or 1 (bottom hanger)")
        options = self.native_object("ImportExportOption")
        if "scale" in command:
            if hanger.suffix.lower() != ".obj":
                raise core.BridgeError("invalid_arguments", "scale only applies to an .obj hanger")
            self.set_option(options, "scale", float(command["scale"]))
        before = self.pt_names()
        result = {"action": "auto_hang", "garment_path": str(garment), "hanger_path": str(hanger), "hang_type": hang,
                  "hang_type_meaning": ("top hanger", "bottom hanger")[hang], "hanger_import_scale": getattr(options, "scale", None),
                  "patterns_before": before}
        result["recovery"] = self.pt_backup(command)
        returned = self.mutate(U, "AutoHang", str(garment), str(hanger), hang, options)
        result["native_returned"] = returned
        if returned is not True:
            raise core.BridgeError("verification_failed", "Native AutoHang returned " + repr(returned), None, result)
        result["patterns_after"] = self.pt_names()
        result["pattern_list_changed"] = result["patterns_after"] != before
        return result, self.verification("observed", ["recovery_archive_saved", "native_returned_true", "pattern_list_read"], "native_return_and_readback",
                                         ["hanger placement (needs a capture)", "whether the garment is added to or replaces the scene"])

    def pt_pins(self, command, action):
        before = self.api(P, "GetPinListSize")
        if action == "remove_all_pins" and not before:
            return {"native_returned": None, "native_call_skipped": True, "pin_count_before": 0, "pin_count_after": 0}, \
                self.verification("verified", ["native_pin_count_readback_already_zero"], "native_readback")
        if action == "add_validation_pins":
            values = [float(v) for v in command["values"]]
            returned = self.mutate(U, "AddPinsForFabricValidation", *values)
            result = {"values": values, "native_returned": returned}
        elif action == "remove_pin":
            if not before:
                raise core.BridgeError("precondition_failed", "There is no pin to remove")
            returned = self.mutate(P, "RemovePin")
            result = {"native_returned": returned}
        else:
            returned = self.mutate(P, "RemoveAllPins")
            result = {"native_returned": returned}
        after = self.api(P, "GetPinListSize")
        result.update(pin_count_before=before, pin_count_after=after)
        self.verify(returned is True, "Native pin call returned " + repr(returned))
        if action == "add_validation_pins" and before < after:
            level = "verified"
        elif action == "add_validation_pins" and after:
            # CLO docs only say 'Adjust lengths and adjust pin locations': existing pins may be moved instead of added.
            level, result["note"] = "observed", "pin count did not increase; existing pins may have been adjusted"
        elif {"remove_pin": after == before - 1, "remove_all_pins": after == 0}.get(action):
            level = "verified"
        else:
            raise core.BridgeError("verification_failed", "Pin count did not change as expected", None, result)
        unverified = ["which pin RemovePin removes"] if action == "remove_pin" else \
            ["meaning of the four size values (documented only as 'adjust lengths and adjust pin locations')"] if action == "add_validation_pins" else []
        return result, self.verification(level, ["native_returned_true", "native_pin_count_readback"], "native_readback", unverified)
