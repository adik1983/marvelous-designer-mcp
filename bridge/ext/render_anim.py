"""Rendering, image/video export, 3D view display, animation timeline and wind commands.

Semantics: CLO API reference (developer.clo3d.com/list.html, SDK v11). Where the reference is silent,
the MD 2026.1.219 r58919 binaries were read offline (libCloScene.dylib ExportAPI/UtilityAPI wrappers,
MarvelousDesigner_PER CLOFileIOImpl); those facts are marked "BIN" below. Exports write only into a
private staging directory and are published under artifacts/ after a magic/size check. Module-level
helpers take the dispatcher as `self` to avoid mixin name collisions.

BIN facts (MD 2026.1.219):
- ExportStdViewImage(view, path, colorway, w, h, frame_all): `path` must be a FILE path with an
  extension ("Please provide filepath with extension" otherwise; the documented `_outputFolderPath`
  name is misleading); the image is written exactly there and a JSON string is returned
  ({"images": [{"imagePath", "colorwayName", "colorwayFolderPath"}], ...}). The 6th bool frames all
  objects (ZoomExtentsAllObjects) instead of the garment patterns (ZoomExtentsAllPatterns, = 5-arg
  form). View indices: 0 bottom, 1 front-right, 2 front, 3 front-left, 4 right, 5 top, 6 left, 8 back.
- ExportTurntableImages(path, n, w, h, start): every int must be >= 1, else [] without writing
  (start=0, the documented default, fails). Image 0 (front) goes to `path` itself, images
  i = start..n-1 to "<path stem>_<i>.<ext>" after rotating i*360/n degrees. Returned paths are
  pushed even when QImage::save failed, so every path is re-checked.
- ExportRenderingImageForCustomView (both overloads) returns "" without rendering;
  ExportRenderingImageForZcmrFile loads the .zcmr as a custom view, deletes it again and returns "".
- Get/SetRenderingProperties and Get/SetRenderImageVideoProperties: getters return "{}", setters
  ignore their argument. SetViewPoint and SetCropBackground are no-ops, GetViewPoint returns -1.
- GetCustomViewInformation leaves out "customViewList" when the project has no custom view.
- GenerateZcmrFrom3DWindow(path, True) adds a custom view named after the file stem, then writes the
  camera to `path` (the list keeps the camera, not a reference to the file).
- ExportTurntableVideo opens MD's Video Capture dialog and records asynchronously (it can also raise
  modal message boxes); ExportAnimationVideo(path, VideoExportOption) is synchronous and dialog-free
  and copies a QuickTime stream ("video.mov") to `path`.
- SetFormat3DBackground divides each channel by 255 (inputs are 0..255).
- Wind active/position/rotation act on the first wind controller (no-op without one) and share the
  WindProperty fields of the controller options (same units: rotation in degrees).
"""
import math
import os
import re
import shutil
import zipfile
from pathlib import Path

BridgeError = core.BridgeError  # noqa: F821  (injected by the dispatcher loader)
_native_json = core._native_json  # noqa: F821
_short = core._short  # noqa: F821
_contained = core._contained  # noqa: F821
png_info = core.png_info  # noqa: F821
PROTECTED_ARTIFACT_DIRS = core.PROTECTED_ARTIFACT_DIRS  # noqa: F821
IMAGE_EXTENSIONS = core.IMAGE_EXTENSIONS  # noqa: F821

IMAGE_OUT = (".png", ".jpg", ".jpeg")
VIDEO_OUT = (".mp4", ".mov", ".avi")
# BIN: ExportStdViewImage camera presets (Snapshot::GetSnapshotImagesByCameraPosition).
STD_VIEWS = {0: "bottom", 1: "front_right", 2: "front", 3: "front_left", 4: "right", 5: "top", 6: "left", 8: "back"}
TURNTABLE_PLUGIN_ERROR = "nullptr / plugin error"
MAX_OUTPUT_BYTES = 2 * 1024 * 1024 * 1024
MAX_OUTPUT_FILES = 500
RENDER_FIELDS = {"m_RenderEngineType": "int", "m_bCPUSupporting": "bool", "m_bLowGPUPriority": "bool", "m_NoiseThreshold": "float",
                 "m_MaxRenderTime": "int", "m_SeamPuckeringIntensity": "float", "m_LightQuality": "int", "m_MaterialQuality": "int",
                 "m_bKnitWearFrustumCulling": "bool", "m_bKnitWearLOD": "bool", "m_ColorMappingType": "int", "m_BurnValue": "float",
                 "m_bLinearWorkFlow": "bool", "m_ImageFilterSize": "float"}
IMAGE_VIDEO_FIELDS = {"m_Colorway": "int", "m_ImageVideo": "int", "m_ViewPoint": "int", "m_ImageCount": "int", "m_RotationAngle": "int",
                      "m_RotationAxis": "int", "m_RotationAxisX": "float", "m_RotationAxisZ": "float", "m_RotationDirection": "int",
                      "m_bTurnTableSaveVideo": "bool", "m_TotalDuration": "float", "m_FrameDuration": "float", "m_bSaveGIF": "bool",
                      "m_Region": "int", "m_bAnimationSaveVideo": "bool", "m_AnimationFPS": "float", "m_bAnimSaveGIF": "bool",
                      "m_ImageSize": "int", "m_Orientation": "int", "m_Width": "float", "m_Height": "float", "m_bMaintainRatio": "bool",
                      "m_Unit": "int", "m_Resolution": "int", "m_ColorHex": "str", "m_Texture": "str", "m_bTransparency": "bool",
                      "m_bBackgroundCrop": "bool", "m_FileName": "str", "m_FilePath": "str", "m_ImageFormat": "int", "m_VideoFormat": "int",
                      "m_bPanaromicCustomView": "bool", "m_bPanaromicColorways": "bool", "m_bSaveHtml": "bool"}
SCHEMATIC = (("enabled", "SetSchematicRender", "bool"), ("cloth_render_type", "SetSchematicClothRenderType", "texture"),
             ("cloth_color", "SetSchematicClothColor", "rgb"), ("brightness", "SetSchematicBrightness", "int"),
             ("silhouette_line_width", "SetSchematicSilhouetteLineWidth", "int"), ("seam_line_width", "SetSchematicSeamLineWidth", "int"),
             ("internal_line_width", "SetSchematicInternalLineWidth", "int"), ("topstitch_line_scale_pct", "SetSchematicTopstitchLineScalePercent", "int"),
             ("show_silhouette_line", "SetShowSchematicSilhouetteLine", "bool"), ("show_seam_line", "SetShowSchematicSeamLine", "bool"),
             ("show_internal_line", "SetShowSchematicInternalLine", "bool"), ("show_topstitch_line", "SetShowSchematicTopstitchLine", "bool"))
