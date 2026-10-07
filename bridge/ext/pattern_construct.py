"""Construction details through the pattern-JSON round trip: darts (pattern.dart), pleat fold lines (pattern.pleats) and
fold angles of internal lines (internal_line.fold).

MD 2026.1.219 has no API for darts, pleats or internal-line fold angles (its GUI Pleats tool has no binding). The pattern
JSON carries all three (live exports, 2026-10-07):
- ShapeInfo.LineList: one entry per outline line in line-index order, {"ID", "PointList"}; consecutive lines share the
  corner point (same point ID); corners are "Straight", curve points "Polyline"; coordinates in the pattern.create frame (mm).
- InternalLineList: {"LineList": [one line], "ID", "ShapeType": 1, "IsClosed": false, "FoldData": {"iAngle", "iStrength",
  "bRenderFolded"}}. Fold angle 0..360 with 180 flat, strength 0..20 (MD manual, as for seams).
- SeamLinePairGroupList places each seam side on the outline of its ShapeID (the pattern "ID") by LengthParam
  {fStart, fEnd}: fractions of the whole outline length counted from the start of line 0 (live pencil skirt export,
  2026-10-07: 0.18876 x 2363.27 mm = 446.1 mm = end of the hem line); LineID names only the first line. Inserting dart
  lines lengthens the outline, so pattern.dart re-computes every LengthParam of the pattern (without it MD moved the side
  seams onto the waist and dart legs, live). SegmentTopStitchList entries are line-relative (start/end line + ratio).
All three commands are construction steps before draping: ImportPatternJSON re-places the patterns at their arrangement
points (shared round trip Dispatcher.pattern_json_roundtrip: recovery save, base-line de-duplication, physics restore).
"""
import hashlib
import math
import random
import string

BridgeError = core.BridgeError  # noqa: F821  (injected by the dispatcher loader)
point_in_polygon = core.point_in_polygon  # noqa: F821
boundary_distance = core.boundary_distance  # noqa: F821

ID_CHARS = string.ascii_letters + string.digits
EDGE_MARGIN_MM = 5.0
INSIDE_CLEARANCE_MM = 5.0
FOLD_END_INSET_MM = 1.0
DEFAULT_FOLD = {"knife": (20, 340), "box": (340, 20)}


def unique_names(self):
    names = [self.api("pattern_api", "GetPatternPieceName", i) for i in range(self.before["pattern_count"])]
    duplicated = sorted({name for name in names if names.count(name) > 1})
    if duplicated:
        raise BridgeError("precondition_failed", "Pattern names are not unique; the JSON entry cannot be matched safely", {"duplicated": duplicated})
    return names


def require_no_graphics(self):
    graphics = self.graphic_style_inventory()
    if graphics != 0:
        raise BridgeError("precondition_failed", "ImportPatternJSON drops every graphic style (live MD 2026.1.219); construct details before adding graphics"
                          if graphics else "The graphic style inventory is unreadable; the round trip could drop graphic styles unnoticed", {"graphic_styles": graphics})


def json_pattern(document, name):
    found = [p for p in document.get("PatternList") or [] if isinstance(p, dict) and p.get("Name") == name]
    if len(found) != 1 or not isinstance((found[0].get("ShapeInfo") or {}).get("LineList"), list):
        raise BridgeError("precondition_failed", "The pattern is not exactly once in the exported JSON with an outline", {"pattern": name})
    return found[0]


def id_source(self, document, salt):
    """Six-character IDs like MD's, unique in the document; seeded by the operation so a replay builds the same file."""
    taken = set()
    self.json_strings(document, taken)
    rng = random.Random(hashlib.sha256((self.operation_id + salt).encode()).hexdigest())

    def new_id():
        while True:
            value = "".join(rng.choice(ID_CHARS) for _ in range(6))
            if value not in taken:
                taken.add(value)
                return value
    return new_id


def point(identifier, x, y):
    return {"ID": identifier, "PointType": "Straight", "Position": {"x": round(x, 4), "y": round(y, 4)}, "GradingRuleID": 0}


def position(entry):
    return float(entry["Position"]["x"]), float(entry["Position"]["y"])


def signed_area(points):
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1])) / 2.0


