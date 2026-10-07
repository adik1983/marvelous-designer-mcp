"""Seam removal. MD 2026.1.219 has no native seam-delete API (only AddSeamlinePairGroup/Partial and
getters), so sewing.remove round-trips the pattern JSON without the chosen seam groups (shared round trip:
Dispatcher.pattern_json_roundtrip, also used by pattern.json.edit).

Live MD 2026.1.219 (artifacts/placket-probe, artifacts/gidx, 2026-10-06): ImportPatternJSON of an edited
export keeps the avatar, the remaining seams, internal shapes, fabric assignment (by fabric UUID) and
segment topstitches, but re-places every pattern at its arrangement point (the 3D drape is lost),
prepends a default fabric "FABRIC 1" (fabric indices shift), drops graphic styles and resets per-pattern
physics that the JSON does not carry. Readable physics are restored; write-only flags (strengthen, freeze,
hide_3d, lock) cannot be read back. The exported copy of each pattern's base line is dropped before the
import, which otherwise duplicated the contour (2026-10-07). Documents with buttons are refused: the import
re-creates button heads as trims that take the first indices of the trim-inclusive pattern index space
(AddGraphicStyleToPatternV2 then reports "Pattern at index 0 is not a real pattern", collision-thickness
getters read the buttons). To place button pairs on pieces that must not stay sewn, tack them at a button
position instead (two short internal lines sewn together, see scripts/make_jacket_recipe.py).
"""

BridgeError = core.BridgeError  # noqa: F821  (injected by the dispatcher loader)
PHYSICS_WRITE_ONLY = core.PHYSICS_WRITE_ONLY  # noqa: F821


def seam_names(self):
    count = self.api("pattern_api", "GetSeamlinePairGroupCount")
    return [self.api("pattern_api", "GetSeamlinePairGroupName", n) for n in range(count)]


def button_counts(document):
    heads = holes = 0
    for pattern in document.get("PatternList") or []:
        if isinstance(pattern, dict):
            heads += len(pattern.get("ButtonHeadList") or [])
            holes += len(pattern.get("ButtonHoleList") or [])
    return {"heads": heads, "holes": holes}


class Commands:
    def sewing_remove(self, command):
        by_index, by_pair = "group_indices" in command, "between_patterns" in command
        if by_index == by_pair:
            raise BridgeError("invalid_arguments", "Give exactly one of group_indices or between_patterns")
        names = seam_names(self)
        if by_index:
            chosen = sorted(set(int(n) for n in command["group_indices"]))
            missing = [n for n in chosen if not 0 <= n < len(names)]
            if missing:
                raise BridgeError("object_not_found", "Seam group index does not exist", {"missing": missing, "seam_group_count": len(names)})
        else:
            a, b = (self.index(int(n)) for n in command["between_patterns"])
            if a == b:
                raise BridgeError("invalid_arguments", "between_patterns needs two different patterns")
            chosen = sorted(set(self.api("pattern_api", "GetSeamlinePairGroupListInPattern", a))
                            & set(self.api("pattern_api", "GetSeamlinePairGroupListInPattern", b)))
            if not chosen:
                raise BridgeError("object_not_found", "The two patterns share no seam group", {"patterns": [a, b]})
        removed = [names[n] for n in chosen]
        duplicated = sorted({name for name in removed if names.count(name) > 1})
        if duplicated:
            raise BridgeError("precondition_failed", "Seam group names are not unique, the JSON entries cannot be matched safely", {"duplicated_names": duplicated})

        def drop_seams(document):
            groups = document.get("SeamLinePairGroupList")
            if not isinstance(groups, list):
                raise BridgeError("verification_failed", "Pattern JSON export for the seam edit has no SeamLinePairGroupList")
            json_names = [group.get("Name") if isinstance(group, dict) else None for group in groups]
            if sorted(map(str, json_names)) != sorted(map(str, names)):
                raise BridgeError("precondition_failed", "Seam groups in the exported JSON do not match the scene's seam groups",
                                  {"scene": names[:200], "json": json_names[:200]})
            buttons = button_counts(document)
            if buttons["heads"] or buttons["holes"]:
                raise BridgeError("precondition_failed", "The document has buttons or buttonholes; ImportPatternJSON would re-create them as "
                                  "index-shifting trims (graphics then refuse the first patterns). Remove seams before placing buttons, or tack "
                                  "button pairs with two short internal lines sewn together instead of a removable seam", {"buttons": buttons})
            document["SeamLinePairGroupList"] = [group for group in groups if group.get("Name") not in removed]
            return {"buttons": buttons}

        trip = self.pattern_json_roundtrip(command["recovery_path"], ".seams-removed", drop_seams, "seams")
        remaining = seam_names(self)
        expected_remaining = [name for name in names if name not in removed]
        buttons_after = button_counts(trip["after_document"] or {})
        for ok, message, details in ((sorted(remaining) == sorted(expected_remaining), "Seam groups after the import differ from the expected remainder",
                                      {"expected": expected_remaining, "after": remaining}),
                                     (buttons_after == trip["summary"]["buttons"], "Button/buttonhole counts changed during the JSON round trip",
                                      {"before": trip["summary"]["buttons"], "after": buttons_after}),
                                     (trip["base_lines"]["readback"]["status"] != "mismatch", "Pattern base lines after the import differ from the expected count",
                                      trip["base_lines"]["readback"])):
            if not ok:
                raise self.roundtrip_failure(trip, message, details)
        graphics = trip["graphic_styles"]
        side_effects = ["3D drape reset: patterns re-placed at their arrangement points (simulate again)",
                        "the document is unsaved (project path cleared); save it with document.save"]
        if trip["fabrics"]["status"] != "matched":
            side_effects.append("the fabric list differs from before the import (see fabrics: names_before/names_after)")
        if graphics["before"] and graphics["after"] != graphics["before"]:
            side_effects.append("graphic styles dropped by the import (%s -> %s)" % (graphics["before"], graphics["after"]))
        result = {"removed_groups": [{"index": n, "name": names[n]} for n in chosen], "seam_group_count_before": len(names),
                  "seam_group_count_after": len(remaining), "recovery": trip["recovery"], "edited_json": trip["edited_json"],
                  "buttons": buttons_after, "physics_restored": trip["physics_restored"], "checks": trip["physics_checks"],
                  "base_lines": trip["base_lines"], "fabrics": trip["fabrics"], "graphic_styles": graphics, "side_effects": side_effects}
        checks = trip["physics_checks"]
        level = self.settle_checks(checks, result, "Pattern physics restore readback mismatch") if checks else "verified"
        verified = ["recovery_archive_saved", "native_returned_true", "pattern_names_and_order_preserved", "seam_group_names_after_import",
                    "button_counts_preserved", "physics_restore_readback"]
        unverified = ["write-only pattern flags (" + ", ".join(PHYSICS_WRITE_ONLY) + ") are reset by the import",
                      "graphics, zippers and seamline topstitches on removed seams"]
        if trip["base_lines"]["readback"]["status"] == "matched":
            verified.append("base_line_not_duplicated")
        else:
            unverified.append("base line count after the import (pattern JSON readback has no outline)")
        if trip["fabrics"]["status"] == "matched":
            verified.append("original_fabrics_restored")
        else:
            unverified.append("fabric list after the import differs from before (see fabrics)")
        return result, self.verification(level, verified, "native_readback", unverified)


HANDLERS = {"sewing.remove": "sewing_remove"}
