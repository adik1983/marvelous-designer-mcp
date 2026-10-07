"""Pattern review (MD 2026.1.219): view refresh, read-only seam check and a numbered 2D pattern diagram.

view.refresh: Refresh3DWindow and UpdatePropertyWindow are real implementations in 2026.1.219 (static slot analysis,
research/binary-slots-2026.1.219). Their bodies (libCloScene) call only GUIModuleHandler::GetView3DBase() and the
property window; no bound Python call reaches the 2D pattern window's update, so MD offers no 2D refresh.

sewing.check / pattern.diagram data (MD has no native getter for the lines a seam joins):
- ExportPatternJSON into runtime/staging (deleted after parsing): seam pairs, shape and line ids, curve points and
  internal lines. Geometry and seams stay; the first export after a project load rewrites the native pattern UUIDs
  (reported as a side effect, see pr_export_side_effects).
- GetPatternLineInfo: the native outline line indices that md_sewing_create/_segment, md_pattern_edge_set and
  md_pattern_edit take, with MD's own arc lengths. Its "mid"/boundingBox ignore curves (live 2026-10-07), so curve
  shapes come from the JSON points.
- GetPatternInputInformation: inner shapes with the child index the segment tools take.
Live MD 2026.1.219 (2026-10-07): a seam side's LengthParam fStart/fEnd are fractions of the whole outline arc length
from the start of the first JSON outline line; matching runs from fStart to fEnd (Direction false = reverse order).
Spline outline points (pattern.create kind "spline") form a natural cubic spline through the points; the drawn shape
is accepted only when its length matches MD's line length.

Module globals of bridge/dispatcher.py arrive as `core`.
"""
from __future__ import annotations

import math
import struct
import unicodedata
import zlib

HANDLERS = {"view.refresh": "pr_view_refresh", "sewing.check": "pr_sewing_check", "pattern.diagram": "pr_pattern_diagram"}

P = "pattern_api"
U = "utility_api"
VIEW_TARGETS = (("3d_window", "Refresh3DWindow"), ("property_window", "UpdatePropertyWindow"))
NO_2D_REFRESH = ("MD 2026.1.219 binds no Python call that repaints the 2D pattern window (static analysis of the bound "
                 "UtilityAPI/PatternAPI bodies); use md_pattern_diagram for a 2D picture drawn from MD's data")
UNIT_MM = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "inch": 25.4, "in": 25.4}
MATCH_TOL_MM = 0.5
CHECK_DEFAULTS = {"length_tolerance_mm": 2.0, "length_tolerance_ratio": 0.01, "length_error_ratio": 0.1,
                  "min_open_mm": 1.0, "overlap_tolerance_mm": 1.0, "max_findings": 200}
SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}
LIMITS = [
    "2D seam topology and flat arc lengths only: no drape, fit, simulation, collision or layer-order check",
    "twist rule: matched traversals must keep the two pieces' interiors on opposite sides (pieces shown outside-up in 2D, "
    "as MD shows them); intended reversed pieces cannot be told apart, groups MD marks bIsTurned are not judged",
    "length mismatch can be intended ease (sleeve cap, gathers); tolerances are configurable",
    "open edges are often intended (hems, necklines, openings) and are reported as info",
    "seams on inner lines are checked for length and overlap, not for twist (fabric lies on both sides of an inner line)",
    "seam allowance, notches, fold angle/strength, elastic, topstitches, buttons, zippers and trims are not checked",
    "relies on ExportPatternJSON (MD validates nothing, the format is undocumented); JSON and native data are cross-checked",
]


# ---------------------------------------------------------------------------
# Geometry (pure functions; extension mixins share one class namespace)
# ---------------------------------------------------------------------------
def xy(value):
    return (float(value["x"]), float(value["y"]))


def path_length(points):
    return sum(math.dist(points[k], points[k + 1]) for k in range(len(points) - 1))


def signed_area(points):
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1])) / 2.0


def natural_spline(points, chord=False, per_span=16):
    """Samples of the natural cubic spline through `points` (uniform or chord-length parameter)."""
    n = len(points) - 1
    if n < 2:
        return list(points)
    t = [0.0]
    for k in range(n):
        t.append(t[-1] + (math.dist(points[k], points[k + 1]) if chord else 1.0))
    h = [t[k + 1] - t[k] for k in range(n)]
    if min(h) <= 1e-9:
        return list(points)
    curves = []
    for axis in (0, 1):
        y = [p[axis] for p in points]
        # Thomas algorithm for M_1..M_{n-1}; natural ends M_0 = M_n = 0.
        a = [h[k - 1] for k in range(1, n)]
        b = [2.0 * (h[k - 1] + h[k]) for k in range(1, n)]
        c = [h[k] for k in range(1, n)]
        d = [6.0 * ((y[k + 1] - y[k]) / h[k] - (y[k] - y[k - 1]) / h[k - 1]) for k in range(1, n)]
        for k in range(1, n - 1):
            w = a[k] / b[k - 1]
            b[k] -= w * c[k - 1]
            d[k] -= w * d[k - 1]
        m = [0.0] * (n - 1)
        m[-1] = d[-1] / b[-1]
        for k in range(n - 3, -1, -1):
            m[k] = (d[k] - c[k] * m[k + 1]) / b[k]
        curves.append((y, [0.0] + m + [0.0]))
    samples = [points[0]]
    for k in range(n):
        for s in range(1, per_span + 1):
            u = t[k] + h[k] * s / per_span
            value = []
            for y, m in curves:
                left, right = t[k + 1] - u, u - t[k]
                value.append(m[k] * left ** 3 / (6 * h[k]) + m[k + 1] * right ** 3 / (6 * h[k])
                             + (y[k] / h[k] - m[k] * h[k] / 6) * left + (y[k + 1] / h[k] - m[k + 1] * h[k] / 6) * right)
            samples.append((value[0], value[1]))
    return samples


def line_shape(points, native_length):
    """Drawing samples for one line. Curves: the candidate whose length matches MD's line length."""
    if len(points) <= 2:
        return list(points), "straight", True
    candidates = [("natural_spline_uniform", natural_spline(points)), ("natural_spline_chord", natural_spline(points, chord=True)),
                  ("polyline_through_points", list(points))]
    if not isinstance(native_length, (int, float)) or native_length <= 0:
        return candidates[0][1], candidates[0][0] + "_length_unchecked", False
    basis, samples = min(candidates, key=lambda item: abs(path_length(item[1]) - native_length))
    return samples, basis, abs(path_length(samples) - native_length) <= max(0.5, 0.005 * native_length)


def point_along(samples, fraction):
    """Point and unit tangent at an arc-length fraction of a sampled line."""
    total = path_length(samples)
    target, walked = max(0.0, min(1.0, fraction)) * total, 0.0
    for k in range(len(samples) - 1):
        a, b = samples[k], samples[k + 1]
        step = math.dist(a, b)
        if step > 0 and (walked + step >= target or k == len(samples) - 2):
            u = min(1.0, max(0.0, (target - walked) / step))
            return (a[0] + u * (b[0] - a[0]), a[1] + u * (b[1] - a[1])), ((b[0] - a[0]) / step, (b[1] - a[1]) / step)
        walked += step
    return samples[0], (1.0, 0.0)


def sub_samples(samples, f0, f1):
    """Part of a sampled line between two arc-length fractions (f0 < f1)."""
    total = path_length(samples)
    if total <= 0:
        return [samples[0], samples[-1]]
    start, end = point_along(samples, f0)[0], point_along(samples, f1)[0]
    out, walked = [start], 0.0
    for k in range(len(samples) - 1):
        walked += math.dist(samples[k], samples[k + 1])
        if f0 * total < walked < f1 * total:
            out.append(samples[k + 1])
    out.append(end)
    return out


def point_in_polygon(point, polygon):
    inside, j = False, len(polygon) - 1
    for i in range(len(polygon)):
        (xi, yi), (xj, yj) = polygon[i], polygon[j]
        if (yi > point[1]) != (yj > point[1]) and point[0] < (xj - xi) * (point[1] - yi) / ((yj - yi) or 1e-12) + xi:
            inside = not inside
        j = i
    return inside


# ---------------------------------------------------------------------------
# Scene model: native lines/children + exported pattern JSON (pure)
# ---------------------------------------------------------------------------
def native_outline(info):
    lines = info.get("lines") if isinstance(info, dict) and info.get("status") == "success" else None
    if not isinstance(lines, list):
        return None
    rows = []
    for line in lines:
        try:
            rows.append({"index": int(line["lineIndex"]), "start": xy(line["start"]), "end": xy(line["end"]), "length": float(line["length"])})
        except (KeyError, TypeError, ValueError):
            return None
    return sorted(rows, key=lambda row: row["index"])


