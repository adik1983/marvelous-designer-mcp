"""Avatar tools (MD 2026.1.219): read-only avatar/measurement/grading inspection, avatar management
(delete, activation, exports, smoothing, stiffness, textures, measurement imports, pattern-to-measure
attachments) and grading (size groups, quantity mix, offsets, paired avatars, grade rules).

Native semantics follow the CLO API reference (developer.clo3d.com list):
- GetAvatarTexureMap/SetAvatarTexureMap take a texture TYPE (0 BaseColor, 1 Metalness, 2 Normal,
  3 Glossiness, 4 Alpha, 5 Displacement), not an avatar index; the target avatar is undocumented.
- SetAvatarMeshTexture(shape name, mat mesh index 0 face/1 body/2 arm/3 leg, image path);
  SetAvatarOpacityMapByIndex(image path, mat shape index 0..3) (listed without module group).
- ImportAvatarMeasurement(csv path, avt path, options); ImportMeasurement takes a CSV file.
- SetAvatarSmooth level 1..3; SetAvatarSoftBodyStiffness 5000..10000, 0 disables soft body.
  MD 2026.1.219 (binary analysis): SetAvatarSoftBodyStiffness is the soft body switch (SetAvatarProperties
  ignores SoftBodySimulation) and is ignored while Divide Mesh is on; SetAvatarSmooth (level 0 turns Divide
  Mesh off) is ignored while soft body is on. Both conflicts are refused with precondition_failed.
- Every grading writer and most grading readers are constant no-op stubs in MD 2026.1.219
  (config/host.json stubbed_api): the dispatcher refuses them before any native call.
- Grading offsets: one [x, y] row per grading size, mm relative to the currently selected size
  (its row is the reference: [0, 0], scale [1, 1]); points/buttons in 2D window axes (Y up),
  graphics X right / Y down; graphic calls index the full pattern list (buttons/bindings included).
  Grading writes do not refresh the GUI grading widgets.
- Live MD Personal 2026.1.219: AddGradingSizeGroup(False) returned an invalid index and AddGradingSize
  returned False; the documented grading getters GetGradingSizeGroupCount, GetGradingSizeNameList,
  GetCurrentGradingSizeIndex and GetGradingPairedAvatar do not exist in this runtime.
- utility_api.GetAvatarOpacityMaps crashes MD 2026.1.219 (core HOST_CRASHING_SYMBOLS): never called.

RemovePatternFromAvatarMeasure no longer exists in 2026.1.219; detaching uses
SetPatternEdgeToAvatarMeasure(..., attach=False) (research inference). The pattern-to-avatar-measure
getters and SetPatternEdgeToAvatarMeasure are undocumented. Module globals of bridge/dispatcher.py
arrive as `core`.
"""
from __future__ import annotations

import math
from pathlib import Path

HANDLERS = {"avatar.inspect": "av_inspect", "avatar.manage": "av_manage", "grading": "av_grading"}

P = "pattern_api"
U = "utility_api"
E = "export_api"
# Documented ImportMeasurement / ImportAvatarMeasurement input: "Avatar Measurement CSV file".
MEASUREMENT_FILES = (".csv",)
# Documented ImportGradeRuleToSizeGroup input: a grade rule (.rul) file.
GRADE_RULE_FILES = (".rul",)
MEASUREMENT_FIELDS = ("measurementName", "measurementType", "value", "unit", "basicLength", "surfaceLength")
# Documented _textureType of Get/SetAvatarTexureMap (index = native value).
TEXTURE_TYPES = ("base_color", "metalness", "normal", "glossiness", "alpha", "displacement")
# Documented mat mesh / mat shape index of SetAvatarMeshTexture and SetAvatarOpacityMapByIndex.
BODY_PARTS = ("face", "body", "arm", "leg")
GENDERS = {0: "male", 1: "female", -1: "unknown"}
HOST_GRADING_NOTE = ("MD Personal 2026.1.219 provides no grading size groups (live: AddGradingSizeGroup(False) returned an "
                     "invalid index and AddGradingSize returned False); grading writes need a host with grading rule tables")
OFFSET_NOTE = ("one [x, y] row per grading size (size order; GetGradingSizeNameList is missing in MD 2026.1.219), mm relative to the "
               "currently selected size whose row reads [0, 0]; point/button/buttonhole: 2D window axes, Y up; graphic: X right, Y down; "
               "graphic scale: ratios, current size [1, 1]; empty: object not found or no grading")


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


def plain(value):
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (list, tuple)):
        return [plain(item) for item in list(value)[:5000]]
    if isinstance(value, dict):
        return {str(key): plain(item) for key, item in value.items()}
    return repr(value)[:200]


def rows_equal(expected, actual, tolerance=1e-3):
    try:
        return len(expected) == len(actual) and all(len(a) == len(b) and all(math.isclose(float(x), float(y), abs_tol=tolerance) for x, y in zip(a, b))
                                                    for a, b in zip(expected, actual))
    except (TypeError, ValueError):
        return False


def graded_rows_check(expected, actual, neutral):
    """Readback check of a documented per-size grading setter.

    One row per grading size; the currently selected size is the reference row (ignored by the
    setter, reads `neutral`: [0, 0] offsets, [1, 1] scale), so exactly one differing row that reads
    `neutral` still matches.
    """
    record = {"expected": expected, "actual": plain(actual)}
    if not isinstance(actual, (list, tuple)) or len(actual) != len(expected):
        return dict(record, status="mismatch")
    differing = [i for i, (a, b) in enumerate(zip(expected, actual)) if not rows_equal([a], [b])]
    if len(differing) == 1 and rows_equal([list(neutral)], [actual[differing[0]]]):
        record["reference_size_row"] = differing[0]
        differing = []
    return dict(record, status="mismatch" if differing else "matched")


def native_failed(dispatcher, data):
    status = dispatcher.native_status(data)
    return status in ("error", "failed", "fail", "failure") or (isinstance(data, dict) and data.get("success") is False)


INSPECT = {"avatars": ((), ("texture_types",)), "measurements": (("avatar_index",), ()),
           "measure_links": ((), ("avatar_index", "measure_names", "pattern_names", "pattern_index", "measure_name")),
           "grading": ((), ("size_group_index", "pattern_index", "point_index", "button_index", "buttonhole_index", "graphic_index"))}
