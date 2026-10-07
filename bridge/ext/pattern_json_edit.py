"""Typed pattern-JSON edits (pattern.json.edit): single button heads and buttonholes, seam fold angle/strength.

MD 2026.1.219 has no working API for these (AddButtonToPattern/AddButtonHoleToPattern are constant-false stubs, fold
data has no setter), but ExportPatternJSON carries them and ImportPatternJSON applies them. MD validates nothing on
import, so every operation is checked here before any mutation; the edit runs through the shared round trip
(Dispatcher.pattern_json_roundtrip: recovery archive, import, physics restore) and is read back by a fresh export and
GetButtonPairInfoAsJson.

Structures, all from live MD exports (2026-10-07):
- ButtonHeadList / ButtonHoleList entries {"fOffSetX", "fOffSetY", "fAngle"}: mm in the frame of the pattern's
  ShapeInfo points (the pattern.create frame). PlaceButtonPairsOnEdge reports the same values as worldX/worldY, and a
  head at (100, 200) on a 0..200 x 0..400 piece measured 100 mm from the edge (live 2026-10-07).
- SeamLinePairGroupList[].FoldData {"iAngle": 180, "iStrength": 5} (integers). MD manual: angle 0..360 with 180 flat,
  strength 0..20, both fixed on turned seams ("bIsTurned"). libCloScene also knows "bRenderFolded" (passed through).
Notches (NotchList) and seam allowances (OuterSeamAllowanceList) pass through unchanged and are counted on readback:
no MD export with entries exists to establish their structure, and no API creates them.
"""
import math

BridgeError = core.BridgeError  # noqa: F821  (injected by the dispatcher loader)
OUTLINE_MIN_CLEARANCE_MM = core.OUTLINE_MIN_CLEARANCE_MM  # noqa: F821
point_in_polygon = core.point_in_polygon  # noqa: F821
boundary_distance = core.boundary_distance  # noqa: F821
_native_json = core._native_json  # noqa: F821
_short = core._short  # noqa: F821

LISTS = {"button": "ButtonHeadList", "buttonhole": "ButtonHoleList"}
ENTRY_KEYS = ("fOffSetX", "fOffSetY", "fAngle")
FOLD_KEYS = {"iAngle", "iStrength", "bRenderFolded"}
# op -> (required fields, optional fields); "op" itself is implied.
OP_FIELDS = {"button_add": ({"pattern", "x_mm", "y_mm"}, {"angle_deg"}),
             "buttonhole_add": ({"pattern", "x_mm", "y_mm"}, {"angle_deg"}),
             "button_move": ({"pattern", "item"}, {"x_mm", "y_mm", "angle_deg"}),
             "buttonhole_move": ({"pattern", "item"}, {"x_mm", "y_mm", "angle_deg"}),
             "button_remove": ({"pattern", "item"}, set()),
             "buttonhole_remove": ({"pattern", "item"}, set()),
             "fold_set": ({"seam_group"}, {"fold_angle_deg", "fold_strength"})}
READBACK_TOLERANCE_MM = 1e-3
COINCIDENT_MM = 0.5
SHIFT_NOTE = ("ImportPatternJSON creates every button head as a trim ahead of all patterns in MD's trim-inclusive pattern index "
              "space (live MD 2026.1.219: GetAddlThicknessCollisionValue(0..k-1) read the k heads, AddGraphicStyleToPatternV2 on "
              "pattern 1 answered 'not a real pattern' with two heads, unchanged after save and reopen). Afterwards graphics and "
              "collision thickness must not be set by pattern index, and readable pattern physics are not restored.")


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def check_operations(operations):
    """Field combinations per op (the schema keeps one flat item shape); nothing native has run yet."""
    for n, op in enumerate(operations):
        required, optional = OP_FIELDS[op["op"]]
        given = set(op) - {"op"}
        missing, extra = sorted(required - given), sorted(given - required - optional)
        if missing or extra:
            raise BridgeError("invalid_arguments", "operations[%d] (%s) has missing or foreign fields" % (n, op["op"]),
                              {"missing": missing, "not_allowed": extra, "allowed": sorted(required | optional)})
        if (op["op"].endswith("_move") or op["op"] == "fold_set") and not given & optional:
            raise BridgeError("invalid_arguments", "operations[%d] (%s) changes nothing" % (n, op["op"]), {"one_of": sorted(optional)})