def native_children(info):
    """Child shapes listed by GetPatternInputInformation (child index = md_sewing_create_segment child_a/child_b).

    All are kept and matched to the JSON internal lines by geometry: live MD 2026.1.219 lists a fresh API pattern's
    outline copy as child 0 ("Base Line") and its first inner shape as child 2, but after a project reload the inner
    shapes come first (jacket fixture: tack line 0, pocket shape 1, outline copy 2)."""
    records = info.get("Pattern InputInformation") if isinstance(info, dict) else None
    children = records[0].get("Children Information") if isinstance(records, list) and len(records) == 1 and isinstance(records[0], dict) else None
    rows = []
    for child in children if isinstance(children, list) else []:
        if not isinstance(child, dict) or "Shape index" not in child:
            continue
        try:
            points = [(float(p["Point positionX"]), float(p["Point positionY"])) for p in child.get("PointList", []) if "Point index" in p]
            lengths = [float(line["Line length"]) for line in child.get("LineList", []) if "Line index" in line]
            rows.append({"child": int(child["Shape index"]), "type": child.get("Shape type"), "points": points, "line_lengths": lengths})
        except (KeyError, TypeError, ValueError):
            continue
    return rows


def json_lines(lines, factor):
    rows = []
    for line in lines if isinstance(lines, list) else []:
        points = [(float(p["Position"]["x"]) * factor, float(p["Position"]["y"]) * factor) for p in line.get("PointList", [])
                  if isinstance(p, dict) and isinstance(p.get("Position"), dict)]
        if len(points) >= 2:
            rows.append({"id": line.get("ID"), "points": points})
    return rows


def close(a, b, tol=MATCH_TOL_MM):
    return math.dist(a, b) <= tol


def match_outline(json_rows, native_rows):
    """JSON line position -> native line index by endpoints; identity, rotation, then greedy. None when unmatched."""
    n = len(native_rows)
    if n == 0 or len(json_rows) != n:
        return None

    def fits(k, j):
        return close(json_rows[k]["points"][0], native_rows[j]["start"]) and close(json_rows[k]["points"][-1], native_rows[j]["end"])
    for shift in range(n):
        if all(fits(k, (k + shift) % n) for k in range(n)):
            return [native_rows[(k + shift) % n]["index"] for k in range(n)]
    used, mapping = set(), []
    for k in range(n):
        found = [j for j in range(n) if j not in used and fits(k, j)]
        if len(found) != 1:
            return None
        used.add(found[0])
        mapping.append(native_rows[found[0]]["index"])
    return mapping


def corner_chain(rows, closed):
    chain = [row["points"][0] for row in rows]
    if not closed and rows:
        chain.append(rows[-1]["points"][-1])
    return chain


def same_chain(a, b, closed):
    if len(a) != len(b) or not a:
        return False
    options = [b, list(reversed(b))]
    shifts = range(len(b)) if closed else (0,)
    return any(all(close(p, q[(k + s) % len(q)]) for k, p in enumerate(a)) for q in options for s in shifts)


def build_model(native, document):
    """Join native line/child data with the exported pattern JSON. Returns the model; problems are listed, not raised."""
    problems = []
    unit = str(document.get("Unit", "mm")).lower()
    if unit not in UNIT_MM:
        raise core.BridgeError("precondition_failed", "Pattern JSON uses an unknown unit", {"unit": document.get("Unit")})
    factor = UNIT_MM[unit]
    json_patterns = [p for p in document.get("PatternList") or [] if isinstance(p, dict)]
    pieces = []
    for item in native:
        piece = {"index": item["index"], "name": item["name"], "json_id": None, "lines": [], "inner": [], "matched": False}
        pieces.append(piece)
        if item["outline"] is None:
            problems.append({"pattern": item["index"], "problem": "GetPatternLineInfo has no line coordinates"})
    used = set()
    for piece, item in zip(pieces, native):
        if item["outline"] is None:
            continue
        order = [item["index"]] if item["index"] < len(json_patterns) else []
        order += [k for k, p in enumerate(json_patterns) if p.get("Name") == item["name"] and k not in order]
        order += [k for k in range(len(json_patterns)) if k not in order]
        for k in order:
            if k in used:
                continue
            rows = json_lines((json_patterns[k].get("ShapeInfo") or {}).get("LineList"), factor)
            mapping = match_outline(rows, item["outline"])
            if mapping is None:
                continue
            used.add(k)
            by_index = {row["index"]: row for row in item["outline"]}
            piece.update(json_id=json_patterns[k].get("ID"), json_position=k, matched=True,
                         json_name_matches=json_patterns[k].get("Name") == item["name"])
            walked = 0.0
            for row, native_index in zip(rows, mapping):
                length = by_index[native_index]["length"]
                samples, basis, ok = line_shape(row["points"], length)
                piece["lines"].append({"index": native_index, "json_id": row["id"], "length": length, "start_mm": walked,
                                       "samples": samples, "shape": basis, "shape_matches_length": ok, "curved": len(row["points"]) > 2})
                walked += length
            piece["perimeter"] = walked
            polygon = [point for line in piece["lines"] for point in line["samples"][:-1]]
            piece["polygon"] = polygon
            area = signed_area(polygon)
            piece["winding"] = 1 if area > 1e-6 else -1 if area < -1e-6 else 0
            outline_chain = corner_chain(rows, True)
            children = list(item["children"])
            for entry in json_patterns[k].get("InternalLineList") or []:
                if not isinstance(entry, dict):
                    continue
                inner_rows = json_lines(entry.get("LineList"), factor)
                if not inner_rows:
                    continue
                closed = bool(entry.get("IsClosed"))
                chain = corner_chain(inner_rows, closed)
                child = next((c for c in children if same_chain(chain, c["points"], closed)), None) or next(
                    (c for c in children if len(c["line_lengths"]) == len(inner_rows) and c["points"]
                     and close(chain[0], c["points"][0]) and close(inner_rows[-1]["points"][-1], c["points"][-1 if not closed else 0])), None)
                if child is not None:
                    children.remove(child)
                lengths = child["line_lengths"] if child is not None and len(child["line_lengths"]) == len(inner_rows) else None
                inner_lines = []
                for n, row in enumerate(inner_rows):
                    length = lengths[n] if lengths else None
                    samples, basis, ok = line_shape(row["points"], length)
                    inner_lines.append({"index": n, "json_id": row["id"], "length": length if lengths else path_length(samples),
                                        "samples": samples, "shape": basis, "shape_matches_length": ok and lengths is not None})
                piece["inner"].append({"child": child["child"] if child else None, "json_id": entry.get("ID"), "closed": closed,
                                       "shape_type": entry.get("ShapeType"), "lines": inner_lines,
                                       "total": sum(line["length"] for line in inner_lines),
                                       "outline_duplicate": closed and same_chain(chain, outline_chain, True),
                                       "length_basis": "native" if lengths else "json_samples"})
            break
        if not piece["matched"]:
            problems.append({"pattern": item["index"], "problem": "no exported pattern matches this piece's outline lines"})
    return {"pieces": pieces, "unit": unit, "problems": problems, "json_pattern_count": len(json_patterns),
            "groups_json": [g for g in document.get("SeamLinePairGroupList") or [] if isinstance(g, dict)]}


# ---------------------------------------------------------------------------
# Seam analysis (pure)
# ---------------------------------------------------------------------------
def ref(piece):
    return {"index": piece["index"], "name": piece["name"]}


def intervals(start, length, period):
    """[start, start+length] on a closed loop of `period` as non-wrapping pieces."""
    start %= period
    if length >= period - 1e-6:
        return [(0.0, period)]
    end = start + length
    return [(start, end)] if end <= period + 1e-9 else [(start, period), (0.0, end - period)]


def overlap(a, b):
    return sum(max(0.0, min(x1, y1) - max(x0, y0)) for x0, x1 in a for y0, y1 in b)


def line_ranges(lines, spans, min_mm=0.05):
    """Spans (outline mm) per line. Stretches below min_mm are float noise: MD stores fractions as float32
    (live: 0.16666667 of a 1200 mm outline reaches 4e-6 mm into the next line)."""
    out = []
    for line in lines:
        lo, hi = line["start_mm"], line["start_mm"] + line["length"]
        for a, b in spans:
            x0, x1 = max(lo, a), min(hi, b)
            if x1 - x0 > min_mm:
                out.append({"line": line["index"], "from_mm": round(x0 - lo, 2), "to_mm": round(x1 - lo, 2), "length_mm": round(x1 - x0, 2),
                            "whole_line": x0 - lo <= 0.05 and hi - x1 <= 0.05})
    return out