# CLO docs option tables (Set*DisplayProperties / SetShowHideColorOptions / SetTrimDisplaySettings).
DISPLAY_OPTIONS = {
    "garment_option": ("SetGarmentDisplayProperties", ["garment", "archived_pattern", "seamlines", "internal_lines", "baselines", "pen_3d", "threads",
                                                       "pins", "garment_measurements", "measurements_2d", "fitting_suit", "all"]),
    "environment_option": ("SetEnvironmentDisplayProperties", ["light_3d", "light_render", "wind_controller", "shadow_3d", "ground_grid", "grid", "all"]),
    "color_option": ("SetShowHideColorOptions", ["all", "freeze", "strengthen", "solidify", "layer", "mesh_all", "mesh_subdivide", "mesh_freeze",
                                                 "mesh_strengthen", "mesh_solidify"]),
    "trim_option": ("SetTrimDisplaySettings", ["button", "pipings", "bond_skive", "puckering", "all_trims", "all"]),
}
GARMENT_STYLES = ["textured", "thick_textured", "monochrome", "translucent", "mesh", "thick_textured_back", "random_color"]
VIEWPOINTS = {"current": 0, "custom": 1}
WIND_FIELDS = (("wind_active", "bWindActive", "bool"), ("wind_type", "windType", "int"), ("strength", "strength", "float"), ("decay", "decay", "float"),
               ("frequency", "frequency", "float"), ("turbulence", "turbulence", "float"), ("x", "x", "float"), ("y", "y", "float"), ("z", "z", "float"),
               ("rotation_x", "rotationX", "angle"), ("rotation_y", "rotationY", "angle"), ("rotation_z", "rotationZ", "angle"))
COLOR_HEX = re.compile(r"^#?[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?$")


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


def check(checks, key, expected, actual, matched, reason=None):
    if actual is None and reason is not None:
        checks[key] = {"status": "readback_unavailable", "expected": expected, "reason": reason}
    else:
        checks[key] = {"status": "matched" if matched else "mismatch", "expected": expected, "actual": actual}


def finite_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def artifact_dir(self, value):
    raw = Path(value)
    path = (raw if raw.is_absolute() else self.root / raw).resolve()
    artifacts = self.root / "artifacts"
    if not _contained(path, artifacts) or path == artifacts:
        raise BridgeError("unsafe_path", "Output folders must be inside <workspace>/artifacts/")
    if any(part.casefold() in PROTECTED_ARTIFACT_DIRS for part in path.relative_to(self.root).parts):
        raise BridgeError("unsafe_path", "Protected workspace directories are not artifact paths")
    if path.exists() and not path.is_dir():
        raise BridgeError("invalid_path", "Output folder path is an existing file")
    return path


def detect(path):
    """(format, ok) by content: png/jpeg images, mp4/avi videos, zip containers."""
    with path.open("rb") as stream:
        head = stream.read(64)
    if png_info(path) is not None:
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head[4:8] == b"ftyp":
        return "mov" if head[8:12] == b"qt  " else "mp4"
    if head.startswith(b"RIFF") and head[8:12] == b"AVI ":
        return "avi"
    if head.startswith(b"GIF8"):
        return "gif"
    if head.startswith(b"PK\x03\x04"):
        return "zip"
    return None


SUFFIX_FORMATS = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".mp4": "mp4", ".mov": "mov", ".avi": "avi", ".zcmr": "zip"}
FORMAT_SUFFIX = {"png": ".png", "jpeg": ".jpg", "mp4": ".mp4", "mov": ".mov", "avi": ".avi", "gif": ".gif"}


def native_paths(returned):
    """Paths named by a native return (str, list of str, nested lists, or 'path + colorway name' text)."""
    items = []
    if isinstance(returned, str):
        items.append(returned)
        items += re.findall(r"(/[^\n\r\t\"',;]+\.[A-Za-z0-9]{2,5})", returned)
    elif isinstance(returned, (list, tuple)):
        for item in returned:
            items += native_paths(item)
    return list(dict.fromkeys(item.strip() for item in items if item and item.strip()))


def gather(stage, returned):
    """Files the native call produced: everything in the stage plus reported regular files elsewhere (copied in)."""
    adopted = []
    for item in native_paths(returned):
        source = Path(item)
        try:
            if source.is_file() and not source.is_symlink() and not _contained(source.resolve(), stage.resolve()) and 0 < source.stat().st_size <= MAX_OUTPUT_BYTES:
                destination = stage / source.name
                if not destination.exists():
                    shutil.copyfile(source, destination)
                    adopted.append(str(source))
        except OSError:
            continue
    files = sorted(item for item in stage.rglob("*") if item.is_file() and not item.is_symlink())
    if len(files) > MAX_OUTPUT_FILES:
        raise BridgeError("scene_limit", "Native export produced more than %d files" % MAX_OUTPUT_FILES)
    return files, adopted


def custom_views(self):
    raw, reason = read(self, "utility_api", "GetCustomViewInformation")
    if reason is not None:
        return None, reason
    # BIN: with no custom view MD leaves "customViewList" out of the JSON (dumped as null or {}).
    if raw is None or (isinstance(raw, str) and raw.strip() in ("", "null", "{}")):
        return [], None
    data = _native_json(raw)
    if data is None or data == {}:
        return [], None
    views = data.get("customViewList") if isinstance(data, dict) else None
    return (views, None) if isinstance(views, list) else (None, "unexpected GetCustomViewInformation shape: " + str(_short(raw, 200)))


def folder_arg(stage):
    """Native folder argument with a trailing separator (MD takes GetOnlyPath of folder arguments)."""
    return str(stage) + os.sep


def empty_render_properties(parsed):
    return isinstance(parsed, dict) and not parsed


def norm_variants(name):
    text = name[2:] if name.startswith("m_") else name
    text = re.sub(r"[^a-z0-9]", "", text.lower())
    return {text, text[1:]} if text.startswith("b") and len(text) > 1 else {text}


def flatten_leaves(value, out=None):
    out = {} if out is None else out
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, (dict, list)):
                flatten_leaves(item, out)
            else:
                out.setdefault(str(key), item)
    elif isinstance(value, list):
        for item in value:
            flatten_leaves(item, out)
    return out