MANAGE = {"delete": (("indices", "expected_names", "recovery_path"), ()),
          "activation": (("avatar_name", "active"), ()),
          "export_avt": (("path",), ("overwrite",)), "export_pose": (("path",), ("overwrite",)),
          "smooth": (("avatar_index", "level"), ()), "soft_body_stiffness": (("avatar_index", "stiffness"), ("disable_divide_mesh",)),
          "texture_map": (("texture_type", "path"), ()), "mesh_texture": (("shape_name", "body_part", "path"), ()),
          "opacity_map": (("path",), ("body_part",)),
          "import_measurement": (("path", "recovery_path"), ()), "import_smp": (("path", "recovery_path"), ()),
          "import_avatar_measurement": (("avatar_path", "path", "recovery_path"), ()),
          "attach_measure": (("pattern_index", "line_index", "measure_name"), ()),
          "edge_measure": (("pattern_index", "line_index", "measure_name", "attach"), ())}
GRADING = {"add_size_group": ((), ("assign_to_all_patterns",)), "add_size": (("size_group_index", "size_name"), ()),
           "set_quantity_mix": (("size_group_index", "quantities"), ()),
           "set_point_offsets": (("pattern_index", "point_indices", "rows"), ()),
           "set_button_offsets": (("button_index", "rows"), ()), "set_buttonhole_offsets": (("buttonhole_index", "rows"), ()),
           "set_graphic_offsets": (("graphic_index", "pattern_index", "rows"), ()),
           "set_graphic_scale": (("graphic_index", "pattern_index", "rows"), ()),
           "paired_avatar": (("size_index", "avatar_name"), ()), "paired_avatar_file": (("size_index", "path"), ()),
           "paired_avatar_sizing": (("size_index", "path"), ()), "import_grade_rule": (("size_group_index", "path"), ())}
# Documented reasons for a False return of the grading setters (CLO API reference).
GRADING_FALSE = {
    "AddGradingSize": "no grading table exists, the group index is out of range, or the size name is empty/duplicated",
    "SetGradingSizeQuantityMix": "the group index is invalid",
    "ImportGradeRuleToSizeGroup": "the group index is out of range, the file does not exist, or the .rul contains no valid size",
    "SetPatternPointsGradingPositionOffsets": "the pattern/point is not found, the pattern has no grading rule table, the row count does not "
                                              "match the grading size count, or a point's grading data is stale",
    "SetButtonGradingPositionOffsets": "the button is not found, no grading rule table exists, or the row count does not match the grading size count",
    "SetButtonHoleGradingPositionOffsets": "the buttonhole is not found, no grading rule table exists, or the row count does not match the grading size count",
    "SetGraphicGradingPositionOffsets": "the graphic/pattern is not found, the pattern has no grading rule table, or the row count does not match the "
                                        "grading size count",
    "SetGraphicGradingScaleRatios": "the graphic/pattern is not found, the pattern has no grading rule table, or the row count does not match the "
                                    "grading size count",
    "SetGradingPairedAvatar": "no grading table exists, the size index is out of range, or no scene avatar matches the name",
    "SetGradingPairedAvatarFromFile": "no grading table exists, the size index is out of range, or the .avt failed to load",
    "SetGradingPairedAvatarSizing": "no grading table or paired avatar exists for the size, the index is out of range, the avatar is not resizable, "
                                    "the .avs is missing/empty/unsupported (4.x v1/v2) or its gender/avatar ID does not match",
}


# The grading writer each action needs; refused up front when the host stubs it (config/host.json).
GRADING_NATIVE = {"add_size_group": "AddGradingSizeGroup", "add_size": "AddGradingSize", "set_quantity_mix": "SetGradingSizeQuantityMix",
                  "import_grade_rule": "ImportGradeRuleToSizeGroup", "set_point_offsets": "SetPatternPointsGradingPositionOffsets",
                  "set_button_offsets": "SetButtonGradingPositionOffsets", "set_buttonhole_offsets": "SetButtonHoleGradingPositionOffsets",
                  "set_graphic_offsets": "SetGraphicGradingPositionOffsets", "set_graphic_scale": "SetGraphicGradingScaleRatios",
                  "paired_avatar": "SetGradingPairedAvatar", "paired_avatar_file": "SetGradingPairedAvatarFromFile",
                  "paired_avatar_sizing": "SetGradingPairedAvatarSizing"}


def av_property_text(self, index, key):
    """One GetAvatarProperties value as lower-case text ("" when unreadable or absent)."""
    props, reason = self.try_api(U, "GetAvatarProperties", index)
    return str(props.get(key, "")).strip().lower() if reason is None and isinstance(props, dict) else ""


def av_soft_body_flag(self, index):
    """SoftBodySimulation from GetAvatarProperties as a bool ("0"/"1" live, "true/false" documented), or None."""
    return {"1": True, "true": True, "0": False, "false": False}.get(av_property_text(self, index, "SoftBodySimulation"))


def av_divide_mesh(self, index):
    """Divide Mesh (avatar smoothing) on/off from GetAvatarProperties["DivideMesh"] (any value but "0" is on), or None."""
    value = av_property_text(self, index, "DivideMesh")
    return None if not value else value not in ("0", "false")