def resolve_side(model, side):
    """One seam side -> where it lies and what it covers (outline fractions, live-verified semantics)."""
    shape_id, line_id = side.get("ShapeID"), side.get("LineID")
    try:
        f0, f1 = float(side["LengthParam"]["fStart"]), float(side["LengthParam"]["fEnd"])
    except (KeyError, TypeError, ValueError):
        return {"resolved": False, "reason": "LengthParam missing", "shape_id": shape_id, "line_id": line_id}
    forward = side.get("Direction") is not False
    for piece in model["pieces"]:
        if not piece["matched"]:
            continue
        if piece["json_id"] == shape_id:
            on, lines, period, child = "outline", piece["lines"], piece["perimeter"], None
        else:
            inner = next((entry for entry in piece["inner"] if entry["json_id"] == shape_id), None)
            if inner is None:
                continue
            walked = 0.0
            for line in inner["lines"]:
                line["start_mm"] = walked
                walked += line["length"]
            on, lines, period, child = "inner_line", inner["lines"], inner["total"], inner["child"]
        raw = (f1 - f0) if forward else (f0 - f1)
        if raw < -1e-9:
            raw += 1.0
        length = raw * period
        first = f0 * period if forward else f1 * period
        spans = intervals(first, length, period) if length > 0 and period > 0 else []
        ranges = line_ranges(lines, spans)
        named = next((line for line in lines if line["json_id"] == line_id), None)
        start = f0 * period
        # The named line holds the side's first matched point (fStart); 0 and the perimeter are the same point.
        consistent = named is not None and any(named["start_mm"] - 0.5 <= start + shift <= named["start_mm"] + named["length"] + 0.5
                                               for shift in (-period, 0.0, period))
        return {"resolved": True, "piece": piece, "on": on, "child": child, "inner": None if on == "outline" else shape_id,
                "forward": forward, "f0": f0, "f1": f1, "length": length, "spans": spans, "period": period, "ranges": ranges,
                "lines": sorted({row["line"] for row in ranges}), "line_id_consistent": consistent, "start_mm": start}
    return {"resolved": False, "reason": "ShapeID matches no exported pattern or inner line", "shape_id": shape_id, "line_id": line_id}


def side_record(side):
    if not side["resolved"]:
        return {"resolved": False, "reason": side["reason"], "shape_id": side.get("shape_id"), "line_id": side.get("line_id")}
    return {"pattern": ref(side["piece"]), "on": side["on"], "child": side["child"], "inner_line_id": side["inner"],
            "lines": side["lines"], "line_ranges": side["ranges"],
            "length_mm": round(side["length"], 2), "direction": "forward" if side["forward"] else "reverse",
            "fraction_start": side["f0"], "fraction_end": side["f1"], "line_id_consistent": side["line_id_consistent"]}


def interior_left(side):
    """Whether the piece interior lies left of the matched traversal (Y-up frame); None when not assessable."""
    if side["on"] != "outline" or not side["piece"].get("winding"):
        return None
    return (1 if side["forward"] else -1) * side["piece"]["winding"] > 0


def analyze(model, native_groups, options):
    """Seam findings + per-group and per-piece records. native_groups: {"names": [...], "membership": {index: [groups]}}."""
    opts = dict(CHECK_DEFAULTS, **{k: v for k, v in options.items() if k in CHECK_DEFAULTS})
    findings, groups, sides_by_piece = [], [], {}
    names = list(native_groups["names"])

    def add(kind, severity, message, **fields):
        findings.append({"type": kind, "severity": severity, "message": message, **fields})
    for problem in model["problems"]:
        add("model_mismatch", "error", "Native pattern data and exported JSON disagree: " + problem["problem"],
            patterns=[ref(model["pieces"][problem["pattern"]])])
    for position, group in enumerate(model["groups_json"]):
        name = group.get("Name")
        native_index = position if position < len(names) and names[position] == name else (names.index(name) if names.count(name) == 1 else None)
        info = {"index": native_index, "name": name}
        record = {"index": native_index, "name": name, "json_position": position, "turned": group.get("bIsTurned"),
                  "fold": group.get("FoldData"), "pairs": []}
        groups.append(record)
        if native_index is None:
            add("seam_data_mismatch", "error", "Exported seam group has no native group with this name", seam_group=info)
        for pair_number, pair in enumerate(group.get("PairList") or []):
            sides = [resolve_side(model, pair.get(key) or {}) for key in ("First", "Second")]
            row = {"pair": pair_number, "sides": [side_record(side) for side in sides]}
            record["pairs"].append(row)
            unresolved = [side for side in sides if not side["resolved"]]
            if unresolved:
                add("unresolved_seam_reference", "error", "Seam side refers to a shape or line that is not in the scene", seam_group=info,
                    pair=pair_number, measurements={"unresolved": [side_record(side) for side in unresolved]})
                continue
            patterns = [ref(side["piece"]) for side in sides]
            where = [{"pattern": side["piece"]["index"], "child": side["child"], "lines": side["lines"]} for side in sides]
            for side in sides:
                sides_by_piece.setdefault((side["piece"]["index"], side["on"], side["inner"]), []).append((info, pair_number, side))
                if side["length"] <= 0.01:
                    add("zero_length_seam", "error", "Seam side has no length", seam_group=info, pair=pair_number, patterns=[ref(side["piece"])])
                if not side["line_id_consistent"]:
                    # The fraction reading (live-verified) puts the side's start outside the line MD names: do not trust this side.
                    add("seam_data_mismatch", "error", "Seam side's LineID does not hold its start fraction", seam_group=info, pair=pair_number,
                        patterns=[ref(side["piece"])], measurements={"side": side_record(side)})
            a, b = sides[0]["length"], sides[1]["length"]
            diff, longer = abs(a - b), max(a, b)
            ratio = diff / longer if longer > 0 else 0.0
            row.update(length_difference_mm=round(diff, 2), length_ratio=round(ratio, 4))
            if diff > max(opts["length_tolerance_mm"], opts["length_tolerance_ratio"] * longer):
                severity = "error" if ratio >= opts["length_error_ratio"] else "warning"
                add("length_mismatch", severity, "Sewn lengths differ by %.1f mm (%.1f %%)" % (diff, 100 * ratio), seam_group=info, pair=pair_number,
                    patterns=patterns, lines=where, measurements={"length_a_mm": round(a, 2), "length_b_mm": round(b, 2),
                                                                   "difference_mm": round(diff, 2), "ratio": round(ratio, 4)})
            sides_left = [interior_left(side) for side in sides]
            if None in sides_left:
                row["orientation"] = "not_assessable_inner_line" if any(side["on"] != "outline" for side in sides) else "not_assessable_degenerate_outline"
            elif group.get("bIsTurned") is True:
                row["orientation"] = "not_assessed_turned_group"
            else:
                row["orientation"] = "twisted" if sides_left[0] == sides_left[1] else "consistent"
                if row["orientation"] == "twisted":
                    add("twisted_seam", "error", "Matched traversals keep both piece interiors on the same side (seam is turned over); reverse one side's direction",
                        seam_group=info, pair=pair_number, patterns=patterns, lines=where,
                        measurements={"directions": [side_record(side)["direction"] for side in sides],
                                      "interior_left_of_traversal": sides_left})
    membership_json = {}
    for record in groups:
        for row in record["pairs"]:
            for side in row["sides"]:
                if "pattern" in side and record["index"] is not None:
                    membership_json.setdefault(side["pattern"]["index"], set()).add(record["index"])
    mismatched = [piece["index"] for piece in model["pieces"]
                  if set(native_groups["membership"].get(piece["index"], [])) != membership_json.get(piece["index"], set())]
    if len(model["groups_json"]) != len(names):
        add("seam_data_mismatch", "error", "Native seam group count differs from the exported JSON",
            measurements={"native": len(names), "json": len(model["groups_json"])})
    for index in mismatched:
        add("seam_data_mismatch", "error", "Native seam membership of this piece differs from the exported JSON", patterns=[ref(model["pieces"][index])],
            measurements={"native": sorted(native_groups["membership"].get(index, [])), "json": sorted(membership_json.get(index, set()))})
    pieces = []
    for piece in model["pieces"]:
        record = {"index": piece["index"], "name": piece["name"], "seam_groups": sorted(native_groups["membership"].get(piece["index"], []))}
        pieces.append(record)
        if not piece["matched"]:
            continue
        own = sides_by_piece.get((piece["index"], "outline", None), [])
        covered = [span for _, _, side in own for span in side["spans"]]
        merged = []
        for a, b in sorted(covered):
            if merged and a <= merged[-1][1] + 1e-6:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        gaps, cursor = [], 0.0
        for a, b in merged:
            if a - cursor > opts["min_open_mm"]:
                gaps.append((cursor, a))
            cursor = max(cursor, b)
        if piece["perimeter"] - cursor > opts["min_open_mm"]:
            gaps.append((cursor, piece["perimeter"]))
        open_ranges = line_ranges(piece["lines"], gaps)
        sewn = sum(b - a for a, b in merged)
        inner_sides = sum(len(v) for (index, on, _), v in sides_by_piece.items() if index == piece["index"] and on == "inner_line")
        record.update(perimeter_mm=round(piece["perimeter"], 2), sewn_outline_mm=round(sewn, 2), open_outline_mm=round(piece["perimeter"] - sewn, 2),
                      open_edges=open_ranges, seam_sides_on_outline=len(own), seam_sides_on_inner_lines=inner_sides,
                      lines=[{"index": line["index"], "length_mm": round(line["length"], 2), "curved": line["curved"], "shape": line["shape"],
                              "shape_matches_length": line["shape_matches_length"]} for line in piece["lines"]],
                      inner_lines=[{"child": entry["child"], "closed": entry["closed"], "line_count": len(entry["lines"]),
                                    "length_mm": round(entry["total"], 2), "outline_duplicate": entry["outline_duplicate"]} for entry in piece["inner"]])
        if not own and not inner_sides and not native_groups["membership"].get(piece["index"]):
            add("orphan_pattern", "warning", "Piece is not sewn to anything", patterns=[ref(piece)])
        elif open_ranges:
            add("open_edge", "info", "%.1f mm of the outline is not sewn" % (piece["perimeter"] - sewn), patterns=[ref(piece)],
                lines=[{"pattern": piece["index"], "child": None, "lines": sorted({row["line"] for row in open_ranges})}],
                measurements={"open_ranges": open_ranges, "open_mm": round(piece["perimeter"] - sewn, 2), "perimeter_mm": round(piece["perimeter"], 2)})
    for (index, on, inner), entries in sorted(sides_by_piece.items(), key=lambda item: (item[0][0], item[0][1], str(item[0][2]))):
        for i in range(len(entries)):
            for j in range(i + 1, len(entries)):
                (g1, p1, s1), (g2, p2, s2) = entries[i], entries[j]
                shared = overlap(s1["spans"], s2["spans"])
                if shared <= opts["overlap_tolerance_mm"]:
                    continue
                spans = [(max(a0, b0), min(a1, b1)) for a0, a1 in s1["spans"] for b0, b1 in s2["spans"] if min(a1, b1) > max(a0, b0)]
                piece = s1["piece"]
                lines = s1["piece"]["lines"] if on == "outline" else next(e for e in piece["inner"] if e["json_id"] == inner)["lines"]
                add("multiply_sewn_edge", "warning", "%.1f mm of this %s carry two seams" % (shared, "edge" if on == "outline" else "inner line"),
                    patterns=[ref(piece)], seam_groups=[dict(g1, pair=p1), dict(g2, pair=p2)],
                    lines=[{"pattern": index, "child": s1["child"], "lines": sorted({row["line"] for row in line_ranges(lines, spans)})}],
                    measurements={"overlap_mm": round(shared, 2), "ranges": line_ranges(lines, spans)})
    findings.sort(key=lambda item: (SEVERITY_ORDER[item["severity"]], item["type"]))
    for number, finding in enumerate(findings, 1):
        finding["id"] = "F%d" % number
    return {"findings": findings, "seam_groups": groups, "patterns": pieces, "options": opts}