def coerce(value, kind):
    if value is None:
        return None
    try:
        if kind == "bool":
            if isinstance(value, bool):
                return value
            return {"true": True, "false": False, "1": True, "0": False}.get(str(value).strip().lower())
        if kind == "int":
            number = float(value)
            return int(number) if math.isfinite(number) and number == int(number) else None
        if kind == "float":
            number = float(value)
            return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None
    return str(value)


def property_map(raw, fields):
    """Map a native property string (JSON assumed) onto the option field names; (values, unmatched fields, parsed)."""
    parsed = _native_json(raw) if isinstance(raw, str) else raw
    leaves = flatten_leaves(parsed) if isinstance(parsed, (dict, list)) else {}
    keyed = {}
    for key, value in leaves.items():
        for variant in norm_variants(key):
            keyed.setdefault(variant, value)
    values, missing = {}, []
    for field, kind in fields.items():
        match = next((keyed[v] for v in norm_variants(field) if v in keyed), None)
        converted = coerce(match, kind)
        if converted is None:
            missing.append(field)
        else:
            values[field] = converted
    return values, missing, parsed


# ---------------------------------------------------------------------------
# Action tables
# ---------------------------------------------------------------------------
RENDER_SETTINGS = {
    "get": ((), ()),
    "set_render": (("values",), ()),
    "set_image_video": (("values",), ()),
    "set_schematic": ((), tuple(field for field, _, _ in SCHEMATIC)),
}
RENDER_IMAGE = {
    "std_view": (("path", "view_index"), ("colorway_index", "width", "height", "std_view_flag", "overwrite")),
    "custom_view_render": (("path",), ("custom_view_index", "custom_view_name", "colorway_index", "overwrite")),
    "zcmr_render": (("path", "zcmr_path"), ("colorway_index", "overwrite")),
    "turntable_images": (("folder", "count"), ("width", "height", "start_index", "overwrite")),
    "turntable_video": (("path",), ("overwrite",)),
    "custom_view_snapshot": (("folder", "width", "height"), ("prefix", "overwrite")),
    "zcmr_export": (("folder",), ("overwrite",)),
    "zcmr_from_view": (("path",), ("add_to_list", "overwrite")),
}
VIEW_DISPLAY = {
    "get": ((), ()),
    "toggle": (("show",), tuple(DISPLAY_OPTIONS)),
    "background": (("color",), ()),
    "crop_background": (("enabled",), ()),
    "zoom_to_garment": ((), ()),
    "quality_render": (("enabled",), ()),
    "garment_style": (("style",), ()),
    "render_viewpoint": (("viewpoint",), ()),
    "load_custom_view": (("custom_view_index",), ()),
}
TIMELINE = {
    "get": ((), ("layer_index",)),
    "set_frames": ((), ("start_frame", "end_frame", "current_frame")),
    "move_to_frame": (("frame",), ()),
    "recording": (("enabled",), ()),
    "copy_first_cache": ((), ()),
    "export_video": (("path",), ("width", "height", "fps", "start_frame", "end_frame", "overwrite")),
}
WIND = {
    "get": ((), ("controller_index",)),
    "set": ((), ("active", "position", "rotation", "controller_index", "controller")),
}