def entry_tuple(entry, where):
    if not isinstance(entry, dict) or set(entry) != set(ENTRY_KEYS) or not all(is_number(entry[key]) for key in ENTRY_KEYS):
        raise BridgeError("precondition_failed", "Unrecognized button/buttonhole entry in the exported JSON; only "
                          "{fOffSetX, fOffSetY, fAngle} entries are evidenced for MD 2026.1.219", {"where": where, "entry": _short(entry)})
    return tuple(float(entry[key]) for key in ENTRY_KEYS)


def outline_of(self, pattern, name):
    loop = self.json_line_loop((pattern.get("ShapeInfo") or {}).get("LineList")) if isinstance(pattern.get("ShapeInfo"), dict) else None
    if not loop or len(loop) < 3:
        raise BridgeError("precondition_failed", "The exported pattern has no readable ShapeInfo outline to validate positions against", {"pattern": name})
    points = [(x, y) for x, y, _ in loop]
    curved = any(kind != "Straight" for _, _, kind in loop)
    extent = max(max(p[0] for p in points) - min(p[0] for p in points), max(p[1] for p in points) - min(p[1] for p in points))
    # Spline outlines are known only by their control points; demand more clearance from that polygon.
    clearance = max(OUTLINE_MIN_CLEARANCE_MM, 0.02 * extent) if curved else OUTLINE_MIN_CLEARANCE_MM
    return {"points": points, "curved": curved, "clearance_mm": clearance}


def check_position(outline, x, y, where):
    inside = point_in_polygon((x, y), outline["points"])
    distance = boundary_distance((x, y), outline["points"])
    if not inside or distance < outline["clearance_mm"]:
        xs, ys = [p[0] for p in outline["points"]], [p[1] for p in outline["points"]]
        raise BridgeError("invalid_geometry", "Button/buttonhole position must lie inside the pattern outline with clearance (pattern.create frame, mm)",
                          {"where": where, "xy_mm": [x, y], "inside_outline": inside, "distance_to_outline_mm": round(distance, 3),
                           "required_clearance_mm": outline["clearance_mm"], "curved_outline": outline["curved"],
                           "outline_bbox_mm": {"minX": min(xs), "maxX": max(xs), "minY": min(ys), "maxY": max(ys)}})
    return round(distance, 3)


def fold_values(group, name):
    fold = group.get("FoldData")
    if not isinstance(fold, dict) or not set(fold) <= FOLD_KEYS or not {"iAngle", "iStrength"} <= set(fold) \
            or not all(isinstance(fold[key], int) and not isinstance(fold[key], bool) for key in ("iAngle", "iStrength")):
        raise BridgeError("precondition_failed", "Unrecognized FoldData in the exported seam group; only integer {iAngle, iStrength} is evidenced",
                          {"seam_group": name, "fold_data": _short(fold)})
    return fold


def same_entries(expected, actual):
    a, b = sorted(expected), sorted(actual)
    return len(a) == len(b) and all(all(abs(p - q) <= READBACK_TOLERANCE_MM for p, q in zip(u, v)) for u, v in zip(a, b))