def summarize(analysis, scope=None):
    findings = analysis["findings"]
    if scope is not None:
        def touches(finding):
            listed = [p["index"] for p in finding.get("patterns", [])] + [row["pattern"] for row in finding.get("lines", [])]
            return not listed or any(i in scope for i in listed)
        findings = [finding for finding in findings if touches(finding)]
    by_severity, by_type = {"error": 0, "warning": 0, "info": 0}, {}
    for finding in findings:
        by_severity[finding["severity"]] += 1
        by_type[finding["type"]] = by_type.get(finding["type"], 0) + 1
    return findings, {"findings_by_severity": by_severity, "findings_by_type": by_type,
                      "status": "errors_found" if by_severity["error"] else "warnings_found" if by_severity["warning"] else "no_errors_or_warnings"}


# ---------------------------------------------------------------------------
# Drawing: one display list, two backends (SVG text and an own anti-aliased PNG raster)
# ---------------------------------------------------------------------------
GROUP_COLORS = ((0, 114, 178), (0, 158, 115), (142, 68, 173), (86, 180, 233), (23, 190, 207), (140, 86, 75),
                (127, 127, 0), (204, 121, 167), (31, 58, 147), (46, 125, 50), (94, 60, 153), (0, 128, 128))
INK, GREY, WHITE = (25, 25, 25), (120, 120, 120), (255, 255, 255)
RED, ORANGE, MAGENTA = (210, 30, 30), (230, 120, 0), (200, 0, 160)
PIECE_FILL, ORPHAN_FILL = (243, 246, 250), (252, 232, 232)

# Stroke font (own design): glyph cell x 0..4, y 0..6 (cap height), y up; "|" separates polylines.
_FONT_SRC = {
    "0": "1,0 0,1 0,5 1,6 3,6 4,5 4,1 3,0 1,0|0.7,1.3 3.3,4.7", "1": "1,5 2,6 2,0|1,0 3,0", "2": "0,5 1,6 3,6 4,5 4,4 0,0 4,0",
    "3": "0,5 1,6 3,6 4,5 4,4 3,3 1.5,3|3,3 4,2 4,1 3,0 1,0 0,1", "4": "3,0 3,6 0,2 4,2",
    "5": "4,6 0,6 0,3.5 3,3.5 4,2.5 4,1 3,0 1,0 0,1", "6": "3.5,6 2,6 0,4 0,1 1,0 3,0 4,1 4,2.5 3,3.5 1,3.5 0,2.5",
    "7": "0,6 4,6 1.5,0", "8": "1,3 0,4 0,5 1,6 3,6 4,5 4,4 3,3 1,3 0,2 0,1 1,0 3,0 4,1 4,2 3,3",
    "9": "0.5,0 2,0 4,2 4,5 3,6 1,6 0,5 0,3.5 1,2.5 3,2.5 4,3.5",
    "A": "0,0 0,4 2,6 4,4 4,0|0,2.5 4,2.5", "B": "0,0 0,6 3,6 4,5 4,4 3,3 0,3|3,3 4,2 4,1 3,0 0,0", "C": "4,5 3,6 1,6 0,5 0,1 1,0 3,0 4,1",
    "D": "0,0 0,6 2.5,6 4,4.5 4,1.5 2.5,0 0,0", "E": "4,6 0,6 0,0 4,0|0,3 3,3", "F": "4,6 0,6 0,0|0,3 3,3",
    "G": "4,5 3,6 1,6 0,5 0,1 1,0 3,0 4,1 4,3 2.2,3", "H": "0,0 0,6|4,0 4,6|0,3 4,3", "I": "1,6 3,6|2,6 2,0|1,0 3,0",
    "J": "1.5,6 4,6|3,6 3,1 2,0 1,0 0,1", "K": "0,0 0,6|4,6 0,2|1.3,3.3 4,0", "L": "0,6 0,0 4,0", "M": "0,0 0,6 2,3 4,6 4,0",
    "N": "0,0 0,6 4,0 4,6", "O": "1,0 0,1 0,5 1,6 3,6 4,5 4,1 3,0 1,0", "P": "0,0 0,6 3,6 4,5 4,4 3,3 0,3",
    "Q": "1,0 0,1 0,5 1,6 3,6 4,5 4,1 3,0 1,0|2.5,1.5 4,-0.5", "R": "0,0 0,6 3,6 4,5 4,4 3,3 0,3|2,3 4,0",
    "S": "4,5 3,6 1,6 0,5 0,4 1,3 3,3 4,2 4,1 3,0 1,0 0,1", "T": "0,6 4,6|2,6 2,0", "U": "0,6 0,1 1,0 3,0 4,1 4,6",
    "V": "0,6 2,0 4,6", "W": "0,6 1,0 2,4 3,0 4,6", "X": "0,0 4,6|0,6 4,0", "Y": "0,6 2,3 4,6|2,3 2,0", "Z": "0,6 4,6 0,0 4,0",
    " ": "", ".": "1.8,0 2.2,0", ",": "2.3,0.6 1.6,-1", "-": "0.8,3 3.2,3", "_": "0,-0.8 4,-0.8", ":": "1.8,1 2.2,1|1.8,4.5 2.2,4.5",
    ";": "1.8,4.5 2.2,4.5|2.3,0.6 1.6,-1", "/": "0.5,0 3.5,6", "(": "3,6.5 1.5,5 1.5,1 3,-0.5", ")": "1,6.5 2.5,5 2.5,1 1,-0.5",
    "[": "3,6.5 1.5,6.5 1.5,-0.5 3,-0.5", "]": "1,6.5 2.5,6.5 2.5,-0.5 1,-0.5", "#": "1.3,0.5 1.7,5.5|2.7,0.5 3.1,5.5|0.3,2 4,2|0.2,4 3.9,4",
    "!": "2,6 2,2|1.8,0 2.2,0", "?": "0,5 1,6 3,6 4,5 4,4 2,2.5 2,1.8|1.8,0 2.2,0",
    "%": "0,0 4,6|0.4,5 1,5.6 1.6,5 1,4.4 0.4,5|2.4,1 3,1.6 3.6,1 3,0.4 2.4,1", "+": "0.5,3 3.5,3|2,1.5 2,4.5", "=": "0.5,2 3.5,2|0.5,4 3.5,4",
    "<": "3.5,5 0.5,3 3.5,1", ">": "0.5,5 3.5,3 0.5,1", "'": "2,6 2,4.5", '"': "1.3,6 1.3,4.5|2.7,6 2.7,4.5",
    "*": "2,1.5 2,4.5|0.7,2.2 3.3,3.8|0.7,3.8 3.3,2.2", "|": "2,-1 2,7", "~": "0,3 1,3.6 3,2.4 4,3",
    "&": "4,0 0.8,4.2 0.8,5.2 1.6,6 2.4,6 3.2,5.2 3.2,4.4 0,2 0,1 1,0 2.5,0 4,2",
}
FONT = {char: [[tuple(float(v) for v in point.split(",")) for point in line.split()] for line in source.split("|") if line]
        for char, source in _FONT_SRC.items()}