class Commands:
    # ------------------------------------------------------------------ render.settings
    def ra_render_settings(self, command):
        action = checked_action(self, command, RENDER_SETTINGS)
        u = "utility_api"
        if action == "get":
            result = {"unavailable": {}}
            empty = []
            for label, getter, fields in (("rendering", "GetRenderingProperties", RENDER_FIELDS), ("image_video", "GetRenderImageVideoProperties", IMAGE_VIDEO_FIELDS)):
                raw, reason = read(self, u, getter)
                if reason:
                    result["unavailable"][label] = reason
                    continue
                values, missing, parsed = property_map(raw, fields)
                result[label] = {"fields": values, "unmatched_fields": missing, "native": _short(parsed, 6000)}
                if empty_render_properties(parsed):
                    empty.append(getter)
            result["schematic_render"], reason = read(self, u, "GetSchematicRender")
            if reason:
                result["unavailable"]["schematic_render"] = reason
            if empty:
                result["host_note"] = (", ".join(empty) + " returned {}: this host keeps no render properties (BIN MD 2026.1.219: "
                                       "getters return {}, Set*Properties ignore their argument; CLO Render only)")
            return result, self.verification("observed", ["native_render_property_getters"], "native_readback",
                                             ["mapping of native getter keys onto option fields (name-normalized)"])
        if action in ("set_render", "set_image_video"):
            fields = RENDER_FIELDS if action == "set_render" else IMAGE_VIDEO_FIELDS
            type_name, getter, setter = (("RenderPropertyOptions", "GetRenderingProperties", "SetRenderingProperties") if action == "set_render"
                                         else ("RenderImageVideoOptions", "GetRenderImageVideoProperties", "SetRenderImageVideoProperties"))
            raw, reason = read(self, u, getter)
            current, missing, parsed = property_map(raw, fields) if reason is None else ({}, list(fields), None)
            if reason is None and empty_render_properties(parsed):
                # Nothing could be read back and (BIN) the setter ignores the struct on this host. Checked before
                # render_values, which creates m_FilePath folders.
                raise BridgeError("unsupported_host_option", getter + " returned {}: this host keeps no render properties, so " + setter +
                                  " has no readable effect (BIN MD 2026.1.219: the getter is a stub returning {} and the setter ignores its "
                                  "argument; render settings belong to CLO Render)", {"getter": getter, "native_return": _short(raw, 200)})
            requested = render_values(self, command["values"], fields)
            unknown = [field for field in missing if field not in requested]
            if unknown:
                raise BridgeError("precondition_failed", "Current values of " + str(len(unknown)) + " fields are not readable; the native setter takes the whole "
                                  "option object, so unspecified fields would be overwritten with defaults. Provide them explicitly.",
                                  {"unreadable_fields": unknown, "getter_reason": reason, "getter_excerpt": _short(raw, 1500) if reason is None else None})
            options = self.native_object(type_name)
            sent = {}
            for field, kind in fields.items():
                value = requested.get(field, current.get(field))
                self.set_option(options, field, value)
                sent[field] = value
            self.mutate(u, setter, options)
            raw_after, reason = read(self, u, getter)
            after, _, _ = property_map(raw_after, fields) if reason is None else ({}, list(fields), None)
            checks = {}
            for field, value in requested.items():
                kind = fields[field]
                self.record_check(checks, field, value, after.get(field), "str" if kind == "str" else kind,
                                  reason or ("field not readable in getter output" if field not in after else None))
            result = {"requested": requested, "sent": sent, "checks": checks}
            level = self.settle_checks(checks, result, "Render property readback mismatch")
            return result, self.verification(level, ["full_option_object_round_trip", "render_property_getter_readback"], "native_readback",
                                             ["rendered output with these settings", "field value meanings (enums undocumented)"])
        # set_schematic
        given = [(field, setter, kind) for field, setter, kind in SCHEMATIC if field in command]
        if not given:
            raise BridgeError("invalid_arguments", "Provide at least one schematic setting")
        calls = []
        for field, setter, kind in given:
            value = command[field]
            if kind == "rgb":
                args = (int(value["r"]), int(value["g"]), int(value["b"]))
            elif kind == "texture":
                args = (value == "texture",)
            else:
                args = (bool(value),) if kind == "bool" else (int(value),)
            # Schematic render is 3D-window display state (no garment change).
            self.ui_call(u, setter, *args)
            calls.append(setter)
        checks = {}
        if "enabled" in command:
            actual, reason = read(self, u, "GetSchematicRender")
            check(checks, "enabled", command["enabled"], actual, actual is command["enabled"], reason)
        result = {"native_calls": calls, "checks": checks}
        level = self.settle_checks(checks, result, "Schematic render readback mismatch")
        write_only = [field for field, _, _ in given if field != "enabled"]
        if write_only:
            level = "observed"
        return result, self.verification(level, ["native_setters_returned"] + (["schematic_render_readback"] if checks else []),
                                         "native_readback" if checks else "native_return_only", [field + " (write-only)" for field in write_only])

    # ------------------------------------------------------------------ render.image
    def ra_render_image(self, command):
        action = checked_action(self, command, RENDER_IMAGE)
        e = "export_api"
        overwrite = command.get("overwrite", False)
        colorway = int(command.get("colorway_index", 0))
        if action == "turntable_video":
            # BIN: ExportTurntableVideo runs DialogController::ExecVideoCaptureDialog (Video Capture dialog, asynchronous
            # recording, possible modal message boxes on the main thread the bridge runs on). Never called.
            raise BridgeError("unsupported_host_option", "ExportTurntableVideo is not dialog-free on MD 2026.1.219: it opens the Video Capture "
                              "dialog, records asynchronously (no file when the call returns) and can raise modal message boxes that block "
                              "the bridge; use turntable_images or animation.timeline export_video", {"native_called": False})
        if action in ("turntable_images", "custom_view_snapshot", "zcmr_export"):
            folder = artifact_dir(self, command["folder"])
            expected_names = None
            if action == "turntable_images":
                count, start = int(command["count"]), int(command.get("start_index", 1))
                if start > max(1, count - 1):
                    raise BridgeError("invalid_arguments", "start_index must be 1..max(1, count-1) (image 0 is always written)", {"count": count})
            else:
                views, reason = custom_views(self)
                if views is not None and not views:
                    raise BridgeError("precondition_failed", "The project has no custom views (render.image zcmr_from_view add_to_list=true adds one)")
            stage = self.staging_dir("-render")
            if action == "turntable_images":
                base = stage / "turntable.png"
                width, height = int(command.get("width", 1024)), int(command.get("height", 1024))
                args = [str(base), count, width, height, start]
                returned = self.ui_call(e, "ExportTurntableImages", *args)
                native_args = {"_filePath": args[0], "_numberOfImages": count, "_width": width, "_height": height, "_startIndex": start}
                kinds, native = ("png", "jpeg"), "ExportTurntableImages"
                # BIN: image 0 at the base path, then <stem>_<i>.png for i = start..count-1 at i*360/count degrees.
                expected_names = {base.name: 0.0}
                expected_names.update({"%s_%d%s" % (base.stem, i, base.suffix): round(i * 360.0 / count, 6) for i in range(start, count)})
                if isinstance(returned, (list, tuple)) and TURNTABLE_PLUGIN_ERROR in [str(item) for item in returned]:
                    raise BridgeError("unsupported_host_option", "ExportTurntableImages reported '" + TURNTABLE_PLUGIN_ERROR +
                                      "' (MD's video-capture plugin/dialog is unavailable)", {"native_return": _short(returned, 500), "native_args": native_args})
            elif action == "custom_view_snapshot":
                args = [folder_arg(stage), int(command["width"]), int(command["height"]), command.get("prefix", "")]
                returned = self.ui_call(e, "ExportCustomViewSnapshot", *args)
                native_args = {"_targetFolderPath": args[0], "_width": args[1], "_height": args[2], "_outputPrefix": args[3]}
                kinds, native = ("png", "jpeg"), "ExportCustomViewSnapshot"
            else:
                args = [folder_arg(stage)]
                returned = self.ui_call(e, "ExportZCMR", *args)
                native_args = {"_folderPath": args[0]}
                kinds, native = ("zip", None), "ExportZCMR"
            files, adopted = gather(stage, returned)
            if not files:
                empty = isinstance(returned, (list, tuple)) and not returned
                raise BridgeError("verification_failed", "Native " + native + (" returned an empty list and" if empty else "") + " produced no files",
                                  {"native_return": _short(returned, 500), "native_args": native_args})
            missing = [item for item in native_paths(returned) if item.lower().endswith(IMAGE_OUT + (".zcmr",)) and not Path(item).is_file()]
            if missing:
                raise BridgeError("verification_failed", "Native " + native + " returned paths that were not written",
                                  {"missing": missing[:20], "native_return": _short(returned, 500), "native_args": native_args})
            formats = {}
            for item in files:
                fmt = detect(item)
                formats[item.name] = fmt
                if item.stat().st_size == 0 or (kinds[1] is not None and fmt not in kinds):
                    raise BridgeError("verification_failed", "Native output " + item.name + " is empty or not a PNG/JPEG image", {"format": fmt})
            artifacts = self.promote_tree(stage, folder / "_", overwrite)
            images = [{"path": item["path"], "sha256": item["sha256"], "bytes": item["bytes"], **(png_dims(Path(item["path"])) or {})}
                      for item in artifacts if Path(item["path"]).suffix.lower() in IMAGE_OUT]
            unverified = []
            if expected_names is not None:
                for image in images:
                    angle = expected_names.get(Path(image["path"]).name)
                    if angle is not None:
                        image["turntable_angle_deg"] = angle
                absent = sorted(set(expected_names) - {item.name for item in files})
                if absent or len(files) != len(expected_names):
                    unverified.append("turntable files differ from the expected %d (missing: %s)" % (len(expected_names), ", ".join(absent) or "none"))
            if action == "zcmr_export":
                unverified += [name + " is not a ZIP container" for name, fmt in formats.items() if fmt != "zip"]
            result = {"native_call": native, "native_args": native_args, "artifacts": artifacts, "images": images, "formats": formats,
                      "adopted_from_native_paths": adopted, "native_return": _short(returned, 1000), "document": "untouched (file export)"}
            level = "verified" if not unverified else "observed"
            return result, self.verification(level, ["native_files_collected", "content_magic_checked", "artifact_size_and_sha256"] +
                                             (["turntable_file_names"] if expected_names is not None and not unverified else []), "file_verified",
                                             unverified + ["image content shows the requested view"])
        exts = (".zcmr",) if action == "zcmr_from_view" else IMAGE_OUT
        target = self.artifact_path(command["path"], exts)
        if target.exists() and not overwrite:
            raise BridgeError("file_exists", "Refusing to overwrite existing artifact")
        if action == "zcmr_from_view":
            return zcmr_from_view(self, command, target, overwrite)
        stage = self.staging_dir("-render")
        staged = stage / target.name
        if action == "std_view":
            view_index = int(command["view_index"])
            if view_index not in STD_VIEWS:
                raise BridgeError("invalid_arguments", "view_index must be one of " + ", ".join("%d %s" % item for item in sorted(STD_VIEWS.items())))
            # BIN: the "_outputFolderPath" argument must be a file path with an extension; MD writes exactly that file.
            args = [view_index, str(staged), colorway, int(command.get("width", 1024)), int(command.get("height", 1024)),
                    bool(command.get("std_view_flag", False))]
            returned = self.ui_call(e, "ExportStdViewImage", *args)
            native_args = {"_viewIndex": args[0], "_outputFolderPath": args[1], "_colorwayIndex": args[2], "_width": args[3], "_height": args[4],
                           "frame_all_objects": args[5]}
            native = "ExportStdViewImage"
        elif action == "custom_view_render":
            if ("custom_view_index" in command) == ("custom_view_name" in command):
                raise BridgeError("invalid_arguments", "Provide exactly one of custom_view_index or custom_view_name")
            views, reason = custom_views(self)
            names = [view.get("name") for view in views if isinstance(view, dict)] if views is not None else None
            if "custom_view_index" in command and views is not None and not 0 <= command["custom_view_index"] < len(views):
                raise BridgeError("object_not_found", "custom_view_index is outside the custom view list", {"custom_view_count": len(views)})
            if "custom_view_name" in command and names is not None and command["custom_view_name"] not in names:
                raise BridgeError("object_not_found", "No custom view has that name", {"names": names[:50]})
            view = int(command["custom_view_index"]) if "custom_view_index" in command else command["custom_view_name"]
            args = [str(staged), view, colorway]
            returned = self.ui_call(e, "ExportRenderingImageForCustomView", *args)
            native_args = {"output_path": args[0], "custom_view": view, "arg2_colorway_index_assumed": colorway}
            native = "ExportRenderingImageForCustomView"
        else:  # zcmr_render
            zcmr = self.path(command["zcmr_path"], (".zcmr",), True)
            args = [str(zcmr), str(staged), colorway]
            returned = self.ui_call(e, "ExportRenderingImageForZcmrFile", *args)
            native_args = {"zcmr_path": args[0], "output_path": args[1], "arg2_colorway_index_assumed": colorway}
            native = "ExportRenderingImageForZcmrFile"
        if action != "std_view" and returned in ("", None) and not any(stage.iterdir()):
            raise BridgeError("unsupported_host_option", "Native " + native + " returned an empty string and rendered nothing: MD 2026.1.219 "
                              "implements it as a stub (BIN; CLO Render feature). Use std_view or custom_view_snapshot",
                              {"native_return": returned, "native_args": native_args})
        result, verification = publish_single(self, stage, staged, target, returned, native, overwrite, native_args=native_args)
        if action == "std_view":
            data = _native_json(returned) if isinstance(returned, str) else None
            listed = data.get("images") if isinstance(data, dict) else None
            first = listed[0] if isinstance(listed, list) and listed and isinstance(listed[0], dict) else {}
            result.update({"view": STD_VIEWS[view_index], "native_image_path": first.get("imagePath"), "colorway_name": first.get("colorwayName")})
        return result, verification

    # ------------------------------------------------------------------ view.display
    def ra_view_display(self, command):
        action = checked_action(self, command, VIEW_DISPLAY)
        u = "utility_api"
        if action == "get":
            result = {"unavailable": {}}
            for field, getter in (("quality_render", "GetQualityRenderStatus"), ("garment_style_index", "Get3DGarmentRenderingStyle"),
                                  ("render_viewpoint_index", "GetViewPoint")):
                result[field], reason = read(self, u, getter)
                if reason:
                    result["unavailable"][field] = reason
            style = result.get("garment_style_index")
            result["garment_style"] = GARMENT_STYLES[style] if isinstance(style, int) and 0 <= style < len(GARMENT_STYLES) else None
            result["render_viewpoint"] = {v: k for k, v in VIEWPOINTS.items()}.get(result.get("render_viewpoint_index"))
            if result.get("render_viewpoint_index") == -1:
                result["render_viewpoint_note"] = "GetViewPoint returned -1 (not set; BIN MD 2026.1.219: constant -1, CLO Render setting)"
            views, reason = custom_views(self)
            result["custom_views"] = views[:100] if views is not None else None
            if reason:
                result["unavailable"]["custom_views"] = reason
            return result, self.verification("observed", ["native_view_getters"], "native_readback",
                                             ["show/hide toggles, background and crop have no getters"])
        checks, unverified, calls = {}, [], []

        def call(name, *args):
            self.ui_call(u, name, *args)
            calls.append(name)
        if action == "toggle":
            given = [key for key in DISPLAY_OPTIONS if key in command]
            if len(given) != 1:
                raise BridgeError("invalid_arguments", "Provide exactly one of " + ", ".join(DISPLAY_OPTIONS))
            setter, options = DISPLAY_OPTIONS[given[0]]
            call(setter, options.index(command[given[0]]), bool(command["show"]))
            unverified.append(given[0] + " state (write-only: no native getter)")
        elif action == "background":
            color = command["color"]
            # BIN: SetFormat3DBackground divides each channel by 255 (0..255 inputs).
            call("SetFormat3DBackground", float(color["r"]), float(color["g"]), float(color["b"]))
            unverified.append("background color (no getter)")
        elif action == "crop_background":
            call("SetCropBackground", bool(command["enabled"]))
            unverified.append("crop state (no getter; BIN MD 2026.1.219: SetCropBackground only logs the call, expect no change)")
        elif action == "zoom_to_garment":
            call("SetZoomView")
            unverified.append("camera framing (no getter)")
        elif action == "quality_render":
            call("SetQualityRender", bool(command["enabled"]))
            actual, reason = read(self, u, "GetQualityRenderStatus")
            check(checks, "quality_render", command["enabled"], actual, actual is command["enabled"], reason)
        elif action == "garment_style":
            index = GARMENT_STYLES.index(command["style"])
            call("Set3DGarmentRenderingStyle", index)
            actual, reason = read(self, u, "Get3DGarmentRenderingStyle")
            check(checks, "garment_style_index", index, actual, actual == index, reason)
        elif action == "render_viewpoint":
            index = VIEWPOINTS[command["viewpoint"]]
            call("SetViewPoint", index)
            actual, reason = read(self, u, "GetViewPoint")
            if actual == -1:
                raise BridgeError("unsupported_host_option", "GetViewPoint still returns -1 after SetViewPoint: this host keeps no render view point "
                                  "(BIN MD 2026.1.219: SetViewPoint only logs, GetViewPoint returns -1; CLO Render setting)",
                                  {"requested": index, "actual": actual})
            check(checks, "render_viewpoint_index", index, actual, actual == index, reason)
        else:  # load_custom_view
            views, reason = custom_views(self)
            index = int(command["custom_view_index"])
            if views is not None and not 0 <= index < len(views):
                raise BridgeError("object_not_found", "custom_view_index is outside the custom view list", {"custom_view_count": len(views)})
            call("LoadCustomViewIn3DWindow", index)
            unverified.append("3D camera now shows the custom view (no camera getter)")
        result = {"action": action, "native_calls": calls, "checks": checks, "state": "3D view/display state only; garment and document untouched"}
        level = self.settle_checks(checks, result, "View display readback mismatch")
        if unverified:
            level = "observed"
        return result, self.verification(level, ["native_ui_calls_returned"] + (["native_getter_readback"] if checks else []),
                                         "native_readback" if checks else "native_return_only", unverified)

    # ------------------------------------------------------------------ animation.timeline
    def ra_animation_timeline(self, command):
        action = checked_action(self, command, TIMELINE)
        u = "utility_api"
        frames = timeline_frames(self)
        if action == "get":
            layer = int(command.get("layer_index", 0))
            pair, reason = read(self, u, "GetAnimationLayerFrameRange", layer)
            valid = isinstance(pair, (list, tuple)) and len(pair) == 2 and all(finite_number(v) and v > -1e30 for v in pair)
            result = {**frames, "layer_index": layer, "layer_frame_range": list(pair) if valid else None,
                      "layer_frame_range_reason": reason or (None if valid else "invalid range (CLO docs: -FLT_MAX when invalid)")}
            return result, self.verification("observed", ["native_animation_frame_getters"], "native_readback", ["frame unit (frames vs seconds)"])
        if action == "set_frames":
            keys = [key for key in ("start_frame", "end_frame", "current_frame") if key in command]
            if not keys:
                raise BridgeError("invalid_arguments", "Provide start_frame, end_frame and/or current_frame")
            start = float(command.get("start_frame", frames["start_frame"] if finite_number(frames["start_frame"]) else 0.0))
            end = command.get("end_frame", frames["end_frame"])
            if ("start_frame" in command or "end_frame" in command) and finite_number(end) and not start < float(end):
                raise BridgeError("invalid_arguments", "start_frame must be below end_frame", {"current_frames": frames})
            order = (["end_frame", "start_frame"] if finite_number(frames["end_frame"]) and start >= frames["end_frame"] else ["start_frame", "end_frame"]) + ["current_frame"]
            setters = {"start_frame": "SetStartAnimationFrame", "end_frame": "SetEndAnimationFrame", "current_frame": "SetCurrentAnimationFrame"}
            for key in order:
                if key in command:
                    self.mutate(u, setters[key], float(command[key]))
            after = timeline_frames(self)
            checks = {}
            for key in keys:
                self.record_check(checks, key, float(command[key]), after[key], "float", after["unavailable"].get(key))
            result = {"frames_before": frames, "frames_after": after, "order": [key for key in order if key in command], "checks": checks}
            level = self.settle_checks(checks, result, "Animation frame readback mismatch")
            return result, self.verification(level, ["animation_frame_getter_readback"], "native_readback")
        if action == "move_to_frame":
            frame = float(command["frame"])
            self.mutate(u, "MoveAnimationFrame", frame)
            after = timeline_frames(self)
            checks = {}
            self.record_check(checks, "current_frame", frame, after["current_frame"], "float", after["unavailable"].get("current_frame"))
            result = {"frame": frame, "frames_before": frames, "frames_after": after, "checks": checks}
            level = self.settle_checks(checks, result, "Current frame after MoveAnimationFrame differs")
            return result, self.verification(level, ["current_frame_readback"], "native_readback", ["cloth shape shown at that frame"])
        if action in ("recording", "copy_first_cache"):
            if action == "recording":
                self.mutate(u, "SetAnimationRecording", bool(command["enabled"]))
                unverified = ["recording state (no getter); recording may continue after the call returns"]
            else:
                if self.before["pattern_count"] == 0:
                    raise BridgeError("precondition_failed", "Copying the first cloth cache requires garment patterns")
                self.mutate(u, "CopyFromFirstClothCache")
                unverified = ["cloth positions at the current frame (no cloth position readback in MD)"]
            return {"action": action, "frames_after": timeline_frames(self)}, self.verification("observed", ["native_call_returned"], "native_return_only", unverified)
        # export_video
        target = self.artifact_path(command["path"], VIDEO_OUT)
        overwrite = command.get("overwrite", False)
        if target.exists() and not overwrite:
            raise BridgeError("file_exists", "Refusing to overwrite existing artifact")
        start = command.get("start_frame", frames["start_frame"])
        end = command.get("end_frame", frames["end_frame"])
        if not (finite_number(start) and finite_number(end)) or not start < end:
            raise BridgeError("invalid_arguments", "start_frame must be below end_frame (current frames: %r..%r)" % (frames["start_frame"], frames["end_frame"]))
        options = self.native_object("VideoExportOption")
        sent = {"width": int(command.get("width", 1280)), "height": int(command.get("height", 720)), "fps": int(command.get("fps", 30)),
                "startFrame": int(round(start)), "endFrame": int(round(end))}
        for prop, value in sent.items():
            self.set_option(options, prop, value)
        stage = self.staging_dir("-render")
        staged = stage / target.name
        # Dialog-free overload (CLO docs; BIN: DialogController::ExportAnimationVideoSilent, synchronous, encodes a
        # QuickTime stream and copies it to the path). It returns "" when no encoder/animation layer is available.
        returned = self.ui_call("export_api", "ExportAnimationVideo", str(staged), options)
        result, verification = publish_single(self, stage, staged, target, returned, "ExportAnimationVideo", overwrite, video=True,
                                              native_args={"_filePath": str(staged), "_options": sent},
                                              hint="MD returns '' when no video encoder or animation layer is available or the frame range is invalid")
        result["video_options"] = sent
        return result, verification

    # ------------------------------------------------------------------ wind
    def ra_wind(self, command):
        action = checked_action(self, command, WIND)
        u = "utility_api"
        index = int(command.get("controller_index", 0))
        if action == "get":
            # BIN: an out-of-range controller_index reads a default WindControllerOptions (no error).
            return wind_state(self, index), self.verification("observed", ["native_wind_getters"], "native_readback",
                                                               ["position unit (mm assumed)", "wind_type value meanings",
                                                                "controller_index existence (out-of-range indices read defaults)"])
        if not any(key in command for key in ("active", "position", "rotation", "controller")):
            raise BridgeError("invalid_arguments", "Provide active, position, rotation and/or controller")
        if self.explicit(command, ["controller_index"]) and "controller" not in command:
            raise BridgeError("invalid_arguments", "controller_index is only valid with controller")
        before = wind_state(self, index)
        sent = options = None
        if "controller" in command:
            # Read and fill the whole option object before any native write.
            spec = command["controller"]
            if not spec:
                raise BridgeError("invalid_arguments", "controller needs at least one field")
            options = self.api(u, "GetWindControllerSettings", index)
            sent = {}
            for field, prop, kind in WIND_FIELDS:
                if field in spec:
                    value = bool(spec[field]) if kind == "bool" else int(spec[field]) if kind == "int" else float(spec[field])
                    self.set_option(options, prop, value)
                    sent[prop] = value
        if "active" in command:
            self.mutate(u, "SetWindActive", bool(command["active"]))
        for key, setter in (("position", "SetWindPosition"), ("rotation", "SetWindRotation")):
            if key in command:
                value = command[key]
                self.mutate(u, setter, float(value["x"]), float(value["y"]), float(value["z"]))
        if options is not None:
            ok = self.mutate(u, "SetWindControllerSettings", index, options)
            self.verify(ok is True, "Native SetWindControllerSettings returned false (CLO docs: invalid controller index)")
        after = wind_state(self, index)
        checks = {}
        if "active" in command:
            check(checks, "active", command["active"], after["active"], after["active"] is command["active"], after["unavailable"].get("active"))
        for key in ("position", "rotation"):
            if key in command:
                for axis_index, axis in enumerate("xyz"):
                    actual = after[key][axis_index] if isinstance(after.get(key), list) and len(after[key]) == 3 else None
                    self.record_check(checks, key + "." + axis, float(command[key][axis]), actual, "angle" if key == "rotation" else "float",
                                      after["unavailable"].get(key) or ("unexpected readback shape" if actual is None else None))
        if sent is not None:
            controller = after.get("controller") or {}
            for field, prop, kind in WIND_FIELDS:
                if field in command["controller"]:
                    self.record_check(checks, "controller." + field, sent[prop], controller.get(field), kind,
                                      after["unavailable"].get("controller") or ("field missing" if field not in controller else None))
        result = {"controller_index": index, "before": before, "after": after, "controller_sent": sent, "checks": checks}
        level = self.settle_checks(checks, result, "Wind readback mismatch")
        return result, self.verification(level, ["wind_getter_readback"], "native_readback", ["simulated wind effect on the cloth", "position unit (mm assumed)"])