def crosses(p1, p2, q1, q2):
    """Proper intersection of two segments (touching endpoints do not count)."""
    def orient(a, b, c):
        value = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
        return 0 if abs(value) < 1e-9 else (1 if value > 0 else -1)
    o1, o2, o3, o4 = orient(p1, p2, q1), orient(p1, p2, q2), orient(q1, q2, p1), orient(q1, q2, p2)
    return o1 * o2 < 0 and o3 * o4 < 0


def outline_points(self, pattern, name):
    loop = self.json_line_loop(pattern["ShapeInfo"]["LineList"])
    if not loop or len(loop) < 3:
        raise BridgeError("precondition_failed", "The exported pattern outline is unreadable", {"pattern": name})
    return [(x, y) for x, y, _ in loop]


def chord(points, origin, direction):
    """Longest inside chord of the outline polygon along the infinite line origin + s*direction."""
    hits = []
    for a, b in zip(points, points[1:] + points[:1]):
        ex, ey = b[0] - a[0], b[1] - a[1]
        denominator = direction[0] * ey - direction[1] * ex
        if abs(denominator) < 1e-12:
            continue
        s = ((a[0] - origin[0]) * ey - (a[1] - origin[1]) * ex) / denominator
        u = ((a[0] - origin[0]) * direction[1] - (a[1] - origin[1]) * direction[0]) / denominator
        if 0.0 <= u < 1.0:
            hits.append(s)
    hits.sort()
    pairs = [(hits[i], hits[i + 1]) for i in range(0, len(hits) - 1, 2)]
    return max(pairs, key=lambda pair: pair[1] - pair[0]) if pairs else None


def roundtrip_checks(self, trip):
    """Closed base lines after the import (one contour per pattern; an extra, stale one fails the command) and the
    restored fabric list. Returns (base line readback, verified checks, unverified notes)."""
    readback = trip["base_lines"]["readback"]
    if readback["status"] == "mismatch":
        raise self.roundtrip_failure(trip, "MD imported an extra closed contour (base line)", {"base_lines": readback})
    checks, unverified = [], []
    if readback["status"] == "matched":
        checks.append("base_line_not_duplicated")
    else:
        unverified.append("base line count (pattern JSON unreadable)")
    if trip["fabrics"]["status"] == "matched":
        checks.append("original_fabrics_restored")
    else:
        unverified.append("fabric list after the import differs from before (see fabrics)")
    return readback, checks, unverified


SEAM_EPS_MM = 0.05


def native_line_lengths(self, index):
    """Arc length of every outline line in line-index order (GetPatternLineInfo), or a refusal."""
    info = core._native_json(self.api("pattern_api", "GetPatternLineInfo", index))  # noqa: F821
    rows = info.get("lines") if isinstance(info, dict) and info.get("status") == "success" else None
    try:
        lengths = [float(row["length"]) for row in sorted(rows, key=lambda row: int(row["lineIndex"]))]
    except (KeyError, TypeError, ValueError):
        lengths = None
    if not lengths or any(not math.isfinite(v) or v <= 0 for v in lengths):
        raise BridgeError("precondition_failed", "Native outline line lengths are unavailable (GetPatternLineInfo)")
    return lengths


def seam_sides(document, shape_id):
    """Seam sides on the outline of shape_id: (group name, LengthParam dict, Direction)."""
    for group in document.get("SeamLinePairGroupList") or []:
        for pair in (group.get("PairList") or []) if isinstance(group, dict) else []:
            for key in ("First", "Second"):
                side = pair.get(key) if isinstance(pair, dict) else None
                if isinstance(side, dict) and side.get("ShapeID") == shape_id:
                    param = side.get("LengthParam")
                    if not isinstance(param, dict) or not all(isinstance(param.get(k), (int, float)) for k in ("fStart", "fEnd")):
                        raise BridgeError("precondition_failed", "A seam on this pattern has no numeric LengthParam", {"seam": group.get("Name")})
                    yield group.get("Name"), param, side.get("Direction") is not False


def covered(param, forward, total):
    """Arc-length intervals (mm) a seam side covers on a closed outline of length total."""
    a, b = param["fStart"] * total, param["fEnd"] * total
    if not forward:
        a, b = b, a
    return [(a, b)] if a <= b else [(a, total), (0.0, b)]