ADVANCE = 5.5  # glyph units per character
TRANSLIT = {"Ä": "AE", "Ö": "OE", "Ü": "UE", "ß": "SS", "ä": "AE", "ö": "OE", "ü": "UE"}


def raster_text(text):
    """What the PNG font can draw: upper case ASCII (umlauts transliterated, other marks stripped, unknown -> ?)."""
    out = []
    for char in str(text):
        char = TRANSLIT.get(char, char)
        char = unicodedata.normalize("NFKD", char).encode("ascii", "ignore").decode() or "?"
        out.append("".join(c if c.upper() in FONT else "?" for c in char.upper()))
    return "".join(out)


def text_box(text, size):
    """Width/height in px of a label with cap height `size` (same metric for SVG and PNG)."""
    unit = size / 6.0
    return max(1, len(raster_text(text))) * ADVANCE * unit - 1.5 * unit + 0.9 * size, 1.9 * size


class Raster:
    """Minimal RGB canvas: anti-aliased round-capped strokes, scanline polygon fill, PNG encoding (zlib only)."""

    def __init__(self, width, height):
        self.w, self.h = width, height
        self.buf = bytearray(b"\xff" * (width * height * 3))

    def fill_polygon(self, points, color):
        rows = {}
        for k in range(len(points)):
            (x0, y0), (x1, y1) = points[k], points[(k + 1) % len(points)]
            if y0 == y1:
                continue
            if y0 > y1:
                x0, y0, x1, y1 = x1, y1, x0, y0
            for y in range(max(0, math.ceil(y0 - 0.5)), min(self.h - 1, math.ceil(y1 - 0.5) - 1) + 1):
                cy = y + 0.5
                rows.setdefault(y, []).append(x0 + (cy - y0) * (x1 - x0) / (y1 - y0))
        fill = bytes(color)
        for y, xs in rows.items():
            xs.sort()
            for k in range(0, len(xs) - 1, 2):
                a, b = max(0, math.ceil(xs[k] - 0.5)), min(self.w - 1, math.floor(xs[k + 1] - 0.5))
                if b >= a:
                    start = (y * self.w + a) * 3
                    self.buf[start:start + (b - a + 1) * 3] = fill * (b - a + 1)

    def fill_rect(self, x0, y0, x1, y1, color):
        self.fill_polygon([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], color)

    def segment(self, x0, y0, x1, y1, width, color):
        r = width / 2.0
        reach = r + 0.5
        dx, dy = x1 - x0, y1 - y0
        length2 = dx * dx + dy * dy
        top, bottom = max(0, int(math.floor(min(y0, y1) - reach))), min(self.h - 1, int(math.ceil(max(y0, y1) + reach)))
        left, right = max(0, int(math.floor(min(x0, x1) - reach))), min(self.w - 1, int(math.ceil(max(x0, x1) + reach)))
        inner2, outer2 = max(0.0, r - 0.5) ** 2, reach * reach
        buf, w = self.buf, self.w
        cr, cg, cb = color
        span = (reach + 1.0) * math.sqrt(length2) / abs(dy) if abs(dy) > 1e-6 else None
        for py in range(top, bottom + 1):
            cy = py + 0.5
            if span is not None:
                xc = x0 + (cy - y0) * dx / dy
                lo, hi = max(left, int(xc - span)), min(right, int(xc + span) + 1)
            else:
                lo, hi = left, right
            for px in range(lo, hi + 1):
                cx = px + 0.5
                if length2 > 0:
                    t = ((cx - x0) * dx + (cy - y0) * dy) / length2
                    t = 0.0 if t < 0 else 1.0 if t > 1 else t
                    ex, ey = cx - x0 - t * dx, cy - y0 - t * dy
                else:
                    ex, ey = cx - x0, cy - y0
                d2 = ex * ex + ey * ey
                if d2 >= outer2:
                    continue
                i = (py * w + px) * 3
                if d2 <= inner2:
                    buf[i], buf[i + 1], buf[i + 2] = cr, cg, cb
                    continue
                a = reach - math.sqrt(d2)
                if a > 1.0:
                    a = 1.0
                inv = 1.0 - a
                buf[i] = int(buf[i] * inv + cr * a + 0.5)
                buf[i + 1] = int(buf[i + 1] * inv + cg * a + 0.5)
                buf[i + 2] = int(buf[i + 2] * inv + cb * a + 0.5)

    def polyline(self, points, width, color, dash=None):
        for a, b in dashed(points, dash):
            self.segment(a[0], a[1], b[0], b[1], width, color)

    def text(self, x, y, text, size, color):
        """Centered at (x, y) in px (y down)."""
        text = raster_text(text)
        unit = size / 6.0
        total = len(text) * ADVANCE * unit - 1.5 * unit
        left, base = x - total / 2.0, y + size / 2.0
        width = max(1.1, size * 0.13)
        for n, char in enumerate(text):
            for line in FONT.get(char, FONT["?"]):
                pts = [(left + (n * ADVANCE + gx) * unit, base - gy * unit) for gx, gy in line]
                if len(pts) == 1:
                    pts = pts * 2
                for a, b in zip(pts, pts[1:]):
                    self.segment(a[0], a[1], b[0], b[1], width, color)

    def png(self):
        stride = self.w * 3
        raw = b"".join(b"\x00" + bytes(self.buf[y * stride:(y + 1) * stride]) for y in range(self.h))

        def chunk(tag, data):
            return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", self.w, self.h, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def dashed(points, dash):
    """Consecutive point pairs, cut into dash/gap lengths (px) when dash = (on, off)."""
    pairs = list(zip(points, points[1:]))
    if not dash:
        return pairs
    on, off = dash
    out, phase, drawing = [], 0.0, True
    for a, b in pairs:
        length, done = math.dist(a, b), 0.0
        while done < length - 1e-9:
            step = min((on if drawing else off) - phase, length - done)
            if drawing:
                p, q = done / length, (done + step) / length
                out.append(((a[0] + p * (b[0] - a[0]), a[1] + p * (b[1] - a[1])), (a[0] + q * (b[0] - a[0]), a[1] + q * (b[1] - a[1]))))
            done += step
            phase += step
            if phase >= (on if drawing else off) - 1e-9:
                phase, drawing = 0.0, not drawing
    return out


def svg_escape(text):
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;").replace("'", "&#39;"))


def rgb(color):
    return "#%02x%02x%02x" % tuple(color)


def lighten(color, amount):
    return tuple(int(c + (255 - c) * amount) for c in color)