def render_values(self, values, fields):
    if not 1 <= len(values) <= len(fields):
        raise BridgeError("invalid_arguments", "values needs 1.." + str(len(fields)) + " entries")
    out = {}
    for key, value in values.items():
        kind = fields.get(key)
        if kind is None:
            raise BridgeError("invalid_arguments", "Unknown option field " + key, {"fields": sorted(fields)})
        if kind == "bool":
            if not isinstance(value, bool):
                raise BridgeError("invalid_arguments", key + " must be a boolean")
        elif kind in ("int", "float"):
            if not finite_number(value) or abs(value) > 1000000 or (kind == "int" and int(value) != value):
                raise BridgeError("invalid_arguments", key + " must be a finite " + ("integer" if kind == "int" else "number"))
            value = int(value) if kind == "int" else float(value)
        else:
            if not isinstance(value, str) or len(value) > 1024 or "\x00" in value:
                raise BridgeError("invalid_arguments", key + " must be a string up to 1024 characters")
            if key == "m_FilePath":
                value = str(artifact_dir(self, value))
                Path(value).mkdir(parents=True, exist_ok=True)
            elif key == "m_FileName":
                if not value or "/" in value or "\\" in value or value in (".", ".."):
                    raise BridgeError("invalid_arguments", "m_FileName must be a plain file name")
            elif key == "m_Texture" and value:
                value = str(self.path(value, IMAGE_EXTENSIONS, True))
            elif key == "m_ColorHex" and not COLOR_HEX.match(value):
                raise BridgeError("invalid_arguments", "m_ColorHex must look like #RRGGBB or #RRGGBBAA")
        out[key] = value
    return out