class Commands:
    def pattern_json_edit(self, command):
        operations = command["operations"]
        check_operations(operations)
        count = self.before["pattern_count"]
        bad = [op["pattern"] for op in operations if "pattern" in op and not 0 <= op["pattern"] < count]
        if bad:
            raise BridgeError("object_not_found", "Invalid pattern index", {"indices": bad, "pattern_count": count})
        names = [self.api("pattern_api", "GetPatternPieceName", i) for i in range(count)]
        if len(set(names)) != len(names):
            raise BridgeError("precondition_failed", "Pattern names are not unique; the JSON entries cannot be matched to scene indices safely",
                              {"duplicated": sorted({n for n in names if names.count(n) > 1})})
        seams = []
        if any(op["op"] == "fold_set" for op in operations):
            seams = [self.api("pattern_api", "GetSeamlinePairGroupName", n) for n in range(self.api("pattern_api", "GetSeamlinePairGroupCount"))]
            for op in operations:
                if op["op"] == "fold_set" and not 0 <= op["seam_group"] < len(seams):
                    raise BridgeError("object_not_found", "Seam group index does not exist", {"seam_group": op["seam_group"], "seam_group_count": len(seams)})
                if op["op"] == "fold_set" and seams.count(seams[op["seam_group"]]) > 1:
                    raise BridgeError("precondition_failed", "Seam group names are not unique; the JSON entry cannot be matched safely",
                                      {"seam_group": op["seam_group"], "name": seams[op["seam_group"]]})
        graphics = self.graphic_style_inventory()
        if graphics != 0:
            raise BridgeError("precondition_failed", "ImportPatternJSON drops every graphic style (live MD 2026.1.219: 1 -> 0); "
                              "edit the pattern JSON before adding graphics" if graphics else "The graphic style inventory is unreadable; "
                              "ImportPatternJSON would drop graphic styles unnoticed", {"graphic_styles": graphics})
        accept_shift = command.get("accept_button_index_shift", False)

        def edit(document):
            if document.get("Unit") != "mm":
                raise BridgeError("precondition_failed", "The exported pattern JSON is not in millimetres", {"unit": _short(document.get("Unit"))})
            entries = {p.get("Name"): p for p in document["PatternList"] if isinstance(p, dict)}
            if sorted(map(str, entries)) != sorted(map(str, names)) or len(entries) != len(document["PatternList"]):
                raise BridgeError("precondition_failed", "Patterns in the exported JSON do not match the scene's patterns",
                                  {"scene": names[:200], "json": [_short(p.get("Name") if isinstance(p, dict) else p) for p in document["PatternList"]][:200]})
            lists = {name: {kind: [entry_tuple(e, name + "." + key) for e in (pattern.get(key) or [])] for kind, key in LISTS.items()}
                     for name, pattern in entries.items()}
            outlines, applied, folds = {}, [], {}
            groups = document.get("SeamLinePairGroupList") if isinstance(document.get("SeamLinePairGroupList"), list) else []
            for n, op in enumerate(operations):
                where = "operations[%d]" % n
                if op["op"] == "fold_set":
                    name = seams[op["seam_group"]]
                    found = [g for g in groups if isinstance(g, dict) and g.get("Name") == name]
                    if len(found) != 1:
                        raise BridgeError("precondition_failed", "The seam group is not exactly once in the exported JSON", {"seam_group": name, "found": len(found)})
                    if found[0].get("bIsTurned") is True:
                        raise BridgeError("precondition_failed", "Fold angle and strength are fixed on turned seams (bIsTurned)", {"seam_group": name})
                    fold = fold_values(found[0], name)
                    before = {"angle_deg": fold["iAngle"], "strength": fold["iStrength"]}
                    fold["iAngle"] = int(op.get("fold_angle_deg", fold["iAngle"]))
                    fold["iStrength"] = int(op.get("fold_strength", fold["iStrength"]))
                    folds[name] = {"seam_group": op["seam_group"], "name": name, "angle_deg": fold["iAngle"], "strength": fold["iStrength"]}
                    applied.append({"op": op["op"], "seam_group": op["seam_group"], "name": name, "before": before,
                                    "after": {"angle_deg": fold["iAngle"], "strength": fold["iStrength"]}})
                    continue
                kind, action = op["op"].rsplit("_", 1)
                name = names[op["pattern"]]
                items = lists[name][kind]
                if action != "add" and not 0 <= op["item"] < len(items):
                    raise BridgeError("object_not_found", "%s item does not exist on the pattern" % kind, {"where": where, "pattern": op["pattern"],
                                                                                                         "item": op["item"], "count": len(items)})
                if action == "remove":
                    old = items.pop(op["item"])
                    applied.append({"op": op["op"], "pattern": op["pattern"], "name": name, "item": op["item"], "removed": list(old)})
                    continue
                old = items[op["item"]] if action == "move" else (None, None, 0.0)
                x, y = float(op.get("x_mm", old[0])), float(op.get("y_mm", old[1]))
                angle = float(op.get("angle_deg", old[2]))
                if name not in outlines:
                    outlines[name] = outline_of(self, entries[name], name)
                distance = check_position(outlines[name], x, y, where)
                if action == "add":
                    items.append((x, y, angle))
                else:
                    items[op["item"]] = (x, y, angle)
                applied.append({"op": op["op"], "pattern": op["pattern"], "name": name, "item": len(items) - 1 if action == "add" else op["item"],
                                "xy_mm": [x, y], "angle_deg": angle, "distance_to_outline_mm": distance})
            for name, kinds in lists.items():
                for kind, items in kinds.items():
                    for i, a in enumerate(items):
                        for j in range(i + 1, len(items)):
                            if math.dist(a[:2], items[j][:2]) < COINCIDENT_MM:
                                raise BridgeError("invalid_geometry", "Two %ss of one pattern would coincide; they could not be told apart" % kind,
                                                  {"pattern": name, "items": [i, j], "xy_mm": list(a[:2])})
            heads = sum(len(kinds["button"]) for kinds in lists.values())
            if heads and accept_shift is not True:
                raise BridgeError("precondition_failed", "The edited document has button heads. " + SHIFT_NOTE + " Set accept_button_index_shift=true "
                                  "to proceed, or use md_button_pairs for button pairs on sewn flat pieces", {"button_heads": heads})
            for name, kinds in lists.items():
                for kind, key in LISTS.items():
                    entries[name][key] = [dict(zip(ENTRY_KEYS, values)) for values in kinds[kind]]
            return {"lists": lists, "folds": folds, "applied": applied,
                    "counts": {name: {key: len(entries[name].get(key) or []) for key in ("NotchList", "OuterSeamAllowanceList")} for name in entries},
                    "seam_names": sorted(str(g.get("Name")) for g in groups if isinstance(g, dict))}

        trip = self.pattern_json_roundtrip(command["recovery_path"], ".edited", edit, "json-edit")
        expected, after = trip["summary"], trip["after_document"]
        if not isinstance(after, dict) or not isinstance(after.get("PatternList"), list):
            raise self.roundtrip_failure(trip, "The pattern JSON readback export failed; the edit is not verified", {})
        after_entries = {p.get("Name"): p for p in after["PatternList"] if isinstance(p, dict)}
        checks, mismatched = {}, {}
        for name, kinds in expected["lists"].items():
            pattern = after_entries.get(name) or {}
            for kind, key in LISTS.items():
                actual = [tuple(float(e.get(k, math.nan)) if isinstance(e, dict) and is_number(e.get(k)) else math.nan for k in ENTRY_KEYS)
                          for e in pattern.get(key) or []]
                checks[name + "." + key] = "matched" if same_entries(kinds[kind], actual) else "mismatch"
                if checks[name + "." + key] == "mismatch":
                    mismatched[name + "." + key] = {"expected": [list(v) for v in kinds[kind]][:100], "after": [list(v) for v in actual][:100]}
            for key, before in expected["counts"][name].items():
                now = len(pattern.get(key) or [])
                checks[name + "." + key + ".count"] = "matched" if now == before else "mismatch"
                if now != before:
                    mismatched[name + "." + key + ".count"] = {"expected": before, "after": now}
        groups = [g for g in after.get("SeamLinePairGroupList") or [] if isinstance(g, dict)]
        seam_names_after = sorted(str(g.get("Name")) for g in groups)
        checks["seam_group_names"] = "matched" if seam_names_after == expected["seam_names"] else "mismatch"
        if checks["seam_group_names"] == "mismatch":
            mismatched["seam_group_names"] = {"expected": expected["seam_names"][:200], "after": seam_names_after[:200]}
        for name, fold in expected["folds"].items():
            data = next((g.get("FoldData") for g in groups if g.get("Name") == name), None)
            actual = {"angle_deg": data.get("iAngle"), "strength": data.get("iStrength")} if isinstance(data, dict) else None
            ok = actual == {"angle_deg": fold["angle_deg"], "strength": fold["strength"]}
            checks["fold." + name] = "matched" if ok else "mismatch"
            if not ok:
                mismatched["fold." + name] = {"expected": fold, "after": actual}
        base_lines = trip["base_lines"]["readback"]
        checks["base_lines"] = base_lines["status"]
        if base_lines["status"] == "mismatch":
            mismatched["base_lines"] = base_lines
        totals = {"heads": sum(len(k["button"]) for k in expected["lists"].values()), "holes": sum(len(k["buttonhole"]) for k in expected["lists"].values())}
        raw, reason = self.try_api("utility_api", "GetButtonPairInfoAsJson", 50.0, 5.0)
        info = _native_json(raw) if reason is None else None
        native = {"heads": info.get("buttonHeadCount"), "holes": info.get("buttonHoleCount")} if isinstance(info, dict) and "raw" not in info else None
        checks["native_button_counts"] = "readback_unavailable" if native is None else "matched" if native == totals else "mismatch"
        if checks["native_button_counts"] == "mismatch":
            mismatched["native_button_counts"] = {"expected": totals, "after": native}
        if mismatched:
            raise self.roundtrip_failure(trip, "The pattern JSON readback differs from the edit", {"mismatched": mismatched})
        heads = trip["button_heads_imported"]
        side_effects = ["the scene was replaced: 3D drape reset (patterns at their arrangement points), arrangement shape style back to Curved; simulate again",
                        "the document is unsaved (project path cleared); save it with document.save"]
        if trip["fabrics"]["status"] != "matched":
            side_effects.append("the fabric list differs from before the import (see fabrics: names_before/names_after)")
        if heads:
            side_effects.append("readable pattern physics were not restored (index space shifted by the imported button heads); see physics_not_restored")
        result = {"operations_applied": expected["applied"], "recovery": trip["recovery"], "edited_json": trip["edited_json"],
                  "patterns": [{"index": i, "name": name, "button_heads": [list(v) for v in expected["lists"][name]["button"]],
                                "buttonholes": [list(v) for v in expected["lists"][name]["buttonhole"]]} for i, name in enumerate(names)],
                  "fold": list(expected["folds"].values()), "button_counts": {"json": totals, "native": native},
                  "base_lines": trip["base_lines"], "fabrics": trip["fabrics"], "physics_restored": trip["physics_restored"], "physics_not_restored": trip["physics_not_restored"],
                  "trim_index_shift": {"button_heads_ahead_of_patterns": heads, "note": SHIFT_NOTE} if heads else None,
                  "readback_checks": checks, "units": "mm in the pattern.create frame (pattern JSON ShapeInfo coordinates); angles in degrees",
                  "side_effects": side_effects}
        physics = trip["physics_checks"]
        level = self.settle_checks(physics, result, "Pattern physics restore readback mismatch") if physics else "verified"
        if checks["native_button_counts"] != "matched" or base_lines["status"] != "matched":
            level = "observed"
        verified = ["recovery_archive_saved", "native_returned_true", "pattern_names_and_order_preserved", "json_readback_button_lists",
                    "notch_and_seam_allowance_counts_preserved", "seam_group_names_preserved"]
        verified += [name for name, ok in (("json_readback_fold_data", bool(expected["folds"])),
                                           ("native_button_pair_counts", checks["native_button_counts"] == "matched"),
                                           ("base_line_not_duplicated", base_lines["status"] == "matched"),
                                           ("original_fabrics_restored", trip["fabrics"]["status"] == "matched"),
                                           ("physics_restore_readback", bool(physics))) if ok]
        unverified = ["visible button rotation from fAngle (live 2026-10-07: 90 degrees kept in JSON, not visibly rotated in 3D)",
                      "fold angle/strength effect on the simulated drape",
                      "write-only pattern flags (strengthen, freeze, hide_3d, lock) are reset by the import"]
        if checks["native_button_counts"] != "matched":
            unverified.append("native button counts (GetButtonPairInfoAsJson unreadable)")
        if base_lines["status"] != "matched":
            unverified.append("base line count after the import (no readable outline)")
        if trip["fabrics"]["status"] != "matched":
            unverified.append("fabric list after the import differs from before (see fabrics)")
        return result, self.verification(level, verified, "native_readback", unverified)


HANDLERS = {"pattern.json.edit": "pattern_json_edit"}