def render_svg(width, height, items):
    out = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d">' % (width, height, width, height),
           '<rect width="100%" height="100%" fill="#ffffff"/>']
    for item in items:
        kind = item[0]
        if kind == "fill":
            out.append('<polygon points="%s" fill="%s"/>' % (" ".join("%.1f,%.1f" % p for p in item[1]), rgb(item[2])))
        elif kind == "line":
            _, points, width_px, color, dash = item
            extra = ' stroke-dasharray="%.1f %.1f" stroke-linecap="butt"' % dash if dash else ' stroke-linecap="round"'
            out.append('<polyline points="%s" fill="none" stroke="%s" stroke-width="%.2f" stroke-linejoin="round"%s/>'
                       % (" ".join("%.1f,%.1f" % p for p in points), rgb(color), width_px, extra))
        elif kind == "label":
            _, x, y, text, size, color, background, border = item
            w, h = text_box(text, size)
            if background is not None:
                out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="%.1f" fill="%s"%s/>'
                           % (x - w / 2, y - h / 2, w, h, h * 0.2, rgb(background), ' stroke="%s" stroke-width="1"' % rgb(border) if border else ""))
            out.append('<text x="%.1f" y="%.1f" font-family="Helvetica, Arial, sans-serif" font-weight="600" font-size="%.1f" fill="%s" '
                       'text-anchor="middle" dominant-baseline="central">%s</text>' % (x, y, size / 0.72, rgb(color), svg_escape(text)))
    out.append("</svg>")
    return "\n".join(out) + "\n"


def render_png(width, height, items):
    canvas = Raster(width, height)
    for item in items:
        kind = item[0]
        if kind == "fill":
            canvas.fill_polygon(item[1], item[2])
        elif kind == "line":
            canvas.polyline(item[1], item[2], item[3], item[4])
        elif kind == "label":
            _, x, y, text, size, color, background, border = item
            w, h = text_box(text, size)
            if background is not None:
                if border:
                    canvas.fill_rect(x - w / 2 - 1, y - h / 2 - 1, x + w / 2 + 1, y + h / 2 + 1, border)
                canvas.fill_rect(x - w / 2, y - h / 2, x + w / 2, y + h / 2, background)
            canvas.text(x, y, text, size, color)
    return canvas.png()