def png_dims(path):
    info = png_info(path)
    return {"width": info["width"], "height": info["height"], "mime_type": "image/png"} if info else None


def publish_single(self, stage, staged, target, returned, native, overwrite, video=False, native_args=None, hint=None):
    files, adopted = gather(stage, returned)
    details = {"native_return": _short(returned, 500), "native_args": native_args}
    if hint:
        details["hint"] = hint
    if not files:
        raise BridgeError("verification_failed", "Native " + native + " produced no file", details)
    produced = staged if staged in files else files[0]
    fmt = detect(produced)
    wanted = SUFFIX_FORMATS.get(target.suffix.lower())
    unverified = []
    adjusted = False
    if fmt is None or (not video and fmt not in ("png", "jpeg")) or (video and fmt not in ("mp4", "mov", "avi", "gif")):
        if video and fmt is None and produced.stat().st_size > 0:
            unverified.append("video container not recognised (size only)")
        else:
            raise BridgeError("verification_failed", "Native " + native + " output is not a " + ("video" if video else "PNG/JPEG image"),
                              dict(details, format=fmt))
    elif fmt != wanted:
        target = target.with_suffix(FORMAT_SUFFIX[fmt])
        adjusted = True
        if target.exists() and not overwrite:
            raise BridgeError("file_exists", "Refusing to overwrite existing artifact " + str(target))
    target.parent.mkdir(parents=True, exist_ok=True)
    artifact = self.promote(produced, target, overwrite)
    extra = [str(item.name) for item in files if item != produced]
    result = {"native_call": native, "native_args": native_args, "artifact": artifact, "format": fmt, "target_suffix_adjusted": adjusted,
              "native_return": _short(returned, 1000), "adopted_from_native_paths": adopted, "other_native_outputs_not_published": extra,
              "document": "untouched (file export)"}
    if not video:
        dims = png_dims(Path(artifact["path"]))
        result["images"] = [{"path": artifact["path"], "sha256": artifact["sha256"], "bytes": artifact["bytes"], **(dims or {"mime_type": "image/jpeg"})}]
    level = "verified" if not unverified else "observed"
    return result, self.verification(level, ["native_output_collected", "content_magic_checked", "artifact_size_and_sha256"], "file_verified",
                                     unverified + (["video length/frames"] if video else ["image content shows the requested view"]))