def fold_entry(entry, where):
    fold = entry.get("FoldData")
    if not isinstance(fold, dict) or not all(isinstance(fold.get(key), int) and not isinstance(fold.get(key), bool) for key in ("iAngle", "iStrength")):
        raise BridgeError("precondition_failed", "Unrecognized FoldData on the internal line; only integer {iAngle, iStrength} is evidenced", {"where": where})
    return fold


class Commands:
    # ---------------------------------------------------------------- darts
    def pattern_dart(self, command):
        index = self.index(command["pattern"])
        line = int(command["line"])
        t, width, depth = float(command.get("position", 0.5)), float(command["width_mm"]), float(command["depth_mm"])
        names = unique_names(self)
        name = names[index]
        require_no_graphics(self)
        lengths = native_line_lengths(self, index)
        remap = {}

        def edit(document):
            pattern = json_pattern(document, name)
            lines = pattern["ShapeInfo"]["LineList"]
            if not 0 <= line < len(lines):
                raise BridgeError("object_not_found", "Outline line does not exist", {"line": line, "line_count": len(lines)})
            if len(lengths) != len(lines):
                raise BridgeError("precondition_failed", "Native and JSON outline line counts differ", {"native": len(lengths), "json": len(lines)})
            target = lines[line]
            corners = target.get("PointList") or []
            if len(corners) != 2 or any(entry.get("PointType") != "Straight" for entry in corners):
                raise BridgeError("precondition_failed", "Darts are inserted into straight outline lines only (this line is curved)", {"line": line})
            line_id = target.get("ID")
            total, start = sum(lengths), sum(lengths[:line])
            end = start + lengths[line]
            sides = list(seam_sides(document, pattern.get("ID")))
            used = sorted({seam for seam, param, forward in sides
                           if any(a < end - SEAM_EPS_MM and b > start + SEAM_EPS_MM for a, b in covered(param, forward, total))})
            # Topstitches are line-relative; one that starts or ends on the line, or spans it, would run over the dart.
            order = [entry.get("ID") for entry in lines]
            for item in pattern.get("SegmentTopStitchList") or []:
                first, last = item.get("startLineUUID"), item.get("endLineUUID")
                if line_id in (first, last) or (first in order and last in order and first != last and (
                        order.index(first) < line < order.index(last) or order.index(last) < line < order.index(first))):
                    used.append("topstitch " + str(item.get("uuid")))
            if used:
                raise BridgeError("precondition_failed", "The line carries seams or topstitches; insert the dart before sewing it", {"line": line, "used_by": used})
            a, b = position(corners[0]), position(corners[1])
            length = math.dist(a, b)
            u = ((b[0] - a[0]) / length, (b[1] - a[1]) / length)
            centre = (a[0] + u[0] * t * length, a[1] + u[1] * t * length)
            p1 = (centre[0] - u[0] * width / 2, centre[1] - u[1] * width / 2)
            p2 = (centre[0] + u[0] * width / 2, centre[1] + u[1] * width / 2)
            if min(math.dist(a, p1), math.dist(p2, b)) < EDGE_MARGIN_MM or t * length - width / 2 < 0 or t * length + width / 2 > length:
                raise BridgeError("invalid_geometry", "The dart must lie on the line at least %g mm away from both corners" % EDGE_MARGIN_MM,
                                  {"line_length_mm": round(length, 3), "dart_from_mm": round(t * length - width / 2, 3), "dart_to_mm": round(t * length + width / 2, 3)})
            points = outline_points(self, pattern, name)
            normals = [(-u[1], u[0]), (u[1], -u[0])]
            inward = next((n for n in normals if point_in_polygon((centre[0] + n[0], centre[1] + n[1]), points)), None)
            if inward is None:
                raise BridgeError("invalid_geometry", "The inside of the pattern could not be determined at the dart position")
            apex = (centre[0] + inward[0] * depth, centre[1] + inward[1] * depth)
            clearance = boundary_distance(apex, points)
            if not point_in_polygon(apex, points) or clearance < INSIDE_CLEARANCE_MM:
                raise BridgeError("invalid_geometry", "The dart apex must lie inside the pattern at least %g mm from the outline" % INSIDE_CLEARANCE_MM,
                                  {"apex_mm": [round(apex[0], 3), round(apex[1], 3)], "distance_to_outline_mm": round(clearance, 3)})
            edges = [(points[i], points[(i + 1) % len(points)]) for i in range(len(points))]
            if any(crosses(p1, apex, *edge) or crosses(apex, p2, *edge) for edge in edges):
                raise BridgeError("invalid_geometry", "A dart leg would cross the pattern outline")
            new_id = id_source(self, document, "dart")
            ids = {"p1": new_id(), "apex": new_id(), "p2": new_id()}
            lines[line:line + 1] = [
                {**target, "PointList": [corners[0], point(ids["p1"], *p1)]},
                {"ID": new_id(), "PointList": [point(ids["p1"], *p1), point(ids["apex"], *apex)]},
                {"ID": new_id(), "PointList": [point(ids["apex"], *apex), point(ids["p2"], *p2)]},
                {"ID": new_id(), "PointList": [point(ids["p2"], *p2), corners[1]]}]
            # Positions after the line move by the added length; the line itself carries no seam (checked above).
            delta = math.dist(a, p1) + 2 * math.dist(p1, apex) + math.dist(p2, b) - lengths[line]
            remap.update(total_before_mm=total, total_after_mm=total + delta, sides=[])
            for seam, param, _ in sides:
                for key in ("fStart", "fEnd"):
                    arc = float(param[key]) * total
                    param[key] = (arc + delta if arc >= end - SEAM_EPS_MM else arc) / (total + delta)
                remap["sides"].append((seam, dict(param)))
            return {"loop": self.json_line_loop(lines), "points": {"p1": p1, "apex": apex, "p2": p2}, "line_length_mm": length,
                    "leg_length_mm": math.dist(p1, apex)}

        trip = self.pattern_json_roundtrip(command["recovery_path"], ".dart", edit, "dart")
        summary = trip["summary"]
        after = json_pattern(trip["after_document"], name) if isinstance(trip["after_document"], dict) else None
        if after is None or not self.same_loop(self.json_line_loop(after["ShapeInfo"]["LineList"]), summary["loop"]):
            raise self.roundtrip_failure(trip, "The dart outline was not read back from MD", {"pattern": name})
        # MD keeps the re-computed seam positions and the outline length the remap assumed.
        after_total = sum(native_line_lengths(self, index))
        after_sides = [dict(param) for _, param, _ in seam_sides(trip["after_document"], after.get("ID"))]
        written = [param for _, param in remap["sides"]]
        if abs(after_total - remap["total_after_mm"]) > 0.5 or len(after_sides) != len(written) or any(
                abs(x[k] - y[k]) > 1e-5 for x, y in zip(after_sides, written) for k in ("fStart", "fEnd")):
            raise self.roundtrip_failure(trip, "Seam positions on the pattern were not kept after the import", {
                "outline_mm": {"expected": round(remap["total_after_mm"], 3), "native": round(after_total, 3)}, "seam_sides": len(after_sides)})
        legs = (line + 1, line + 2)
        groups_before = self.api("pattern_api", "GetSeamlinePairGroupCount")
        # Leg 1 runs edge point -> apex, leg 2 apex -> edge point: sewing leg 2 reversed joins the edge points and the apex.
        ok = self.mutate("pattern_api", "AddSeamlinePairGroup", index, legs[0], index, legs[1], True, False)
        self.verify(ok is True and self.api("pattern_api", "GetSeamlinePairGroupCount") == groups_before + 1, "The dart legs were not sewn")
        lengths = [self.api("pattern_api", "GetLineLength", index, leg) for leg in legs]
        self.verify(all(isinstance(v, (int, float)) for v in lengths) and abs(lengths[0] - lengths[1]) <= 0.01 * max(lengths),
                    "Dart legs differ in length: " + repr(lengths))
        contour, checks, unverified = roundtrip_checks(self, trip)
        result = {"pattern": index, "name": name, "line": line, "dart_lines": list(legs), "seam_group_index": groups_before,
                  "points_mm": {key: [round(v[0], 3), round(v[1], 3)] for key, v in summary["points"].items()},
                  "leg_lengths_mm": lengths, "line_index_shift": "outline lines after %d moved up by 3" % line,
                  "recovery": trip["recovery"], "physics_restored": trip["physics_restored"], "base_lines": contour, "fabrics": trip["fabrics"],
                  "seam_positions": {"remapped_sides": len(written), "outline_mm_before": round(remap["total_before_mm"], 3), "outline_mm_after": round(after_total, 3)},
                  "side_effects": ["patterns re-placed at their arrangement points (3D drape reset); simulate again", "the document is unsaved"]}
        return result, self.verification("verified", ["recovery_archive_saved", "outline_json_readback", "seam_positions_remapped", "dart_legs_sewn",
                                                      "dart_leg_lengths_equal"] + checks,
                                         "native_readback", ["drape effect of the dart (simulate, md_fit_map)"] + unverified)

    # -------------------------------------------------------- pleat fold lines
    def pattern_pleats(self, command):
        index = self.index(command["pattern"])
        names = unique_names(self)
        name = names[index]
        require_no_graphics(self)
        vertical = command.get("orientation", "vertical") == "vertical"
        positions = [float(v) for v in command["positions_mm"]]
        if sorted(positions) != positions or len(set(positions)) != len(positions):
            raise BridgeError("invalid_arguments", "positions_mm must be strictly increasing")
        kind = command.get("type", "knife")
        if kind == "custom":
            if len(command.get("fold_angles_deg") or []) != len(positions):
                raise BridgeError("invalid_arguments", "type custom needs one fold_angles_deg value per position")
            angles = [int(v) for v in command["fold_angles_deg"]]
        else:
            if "fold_angles_deg" in command:
                raise BridgeError("invalid_arguments", "fold_angles_deg is only used with type custom")
            first, second = DEFAULT_FOLD[kind] if "fold_angle_deg" not in command else (int(command["fold_angle_deg"]), 360 - int(command["fold_angle_deg"]))
            angles = [first if n % 2 == 0 else second for n in range(len(positions))]
        strength = int(command.get("fold_strength", 10))

        def edit(document):
            pattern = json_pattern(document, name)
            points = outline_points(self, pattern, name)
            new_id = id_source(self, document, "pleats")
            created = []
            for n, (value, angle) in enumerate(zip(positions, angles)):
                origin, direction = ((value, 0.0), (0.0, 1.0)) if vertical else ((0.0, value), (1.0, 0.0))
                span = chord(points, origin, direction)
                if span is None or span[1] - span[0] <= 2 * FOLD_END_INSET_MM + 1.0:
                    raise BridgeError("invalid_geometry", "The fold line at %g mm does not cross the pattern" % value, {"position_mm": value})
                start, end = span[0] + FOLD_END_INSET_MM, span[1] - FOLD_END_INSET_MM
                p, q = (origin[0] + direction[0] * start, origin[1] + direction[1] * start), (origin[0] + direction[0] * end, origin[1] + direction[1] * end)
                shape_id = new_id()
                pattern.setdefault("InternalLineList", []).append({
                    "LineList": [{"ID": new_id(), "PointList": [point(new_id(), *p), point(new_id(), *q)]}],
                    "ID": shape_id, "ShapeType": 1, "IsClosed": False,
                    "FoldData": {"iAngle": angle, "iStrength": strength, "bRenderFolded": True}})
                created.append({"id": shape_id, "position_mm": value, "from_mm": [round(p[0], 3), round(p[1], 3)], "to_mm": [round(q[0], 3), round(q[1], 3)],
                                "fold_angle_deg": angle, "fold_strength": strength})
            return {"created": created}

        trip = self.pattern_json_roundtrip(command["recovery_path"], ".pleats", edit, "pleats")
        created = trip["summary"]["created"]
        after = json_pattern(trip["after_document"], name) if isinstance(trip["after_document"], dict) else None
        found = {entry.get("ID"): entry for entry in (after or {}).get("InternalLineList") or [] if isinstance(entry, dict)}
        mismatched = [item["id"] for item in created if (found.get(item["id"]) or {}).get("FoldData", {}).get("iAngle") != item["fold_angle_deg"]]
        if after is None or mismatched:
            raise self.roundtrip_failure(trip, "Fold lines were not read back with their fold data", {"missing_or_changed": mismatched})
        contour, checks, unverified = roundtrip_checks(self, trip)
        result = {"pattern": index, "name": name, "fold_lines": created, "type": kind, "recovery": trip["recovery"],
                  "physics_restored": trip["physics_restored"], "base_lines": contour, "fabrics": trip["fabrics"],
                  "note": "Fold angle 0..360, 180 = flat; knife pleats alternate the two angles, box pleats mirror them. Simulate to form the pleats.",
                  "side_effects": ["patterns re-placed at their arrangement points (3D drape reset)", "the document is unsaved"]}
        return result, self.verification("verified", ["recovery_archive_saved", "fold_lines_json_readback"] + checks, "native_readback",
                                         ["pleat shape after simulation (inspect with md_view_capture3d)"] + unverified)

    # ------------------------------------------------- fold of internal lines
    def internal_line_fold(self, command):
        index = self.index(command["pattern"])
        names = unique_names(self)
        name = names[index]
        require_no_graphics(self)
        selectors = command["lines"]
        values = {key: command[key] for key in ("fold_angle_deg", "fold_strength", "render_folded") if key in command}
        if not values:
            raise BridgeError("invalid_arguments", "Give fold_angle_deg, fold_strength or render_folded")

        def edit(document):
            pattern = json_pattern(document, name)
            shapes = [entry for entry in pattern.get("InternalLineList") or [] if isinstance(entry, dict) and entry.get("ShapeType") == 1]
            chosen = []
            for n, selector in enumerate(selectors):
                if "index" in selector:
                    if not 0 <= selector["index"] < len(shapes):
                        raise BridgeError("object_not_found", "Internal line index does not exist", {"index": selector["index"], "count": len(shapes)})
                    shape = shapes[selector["index"]]
                else:
                    target = (float(selector["near_mm"]["x"]), float(selector["near_mm"]["y"]))
                    ranked = sorted(((min(core.distance_point_segment(target, position(a), position(b))  # noqa: F821
                                          for line in shape.get("LineList") or [] for a, b in zip(line["PointList"], line["PointList"][1:])), k)
                                     for k, shape in enumerate(shapes)), key=lambda item: item[0])
                    if not ranked or ranked[0][0] > 5.0 or (len(ranked) > 1 and ranked[1][0] - ranked[0][0] < 1.0):
                        raise BridgeError("object_not_found", "No unambiguous internal line within 5 mm of near_mm", {"selector": n})
                    shape = shapes[ranked[0][1]]
                fold = fold_entry(shape, "lines[%d]" % n)
                before = dict(fold)
                if "fold_angle_deg" in values:
                    fold["iAngle"] = int(values["fold_angle_deg"])
                if "fold_strength" in values:
                    fold["iStrength"] = int(values["fold_strength"])
                if "render_folded" in values:
                    fold["bRenderFolded"] = bool(values["render_folded"])
                chosen.append({"id": shape.get("ID"), "json_index": shapes.index(shape), "before": before, "after": dict(fold)})
            return {"changed": chosen}

        trip = self.pattern_json_roundtrip(command["recovery_path"], ".folds", edit, "folds")
        changed = trip["summary"]["changed"]
        after = json_pattern(trip["after_document"], name) if isinstance(trip["after_document"], dict) else None
        found = {entry.get("ID"): entry.get("FoldData") for entry in (after or {}).get("InternalLineList") or [] if isinstance(entry, dict)}
        mismatched = [item["id"] for item in changed if {k: (found.get(item["id"]) or {}).get(k) for k in item["after"]} != item["after"]]
        if after is None or mismatched:
            raise self.roundtrip_failure(trip, "Fold data was not read back", {"missing_or_changed": mismatched})
        contour, checks, unverified = roundtrip_checks(self, trip)
        result = {"pattern": index, "name": name, "changed": changed, "recovery": trip["recovery"], "physics_restored": trip["physics_restored"],
                  "base_lines": contour, "fabrics": trip["fabrics"], "side_effects": ["patterns re-placed at their arrangement points (3D drape reset)", "the document is unsaved"]}
        return result, self.verification("verified", ["recovery_archive_saved", "fold_data_json_readback"] + checks, "native_readback",
                                         ["fold effect after simulation"] + unverified)


HANDLERS = {"pattern.dart": "pattern_dart", "pattern.pleats": "pattern_pleats", "internal_line.fold": "internal_line_fold"}