def build_diagram(model, analysis, options):
    """Display list in px (y down) + label table. options: indices, width_px, label_scale, highlight, show_inner, show_direction."""
    pieces = [piece for piece in model["pieces"] if piece["matched"] and (options["indices"] is None or piece["index"] in options["indices"])]
    if not pieces:
        raise core.BridgeError("precondition_failed", "No drawable pattern (none selected or none matched its exported JSON)")
    xs = [p[0] for piece in pieces for p in piece["polygon"]] + [p[0] for piece in pieces for e in piece["inner"] for l in e["lines"] for p in l["samples"]]
    ys = [p[1] for piece in pieces for p in piece["polygon"]] + [p[1] for piece in pieces for e in piece["inner"] for l in e["lines"] for p in l["samples"]]
    min_x, max_x, min_y, max_y = min(xs), max(xs), min(ys), max(ys)
    s = options["label_scale"]
    size_line, size_seam, size_name, size_title = 11 * s, 11 * s, 13 * s, 15 * s
    margin, top = 60 * s, 50 * s
    # Only findings that touch a drawn piece (the whole scene when no subset is chosen).
    findings = summarize(analysis, options["indices"])[0] if options["highlight"] else []
    notes = [f for f in findings if f["type"] != "open_edge"][:14]
    # Estimate for the height cap only; the final height follows the actual legend.
    legend_estimate = (6 + len(notes) + len(pieces) // 6) * size_line * 2.1
    width = int(options["width_px"])
    scale = (width - 2 * margin) / max(max_x - min_x, 1.0)
    if top + (max_y - min_y) * scale + margin + legend_estimate > options["max_height_px"]:
        scale = (options["max_height_px"] - top - margin - legend_estimate) / max(max_y - min_y, 1.0)
    bottom = top + (max_y - min_y) * scale + margin

    def px(point):
        return (margin + (point[0] - min_x) * scale, top + (max_y - point[1]) * scale)
    items, placed, label_items = [], [], []

    def free(x, y, text, size):
        w, h = text_box(text, size)
        box = (x - w / 2 - 2, y - h / 2 - 2, x + w / 2 + 2, y + h / 2 + 2)
        if box[0] < 0 or box[2] > width or box[1] < 0 or box[3] > bottom:
            return None
        return box if not any(box[0] < b[2] and b[0] < box[2] and box[1] < b[3] and b[1] < box[3] for b in placed) else None

    def place(candidates, text, size, color, background, border):
        for x, y in candidates:
            box = free(x, y, text, size)
            if box is not None:
                placed.append(box)
                label_items.append(("label", x, y, text, size, color, background, border))
                return (round(x, 1), round(y, 1))
        x, y = candidates[0]
        label_items.append(("label", x, y, text, size, color, background, border))
        return (round(x, 1), round(y, 1))

    def offsets(piece, samples, fraction, distances):
        """Label points beside a line: inside the piece first (positive distances), outside for negative ones."""
        point, tangent = point_along(samples, fraction)
        normal = (-tangent[1], tangent[0])
        probe = (point[0] + normal[0] * 0.5, point[1] + normal[1] * 0.5)
        inward = 1.0 if point_in_polygon(probe, piece["polygon"]) else -1.0
        base = px(point)
        # px() flips y, so a mm normal (nx, ny) becomes (nx, -ny) on screen.
        return [(base[0] + inward * d * normal[0], base[1] - inward * d * normal[1]) for d in distances]
    orphan = {f["patterns"][0]["index"] for f in findings if f["type"] == "orphan_pattern"}
    for piece in pieces:
        items.append(("fill", [px(p) for p in piece["polygon"]], ORPHAN_FILL if piece["index"] in orphan else PIECE_FILL))
    flagged = {}
    for finding in findings:
        if finding["type"] in ("twisted_seam", "length_mismatch") and finding.get("seam_group"):
            flagged.setdefault(finding["seam_group"]["index"], []).append(finding["type"])
    seam_draw = []
    for record in analysis["seam_groups"]:
        color = GROUP_COLORS[(record["index"] if record["index"] is not None else record["json_position"]) % len(GROUP_COLORS)]
        for row in record["pairs"]:
            for side in row["sides"]:
                if "pattern" in side and (options["indices"] is None or side["pattern"]["index"] in options["indices"]):
                    seam_draw.append((record, row, side, color))
    by_index = {piece["index"]: piece for piece in pieces}

    def side_paths(piece, side):
        lines = piece["lines"] if side["on"] == "outline" else next(e for e in piece["inner"] if e["json_id"] == side["inner_line_id"])["lines"]
        by_line = {line["index"]: line for line in lines}
        paths = []
        for row in side["line_ranges"]:
            line = by_line[row["line"]]
            if line["length"] > 0:
                paths.append(sub_samples(line["samples"], row["from_mm"] / line["length"], row["to_mm"] / line["length"]))
        return paths
    for record, row, side, color in seam_draw:
        piece = by_index.get(side["pattern"]["index"])
        if piece is None:
            continue
        for path in side_paths(piece, side):
            items.append(("line", [px(p) for p in path], 8 * s, lighten(color, 0.2), None))
    if options["highlight"]:
        for finding in findings:
            if finding["type"] in ("open_edge", "multiply_sewn_edge"):
                piece = by_index.get(finding["patterns"][0]["index"])
                if piece is None or (finding["type"] == "multiply_sewn_edge" and finding["lines"][0]["child"] is not None):
                    continue
                ranges = finding["measurements"]["open_ranges" if finding["type"] == "open_edge" else "ranges"]
                by_line = {line["index"]: line for line in piece["lines"]}
                for row in ranges:
                    line = by_line[row["line"]]
                    path = sub_samples(line["samples"], row["from_mm"] / line["length"], row["to_mm"] / line["length"])
                    items.append(("line", [px(p) for p in path], 3.2 * s, ORANGE if finding["type"] == "open_edge" else MAGENTA, (7 * s, 5 * s)))
    for piece in pieces:
        if options["show_inner"]:
            for entry in piece["inner"]:
                if entry["outline_duplicate"]:
                    continue
                for line in entry["lines"]:
                    items.append(("line", [px(p) for p in line["samples"]], 1.4 * s, GREY, (6 * s, 4 * s)))
        polygon = [px(p) for p in piece["polygon"]]
        items.append(("line", polygon + polygon[:1], 1.6 * s, INK, None))
    # Piece names first: they reserve the middle of each piece before line and seam labels look for space,
    # avoiding inner lines (often placed mid-piece) where possible.
    inner_paths = [[px(p) for p in line["samples"]] for piece in pieces for entry in piece["inner"] if not entry["outline_duplicate"]
                   for line in entry["lines"]] if options["show_inner"] else []
    shortened = []
    for piece in pieces:
        center = polygon_label_point(piece["polygon"])
        x, y = px(center)
        name = "P%d %s" % (piece["index"], piece["name"])
        box = [px(p) for p in piece["polygon"]]
        span_x, span_y = max(p[0] for p in box) - min(p[0] for p in box), max(p[1] for p in box) - min(p[1] for p in box)
        if text_box(name, size_name)[0] > 0.9 * span_x or text_box(name, size_name)[1] > 0.45 * span_y:
            # Too small for the full name: index only, the name goes into the legend.
            name = "P%d" % piece["index"]
            shortened.append("P%d %s" % (piece["index"], piece["name"]))
        steps = [(x, y + k * 1.6 * size_name) for k in (0, 1, -1, 2, -2, 3, -3)]
        clear = [spot for spot in steps if not any(path_hits_box(path, spot, text_box(name, size_name)) for path in inner_paths)]
        place(clear + steps, name, size_name, RED if piece["index"] in orphan else INK, WHITE, RED if piece["index"] in orphan else None)
        if piece["index"] in orphan:
            place([(x, y + 2.3 * size_name), (x, y - 2.3 * size_name)], "NO SEAM", size_line, RED, WHITE, None)
    table = []
    for piece in pieces:
        row = {"index": piece["index"], "name": piece["name"], "lines": [], "inner_lines": []}
        table.append(row)
        for line in piece["lines"]:
            spot = place(offsets(piece, line["samples"], 0.5, (13 * s, 24 * s)) + offsets(piece, line["samples"], 0.3, (13 * s,))
                         + offsets(piece, line["samples"], 0.7, (13 * s,)) + offsets(piece, line["samples"], 0.5, (-13 * s, -26 * s)),
                         str(line["index"]), size_line, INK, WHITE, INK)
            row["lines"].append({"index": line["index"], "length_mm": round(line["length"], 2), "label_px": spot})
        if options["show_inner"]:
            for entry in piece["inner"]:
                if entry["outline_duplicate"]:
                    continue
                for line in entry["lines"]:
                    text = "c%s.%d" % ("?" if entry["child"] is None else entry["child"], line["index"])
                    spots = []
                    for fraction in (0.5, 0.25, 0.75):
                        point, tangent = point_along(line["samples"], fraction)
                        base = px(point)
                        normal = (tangent[1], tangent[0])  # screen normal of the mm tangent (y flipped)
                        spots += [(base[0] + normal[0] * d, base[1] + normal[1] * d) for d in (11 * s, -11 * s, 22 * s)]
                    spot = place(spots, text, size_line * 0.9, GREY, WHITE, None)
                    row["inner_lines"].append({"child": entry["child"], "line": line["index"], "length_mm": round(line["length"], 2), "label_px": spot})
    for record, row, side, color in seam_draw:
        piece = by_index.get(side["pattern"]["index"])
        if piece is None:
            continue
        paths = side_paths(piece, side)
        if not paths:
            continue
        mid = paths[len(paths) // 2]
        group = record["index"] if record["index"] is not None else "?"
        text = "S%s" % group + ("!" if record["index"] in flagged else "")
        bad = record["index"] in flagged
        if side["on"] == "outline":
            spots = offsets(piece, mid, 0.5, (-14 * s, -26 * s)) + offsets(piece, mid, 0.25, (-14 * s,)) + offsets(piece, mid, 0.75, (-14 * s,)) \
                + offsets(piece, mid, 0.5, (36 * s,))
        else:
            spots = []
            for fraction in (0.5, 0.3, 0.7):
                point, tangent = point_along(mid, fraction)
                base, normal = px(point), (tangent[1], tangent[0])
                spots += [(base[0] + normal[0] * d, base[1] + normal[1] * d) for d in (-14 * s, 14 * s, -26 * s, 26 * s)]
        place(spots, text, size_seam, WHITE, RED if bad else color, None)
        if options["show_direction"]:
            # Chevron at 80 % of the side in matching order (forward = MD's line order).
            flat = [p for path in paths for p in path]
            if not side["direction"] == "forward":
                flat = list(reversed(flat))
            tip, tangent = point_along(flat, 0.8)
            a = px(tip)
            t = (tangent[0], -tangent[1])
            k = 7 * s
            for sign in (1, -1):
                wing = (a[0] - k * t[0] + sign * k * 0.6 * -t[1], a[1] - k * t[1] + sign * k * 0.6 * t[0])
                items.append(("line", [wing, a], 2.0 * s, RED if bad else color, None))
    items.extend(label_items)  # labels above every line
    shown_groups = {record["json_position"] for record, _, _, _ in seam_draw}
    title = "MD pattern diagram: %d piece(s), %d seam group(s), %d finding(s)" % (len(pieces), len(shown_groups), len(summarize(analysis, options["indices"])[0]))
    items.append(("label", width / 2.0, top / 2.0, title, size_title, INK, None, None))
    legend = ["Black numbers inside = outline line index (md_sewing_create line_a/line_b, md_pattern_edge_set, md_pattern_edit)",
              "Colored tags outside = seam group index, both sides same color; chevron = matching direction",
              "Grey dashed = inner line; label cK.L = child K, line L (md_sewing_create_segment child_a/child_b, line)",
              "Red tag S! = seam with finding; orange dashed = open edge; magenta dashed = edge sewn twice"]
    fit = max(10, int((width - 2 * margin) / (ADVANCE * size_line / 6.0)) - 2)
    names = "Pieces: "
    for entry in shortened:
        if len(names) + len(entry) + 2 > fit:
            legend.append(names.rstrip("; "))
            names = "        "
        names += entry + "; "
    if shortened:
        legend.append(names.rstrip("; "))
    for finding in notes:
        group = finding.get("seam_group")
        where = ", ".join("P%d L%s" % (row["pattern"], "/".join(str(v) for v in row["lines"]) or "-") for row in finding.get("lines", []))
        legend.append("%s %s%s: %s%s" % (finding["id"], finding["type"], (" S%s" % group["index"]) if group else "",
                                         finding["message"], (" [" + where + "]") if where else ""))
    if len(findings) > len(notes):
        legend.append("+%d more finding(s), see md_sewing_check" % (len(findings) - len(notes)))
    height = int(min(options["max_height_px"], bottom + (len(legend) + 0.5) * size_line * 2.1))
    y = bottom + size_line
    for line in legend:
        line = line if len(line) <= fit else line[:fit - 3] + "..."
        w, _ = text_box(line, size_line)
        items.append(("label", margin + w / 2.0, y, line, size_line, INK if not line.startswith("F") else RED, None, None))
        y += size_line * 2.1
    return width, height, items, table, {"mm_min": [min_x, min_y], "mm_max": [max_x, max_y], "px_per_mm": scale, "margin_px": margin, "top_px": top}


def path_hits_box(path, center, size):
    """Whether a px polyline crosses the label box of `size` (w, h) centred at `center` (Liang-Barsky clip)."""
    x0, x1 = center[0] - size[0] / 2, center[0] + size[0] / 2
    y0, y1 = center[1] - size[1] / 2, center[1] + size[1] / 2
    for (ax, ay), (bx, by) in zip(path, path[1:]):
        lo, hi, dx, dy = 0.0, 1.0, bx - ax, by - ay
        for p, q in ((-dx, ax - x0), (dx, x1 - ax), (-dy, ay - y0), (dy, y1 - ay)):
            if abs(p) < 1e-12:
                if q < 0:
                    break
                continue
            r = q / p
            if p < 0:
                lo = max(lo, r)
            else:
                hi = min(hi, r)
        else:
            if lo <= hi:
                return True
    return False


def polygon_label_point(polygon):
    """Centroid when inside the piece, else the middle of the widest horizontal chord through it."""
    area = signed_area(polygon)
    if abs(area) > 1e-9:
        cx = sum((a[0] + b[0]) * (a[0] * b[1] - b[0] * a[1]) for a, b in zip(polygon, polygon[1:] + polygon[:1])) / (6 * area)
        cy = sum((a[1] + b[1]) * (a[0] * b[1] - b[0] * a[1]) for a, b in zip(polygon, polygon[1:] + polygon[:1])) / (6 * area)
        if point_in_polygon((cx, cy), polygon):
            return (cx, cy)
    ys = [p[1] for p in polygon]
    y = (min(ys) + max(ys)) / 2.0
    xs = sorted(a[0] + (y - a[1]) * (b[0] - a[0]) / (b[1] - a[1]) for a, b in zip(polygon, polygon[1:] + polygon[:1]) if (a[1] > y) != (b[1] > y))
    chords = [(xs[k + 1] - xs[k], (xs[k] + xs[k + 1]) / 2.0) for k in range(0, len(xs) - 1, 2)]
    return (max(chords)[1], y) if chords else polygon[0]


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------
class Commands:
    def pr_view_refresh(self, command):
        targets = list(command.get("targets", [name for name, _ in VIEW_TARGETS]))
        calls = []
        for name, symbol in VIEW_TARGETS:
            if name in targets:
                returned = self.ui_call(U, symbol)
                calls.append({"target": name, "native_call": U + "." + symbol, "native_return": returned})
        after = self.state()
        unchanged = after["observation_id"] == self.before["observation_id"] and after["document_id"] == self.before["document_id"]
        self.verify(unchanged, "Scene observation changed during a view refresh")
        result = {"refreshed": calls, "not_available": {"2d_pattern_window": NO_2D_REFRESH}, "document": "unchanged (observation re-read)",
                  "note": "Repaint requests only; MD exposes no readback of window contents."}
        return result, self.verification("observed", ["native_calls_returned", "scene_observation_unchanged"], "native_return_only",
                                         ["visible repaint of the requested windows"])

    def pr_collect(self):
        """Native line/child data, native seam groups and the exported pattern JSON (staging, deleted after parsing)."""
        count = self.before["pattern_count"]
        native = []
        for index in range(count):
            if index % 20 == 0:
                self.check_deadline("pattern line read")
            native.append({"index": index, "name": self.api(P, "GetPatternPieceName", index),
                           "outline": native_outline(core._native_json(self.api(P, "GetPatternLineInfo", index))),
                           "children": native_children(core._native_json(self.api(P, "GetPatternInputInformation", index)))})
        group_count = self.api(P, "GetSeamlinePairGroupCount")
        groups = {"names": [self.api(P, "GetSeamlinePairGroupName", n) for n in range(group_count)],
                  "membership": {index: sorted(self.api(P, "GetSeamlinePairGroupListInPattern", index)) for index in range(count)}}
        document = self.pattern_json_probe("review", full=True)
        side_effects = self.pr_export_side_effects()
        if not isinstance(document, dict) or not isinstance(document.get("PatternList"), list):
            raise core.BridgeError("precondition_failed", "ExportPatternJSON gave no readable pattern document; the seam data exists only there")
        return build_model(native, document), groups, side_effects

    def pr_export_side_effects(self):
        """Live MD 2026.1.219 (2026-10-07, jacket fixture): the first ExportPatternJSON after a project load rewrites each
        pattern's long native UUID into the short JSON ID; names, 2D geometry and seams stay. Report it and force the
        after-state re-read (ui_changed is the dispatcher's flag for changes outside document mutations), so the result's
        after.observation_id is current instead of the reused before-state."""
        before = self.before["patterns"]
        after = self.pattern_uuids()
        changed = [{"index": i, "before": old.get("native_uuid"), "after": new}
                   for i, (old, new) in enumerate(zip(before, after)) if old.get("native_uuid") != new]
        if not changed and len(after) == len(before):
            return []
        rows = [(self.api(P, "GetPatternPieceName", i), self.geometry_hash(i)) for i in range(len(after))]
        if len(after) != len(before) or any(row != (old["name"], old["geometry_sha256"]) for row, old in zip(rows, before)):
            raise core.BridgeError("verification_failed", "Pattern count, names or 2D geometry changed during the pattern JSON readback",
                                   {"native_uuid_changes": changed[:100]})
        self.ui_changed = True
        return [{"kind": "native_uuids_rewritten", "patterns": changed[:1000],
                 "note": "MD rewrote native pattern UUIDs into short ids during ExportPatternJSON (first export after a project load); "
                         "names, 2D geometry and seams unchanged. The observation changed: use after.observation_id or md_state_get."}]

    def pr_targets(self, command):
        if "pattern_indices" not in command:
            return None
        return sorted({self.index(int(value)) for value in command["pattern_indices"]})

    def pr_check_options(self, command):
        return {key: command.get(key, default) for key, default in CHECK_DEFAULTS.items()}

    def pr_sewing_check(self, command):
        scope = self.pr_targets(command)
        model, groups, side_effects = self.pr_collect()
        analysis = analyze(model, groups, self.pr_check_options(command))
        findings, summary = summarize(analysis, None if scope is None else set(scope))
        limit = int(command.get("max_findings", CHECK_DEFAULTS["max_findings"]))
        patterns = [row for row in analysis["patterns"] if scope is None or row["index"] in scope]
        seam_groups = [g for g in analysis["seam_groups"] if scope is None or any(
            side.get("pattern", {}).get("index") in scope for row in g["pairs"] for side in row["sides"])]
        clean = not model["problems"] and not any(f["type"] in ("seam_data_mismatch", "unresolved_seam_reference", "model_mismatch") for f in analysis["findings"])
        summary.update(pattern_count=len(model["pieces"]), checked_patterns=len(patterns), seam_group_count=len(groups["names"]),
                       seam_pair_count=sum(len(g["pairs"]) for g in analysis["seam_groups"]), data_consistent=clean)
        result = {"summary": summary, "findings": findings[:limit], "findings_truncated": len(findings) > limit,
                  "seam_groups": seam_groups, "patterns": patterns, "tolerances": analysis["options"], "pattern_scope": scope,
                  "side_effects": side_effects,
                  "does_not_prove": LIMITS,
                  "data_sources": {"seams": "ExportPatternJSON (staged, deleted after parsing; geometry and seams unchanged, see side_effects)",
                                   "line_indices_and_lengths": "GetPatternLineInfo (native outline line index and arc length)",
                                   "inner_line_children": "GetPatternInputInformation",
                                   "cross_check": "native seam group names/count/membership vs JSON"}}
        checks = ["pattern_json_export_parsed", "native_line_info_read", "json_native_geometry_match"]
        if clean:
            checks.append("seam_groups_names_count_membership_match_native")
        return result, self.verification("verified" if clean else "observed", checks, "pattern_json_readback", LIMITS,
                                         scope="2D seam topology and flat arc lengths; not drape, fit or simulation quality")

    def pr_pattern_diagram(self, command):
        scope = self.pr_targets(command)
        base = self.artifact_path(command["path_prefix"] + ".png", (".png",))
        targets = {"png": base, "svg": base.with_suffix(".svg")}
        overwrite = bool(command.get("overwrite", False))
        if not overwrite:
            existing = [str(path) for path in targets.values() if path.exists()]
            if existing:
                raise core.BridgeError("file_exists", "Refusing to overwrite an existing diagram", {"paths": existing})
        model, groups, side_effects = self.pr_collect()
        highlight = bool(command.get("highlight_findings", True))
        analysis = analyze(model, groups, {})
        options = {"indices": None if scope is None else set(scope), "width_px": int(command.get("width_px", 1600)),
                   "max_height_px": 4000, "label_scale": float(command.get("label_scale", 1.0)), "highlight": highlight,
                   "show_inner": bool(command.get("show_inner_lines", True)), "show_direction": bool(command.get("show_seam_direction", True))}
        self.check_deadline("diagram rendering")
        width, height, items, table, frame = build_diagram(model, analysis, options)
        stage = self.staging_dir()
        staged = {"svg": stage / targets["svg"].name, "png": stage / targets["png"].name}
        staged["svg"].write_text(render_svg(width, height, items), encoding="utf-8")
        staged["png"].write_bytes(render_png(width, height, items))
        info = core.png_info(staged["png"])
        self.verify(info is not None and info["width"] == width and info["height"] == height, "Rendered PNG header does not match the diagram size")
        targets["png"].parent.mkdir(parents=True, exist_ok=True)
        png = self.promote(staged["png"], targets["png"], overwrite)
        svg = self.promote(staged["svg"], targets["svg"], overwrite)
        findings, summary = summarize(analysis, options["indices"])
        result = {"images": [{"path": png["path"], "mime_type": "image/png", "width": width, "height": height, "sha256": png["sha256"], "bytes": png["bytes"]}],
                  "svg": svg, "patterns": table, "seam_findings": summary, "findings": [
                      {key: f[key] for key in ("id", "type", "severity", "message") if key in f} for f in findings][:50],
                  "frame": dict(frame, note="pattern 2D frame (mm, Y up, as md_pattern_create); image y grows downward"),
                  "rendering": "own vector display list: SVG text, PNG from a built-in anti-aliased rasterizer (PNG labels in upper case)",
                  "pattern_scope": scope, "side_effects": side_effects}
        unverified = ["visual legibility (inspect the image)"]
        if any(not line["shape_matches_length"] for piece in model["pieces"] for line in piece["lines"] if line["curved"]):
            unverified.append("curve shape of curved lines whose drawn length does not match MD's line length")
        return result, self.verification("verified" if not model["problems"] else "observed",
                                         ["pattern_json_export_parsed", "native_line_info_read", "png_ihdr_matches_size", "artifact_size_and_sha256"],
                                         "png_file_verified", unverified)