class Commands:
    # ------------------------------------------------------------------
    # Helpers (av_ prefix: one namespace with the other extensions)
    # ------------------------------------------------------------------
    def av_names(self):
        count = self.api(E, "GetAvatarCount")
        names = self.api(E, "GetAvatarNameList")
        self.verify(isinstance(count, int) and isinstance(names, list) and len(names) == count, "Native avatar names do not match the avatar count")
        return names

    def av_index(self, value):
        names = self.av_names()
        if not 0 <= value < len(names):
            raise core.BridgeError("object_not_found", "Invalid avatar index", {"index": value, "avatar_count": len(names)})
        return int(value)

    def av_require_avatar(self, label):
        names = self.av_names()
        if not names:
            raise core.BridgeError("precondition_failed", label + " requires a loaded avatar")
        return names

    def av_measurements(self, index):
        raw = self.api(U, "GetAvatarMeasurements", index)
        self.verify(isinstance(raw, (list, tuple)), "GetAvatarMeasurements did not return a list")
        rows = []
        for item in raw:
            rows.append({field: plain(getattr(item, field, None)) for field in MEASUREMENT_FIELDS})
        return rows

    def av_measure_names(self):
        """Measure names over all avatars, or None when unreadable."""
        names = set()
        try:
            for index in range(min(len(self.av_names()), 20)):
                names.update(row["measurementName"] for row in self.av_measurements(index) if isinstance(row["measurementName"], str))
        except core.BridgeError:
            raise
        except Exception:
            return None
        return names

    def av_attachment(self, pattern, measure):
        raw, reason = self.try_api(P, "GetPatternEdgeToAvatarMeasureAttachment", pattern, measure)
        data = core._native_json(raw) if reason is None else None
        return data, reason

    def av_texture_match(self, paths, source_hash):
        """Whether one native-reported texture file has the source bytes (paths may be copies)."""
        if not isinstance(paths, (list, tuple)):
            return None, []
        observed = [self.texture_file(item) for item in paths if isinstance(item, str)]
        return any(item.get("sha256") == source_hash for item in observed), observed

    def av_image(self, value):
        path = self.path(value, core.IMAGE_EXTENSIONS, True)
        if path.stat().st_size > core.MAX_TEXTURE_BYTES:
            raise core.BridgeError("invalid_arguments", "Texture exceeds the 256 MiB observation limit")
        return path

    def av_group_mix(self, group):
        mix, reason = self.try_api(P, "GetGradingSizeQuantityMix", group)
        if reason is not None or not isinstance(mix, dict):
            raise core.BridgeError("object_not_found", "Size group is not readable (GetGradingSizeQuantityMix)", {"size_group_index": group, "reason": reason})
        return dict(mix)

    def av_refused(self, code, message, details, result=None):
        """Report a documented native failure return (False / -1) after the native call ran.

        Extension contract (docs/dev/extension-guide.md): native False/error returns raise
        verification_failed, which the dispatcher reports as partial (known progress, writer not
        blocked). The specific cause (unsupported_host_feature, precondition_failed) travels in
        details.refusal_code together with whether the scene observation stayed unchanged.
        """
        details = dict(details, refusal_code=code)
        try:
            after = self.state()
            details["scene_observation_unchanged"] = self.before is not None and after.get("observation_id") == self.before.get("observation_id")
        except core.BridgeError:
            raise
        except Exception as exc:
            details["scene_observation_unchanged"] = None
            details["state_reason"] = type(exc).__name__ + ": " + str(exc)[:200]
        raise core.BridgeError("verification_failed", message, details, result)

    def av_grading_refused(self, native, returned, details, empty_before=False, result=None):
        """Raise the documented False return of a grading setter with its reasons and the host note."""
        message = native + " returned " + repr(returned) + " (documented when " + GRADING_FALSE[native] + ")"
        if empty_before:
            message += "; the grading readback was empty before the call. " + HOST_GRADING_NOTE
        self.av_refused("precondition_failed", message, dict(details, native_function="pattern_api." + native, native_returned=plain(returned),
                                                             host_note=HOST_GRADING_NOTE), result)

    # ------------------------------------------------------------------
    # avatar.inspect (read-only)
    # ------------------------------------------------------------------
    def av_inspect(self, command):
        action = require_action(self, command, INSPECT)
        if action == "avatars":
            names = self.av_names()
            genders, gender_reason = self.try_api(E, "GetAvatarGenderList")
            gender_ok = gender_reason is None and isinstance(genders, (list, tuple)) and len(genders) == len(names)
            # utility_api.GetAvatarOpacityMaps crashes MD 2026.1.219 (core HOST_CRASHING_SYMBOLS): never read.
            rows = []
            for index, name in enumerate(names):
                row = {"index": index, "name": name}
                if gender_ok:
                    row["gender"] = GENDERS.get(genders[index], "undocumented value " + repr(genders[index])[:40])
                rows.append(row)
            maps = {}
            # Live MD 2026.1.219 read GetAvatarTexureMap(0) safely; other types are read only on request.
            for label in (command.get("texture_types") or ["base_color"]) if names else []:
                value, reason = self.try_api(U, "GetAvatarTexureMap", TEXTURE_TYPES.index(label))
                maps[label] = plain(value) if reason is None else {"unavailable": reason}
            result = {"avatars": rows, "gender_list": plain(genders) if gender_reason is None else {"unavailable": gender_reason},
                      "texture_maps": maps, "opacity_maps": {"unavailable": "GetAvatarOpacityMaps crashes MD 2026.1.219 and is never called"},
                      "notes": "gender: 0 male, 1 female, -1 unknown (documented). texture_maps: GetAvatarTexureMap per texture type (not per "
                               "avatar); which avatar they belong to is undocumented."}
            return result, self.verification("observed", ["native_reads"], "native_readback", ["avatar owning the texture maps"])
        if action == "measurements":
            index = self.av_index(command["avatar_index"])
            rows = self.av_measurements(index)
            return {"avatar_index": index, "measurements": rows, "count": len(rows)}, \
                self.verification("observed", ["native_measurement_read"], "native_readback", ["units per measurement (see unit field)"])
        if action == "measure_links":
            if ("pattern_index" in command) != ("measure_name" in command):
                raise core.BridgeError("invalid_arguments", "pattern_index and measure_name go together (edge attachment read)")
            result, errors = {}, {}
            for key, name, args in (("all_pairs", "GetAllPatternToAvatarMeasures", ()), ("attached_by_measure", "GetPatternsAttachedToAvatarMeasures", ())):
                value, reason = self.try_api(P, name, *args)
                result[key] = plain(value) if reason is None else None
                if reason is not None:
                    errors[key] = reason
            if "avatar_index" in command:
                result["by_avatar"] = plain(self.api(P, "GetPatternToAvatarMeasureByAvatar", self.av_index(command["avatar_index"])))
            if "measure_names" in command:
                result["by_measures"] = plain(self.api(P, "GetPatternToAvatarMeasureByMeasures", list(command["measure_names"])))
            if "pattern_names" in command:
                result["by_patterns"] = plain(self.api(P, "GetPatternToAvatarMeasureByPatterns", list(command["pattern_names"])))
            if "pattern_index" in command:
                data, reason = self.av_attachment(self.index(command["pattern_index"]), command["measure_name"])
                result["edge_attachment"] = data if reason is None else {"unavailable": reason}
            result.update(read_errors=errors, pair_order="(pattern name, avatar measure name) assumed (undocumented getters)",
                          attached_by_measure_format="documented: one map per measure, avatarMeasureName + comma-separated patternNames")
            return result, self.verification("observed", ["native_reads"], "native_readback", ["tuple order"])
        selectors = [key for key in ("size_group_index", "point_index", "button_index", "buttonhole_index", "graphic_index") if key in command]
        if not selectors:
            raise core.BridgeError("invalid_arguments", "action=grading needs size_group_index, point_index, button_index, buttonhole_index or graphic_index")
        if ("point_index" in command or "graphic_index" in command) and "pattern_index" not in command:
            raise core.BridgeError("invalid_arguments", "point_index and graphic_index need pattern_index")
        if "pattern_index" in command and not ({"point_index", "graphic_index"} & command.keys()):
            raise core.BridgeError("invalid_arguments", "pattern_index needs point_index or graphic_index")
        result, checks = {}, ["native_reads"]
        if "size_group_index" in command:
            group = int(command["size_group_index"])
            mix = self.av_group_mix(group)
            total, reason = self.try_api(P, "GetGradingSizeTotalQuantity", group)
            result["size_group"] = {"index": group, "quantity_mix": mix, "total_quantity": total if reason is None else {"unavailable": reason}}
            if reason is None and all(isinstance(v, int) for v in mix.values()):
                result["size_group"]["total_matches_mix_sum"] = total == sum(mix.values())
                checks.append("total_vs_mix_sum_compared")
            if not mix:
                result["size_group"]["note"] = "Empty: no sizes or no such group. " + HOST_GRADING_NOTE
        pattern = self.index(command["pattern_index"]) if "pattern_index" in command else None
        reads = []
        if "point_index" in command:
            reads.append(("pattern_point_offsets", "GetPatternPointGradingPositionOffsets", (pattern, int(command["point_index"]))))
        if "button_index" in command:
            reads.append(("button_offsets", "GetButtonGradingPositionOffsets", (int(command["button_index"]),)))
        if "buttonhole_index" in command:
            reads.append(("buttonhole_offsets", "GetButtonHoleGradingPositionOffsets", (int(command["buttonhole_index"]),)))
        if "graphic_index" in command:
            graphic, _ = self.graphic_index(command["graphic_index"])
            reads += [("graphic_offsets", "GetGraphicGradingPositionOffsets", (graphic, pattern)),
                      ("graphic_scale_ratios", "GetGraphicGradingScaleRatios", (graphic, pattern))]
        for key, name, args in reads:
            value, reason = self.try_api(P, name, *args)
            result[key] = plain(value) if reason is None else {"unavailable": reason}
        result["notes"] = "Offset rows: " + OFFSET_NOTE + ". Graphic reads take (graphic style, pattern in full pattern list order)."
        return result, self.verification("observed", checks, "native_readback", ["size names per row (GetGradingSizeNameList missing in MD 2026.1.219)"])

    # ------------------------------------------------------------------
    # avatar.manage
    # ------------------------------------------------------------------
    def av_manage(self, command):
        action = require_action(self, command, MANAGE)
        return getattr(self, "av_manage_" + action)(command)

    def av_manage_delete(self, command):
        names = self.av_names()
        indices, expected = list(command["indices"]), list(command["expected_names"])
        if len(set(indices)) != len(indices) or len(indices) != len(expected):
            raise core.BridgeError("invalid_arguments", "indices must be unique and match expected_names one to one")
        for index, name in zip(indices, expected):
            if not 0 <= index < len(names) or names[index] != name:
                raise core.BridgeError("precondition_failed", "expected_names do not match the current avatars; re-read avatar.list",
                                       {"index": index, "expected": name, "actual": names[index] if 0 <= index < len(names) else None})
        backup = self.save({"path": str(self.path(command["recovery_path"], (".zprj",)))})["artifact"]
        returned = self.mutate(U, "DeleteAvatar", [int(i) for i in indices])
        remaining = [name for i, name in enumerate(names) if i not in indices]
        result = {"deleted": [{"index": i, "name": n} for i, n in zip(indices, expected)], "recovery": backup, "native_returned": returned,
                  "names_before": names}
        self.verify(returned is True, "Native DeleteAvatar returned " + repr(returned))
        after = self.av_names()
        result.update(names_after=after, note="Avatar indices above deleted ones shift down.")
        if after != remaining:
            raise core.BridgeError("verification_failed", "Remaining avatar names do not match", {"expected": remaining}, result)
        return result, self.verification("verified", ["recovery_archive_saved", "native_returned_true", "remaining_avatar_names"], "native_readback",
                                         ["garment effects of removing a collision avatar"])

    def av_manage_activation(self, command):
        name, active = command["avatar_name"], bool(command["active"])
        names = self.av_names()
        if names.count(name) != 1:
            raise core.BridgeError("object_not_found" if name not in names else "precondition_failed", "avatar_name must name exactly one avatar", {"avatars": names})
        returned = self.mutate(U, "SetAvatarActivation", name, active)
        result = {"avatar_name": name, "active": active, "native_returned": returned}
        self.verify(returned is True, "Native SetAvatarActivation returned " + repr(returned))
        return result, self.verification("observed", ["native_returned_true"], "native_return_only", ["activation state (no native getter)", "simulation effect"])

    def av_export(self, command, native, suffix):
        self.av_require_avatar(native)
        overwrite = bool(command.get("overwrite", False))
        target = self.artifact_path(command["path"], (suffix,))
        staged = self.stage_path(target, overwrite)
        if native == "ExportPose" and not str(staged).isascii():
            # Documented: "_filePath : target file path in ASCII" (ExportPoseW is the wide twin).
            raise core.BridgeError("invalid_arguments", "ExportPose needs an ASCII file path", {"staging_path": str(staged)})
        returned = self.mutate(E, native, str(staged))
        self.verify(returned != "", native + " returned an empty string (documented error return)")
        if not staged.is_file() and isinstance(returned, str) and returned:
            source = Path(returned)
            # Accept only an output inside our staging directory (e.g. an added extension).
            if source.is_file() and not source.is_symlink() and core._contained(source.resolve(), staged.parent):
                source.replace(staged)
        self.verify(staged.is_file() and staged.stat().st_size > 0, native + " wrote no file to the staging path")
        magic = staged.read_bytes()[:8].hex()
        artifact = self.promote(staged, target, overwrite)
        return {"artifact": artifact, "native_returned": returned, "magic_hex": magic, "avatars": self.av_names()}, \
            self.verification("observed", ["native_returned", "artifact_size_and_sha256"], "file_verified",
                              ["which avatar is exported (undocumented)", "file reopen fidelity"])

    def av_manage_export_avt(self, command):
        return self.av_export(command, "ExportAVT", ".avt")

    def av_manage_export_pose(self, command):
        return self.av_export(command, "ExportPose", ".pos")

    def av_manage_smooth(self, command):
        index, level = self.av_index(command["avatar_index"]), int(command["level"])
        if not 1 <= level <= 3:
            raise core.BridgeError("invalid_arguments", "level must be 1..3 (documented maximum subdivision level)")
        # MD 2026.1.219 (binary analysis): SetAvatarSmooth silently refuses to turn Divide Mesh on while soft body is on.
        if level > 0 and av_soft_body_flag(self, index) is True:
            raise core.BridgeError("precondition_failed", "Divide Mesh (avatar smoothing) cannot be turned on while soft body simulation is on: MD ignores "
                                   "SetAvatarSmooth in that state. Turn soft body off first (action soft_body_stiffness with stiffness 0).",
                                   {"avatar_index": index, "level": level, "soft_body_simulation": True})
        before, _ = self.try_api(U, "GetAvatarSubdivisionLevel", index)
        self.verify(self.mutate(U, "SetAvatarSmooth", index, level) is None, "Native SetAvatarSmooth returned an unexpected value")
        after, reason = self.try_api(U, "GetAvatarSubdivisionLevel", index)
        checks = {}
        readable = reason is None and isinstance(after, int) and not isinstance(after, bool)
        self.record_check(checks, "subdivision_level", level, after if readable else None, "int", reason or (None if readable else "not an integer"))
        result = {"avatar_index": index, "level": level, "subdivision_level_before": before, "subdivision_level_after": after,
                  "divide_mesh_after": av_divide_mesh(self, index), "checks": checks}
        verdict = self.settle_checks(checks, result, "Avatar subdivision level readback mismatch")
        # Live MD 2026.1.219: the getter read 1 while the avatar property DivideMesh was "0"; SetAvatarSmooth turned it on.
        return result, self.verification(verdict, ["native_getter_readback"], "native_readback",
                                         ["DivideMesh on/off (the getter reports the stored level)", "appearance"])

    def av_manage_soft_body_stiffness(self, command):
        index, value = self.av_index(command["avatar_index"]), float(command["stiffness"])
        if value != 0.0 and not 5000.0 <= value <= 10000.0:
            raise core.BridgeError("invalid_arguments", "stiffness must be 5000..10000, or 0 to disable soft body simulation (documented)")
        enable = value != 0.0
        before, _ = self.try_api(U, "GetAvatarSoftBodyStiffness", index)
        flag_before, divide_before = av_soft_body_flag(self, index), av_divide_mesh(self, index)
        result = {"avatar_index": index, "stiffness_before": before, "soft_body_before": flag_before,
                  "divide_mesh_before": divide_before, "divide_mesh_disabled": False}
        # MD 2026.1.219 (binary analysis): SetAvatarProperties ignores SoftBodySimulation (it applies only
        # SkinOffsetMM/StaticFriction/KineticFriction). SetAvatarSoftBodyStiffness(i, v) is the switch: v != 0
        # turns soft body on and sets the stiffness, 0 turns it off; it is silently ignored while Divide Mesh is on.
        if enable and divide_before is True:
            if command.get("disable_divide_mesh") is not True:
                raise core.BridgeError("precondition_failed", "Soft body simulation cannot be turned on while Divide Mesh (avatar smoothing) is on: MD "
                                       "ignores SetAvatarSoftBodyStiffness in that state. Retry with disable_divide_mesh=true to switch Divide Mesh "
                                       "off first (SetAvatarSmooth level 0), or switch it off in MD.",
                                       {"avatar_index": index, "divide_mesh": True, "soft_body_simulation": flag_before})
            self.verify(self.mutate(U, "SetAvatarSmooth", index, 0) is None, "Native SetAvatarSmooth returned an unexpected value")
            result.update(divide_mesh_disabled=True, divide_mesh_after_disable=av_divide_mesh(self, index))
            if result["divide_mesh_after_disable"] is not False:
                raise core.BridgeError("verification_failed", "Divide Mesh is still on after SetAvatarSmooth level 0; soft body was not changed", None, result)
        self.verify(self.mutate(U, "SetAvatarSoftBodyStiffness", index, value) is None, "Native SetAvatarSoftBodyStiffness returned an unexpected value")
        actual, reason = self.try_api(U, "GetAvatarSoftBodyStiffness", index)
        flag_after = av_soft_body_flag(self, index)
        checks = {}
        self.record_check(checks, "soft_body_simulation", enable, flag_after, "bool", None if flag_after is not None else "GetAvatarProperties has no SoftBodySimulation")
        if enable:
            self.record_check(checks, "stiffness", value, actual if reason is None else None, "float", reason)
        result.update(stiffness_after=actual, soft_body_after=flag_after, checks=checks,
                      note="With soft body off MD keeps reporting the last stiffness value." if not enable else None)
        message = "Soft body readback mismatch"
        if enable and flag_after is False:
            message = "SoftBodySimulation stayed off after SetAvatarSoftBodyStiffness" + (
                " (GetAvatarProperties reports no DivideMesh; MD ignores the setter while Divide Mesh is on)" if divide_before is None else "")
        level = self.settle_checks(checks, result, message)
        return result, self.verification(level, ["avatar_property_readback", "native_getter_readback"], "native_readback", ["simulation effect"])

    def av_texture_result(self, result, source_hash, paths_before, paths_after, label):
        matched, observed = self.av_texture_match(paths_after, source_hash)
        already, _ = self.av_texture_match(paths_before, source_hash)
        result.update(maps_before=plain(paths_before), maps_after=observed, source_bytes_assigned_before=bool(already))
        if matched:
            return result, self.verification("verified", ["native_texture_byte_sha256_readback"], "native_readback", ["appearance", "target avatar (undocumented)"])
        if paths_after == paths_before:
            raise core.BridgeError("verification_failed", label + " left the native texture list unchanged", None, result)
        return result, self.verification("observed", ["native_texture_list_changed"], "native_readback", ["texture bytes (no listed file matches the source)"])

    def av_manage_texture_map(self, command):
        self.av_require_avatar("SetAvatarTexureMap")
        label = command["texture_type"]
        texture_type = TEXTURE_TYPES.index(label)
        path = self.av_image(command["path"])
        source_hash = core.file_sha256(path)
        before, _ = self.try_api(U, "GetAvatarTexureMap", texture_type)
        self.verify(self.mutate(U, "SetAvatarTexureMap", str(path), texture_type) is None, "Native SetAvatarTexureMap returned an unexpected value")
        after, _ = self.try_api(U, "GetAvatarTexureMap", texture_type)
        return self.av_texture_result({"texture_type": label, "native_texture_type": texture_type, "source_path": str(path), "source_sha256": source_hash},
                                      source_hash, before, after, "SetAvatarTexureMap")

    def av_manage_mesh_texture(self, command):
        names = self.av_require_avatar("SetAvatarMeshTexture")
        shape, part = command["shape_name"], command["body_part"]
        mesh = BODY_PARTS.index(part)
        path = self.av_image(command["path"])
        source_hash = core.file_sha256(path)
        before, _ = self.try_api(U, "GetAvatarTexureMap", 0)
        returned = self.mutate(U, "SetAvatarMeshTexture", shape, mesh, str(path))
        result = {"shape_name": shape, "body_part": part, "native_mat_mesh_index": mesh, "source_path": str(path), "source_sha256": source_hash,
                  "native_returned": returned, "shape_name_is_avatar_name": shape in names}
        self.verify(returned is True, "Native SetAvatarMeshTexture returned " + repr(returned) + " (shape_name must be an avatar shape in the Object Browser)")
        after, _ = self.try_api(U, "GetAvatarTexureMap", 0)
        matched, observed = self.av_texture_match(after, source_hash)
        result.update(base_color_maps_before=plain(before), base_color_maps_after=observed)
        return result, self.verification("verified" if matched else "observed", ["native_returned_true"] + (["native_texture_byte_sha256_readback"] if matched else []),
                                         "native_readback", [] if matched else ["mesh texture (GetAvatarTexureMap(base color) shows no matching file)"])

    def av_manage_opacity_map(self, command):
        self.av_require_avatar("Opacity maps")
        path = self.av_image(command["path"])
        part = command.get("body_part")
        source_hash = core.file_sha256(path)
        if part is None:
            returned = self.mutate(U, "SetAvatarOpacityMap", str(path))
        else:
            returned = self.mutate(U, "SetAvatarOpacityMapByIndex", str(path), BODY_PARTS.index(part))
        self.verify(returned is None, "Native opacity map setter returned an unexpected value")
        # No readback: the only getter (GetAvatarOpacityMaps) crashes MD 2026.1.219.
        return ({"body_part": part, "native_mat_shape_index": None if part is None else BODY_PARTS.index(part), "source_path": str(path),
                 "source_sha256": source_hash, "readback": "unavailable: GetAvatarOpacityMaps crashes MD 2026.1.219"},
                self.verification("observed", ["native_setter_returned"], "native_return_only", ["opacity map assignment", "target avatar", "appearance"]))

    def av_measure_snapshot(self):
        rows = {}
        for index, name in enumerate(self.av_names()[:20]):
            try:
                rows[name] = self.av_measurements(index)
            except Exception as exc:
                rows[name] = {"unavailable": getattr(exc, "code", type(exc).__name__)}
        return rows

    def av_manage_import(self, command, native, args):
        self.av_require_avatar(native)
        recovery = self.path(command["recovery_path"], (".zprj",))
        before = {"avatars": self.av_names(), "measurements": self.av_measure_snapshot()}
        backup = self.save({"path": str(recovery)})["artifact"]
        returned = self.mutate("import_api", native, *args)
        result = {"native_call": native, "inputs": [str(a) for a in args if isinstance(a, (str, Path))], "recovery": backup, "native_returned": returned,
                  "avatars_before": before["avatars"]}
        self.verify(returned is True, "Native " + native + " returned " + repr(returned))
        after = {"avatars": self.av_names(), "measurements": self.av_measure_snapshot()}
        result.update(avatars_after=after["avatars"], measurements_changed=after["measurements"] != before["measurements"],
                      measurements_after=after["measurements"])
        return result, self.verification("observed", ["recovery_archive_saved", "native_returned_true", "avatar_measurements_compared"], "native_readback",
                                         ["which avatar receives the measurements"])

    def av_manage_import_measurement(self, command):
        path = self.path(command["path"], MEASUREMENT_FILES, True)
        return self.av_manage_import(command, "ImportMeasurement", (str(path),))

    def av_manage_import_smp(self, command):
        path = self.path(command["path"], (".smp",), True)
        return self.av_manage_import(command, "ImportSMP", (str(path),))

    def av_manage_import_avatar_measurement(self, command):
        avatar = self.path(command["avatar_path"], (".avt",), True)
        path = self.path(command["path"], MEASUREMENT_FILES, True)
        options = self.native_object("ImportExportOption")
        self.set_option(options, "bAutoTranslate", False)
        # Documented order: ImportAvatarMeasurement(_csvPath, _avtPath, _opt).
        return self.av_manage_import(command, "ImportAvatarMeasurement", (str(path), str(avatar), options))

    def av_attach_preconditions(self, command):
        pattern, line, measure = self.index(command["pattern_index"]), int(command["line_index"]), command["measure_name"]
        if not self.line_exists(pattern, None, line):
            raise core.BridgeError("object_not_found", "line_index is not in the native outline", {"pattern_index": pattern, "line_index": line})
        self.av_require_avatar("Attaching to an avatar measure")
        names = self.av_measure_names()
        if names is not None and measure not in names:
            raise core.BridgeError("object_not_found", "Avatar measure not found", {"available": sorted(names)[:200]})
        return pattern, line, measure, names is not None

    def av_attachment_checks(self, pattern, line, measure, attach):
        data, reason = self.av_attachment(pattern, measure)
        checks = {}
        attached = data.get("is_attached") if isinstance(data, dict) else None
        self.record_check(checks, "is_attached", attach, attached if isinstance(attached, bool) else None, "bool",
                          reason or (None if isinstance(attached, bool) else "is_attached missing in native JSON"))
        if attach:
            line_index = data.get("line_index") if isinstance(data, dict) else None
            self.record_check(checks, "line_index", line, line_index if isinstance(line_index, int) else None, "int", reason)
        return data, checks

    def av_manage_attach_measure(self, command):
        pattern, line, measure, checked = self.av_attach_preconditions(command)
        raw = self.mutate(P, "AttachPatternToAvatarMeasure", pattern, line, measure)
        native = core._native_json(raw)
        result = {"pattern_index": pattern, "line_index": line, "measure_name": measure, "native": native, "measure_name_checked": checked,
                  "note": "MD runs the solver after attaching (slow); native lengths are mm; height/linear measures are rejected (documented)."}
        if native_failed(self, native):
            raise core.BridgeError("verification_failed", "AttachPatternToAvatarMeasure reported an error", {"native": native}, result)
        data, checks = self.av_attachment_checks(pattern, line, measure, True)
        pairs, _ = self.try_api(P, "GetAllPatternToAvatarMeasures")
        result.update(attachment=data, checks=checks, all_pairs=plain(pairs))
        level = self.settle_checks(checks, result, "Attachment readback mismatch")
        return result, self.verification(level, ["native_status", "edge_attachment_readback"], "native_readback", ["fit result after the solver run"])

    def av_manage_edge_measure(self, command):
        pattern, line, measure, checked = self.av_attach_preconditions(command)
        attach = bool(command["attach"])
        returned = self.mutate(P, "SetPatternEdgeToAvatarMeasure", pattern, line, measure, attach)
        result = {"pattern_index": pattern, "line_index": line, "measure_name": measure, "attach": attach, "native_returned": returned,
                  "measure_name_checked": checked, "note": "attach=false detaches (replacement for the removed RemovePatternFromAvatarMeasure; inferred)."}
        self.verify(returned is True, "Native SetPatternEdgeToAvatarMeasure returned " + repr(returned))
        data, checks = self.av_attachment_checks(pattern, line, measure, attach)
        result.update(attachment=data, checks=checks)
        level = self.settle_checks(checks, result, "Attachment readback mismatch")
        return result, self.verification(level, ["native_returned_true", "edge_attachment_readback"], "native_readback", ["fit result after the solver run"])

    # ------------------------------------------------------------------
    # grading
    # ------------------------------------------------------------------
    def av_grading(self, command):
        action = require_action(self, command, GRADING)
        self.require_host_api(GRADING_NATIVE[action])
        if action == "add_size_group":
            assign = bool(command.get("assign_to_all_patterns", False))
            returned = self.mutate(P, "AddGradingSizeGroup", assign)
            result = {"assign_to_all_patterns": assign, "native_returned": returned}
            if not (isinstance(returned, int) and not isinstance(returned, bool) and returned >= 0):
                self.av_refused("unsupported_host_feature",
                                "AddGradingSizeGroup returned " + repr(returned)[:80] + " instead of a group index (documented -1: no pattern editor). "
                                + HOST_GRADING_NOTE, {"native_function": "pattern_api.AddGradingSizeGroup", "native_returned": plain(returned),
                                                      "assign_to_all_patterns": assign}, result)
            mix, reason = self.try_api(P, "GetGradingSizeQuantityMix", returned)
            result.update(size_group_index=returned, quantity_mix=plain(mix) if reason is None else {"unavailable": reason},
                          note="Documented: the new group holds one default size and empty avatar slots (pair via paired_avatar*); "
                               "GUI grading widgets are not refreshed.")
            return result, self.verification("observed", ["native_index_returned"] + (["new_group_readable"] if reason is None else []), "native_readback",
                                             ["group creation (GetGradingSizeGroupCount is missing in MD 2026.1.219)"])
        if action in ("add_size", "set_quantity_mix", "import_grade_rule"):
            group = int(command["size_group_index"])
            before = self.av_group_mix(group)
            if action == "add_size":
                name = command["size_name"]
                if name in before:
                    raise core.BridgeError("precondition_failed", "The size group already lists this size")
                native, args = "AddGradingSize", (group, name)
            elif action == "set_quantity_mix":
                quantities = command["quantities"]
                if not isinstance(quantities, dict) or not quantities or len(quantities) > 200 or not all(
                        isinstance(k, str) and k and isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 1000000 for k, v in quantities.items()):
                    raise core.BridgeError("invalid_arguments", "quantities must map 1..200 size names to integers 0..1000000")
                native, args = "SetGradingSizeQuantityMix", (group, dict(quantities))
            else:
                path = self.path(command["path"], GRADE_RULE_FILES, True)
                native, args = "ImportGradeRuleToSizeGroup", (group, str(path))
            returned = self.mutate(P, native, *args)
            result = {"size_group_index": group, "native_returned": returned, "quantity_mix_before": before}
            if returned is False:
                self.av_grading_refused(native, returned, {"size_group_index": group, "quantity_mix_before": before}, not before, result)
            self.verify(returned is True, "Native " + native + " returned " + repr(returned))
            after = self.av_group_mix(group)
            total, _ = self.try_api(P, "GetGradingSizeTotalQuantity", group)
            result.update(quantity_mix_after=after, total_quantity=total)
            if action == "set_quantity_mix":
                checks = {}
                for name, value in command["quantities"].items():
                    self.record_check(checks, name, value, after.get(name), "int")
                    if name not in after:
                        checks[name] = {"status": "mismatch", "expected": value, "actual": None}
                result["checks"] = checks
                level = self.settle_checks(checks, result, "Quantity mix readback mismatch")
                return result, self.verification(level, ["native_getter_readback"], "native_readback", [])
            if action == "add_size":
                listed = command["size_name"] in after
                return result, self.verification("verified" if listed else "observed", ["native_returned_true"] + (["size_listed_in_quantity_mix"] if listed else []),
                                                 "native_readback", [] if listed else ["size creation (quantity mix does not list it)"])
            result["source_path"] = str(path)
            return result, self.verification("observed", ["native_returned_true", "quantity_mix_compared"], "native_readback", ["grade rule application"])
        if action in ("paired_avatar", "paired_avatar_file", "paired_avatar_sizing"):
            size = int(command["size_index"])
            names_before = self.av_names()
            if action == "paired_avatar":
                if command["avatar_name"] not in names_before:
                    raise core.BridgeError("object_not_found", "avatar_name is not a loaded avatar")
                argument, native = command["avatar_name"], "SetGradingPairedAvatar"
            elif action == "paired_avatar_file":
                argument, native = str(self.path(command["path"], (".avt",), True)), "SetGradingPairedAvatarFromFile"
            else:
                argument, native = str(self.path(command["path"], (".avs",), True)), "SetGradingPairedAvatarSizing"
            returned = self.mutate(P, native, size, argument)
            result = {"size_index": size, "native_call": native, "argument": argument, "native_returned": returned, "avatars_before": names_before}
            if returned is False:
                self.av_grading_refused(native, returned, {"size_index": size, "argument": argument}, result=result)
            self.verify(returned is True, "Native " + native + " returned " + repr(returned))
            checks = ["native_returned_true"]
            if action == "paired_avatar_file":
                result["avatars_after"] = self.av_names()
                if len(result["avatars_after"]) > len(names_before):
                    checks.append("avatar_loaded_additively")
            return result, self.verification("observed", checks, "native_return_only",
                                             ["paired avatar (GetGradingPairedAvatar is missing in MD 2026.1.219)"])
        return self.av_grading_offsets(command, action)

    def av_grading_offsets(self, command, action):
        rows = [[float(v) for v in row] for row in command["rows"]]
        if action == "set_point_offsets":
            pattern = self.index(command["pattern_index"])
            points = [int(v) for v in command["point_indices"]]
            outline, reason = self.try_api(P, "GetPatternOutlinePoints", pattern)
            if reason is not None or not isinstance(outline, (list, tuple)):
                raise core.BridgeError("precondition_failed", "GetPatternOutlinePoints is not readable", {"reason": reason})
            missing = [p for p in points if not 0 <= p < len(outline)]
            if missing:
                raise core.BridgeError("object_not_found", "point_indices must be outline points (GetPatternOutlinePoints order)",
                                       {"missing": missing, "outline_point_count": len(outline)})
            before = {p: self.try_api(P, "GetPatternPointGradingPositionOffsets", pattern, p)[0] for p in points}
            empty = [p for p, value in before.items() if not isinstance(value, (list, tuple)) or not value]
            if empty:
                raise core.BridgeError("precondition_failed", "GetPatternPointGradingPositionOffsets returned no rows (documented: the pattern has no grading "
                                       "rule table or stale grading state). " + HOST_GRADING_NOTE, {"points": empty})
            sizes = sorted({len(value) for value in before.values()})
            if sizes != [len(rows)]:
                raise core.BridgeError("invalid_arguments", "rows must hold one [x, y] per grading size", {"rows": len(rows), "grading_size_counts_read": sizes})
            returned = self.mutate(P, "SetPatternPointsGradingPositionOffsets", pattern, points, rows)
            result = {"pattern_index": pattern, "point_indices": points, "rows": rows, "native_returned": returned, "offsets_before": plain(before)}
            if returned is False:
                self.av_grading_refused("SetPatternPointsGradingPositionOffsets", returned, {"pattern_index": pattern, "point_indices": points}, result=result)
            self.verify(returned is True, "Native SetPatternPointsGradingPositionOffsets returned " + repr(returned))
            after = {p: self.try_api(P, "GetPatternPointGradingPositionOffsets", pattern, p)[0] for p in points}
            checks = {str(p): graded_rows_check(rows, after[p], (0.0, 0.0)) for p in points}
            result.update(offsets_after=plain(after), checks=checks)
            level = self.settle_checks(checks, result, "SetPatternPointsGradingPositionOffsets readback mismatch")
            return result, self.verification(level, ["native_returned_true", "per_point_offsets_readback"], "native_readback",
                                             ["size names per row (GetGradingSizeNameList missing in MD 2026.1.219)"])
        if action in ("set_button_offsets", "set_buttonhole_offsets"):
            key = "button_index" if action == "set_button_offsets" else "buttonhole_index"
            label = "Button" if action == "set_button_offsets" else "ButtonHole"
            target = int(command[key])
            args, getter, setter = (target,), "Get" + label + "GradingPositionOffsets", "Set" + label + "GradingPositionOffsets"
            neutral = (0.0, 0.0)
        else:
            graphic, _ = self.graphic_index(command["graphic_index"])
            # Documented: full pattern list order (buttons/bindings included); bounded here by the real pattern count.
            pattern = self.index(command["pattern_index"])
            args = (graphic, pattern)
            name = "PositionOffsets" if action == "set_graphic_offsets" else "ScaleRatios"
            getter, setter = "GetGraphicGrading" + name, "SetGraphicGrading" + name
            neutral = (1.0, 1.0) if action == "set_graphic_scale" else (0.0, 0.0)
            if action == "set_graphic_scale" and any(value <= 0 for row in rows for value in row):
                raise core.BridgeError("invalid_arguments", "Scale ratios must be > 0 (the current size reads [1, 1])")
        before, reason = self.try_api(P, getter, *args)
        if reason is not None:
            raise core.BridgeError("object_not_found", getter + " is not readable for this object", {"arguments": list(args), "reason": reason})
        if isinstance(before, (list, tuple)) and before and len(before) != len(rows):
            raise core.BridgeError("invalid_arguments", "rows must hold one row per grading size", {"rows": len(rows), "grading_sizes_read": len(before)})
        returned = self.mutate(P, setter, *args, rows)
        result = {"arguments": list(args), "rows": rows, "native_returned": returned, "before": plain(before)}
        if returned is False:
            self.av_grading_refused(setter, returned, {"arguments": list(args)}, not before, result)
        self.verify(returned is True, "Native " + setter + " returned " + repr(returned))
        after, reason = self.try_api(P, getter, *args)
        checks = {"rows": graded_rows_check(rows, after, neutral) if reason is None else {"status": "readback_unavailable", "expected": rows, "reason": reason}}
        result["checks"] = checks
        level = self.settle_checks(checks, result, setter + " readback mismatch")
        return result, self.verification(level, ["native_getter_readback"], "native_readback", ["size names per row (GetGradingSizeNameList missing in MD 2026.1.219)"])