def zcmr_from_view(self, command, target, overwrite):
    add = bool(command.get("add_to_list", False))
    # Count first via the documented getter; an unreadable count is reported, never compared.
    before, before_reason = custom_views(self)
    stage = self.staging_dir("-render")
    output = stage / target.name
    # BIN: with add=True MD adds a custom view named after the file stem (camera data kept in the project, not a
    # reference to the file), then writes the .zcmr; staging keeps the stem and the artifact rules.
    native_args = {"_filePath": str(output), "_addToList": add}
    if add:
        returned = self.mutate("export_api", "GenerateZcmrFrom3DWindow", str(output), True)
    else:
        returned = self.ui_call("export_api", "GenerateZcmrFrom3DWindow", str(output), False)
    if not output.is_file():
        files, _ = gather(stage, returned)
        output = next((item for item in files if item.suffix.lower() == ".zcmr"), output)
    if not output.is_file() or output.stat().st_size == 0:
        raise BridgeError("verification_failed", "GenerateZcmrFrom3DWindow wrote no .zcmr file", {"native_return": _short(returned, 500), "native_args": native_args})
    zip_ok = zipfile.is_zipfile(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    artifact = self.promote(output, target, overwrite)
    after, after_reason = custom_views(self)
    checks, unverified = {}, [] if zip_ok else [".zcmr container format"]
    added_view = None
    if add:
        if before is None or after is None:
            reason = "custom view count unreadable " + ("before: " + str(before_reason) if before is None else "after: " + str(after_reason))
            checks["custom_view_count"] = {"status": "readback_unavailable", "expected": None if before is None else len(before) + 1,
                                           "actual": None if after is None else len(after), "reason": reason}
            unverified.append("custom view added (" + reason + ")")
        else:
            check(checks, "custom_view_count", len(before) + 1, len(after), len(after) == len(before) + 1)
            added_view = after[-1] if after and len(after) == len(before) + 1 else None
    result = {"artifact": artifact, "added_to_custom_view_list": add, "zip_container_valid": zip_ok, "native_return": _short(returned, 500),
              "native_args": native_args, "custom_view_count_before": len(before) if before is not None else None,
              "custom_view_count_after": len(after) if after is not None else None, "checks": checks,
              "added_custom_view_name": added_view.get("name") if isinstance(added_view, dict) else None}
    level = self.settle_checks(checks, result, "Custom view list did not grow by one")
    if unverified:
        level = "observed"
    elif not add:
        level = "verified"
    return result, self.verification(level, ["native_wrote_file", "artifact_size_and_sha256"] + (["zip_container_valid"] if zip_ok else []) +
                                     (["custom_view_count_increment"] if checks.get("custom_view_count", {}).get("status") == "matched" else []),
                                     "native_readback" if add else "file_verified", unverified)


def timeline_frames(self):
    out, unavailable = {}, {}
    for key, getter in (("start_frame", "GetStartAnimationFrame"), ("end_frame", "GetEndAnimationFrame"),
                        ("total_end_frame", "GetTotalEndAnimationFrame"), ("current_frame", "GetCurrentAnimationFrame")):
        value, reason = read(self, "utility_api", getter)
        out[key] = float(value) if finite_number(value) and value > -1e30 else None
        if reason or out[key] is None:
            unavailable[key] = reason or "invalid value"
    out["unavailable"] = unavailable
    return out


def wind_state(self, index):
    u = "utility_api"
    out, unavailable = {}, {}
    out["active"], reason = read(self, u, "GetWindActive")
    if reason:
        unavailable["active"] = reason
    for key, getter in (("position", "GetWindPosition"), ("rotation", "GetWindRotation")):
        value, reason = read(self, u, getter)
        out[key] = [float(v) for v in value] if isinstance(value, (list, tuple)) and all(finite_number(v) for v in value) else None
        if reason or out[key] is None:
            unavailable[key] = reason or "unexpected return"
    options, reason = read(self, u, "GetWindControllerSettings", index)
    if reason:
        unavailable["controller"] = reason
        out["controller"] = None
    else:
        out["controller"] = {field: getattr(options, prop, None) for field, prop, _ in WIND_FIELDS}
    out["controller_index"] = index
    out["unavailable"] = unavailable
    return out


HANDLERS = {"render.settings": "ra_render_settings", "render.image": "ra_render_image", "view.display": "ra_view_display",
            "animation.timeline": "ra_animation_timeline", "wind": "ra_wind"}
