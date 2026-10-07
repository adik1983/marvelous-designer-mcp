"""Parametric pattern blocks -> buildable Marvelous Designer garment plans (no MD calls).

    draft(garment, measurements, options=None, arrangement_points=None) -> plan dict
    python3 -m garments.blocks --garment tshirt --measurements m.json [--options o.json] [--arrangement points.json]
                               [--steps-only] [--output plan.json]
    exit code 0 = all checks passed, 2 = plan printed but a check failed, 1 = no plan (error JSON on stderr)

Garments: tshirt, fitted_bodice, a_line_skirt, pencil_skirt, trousers (drafts in garments/blocks_garments.py).
Measurements are body sizes in mm (null = unknown = missing). The plan lists the patterns (MD outlines, named
lines with MD-exact lengths, area), the seams (line indices, directions, lengths), arrangement points, all
checks, and md_recipe_start steps {id, kind, args} that build the garment.

Pattern indices: MD appends a created pattern at the current pattern count, so pattern `order` k becomes
index base_index + k (option base_index, default 0 = empty scene; scene_setup opens the empty project first).
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

from garments.blocks_core import (DIRECTION_RULE, DraftError, MissingMeasurementsError, matched_directions, outline_report,
                                  rule_directions, signed_area)
from garments.blocks_fv21 import FV21_ARRANGEMENT_POINTS
from garments.blocks_garments import (draft_a_line_skirt, draft_fitted_bodice, draft_pencil_skirt, draft_trousers,
                                      draft_tshirt)
from garments import blocks_schema

ROOT = Path(__file__).resolve().parents[1]
MEASUREMENT_KEYS = ("height", "neck_base_height", "shoulder_height", "chest_height", "waist_height", "hip_height",
                    "crotch_height", "knee_height", "chest_girth", "waist_girth", "hip_girth", "neck_girth",
                    "upper_arm_girth", "wrist_girth", "thigh_girth", "knee_girth", "ankle_girth", "shoulder_width",
                    "back_length", "front_length", "arm_length", "inseam", "across_back", "bust_point_distance")
MEASUREMENT_NOTES = {
    "back_length": "nape (CB neck base) to waist along the back",
    "shoulder_width": "straight shoulder tip to shoulder tip",
    "arm_length": "shoulder tip to wrist",
    "inseam": "crotch to floor",
    "across_back": "optional, straight across the back between the armhole creases",
    "bust_point_distance": "optional, bust point to bust point",
}

# Option tables: name -> (default, minimum, maximum); default None = derived from the measurements;
# booleans have no range. Unknown option names are refused so a typo cannot drop a setting.
_TORSO = {
    "neck_width_mm": (None, 80, 320), "neck_depth_mm": (None, 20, 250), "back_neck_depth_mm": (20, 5, 60),
    "shoulder_slope_deg": (20, 5, 35), "sleeve_length_mm": (None, 60, 1000),
}
GARMENT_OPTIONS = {
    "tshirt": {**_TORSO, "body_ease_mm": (100, 0, 400), "hip_ease_mm": (60, 0, 400), "length_mm": (None, 250, 1500),
               "below_waist_mm": (None, -250, 900), "sleeve_ease_mm": (None, 20, 300), "sleeve_hem_ease_mm": (100, 0, 300),
               "cap_ease_pct": (2, 0, 8), "shoulder_extension_mm": (10, 0, 80), "armhole_drop_mm": (20, 0, 120),
               "front_armhole_scoop_mm": (5, 0, 40)},
    "fitted_bodice": {**_TORSO, "bust_ease_mm": (80, 20, 300), "waist_ease_mm": (40, 0, 200), "side_suppression": (0.35, 0, 1),
                      "front_dart_share": (0.30, 0, 1), "bust_dart": (True,), "bust_dart_intake_mm": (None, 5, 80),
                      "bust_dart_position_mm": (60, 20, 150), "bust_dart_apex_offset_mm": (25, 0, 60),
                      "front_dart_apex_offset_mm": (25, 0, 80), "back_dart_length_ratio": (0.8, 0.3, 0.95), "sleeves": (False,),
                      "sleeve_ease_mm": (None, 20, 300), "sleeve_hem_ease_mm": (60, 0, 300), "cap_ease_pct": (4, 0, 8),
                      "shoulder_extension_mm": (0, 0, 80), "armhole_drop_mm": (10, 0, 120), "front_armhole_scoop_mm": (10, 0, 40)},
    "a_line_skirt": {"waist_ease_mm": (10, 0, 100), "hip_ease_mm": (50, 0, 300), "flare_mm": (100, 0, 4000),
                     "length_mm": (None, 150, 1400), "below_knee_mm": (50, -500, 600), "hip_depth_mm": (None, 100, 350)},
    "pencil_skirt": {"waist_ease_mm": (10, 0, 100), "hip_ease_mm": (40, 0, 300), "length_mm": (None, 150, 1400),
                     "below_knee_mm": (50, -500, 600), "hip_depth_mm": (None, 100, 350), "hem_taper_mm": (20, -50, 80),
                     "side_suppression": (0.5, 0, 1), "front_dart_share": (0.2, 0, 1), "max_dart_intake_mm": (35, 10, 60)},
    "trousers": {"waist_ease_mm": (20, 0, 150), "hip_ease_mm": (60, 0, 300), "crotch_ease_mm": (15, 0, 60),
                 "knee_ease_mm": (100, 20, 600), "hem_width_mm": (None, 200, 1200), "length_mm": (None, 400, 1500),
                 "hem_clearance_mm": (30, 0, 300), "front_back_offset_mm": (10, 0, 40), "front_fork_ratio": (None, 0.03, 0.12),
                 "back_fork_ratio": (None, 0.06, 0.25), "back_waist_rise_mm": (20, 0, 60), "side_suppression": (0.25, 0, 0.6),
                 "front_dart_share": (0.35, 0, 1), "min_dart_intake_mm": (6, 0, 30), "min_thigh_ease_mm": (40, 0, 200),
                 "thigh_level_below_crotch_mm": (25, 5, 80)},
}
PLAN_OPTIONS = {
    "scene_setup": True,            # open artifacts/private-fixtures/empty-project.zprj + import the FV2.1 avatar first
    "base_index": 0,                # current pattern count of the scene the plan runs in
    "workspace_dir": None,          # default: this repository
    "run_name": None,               # artifacts/<run_name>/ for recovery files; default blocks-<garment>
    "empty_project_path": None, "avatar_path": None,
    "fabric": True, "fabric_path": None,      # default fixture: artifacts/private-fixtures/V2_Woven_Poplin_1.zfab
    "particle_distance_mm": 20,     # coarse first drape as in the live recipes; None = no physics step
    "simulate": True, "simulation": None,     # simulation.run arguments merged over SIMULATION_DEFAULTS
    "shape_style": "Curved", "arrangement_overrides": None,
    "layout_gap_mm": 100, "seam_tolerance_mm": 0.5, "girth_tolerance_mm": 1.0,
}
# Coarse first drape of the live T-shirt recipe (tshirt-219b), proven on the FV2.1 mannequin.
SIMULATION_DEFAULTS = {"total_steps": 1500, "chunk_steps": 100, "settle_threshold_mm": 1.5, "probe_every_chunks": 2,
                       "min_steps": 300, "quality": "normal", "timeout_ms": 120000}

_TSHIRT_REQ = ["chest_girth", "hip_girth", "neck_girth", "shoulder_width", "back_length", "waist_height", "hip_height",
               "arm_length", "upper_arm_girth", "wrist_girth"]


def _skirt_required(o):
    keys = ["waist_girth", "hip_girth"]
    if o["hip_depth_mm"] is None:
        keys += ["waist_height", "hip_height"]
    if o["length_mm"] is None:
        keys += ["waist_height", "knee_height"]
    return list(dict.fromkeys(keys))


GARMENTS = {
    "tshirt": (draft_tshirt, lambda o: list(_TSHIRT_REQ)),
    "fitted_bodice": (draft_fitted_bodice, lambda o: ["chest_girth", "waist_girth", "neck_girth", "shoulder_width", "back_length"]
                      + (["arm_length", "upper_arm_girth", "wrist_girth"] if o["sleeves"] else [])),
    "a_line_skirt": (draft_a_line_skirt, _skirt_required),
    "pencil_skirt": (draft_pencil_skirt, _skirt_required),
    "trousers": (draft_trousers, lambda o: ["waist_girth", "hip_girth", "thigh_girth", "knee_girth", "ankle_girth", "waist_height",
                                            "hip_height", "crotch_height", "knee_height"] + (["inseam"] if o["length_mm"] is None else [])),
}
OPTIONAL_MEASUREMENTS = {"fitted_bodice": ["across_back", "bust_point_distance"]}


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def resolve_options(garment, options):
    options = dict(options or {})
    table = GARMENT_OPTIONS[garment]
    unknown = sorted(set(options) - set(table) - set(PLAN_OPTIONS))
    if unknown:
        raise DraftError("unknown options for %s: %s" % (garment, ", ".join(unknown)))
    resolved = {}
    for name, spec in table.items():
        value = options.get(name, spec[0])
        if len(spec) == 1:
            if not isinstance(value, bool):
                raise DraftError("option %s must be true or false" % name)
        elif value is not None:
            if not _number(value) or not spec[1] <= value <= spec[2]:
                raise DraftError("option %s must be a number in [%s, %s]" % (name, spec[1], spec[2]))
            value = float(value)
        resolved[name] = value
    plan = {name: options.get(name, default) for name, default in PLAN_OPTIONS.items()}
    for name in ("scene_setup", "fabric", "simulate"):
        if not isinstance(plan[name], bool):
            raise DraftError("option %s must be true or false" % name)
    for name in ("workspace_dir", "run_name", "empty_project_path", "avatar_path", "fabric_path"):
        if plan[name] is not None and (not isinstance(plan[name], str) or not plan[name]):
            raise DraftError("option %s must be a non-empty string or null" % name)
    overrides = plan["arrangement_overrides"]
    if overrides is not None and (not isinstance(overrides, dict) or not all(isinstance(v, str) for v in overrides.values())):
        raise DraftError("arrangement_overrides must map piece keys to arrangement point names")
    if not isinstance(plan["base_index"], int) or isinstance(plan["base_index"], bool) or plan["base_index"] < 0:
        raise DraftError("base_index must be a non-negative integer")
    if plan["scene_setup"] and plan["base_index"] != 0:
        raise DraftError("scene_setup opens an empty project: base_index must be 0")
    for name in ("layout_gap_mm", "seam_tolerance_mm", "girth_tolerance_mm"):
        if not _number(plan[name]) or plan[name] < 0:
            raise DraftError("option %s must be a non-negative number" % name)
    if plan["shape_style"] not in ("Curved", "Flat"):
        raise DraftError("shape_style must be Curved or Flat")
    if plan["particle_distance_mm"] is not None and (not _number(plan["particle_distance_mm"]) or not 0.8 <= plan["particle_distance_mm"] <= 100):
        raise DraftError("particle_distance_mm must be in [0.8, 100] or null")
    if plan["simulation"] is not None and not isinstance(plan["simulation"], dict):
        raise DraftError("simulation must be an object of simulation.run arguments")
    plan["workspace_dir"] = str(Path(plan["workspace_dir"] or ROOT))
    plan["run_name"] = plan["run_name"] or "blocks-" + garment.replace("_", "-")
    return resolved, plan


def resolve_measurements(garment, measurements, required):
    measurements = dict(measurements or {})
    missing = [key for key in required if measurements.get(key) is None]
    if missing:
        raise MissingMeasurementsError(garment, missing)
    used = {}
    for key in required + OPTIONAL_MEASUREMENTS.get(garment, []):
        value = measurements.get(key)
        if value is None:
            continue
        if not _number(value) or value <= 0:
            raise DraftError("measurement %s must be a positive number of millimetres, got %r" % (key, value))
        used[key] = float(value)
    return used, sorted(set(measurements) - set(MEASUREMENT_KEYS))


def normalize_arrangement(points):
    """name -> index from {name: index}, [{index, name}], an md_arrangement_list result or its job reply."""
    if points is None:
        return dict(FV21_ARRANGEMENT_POINTS)
    if isinstance(points, dict) and "results" in points:
        points = points["results"][0]["result"]
    if isinstance(points, dict) and "arrangements" in points:
        points = [{"index": p["index"], "name": p.get("name") or p["native"]["ArrangementName"]} for p in points["arrangements"]]
    if isinstance(points, list):
        names = [p["name"] for p in points]
        if len(set(names)) != len(names):
            raise DraftError("arrangement list has duplicate names")
        points = {p["name"]: p["index"] for p in points}
    if not isinstance(points, dict) or not all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in points.values()):
        raise DraftError("arrangement points must map names to non-negative integer indices")
    return dict(points)


def _layout(pieces, gap):
    out, cursor = [], 0.0
    for piece in pieces:
        x0, y0, x1, _ = piece.bbox()
        moved = piece.translated(cursor - x0, -y0).rounded()
        out.append(moved)
        cursor = moved.bbox()[2] + gap
    return out


def _level_out(level):
    """Girth measuring line in plan coordinates: horizontal y, an arc (cone pieces) or named outline lines."""
    if level["kind"] == "horizontal":
        return {"kind": "horizontal", "y": _r(level["y"])}
    if level["kind"] == "arc":
        return {"kind": "arc", "center": [_r(c) for c in level["center"]], "radius": _r(level["radius"])}
    return {"kind": "edges", "lines": list(level["lines"])}


def _md_outline(piece):
    return [{"x": x, "y": y, "kind": kind} for x, y, kind in piece.outline]


def _status(ok):
    return "pass" if ok else "fail"


def _r(value, digits=3):
    return round(value, digits) + 0.0


def build_steps(garment, pieces, seams, arrangement, plan):
    ws, run = plan["workspace_dir"], plan["run_name"]
    fixtures = ws + "/artifacts/private-fixtures/"
    base = plan["base_index"]
    steps = []
    if plan["scene_setup"]:
        steps += [
            {"id": "new-scene", "kind": "document.open", "args": {"path": plan["empty_project_path"] or fixtures + "empty-project.zprj",
                                                                 "recovery_path": "%s/artifacts/%s/recovery-before-%s.zprj" % (ws, run, garment.replace("_", "-"))}},
            {"id": "avatar", "kind": "avatar.import", "args": {"path": plan["avatar_path"] or fixtures + "FV2.1_Mannequin.avt",
                                                               "recovery_path": "%s/artifacts/%s/recovery-before-avatar.zprj" % (ws, run)}},
            {"id": "arrangements", "kind": "arrangement.list", "args": {}},
        ]
    for order, piece in enumerate(pieces):
        steps.append({"id": "pattern-" + piece.key.replace("_", "-"), "kind": "pattern.create",
                      "args": {"name": piece.name, "units": "mm", "space": "pattern_2d", "outline": _md_outline(piece)}})
    for item in arrangement:
        steps.append({"id": "arrange-" + pieces[item["pattern_order"]].key.replace("_", "-"), "kind": "arrangement.set",
                      "args": {"index": base + item["pattern_order"], "arrangement_index": item["arrangement_index"],
                               "shape_style": item["shape_style"]}})
    for seam in seams:
        steps.append({"id": "sew-" + seam["name"], "kind": "sewing.create",
                      "args": {"pattern_a": base + seam["a"]["pattern_order"], "line_a": seam["a"]["line"],
                               "pattern_b": base + seam["b"]["pattern_order"], "line_b": seam["b"]["line"],
                               "direction_a": seam["direction_a"], "direction_b": seam["direction_b"]}})
    indices = [base + k for k in range(len(pieces))]
    if plan["fabric"]:
        steps.append({"id": "fabric", "kind": "fabric.add", "args": {"path": plan["fabric_path"] or fixtures + "V2_Woven_Poplin_1.zfab"}})
        for order, piece in enumerate(pieces):
            steps.append({"id": "fabric-" + piece.key.replace("_", "-"), "kind": "fabric.assign",
                          "args": {"fabric_index": "${STEP:fabric.index}", "pattern_index": indices[order]}})
    if plan["particle_distance_mm"] is not None:
        steps.append({"id": "particle-distance", "kind": "pattern.physics.set",
                      "args": {"indices": indices, "particle_distance_mm": plan["particle_distance_mm"]}})
    if plan["simulate"]:
        steps.append({"id": "simulate", "kind": "simulation.run", "args": {**SIMULATION_DEFAULTS, **(plan["simulation"] or {})}})
    return steps


def _checks(draft_, pieces, seams, plan, steps):
    checks = {}
    reports = {p.name: outline_report(p) for p in pieces}
    checks["outlines"] = {"status": _status(all(r["status"] == "pass" for r in reports.values())), "patterns": reports}

    boxes = [(p.name, p.bbox()) for p in pieces]
    overlaps = [(a, b) for i, (a, ba) in enumerate(boxes) for b, bb in boxes[i + 1:]
                if ba[0] < bb[2] and bb[0] < ba[2] and ba[1] < bb[3] and bb[1] < ba[3]]
    checks["layout"] = {"status": _status(not overlaps), "overlapping_bounding_boxes": overlaps}

    used, problems = {}, []
    for seam in seams:
        for end in ("a", "b"):
            ref = seam[end]
            piece = pieces[ref["pattern_order"]]
            count = len(piece.edges)
            if not 0 <= ref["line"] < count or piece.line_names()[ref["line"]] != ref["line_name"]:
                problems.append("%s.%s: line %d is not %s" % (seam["name"], end, ref["line"], ref["line_name"]))
            key = (ref["pattern_order"], ref["line"])
            if key in used:
                problems.append("%s and %s both sew %s line %d" % (used[key], seam["name"], piece.name, ref["line"]))
            used[key] = seam["name"]
    corner_counts = {p.name: sum(1 for _, _, kind in p.outline if kind == "corner") for p in pieces}
    line_counts = {p.name: len(p.edges) for p in pieces}
    problems += ["%s: %d corners but %d lines" % (n, corner_counts[n], line_counts[n]) for n in corner_counts if corner_counts[n] != line_counts[n]]
    checks["line_references"] = {"status": _status(not problems), "problems": problems, "sewable_lines": line_counts}

    tol = plan["seam_tolerance_mm"]
    rows = []
    for seam in seams:
        expected = seam["length_a_mm"] * (1 + (seam["intended_ease_pct"] or 0) / 100.0)
        deviation = seam["length_b_mm"] - expected
        rows.append({"name": seam["name"], "kind": seam["kind"], "length_a_mm": seam["length_a_mm"], "length_b_mm": seam["length_b_mm"],
                     "intended_ease_pct": seam["intended_ease_pct"], "deviation_mm": _r(deviation, 4), "status": _status(abs(deviation) <= tol)})
    checks["seam_lengths"] = {"status": _status(all(r["status"] == "pass" for r in rows)), "tolerance_mm": tol,
                              "seams": [r for r in rows if r["kind"] == "seam"]}
    darts = [r for r in rows if r["kind"] == "dart"]
    checks["darts"] = {"status": _status(all(r["status"] == "pass" for r in darts)), "tolerance_mm": tol, "count": len(darts),
                       "legs": [{"name": r["name"], "leg_a_mm": r["length_a_mm"], "leg_b_mm": r["length_b_mm"], "status": r["status"]} for r in darts]}

    if "sleeve_cap" in draft_.extra:
        cap = draft_.extra["sleeve_cap"]
        sides = {}
        for side in ("l", "r"):
            front = next(s for s in seams if s["name"] == "armhole-front-" + side)
            back = next(s for s in seams if s["name"] == "armhole-back-" + side)
            ef = 100 * (front["length_b_mm"] / front["length_a_mm"] - 1)
            eb = 100 * (back["length_b_mm"] / back["length_a_mm"] - 1)
            total = 100 * ((front["length_b_mm"] + back["length_b_mm"]) / (front["length_a_mm"] + back["length_a_mm"]) - 1)
            # 0.01 percentage points absorb the 0.001 mm rounding of the sent coordinates at the range ends.
            ok = all(-0.01 <= e <= 8.01 and abs(e - cap["configured_ease_pct"]) <= 0.05 for e in (ef, eb, total))
            sides[side] = {"front_ease_pct": _r(ef, 3), "back_ease_pct": _r(eb, 3), "total_ease_pct": _r(total, 3), "status": _status(ok)}
        checks["sleeve_cap_ease"] = {"status": _status(all(v["status"] == "pass" for v in sides.values())), "allowed_pct": [0, 8],
                                     "configured_pct": cap["configured_ease_pct"], "cap_height_mm": _r(cap["cap_height_mm"]),
                                     "cap_top_shift_mm": _r(cap["cap_top_shift_mm"]), "sleeves": sides}

    gtol = plan["girth_tolerance_mm"]
    levels, ok = {}, True
    for level, target in draft_.targets.items():
        holders = [p for p in pieces if level in p.levels]
        drafted = sum(p.girth(level) for p in holders)
        good = abs(drafted - target["target_mm"]) <= gtol
        ok &= good
        levels[level] = {"drafted_mm": _r(drafted), "target_mm": _r(target["target_mm"]), "difference_mm": _r(drafted - target["target_mm"], 4),
                         "measurement": target["measurement"], "ease_mm": _r(target["ease_mm"]), "pieces": [p.name for p in holders],
                         "status": _status(good)}
    for name, minimum in draft_.minimums.items():
        holders = [p for p in pieces if minimum["level"] in p.levels]
        drafted = sum(p.girth(minimum["level"]) for p in holders)
        need = draft_.measurements[minimum["measurement"]] + minimum["min_ease_mm"]
        good = drafted >= need - gtol
        ok &= good
        levels[name] = {"drafted_mm": _r(drafted), "minimum_mm": _r(need), "ease_mm": _r(drafted - draft_.measurements[minimum["measurement"]]),
                        "measurement": minimum["measurement"], "pieces": [p.name for p in holders], "status": _status(good)}
    checks["girths"] = {"status": _status(ok), "tolerance_mm": gtol, "levels": levels}

    rows = []
    for seam in seams:
        pa, pb = pieces[seam["a"]["pattern_order"]], pieces[seam["b"]["pattern_order"]]
        oa, ob = (1 if signed_area([(x, y) for x, y, _ in p.outline]) > 0 else -1 for p in (pa, pb))
        predicted = rule_directions(oa, ob)
        actual = (seam["direction_a"], seam["direction_b"])
        rows.append({"name": seam["name"], "orientation_a": "ccw" if oa > 0 else "cw", "orientation_b": "ccw" if ob > 0 else "cw",
                     "from_corner_match": list(actual), "from_orientation_rule": list(predicted), "status": _status(actual == predicted)})
    checks["directions"] = {"status": _status(all(r["status"] == "pass" for r in rows)), "rule": DIRECTION_RULE, "seams": rows}

    try:
        problems = blocks_schema.validate_steps(steps)
        checks["steps_schema"] = {"status": _status(not problems), "catalog": str(blocks_schema.CATALOG), "problems": problems}
    except FileNotFoundError:
        checks["steps_schema"] = {"status": "not_run", "reason": "bridge/commands.json not found"}
    checks["passed"] = all(v["status"] != "fail" for v in checks.values() if isinstance(v, dict))
    return checks


def draft(garment, measurements, options=None, arrangement_points=None):
    """Draft a garment block and return the buildable plan (see the module docstring)."""
    if garment not in GARMENTS:
        raise DraftError("unknown garment %r (available: %s)" % (garment, ", ".join(GARMENTS)))
    drafter, required = GARMENTS[garment]
    garment_opts, plan = resolve_options(garment, options)
    required_keys = required(garment_opts)
    used, unrecognized = resolve_measurements(garment, measurements, required_keys)
    draft_ = drafter(used, garment_opts)
    draft_.measurements = used
    pieces = _layout(draft_.pieces, plan["layout_gap_mm"])
    by_key = {p.key: k for k, p in enumerate(pieces)}

    points = normalize_arrangement(arrangement_points)
    overrides = plan["arrangement_overrides"] or {}
    unknown = sorted(set(overrides) - set(by_key))
    if unknown:
        raise DraftError("arrangement_overrides name unknown pieces: %s (pieces: %s)" % (", ".join(unknown), ", ".join(by_key)))
    arrangement, missing = [], []
    for order, piece in enumerate(pieces):
        name = overrides.get(piece.key, draft_.placement[piece.key])
        if name not in points:
            missing.append("%s -> %s" % (piece.name, name))
            continue
        arrangement.append({"pattern_order": order, "pattern_name": piece.name, "point_name": name,
                            "arrangement_index": points[name], "shape_style": plan["shape_style"]})
    if missing:
        raise DraftError("arrangement points not in the avatar's list: %s" % "; ".join(missing))

    seams = []
    for spec in draft_.seams:
        pa, pb = pieces[by_key[spec.a[0]]], pieces[by_key[spec.b[0]]]
        da, db = matched_directions(pa, spec.a[1], pb, spec.b[1], spec.match)
        la, lb = pa.line_length(spec.a[1]), pb.line_length(spec.b[1])
        seams.append({"name": spec.name, "kind": spec.kind,
                      "a": {"pattern_order": by_key[spec.a[0]], "pattern_name": pa.name, "line": pa.line_index(spec.a[1]), "line_name": spec.a[1]},
                      "b": {"pattern_order": by_key[spec.b[0]], "pattern_name": pb.name, "line": pb.line_index(spec.b[1]), "line_name": spec.b[1]},
                      "direction_a": da, "direction_b": db, "length_a_mm": _r(la), "length_b_mm": _r(lb), "difference_mm": _r(lb - la),
                      "intended_ease_pct": spec.ease_pct, "corner_match": spec.match})
    steps = build_steps(garment, pieces, seams, arrangement, plan)
    checks = _checks(draft_, pieces, seams, plan, steps)

    sewn = {(s[e]["pattern_order"], s[e]["line"]) for s in seams for e in ("a", "b")}
    patterns = []
    for order, piece in enumerate(pieces):
        x0, y0, x1, y1 = piece.bbox()
        lines = [{"index": i, "name": e.name, "start_corner": e.start, "end_corner": piece.edges[(i + 1) % len(piece.edges)].start,
                  "length_mm": _r(piece.line_length(e.name)), "curved": bool(e.via)} for i, e in enumerate(piece.edges)]
        patterns.append({"order": order, "index": plan["base_index"] + order, "key": piece.key, "name": piece.name,
                         "outline": _md_outline(piece), "lines": lines,
                         "open_lines": [line["name"] for line in lines if (order, line["index"]) not in sewn],
                         "dimensions": {"width_mm": _r(x1 - x0), "height_mm": _r(y1 - y0), **{k: _r(v) for k, v in piece.dims.items()}},
                         "area_mm2": _r(piece.area(), 1), "orientation": checks["outlines"]["patterns"][piece.name]["orientation"],
                         "girth_levels": {name: _level_out(level) for name, level in piece.levels.items()}})
    options_out = {**garment_opts, **{k: (_r(v) if isinstance(v, float) else v) for k, v in draft_.resolved.items()}}
    ease = {k: v for k, v in options_out.items() if "ease" in k and v is not None}
    ease.update({"girth_" + level: _r(t["ease_mm"]) for level, t in draft_.targets.items()})
    return {
        "schema": "garment-block-plan/1",
        "garment": garment,
        "frame": "millimetres, MD 2D pattern frame with y up; every piece counter-clockwise (drawn from its face side)",
        "pattern_index_rule": "pattern.create appends at the current pattern count: order k -> index base_index + k "
                              "(base_index %d%s)" % (plan["base_index"], ", scene_setup opens an empty project" if plan["scene_setup"] else ""),
        "measurements_required": required_keys,
        "measurements_used": used,
        "measurements_unrecognized": unrecognized,
        "measurements_derived": {k: _r(v) for k, v in draft_.derived.items()},
        "measurement_definitions": {k: v for k, v in MEASUREMENT_NOTES.items() if k in used or k in draft_.derived},
        "ease": ease,
        "options": options_out,
        "plan_options": plan,
        "assumptions": draft_.assumptions,
        "patterns": patterns,
        "seams": seams,
        "arrangement": arrangement,
        "checks": checks,
        "steps": steps,
    }


def _read_json(path):
    with open(path) as fh:
        return json.load(fh)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Draft a parametric garment block into an MD build plan (JSON on stdout).")
    parser.add_argument("--garment", required=True, choices=sorted(GARMENTS))
    parser.add_argument("--measurements", required=True, help="JSON object of body measurements in mm (null = unknown)")
    parser.add_argument("--options", help="JSON object of garment and plan options")
    parser.add_argument("--arrangement", help="arrangement points: {name: index}, [{index, name}] or an md_arrangement_list result")
    parser.add_argument("--steps-only", action="store_true", help="print only the md_recipe_start steps")
    parser.add_argument("--output", help="write the JSON here instead of stdout")
    args = parser.parse_args(argv)
    try:
        plan = draft(args.garment, _read_json(args.measurements), _read_json(args.options) if args.options else None,
                     _read_json(args.arrangement) if args.arrangement else None)
    except DraftError as error:
        print(json.dumps({"error": str(error), **({"missing": error.missing} if isinstance(error, MissingMeasurementsError) else {})}), file=sys.stderr)
        return 1
    text = json.dumps(plan["steps"] if args.steps_only else plan, indent=1) + "\n"
    if args.output:
        Path(args.output).write_text(text)
    else:
        sys.stdout.write(text)
    return 0 if plan["checks"]["passed"] else 2


if __name__ == "__main__":
    sys.exit(main())
