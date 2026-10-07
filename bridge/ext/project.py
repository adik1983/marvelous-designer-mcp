"""Project extension (MD 2026.1.219): read-only project/file/metadata/library inspection, project
file operations with recovery saves, garment metadata, API metadata of CLO files, and MD's global
user libraries.

library.manage writes MD's global library (outside the project): recovery_path cannot undo it.
Module globals of bridge/dispatcher.py arrive as `core`.

Semantics follow CLO's API reference (developer.clo3d.com): utility_api Get/SetAPIMetaData take a
CLO FILE path (the metadata lives in that file), AddColorSwatch keys all three maps by PLM ID,
ValidateCLOFile returns {"isValid": "true"/"false", "fileType": ...}, ImportFile(path, options)
loads OBJ/FBX/glTF as avatar (ImportObjectType 0) or trim (1), SaveCLOFileThumbnail writes a PNG.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import zipfile

HANDLERS = {"project.inspect": "proj_inspect", "project.manage": "proj_manage", "library.manage": "proj_library"}

U = "utility_api"
CLO_FILES = (".zprj", ".zpac", ".zfab", ".jfab", ".avt", ".pos", ".zcmr")
METADATA_FILES = (".zfab", ".jfab", ".zprj", ".zpac", ".avt")
FABRIC_METADATA_FILES = (".zfab", ".jfab")
# ImportFile(filePath, ImportExportOption): "Load File(obj, fbx, gltf) by obj type", loadObjectType
# 0 avatar, 1 trim (ApiTypes member ImportObjectType). ZPRJ/ZPAC/Alembic have dedicated actions.
IMPORT_FILES = (".obj", ".fbx", ".gltf")
IMPORT_OBJECT_TYPES = {"avatar": 0, "trim": 1}
THUMBNAIL_SOURCES = (".zprj", ".zpac", ".zfab", ".avt")
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg")
THUMBNAIL_OUTPUT = (".png",)  # SaveCLOFileThumbnail: "Save Preview thumbnail image file(png type)"
SWATCH_FILES = (".aco", ".ase", ".csv", ".txt", ".xml", ".json")
ALEMBIC_UNITS = {"mm": "MEASURE_UNIT_MM", "cm": "MEASURE_UNIT_CM", "m": "MEASURE_UNIT_M", "inch": "MEASURE_UNIT_INCH",
                 "feet": "MEASURE_UNIT_FEET", "auto": "MEASURE_UNIT_AUTO"}
MAX_TEXT = 1024
MAX_PLM_ID = 64
SWATCH_NAME_FORBIDDEN = set('/\\:*?"<>|')
# AddBlockTypeToStyle _blockType list (CLO API reference).
BLOCK_TYPES = ("Front Body", "Back Body", "Full Body", "Sleeves", "Collar", "Raglan Front Body", "Raglan Back Body", "Raglan Full Body",
               "Raglan Sleeve", "Raglan Collar", "Hem", "Placket Front", "Cuff", "Front Skirt", "Skirt Back", "Full Skirt", "Front Pants",
               "Back Pants", "Left Pants", "Right Pants", "Front Left Pants", "Front Right Pants", "Back Left Pants", "Back Right Pants",
               "Full Pants", "Waistband", "Cuff Leg")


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


def text_map(value, label, limit=100):
    """Validate a string->string object (the Python schema validator does not check additionalProperties)."""
    if not isinstance(value, dict) or len(value) > limit:
        raise core.BridgeError("invalid_arguments", label + " must be an object with at most %d entries" % limit)
    for key, item in value.items():
        if not isinstance(key, str) or not key or len(key) > 256 or not isinstance(item, str) or len(item) > MAX_TEXT or "\x00" in key + item:
            raise core.BridgeError("invalid_arguments", label + " keys and values must be strings (keys 1..256, values <= %d characters)" % MAX_TEXT)
    return dict(value)


def parsed_metadata(raw):
    data = core._native_json(raw)
    return data if isinstance(data, dict) and "raw" not in data else None


def api_metadata_map(raw):
    """Get(API)MetaData returns a 'json string for meta data [key - value] list'. Accept a JSON
    object, a list of {"key", "value"} objects or [key, value] pairs; "" is no metadata; None when
    the string has another shape."""
    if raw == "":
        return {}
    data = core._native_json(raw)
    if isinstance(data, dict):
        return None if set(data) == {"raw"} and data["raw"] == raw else data
    if isinstance(data, list):
        pairs = {}
        for item in data:
            if isinstance(item, dict) and "key" in item and "value" in item:
                pairs[str(item["key"])] = item["value"]
            elif isinstance(item, (list, tuple)) and len(item) == 2:
                pairs[str(item[0])] = item[1]
            else:
                return None
        return pairs
    return None


def plm_id_for(swatch, name):
    """Stable PLM ID for a colour the caller gave no ID: same swatch + colour name -> same ID."""
    return "MCP-" + hashlib.sha256((swatch + "\x00" + name).encode("utf-8")).hexdigest()[:12].upper()


def garment_package_problem(path):
    """Why a .zpac is not a garment package MD can import without a dialog, or None.

    A genuine ZPAC (e.g. MD's Preset/Skinsuit/SkinSuit.zpac) is a ZIP with a clofiles.json manifest,
    one .pac and its resources. Live MD 2026.1.219: a ZIP holding only a Modular block .pac (MD's
    Preset/Modular/*.zmdr renamed) opened the blocking dialog "Failed to load garment because of this
    pattern data is corrupted" on ImportZpac - so anything else is refused before the native call."""
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            if archive.testzip() is not None:
                return "ZIP member CRC mismatch"
    except (zipfile.BadZipFile, OSError) as exc:
        return "not a ZIP archive (" + str(exc)[:80] + ")"
    if "clofiles.json" not in names:
        return "missing clofiles.json manifest (Modular .zmdr blocks are not garment packages)"
    if sum(name.lower().endswith(".pac") for name in names) != 1:
        return "needs exactly one .pac garment file"
    return None


def package_pose_entries(path):
    """Avatar members (.avt) of a ZPRJ. Live MD 2026.1.219: merging a ZPRJ that carries an avatar into
    a scene with an avatar opened the 'Pose & Size' dialog; a ZPAC with only a .pos did not."""
    try:
        with zipfile.ZipFile(path) as archive:
            return [name for name in archive.namelist() if name.lower().endswith(".avt")]
    except (zipfile.BadZipFile, OSError):
        return []


def image_magic(path):
    head = Path(path).read_bytes()[:8]
    return "png" if head.startswith(b"\x89PNG\r\n\x1a\n") else "jpeg" if head.startswith(b"\xff\xd8\xff") else None


INSPECT = {"info": ((), ()), "validate_file": (("path",), ()), "metadata": ((), ()),
           "file_metadata": (("path",), ()), "libraries": ((), ())}
MANAGE = {"new": (("recovery_path",), ()),
          "import_zprj": (("path", "recovery_path"), ("load_avatar", "load_garment", "load_scene_and_props", "load_render_properties",
                                                      "load_custom_view", "load_display_settings", "translation_native")),
          "import_zpac": (("path", "recovery_path"), ("append",)),
          "import_file": (("path", "recovery_path", "object_type"), ("append",)),
          "import_alembic": (("path", "recovery_path"), ("unit", "scale", "load_type", "align_to_ground", "trace_patterns", "add_arrangement_points",
                                                         "auto_fitting_suit", "morphing_frame_count", "move_garment_to_start", "translation_native")),
          "export_zpac": (("path",), ("overwrite",)),
          "save_thumbnail": (("source_path", "path"), ("thumbnail_index", "overwrite")),
          "set_metadata": (("metadata",), ()), "change_metadata": (("key", "value"), ()),
          "set_file_api_metadata": (("path", "api_metadata"), ())}
LIBRARY = {"create_library": ((), ()), "delete_library": (("library_index",), ()),
           "add_folder": (("library_index", "folder_path"), ()), "delete_folder": (("library_index", "folder_index"), ()),
           "add_swatch": (("tab_name", "colors"), ()),
           "add_swatch_files": (("tab_name", "paths"), ()), "load_swatch_files": (("tab_name", "paths"), ()),
           "rename_tab": (("tab_name", "new_name"), ()), "delete_tab": (("tab_name",), ()),
           "rename_item": (("tab_name", "item_index", "new_name"), ()), "delete_item": (("tab_name", "item_index"), ()),
           "add_style": (("style_name", "category_path"), ("thumbnail_path", "line_name")),
           "add_line": (("line_name", "category_path"), ("thumbnail_path",)),
           "add_block_type": (("block_name", "block_type", "style_name", "category_path"), ("line_name",))}


class Commands:
    # ------------------------------------------------------------------
    # Helpers (proj_ prefix: one namespace with the other extensions)
    # ------------------------------------------------------------------
    def proj_scene_counts(self):
        # Avatar names too: live MD 2026.1.219 ImportAlembic of an animated avatar REPLACED the avatar (count unchanged).
        names, _ = self.try_api("export_api", "GetAvatarNameList")
        return {"pattern_count": self.api("pattern_api", "GetPatternCount"), "sewing_count": self.api("pattern_api", "GetSeamlinePairGroupCount"),
                "fabric_count": self.api("fabric_api", "GetFabricCount", False), "avatar_count": self.api("export_api", "GetAvatarCount"),
                "avatar_names": list(names) if isinstance(names, (list, tuple)) else None}

    def proj_dir(self, value, under_artifacts=False, create=False):
        """A workspace directory (never protected adapter directories); outputs only under artifacts/."""
        raw = Path(value)
        path = (raw if raw.is_absolute() else self.root / raw).resolve()
        if not core._contained(path, self.root) or path == self.root:
            raise core.BridgeError("unsafe_path", "Folder must resolve inside the permitted workspace")
        if any(part.casefold() in core.PROTECTED_ARTIFACT_DIRS for part in path.relative_to(self.root).parts):
            raise core.BridgeError("unsafe_path", "Protected workspace directories are not library folders")
        artifacts = self.root / "artifacts"
        if under_artifacts and (not core._contained(path, artifacts) or path == artifacts):
            raise core.BridgeError("unsafe_path", "This folder receives MD output and must be under <workspace>/artifacts/")
        if create:
            path.mkdir(parents=True, exist_ok=True)
        if not path.is_dir():
            raise core.BridgeError("file_not_found", "Folder does not exist")
        return path

    def proj_tabs(self):
        tabs = self.api(U, "GetColorSwatchLibraryTabList")
        self.verify(isinstance(tabs, list) and all(isinstance(t, str) for t in tabs), "Native swatch tab list is not a list of names")
        return tabs

    def proj_import_result(self, label, path, backup, before, returned, extra=None):
        result = {"source_path": str(path), "source_sha256": core.file_sha256(path), "recovery": backup, "native_call": label,
                  "native_returned": returned, "counts_before": before, **(extra or {})}
        self.verify(returned is True, "Native " + label + " returned " + repr(returned))
        after = self.proj_scene_counts()
        result.update(counts_after=after, project_path_after=self.api(U, "GetProjectFilePath"))
        if after == before:
            raise core.BridgeError("verification_failed", label + " returned True but no pattern/fabric/avatar/sewing count or avatar name changed", None, result)
        if after["avatar_count"] == before["avatar_count"] and after.get("avatar_names") != before.get("avatar_names"):
            result["avatar_replaced"] = {"before": before.get("avatar_names"), "after": after.get("avatar_names")}
        return result

    # ------------------------------------------------------------------
    # project.inspect (read-only)
    # ------------------------------------------------------------------
    def proj_inspect(self, command):
        action = require_action(self, command, INSPECT)
        if action == "info":
            values, errors = {}, {}
            for key, name in (("active_workspace_file_name", "GetActiveWorkspaceFileName"), ("base_path", "GetBasePath"),
                              ("unsaved_changes", "CheckZPRJForUnsavedChanges"), ("asset_share_root", "GetAssetShareRoot")):
                value, reason = self.try_api(U, name)
                values[key] = value
                if reason is not None:
                    errors[key] = reason
            result = {"project_name": self.before["project_name"], "project_path": self.before["project_path"], **values, "read_errors": errors}
            return result, self.verification("observed", ["native_reads"], "native_readback", ["whether the workspace file name includes path/extension"])
        if action == "validate_file":
            # Documented: signature check of the file; map {"isValid": "true"/"false", "fileType": e.g. "CLO Fabric"}.
            path = self.path(command["path"], CLO_FILES, True)
            report = self.api(U, "ValidateCLOFile", str(path))
            self.verify(isinstance(report, dict), "ValidateCLOFile did not return a map")
            report = core._jsonable(report, {})
            valid = str(report.get("isValid", "")).strip().lower()
            result = {"path": str(path), "sha256": core.file_sha256(path), "is_valid": {"true": True, "false": False}.get(valid),
                      "file_type": report.get("fileType"), "report": report}
            return result, self.verification("verified" if result["is_valid"] is not None else "observed", ["native_validation_report"],
                                             "native_readback", [] if result["is_valid"] is not None else ["report lacks isValid true/false"])
        if action == "metadata":
            raw = self.api(U, "GetMetaDataForCurrentGarment")
            return {"garment_metadata": core._native_json(raw),
                    "note": "API metadata belongs to CLO files: read it with action=file_metadata (utility_api.GetAPIMetaData(filePath))."}, \
                self.verification("observed", ["native_reads"], "native_readback", ["garment metadata string format"])
        if action == "file_metadata":
            path = self.path(command["path"], METADATA_FILES, True)
            # GetAPIMetaDataFromFile is the fabric-file reader (.zfab/.jfab); utility GetAPIMetaData(filePath) reads any CLO file.
            module, native = ("fabric_api", "GetAPIMetaDataFromFile") if path.suffix.lower() in FABRIC_METADATA_FILES else (U, "GetAPIMetaData")
            raw = self.api(module, native, str(path))
            data = api_metadata_map(raw)
            return {"path": str(path), "sha256": core.file_sha256(path), "native_call": module + "." + native,
                    "api_metadata": data if data is not None else core._native_json(raw)}, \
                self.verification("observed", ["native_read"], "native_readback", [] if data is not None else ["metadata string is not a key-value JSON"])
        tabs, reason = self.try_api(U, "GetColorSwatchLibraryTabList")
        root, root_reason = self.try_api(U, "GetAssetShareRoot")
        result = {"color_swatch_tabs": tabs if reason is None else {"unavailable": reason},
                  "asset_share_root": root if root_reason is None else {"unavailable": root_reason},
                  "note": "MD exposes no getter for user custom libraries, their folders, swatch items or modular categories."}
        return result, self.verification("observed", ["native_reads"], "native_readback", [])

    # ------------------------------------------------------------------
    # project.manage
    # ------------------------------------------------------------------
    def proj_manage(self, command):
        action = require_action(self, command, MANAGE)
        return getattr(self, "proj_manage_" + action)(command)

    def proj_manage_new(self, command):
        recovery = self.path(command["recovery_path"], (".zprj",))
        backup = self.save({"path": str(recovery)})["artifact"]
        unsaved, reason = self.try_api(U, "CheckZPRJForUnsavedChanges")
        if unsaved is not False:
            # A "save changes?" prompt would block the main thread the bridge runs on. The recovery
            # save completed (known progress -> partial), NewProject was not called.
            raise core.BridgeError("verification_failed", "Refused NewProject: the project still reports unsaved changes after the recovery save, "
                                   "so MD could open a modal prompt", {"unsaved_changes": unsaved, "reason": reason, "new_project_called": False},
                                   {"recovery": backup, "new_project_called": False})
        before = self.proj_scene_counts()
        self.verify(self.mutate(U, "NewProject") is None, "Native NewProject returned an unexpected value")
        after = self.proj_scene_counts()
        result = {"recovery": backup, "counts_before": before, "counts_after": after,
                  "project_name_after": self.api(U, "GetProjectName"), "project_path_after": self.api(U, "GetProjectFilePath")}
        if after["pattern_count"] != 0 or after["sewing_count"] != 0:
            raise core.BridgeError("verification_failed", "NewProject left patterns or sewing in the scene", None, result)
        return result, self.verification("verified", ["recovery_archive_saved", "no_unsaved_changes_before_new", "empty_garment_after"],
                                         "native_readback", ["avatar/scene defaults of the new project"])

    def proj_translation(self, options, command):
        """translationValueX/Y/Z of ImportZPRJOption/ImportAlembicOption (native units: ZPRJ translationUnit, Alembic aUnit)."""
        value = command.get("translation_native")
        if value is None:
            return None
        if not isinstance(value, dict) or set(value) - {"x", "y", "z"} or not value or \
                not all(isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) <= 100000 for v in value.values()):
            raise core.BridgeError("invalid_arguments", "translation_native must be {x, y, z} numbers (|v| <= 100000)")
        for axis, item in value.items():
            self.set_option(options, "translationValue" + axis.upper(), float(item))
        # Live MD 2026.1.219: reading ImportZPRJOption.translationUnit raises "Unable to convert function return value"
        # (CLO_API_UNIT has no Python binding), so the unit is reported, never read through the binding.
        try:
            unit = getattr(options, "translationUnit", None)
        except (TypeError, RuntimeError):
            unit = "unreadable (CLO_API_UNIT has no Python conversion)"
        return {"values": {axis: float(item) for axis, item in value.items()},
                "native_unit_field": None if unit is None else (unit if isinstance(unit, (int, float, str)) else repr(unit))}

    def proj_refuse_pose_dialog(self, path):
        """Live MD 2026.1.219: merging a package that carries avatar/pose data into a scene that already
        has an avatar opens the blocking 'Open - Pose & Size' dialog (maintain current avatar vs. use
        the file's); ImportZPRJOption/ImportExportOption expose no field to answer it."""
        entries = package_pose_entries(path)
        if entries and self.proj_scene_counts().get("avatar_count", 0) > 0:
            raise core.BridgeError("dialog_guard", "This import would open MD's blocking 'Pose & Size' dialog: the package carries "
                                   "an avatar and the scene already has one. Import into a scene without avatar, use import_zpac "
                                   "(a ZPAC with pose data imported without dialog live), or export the garment without avatar.", {"pose_entries": entries[:20]})

    def proj_manage_import_zprj(self, command):
        path = self.path(command["path"], (".zprj",), True)
        recovery = self.path(command["recovery_path"], (".zprj",))
        if path == recovery:
            raise core.BridgeError("invalid_arguments", "Recovery path must differ from input path")
        self.verify(zipfile.is_zipfile(path), "Input project is not a ZPRJ ZIP archive")
        self.proj_refuse_pose_dialog(path)
        options = self.native_object("ImportZPRJOption")
        load_avatar, load_garment = bool(command.get("load_avatar", False)), bool(command.get("load_garment", True))
        if not (load_avatar or load_garment):
            raise core.BridgeError("invalid_arguments", "Merge import needs load_garment and/or load_avatar")
        scene = {field: bool(command.get(key, False)) for key, field in (("load_custom_view", "bLoadCustomView"), ("load_display_settings", "bLoadDisplaySettings"),
                                                                          ("load_render_properties", "bLoadRenderProperties"), ("load_scene_and_props", "bLoadSceneAndProps"))}
        for field, value in (("bAppend", True), ("bLoadAvatar", load_avatar), ("bLoadGarment", load_garment), *scene.items()):
            self.set_option(options, field, value)
        translation = self.proj_translation(options, command)
        before = self.proj_scene_counts()
        path_before = self.api(U, "GetProjectFilePath")
        backup = self.save({"path": str(recovery)})["artifact"]
        returned = self.mutate("import_api", "ImportZprj", str(path), options)
        result = self.proj_import_result("ImportZprj", path, backup, before, returned,
                                         {"append": True, "load_avatar": load_avatar, "load_garment": load_garment, "project_path_before": path_before,
                                          "scene_options": scene, **({"translation": translation} if translation else {})})
        if load_garment and result["counts_after"]["pattern_count"] < before["pattern_count"]:
            raise core.BridgeError("verification_failed", "Merge import reduced the pattern count", None, result)
        return result, self.verification("observed", ["recovery_archive_saved", "native_returned_true", "scene_counts_changed"], "native_readback",
                                         ["merged object placement", "current document path after a merge"])

    def proj_manage_import_zpac(self, command):
        path = self.path(command["path"], (".zpac",), True)
        problem = garment_package_problem(path)
        if problem:
            raise core.BridgeError("invalid_input", "Not an importable garment package: " + problem)
        recovery = self.path(command["recovery_path"], (".zprj",))
        options = self.native_object("ImportExportOption")
        self.set_option(options, "bAdd", bool(command.get("append", True)))
        self.set_option(options, "bAutoTranslate", False)
        before = self.proj_scene_counts()
        backup = self.save({"path": str(recovery)})["artifact"]
        returned = self.mutate("import_api", "ImportZpac", str(path), options)
        result = self.proj_import_result("ImportZpac", path, backup, before, returned, {"append": options.bAdd})
        return result, self.verification("observed", ["recovery_archive_saved", "native_returned_true", "scene_counts_changed"], "native_readback",
                                         ["ZPAC content placement", "append semantics"])

    def proj_manage_import_file(self, command):
        """ImportFile(filePath, ImportExportOption): documented as 'Load File(obj, fbx, gltf) by obj type'
        with loadObjectType 0 avatar / 1 trim (runtime member ImportObjectType). CLO notes the importer
        may show its dialog per file type; ZPRJ/ZPAC/Alembic use their option-driven importers instead."""
        path = self.path(command["path"], IMPORT_FILES, True)
        recovery = self.path(command["recovery_path"], (".zprj",))
        object_type = command["object_type"]
        if object_type not in IMPORT_OBJECT_TYPES:
            raise core.BridgeError("invalid_arguments", "object_type must be avatar or trim")
        append = bool(command.get("append", True))
        options = self.native_object("ImportExportOption")
        self.set_option(options, "ImportObjectType", IMPORT_OBJECT_TYPES[object_type])
        self.set_option(options, "bAdd", append)
        self.set_option(options, "bAutoTranslate", False)
        before = self.proj_scene_counts()
        names_before = self.api("export_api", "GetAvatarNameList")
        backup = self.save({"path": str(recovery)})["artifact"]
        returned = self.mutate("import_api", "ImportFile", str(path), options)
        result = {"source_path": str(path), "source_sha256": core.file_sha256(path), "recovery": backup, "native_call": "ImportFile",
                  "native_returned": returned, "object_type": object_type, "native_import_object_type": IMPORT_OBJECT_TYPES[object_type],
                  "append": append, "extension": path.suffix.lower(), "counts_before": before}
        self.verify(returned is True, "Native ImportFile returned " + repr(returned))
        after = self.proj_scene_counts()
        names_after = self.api("export_api", "GetAvatarNameList")
        result.update(counts_after=after, avatar_names_before=names_before, avatar_names_after=names_after)
        kept = isinstance(names_after, list) and isinstance(names_before, list) and names_after[:len(names_before)] == names_before
        if object_type == "avatar" and append:
            if not (after["avatar_count"] == before["avatar_count"] + 1 and kept):
                raise core.BridgeError("verification_failed", "ImportFile (avatar, append) did not add exactly one avatar while keeping the existing ones", None, result)
            checks = ["avatar_count_increment", "existing_avatar_names_preserved"]
        elif object_type == "avatar":
            if after["avatar_count"] < 1:
                raise core.BridgeError("verification_failed", "ImportFile (avatar, replace) left no avatar", None, result)
            checks = ["avatar_present_after_replace"]
        else:
            if not (after["avatar_count"] == before["avatar_count"] and kept):
                raise core.BridgeError("verification_failed", "ImportFile (trim) changed the avatars", None, result)
            checks = ["avatars_unchanged_by_trim_import"]
        return result, self.verification("observed", ["recovery_archive_saved", "native_returned_true"] + checks,
                                         "native_readback" if object_type == "avatar" else "native_return_only",
                                         ["imported geometry placement and scale"] + (["trim object (MD has no trim getter)"] if object_type == "trim" else []))

    def proj_manage_import_alembic(self, command):
        path = self.path(command["path"], (".abc",), True)
        recovery = self.path(command["recovery_path"], (".zprj",))
        options = self.native_object("ImportAlembicOption")
        applied = {}
        if "unit" in command:
            # Live MD 2026.1.219: ApiTypes.AlembicUnit is a class whose MEASURE_UNIT_* members are instance properties
            # (reading them from the class yields the property descriptor), so read the value from an instance.
            unit = getattr(self.native_object("AlembicUnit"), ALEMBIC_UNITS[command["unit"]], None)
            if unit is None or isinstance(unit, property):
                raise core.BridgeError("unsupported_host_option", "AlembicUnit does not expose " + ALEMBIC_UNITS[command["unit"]])
            current = getattr(options, "aUnit", None)
            self.set_option(options, "aUnit", int(unit) if isinstance(current, int) and not isinstance(current, bool) else unit)
            applied["aUnit"] = {"unit": command["unit"], "native_value": unit if isinstance(unit, (int, float, str)) else repr(unit)}
        for key, field, convert in (("scale", "aScale", float), ("load_type", "aLoadType", int),
                                    ("align_to_ground", "boolAlignBottonToGround", bool), ("trace_patterns", "boolTrace2DPatternsFromUVMap", bool)):
            if key in command:
                self.set_option(options, field, convert(command[key]))
                applied[field] = convert(command[key])
        if "morphing_frame_count" in command:
            self.set_option(options, "morphingFrameCount", int(command["morphing_frame_count"]))
            applied["morphingFrameCount"] = int(command["morphing_frame_count"])
        if "move_garment_to_start" in command:
            self.set_option(options, "boolMoveGarmentToStartPosition", bool(command["move_garment_to_start"]))
            applied["boolMoveGarmentToStartPosition"] = bool(command["move_garment_to_start"])
        translation = self.proj_translation(options, command)
        if translation:
            applied["translation"] = translation
        # Live MD 2026.1.219: with the constructor defaults ImportAlembic tried to fit arrangement points to the imported
        # (animated) avatar and opened a blocking "Arrangement Points were not fitted to the avatar. The avatar must be in a
        # T-pose or A-pose." message box. Both avatar-fitting steps are off unless explicitly requested.
        for key, field in (("add_arrangement_points", "boolAddArrangementPoints"), ("auto_fitting_suit", "boolAutoCreateFittingSuit")):
            value = bool(command.get(key, False))
            if hasattr(options, field):
                self.set_option(options, field, value)
                applied[field] = value
        before = self.proj_scene_counts()
        backup = self.save({"path": str(recovery)})["artifact"]
        returned = self.mutate("import_api", "ImportAlembic", str(path), options)
        result = self.proj_import_result("ImportAlembic", path, backup, before, returned, {"options_applied": applied,
                                         "options_note": "fields not given keep ImportAlembicOption constructor defaults"})
        return result, self.verification("observed", ["recovery_archive_saved", "native_returned_true", "scene_counts_changed"], "native_readback",
                                         ["aLoadType values", "imported object type and placement"])

    def proj_manage_export_zpac(self, command):
        overwrite = bool(command.get("overwrite", False))
        target = self.artifact_path(command["path"], (".zpac",))
        staged = self.stage_path(target, overwrite)
        path_before = self.api(U, "GetProjectFilePath")
        returned = self.mutate("export_api", "ExportZPac", str(staged))
        # Documented return: the output file path, "" on error.
        self.verify(isinstance(returned, str) and returned != "", "Native ExportZPac returned " + repr(returned) + " (documented: empty string on error)")
        self.verify(staged.is_file() and staged.stat().st_size > 0, "ZPAC file was not written")
        archive = zipfile.is_zipfile(staged)
        if archive:
            with zipfile.ZipFile(staged) as handle:
                self.verify(bool(handle.namelist()) and handle.testzip() is None, "ZPAC archive is empty or corrupt")
        artifact = self.promote(staged, target, overwrite)
        path_after = self.api(U, "GetProjectFilePath")
        result = {"artifact": artifact, "native_returned": returned, "zip_archive": archive, "project_path_before": path_before,
                  "project_path_after": path_after, "current_document_path_changed": path_before != path_after}
        return result, self.verification("verified" if archive else "observed", ["artifact_size_and_sha256"] + (["zip_crc"] if archive else []),
                                         "file_verified", ["ZPAC reopen fidelity"])

    def proj_manage_save_thumbnail(self, command):
        source = self.path(command["source_path"], THUMBNAIL_SOURCES, True)
        overwrite = bool(command.get("overwrite", False))
        # Documented: writes a PNG preview; thumbnailIndex = index of the thumbnails stored in the CLO file
        # (their number differs by format).
        target = self.artifact_path(command["path"], THUMBNAIL_OUTPUT)
        staged = self.stage_path(target, overwrite)
        index = int(command.get("thumbnail_index", 0))
        returned = self.mutate(U, "SaveCLOFileThumbnail", str(source), str(staged), index)
        self.verify(returned is True, "Native SaveCLOFileThumbnail returned " + repr(returned) + " (thumbnail_index may exceed the thumbnails stored in this file)")
        self.verify(staged.is_file() and staged.stat().st_size > 0, "Thumbnail was not written")
        kind = image_magic(staged)
        self.verify(kind is not None, "Thumbnail is not a PNG/JPEG image")
        artifact = self.promote(staged, target, overwrite)
        return {"source_path": str(source), "artifact": dict(artifact, image=kind, **(core.png_info(target) or {})), "thumbnail_index": index}, \
            self.verification("verified", ["native_returned_true", "image_magic", "artifact_size_and_sha256"], "file_verified",
                              ["thumbnail count per file format"])

    def proj_metadata_checks(self, expected, raw):
        data = parsed_metadata(raw)
        checks = {}
        for key, value in expected.items():
            self.record_check(checks, key, value, data.get(key) if data is not None and key in data else None, "str",
                              None if data is not None else "garment metadata readback is not a JSON object")
            if data is not None and key not in data:
                checks[key] = {"status": "mismatch", "expected": value, "actual": None}
        return checks, core._native_json(raw)

    def proj_manage_set_metadata(self, command):
        metadata = text_map(command["metadata"], "metadata")
        if not metadata:
            raise core.BridgeError("invalid_arguments", "metadata needs at least one entry")
        before = core._native_json(self.api(U, "GetMetaDataForCurrentGarment"))
        self.verify(self.mutate(U, "SetMetaDataForCurrentGarment", json.dumps(metadata, ensure_ascii=False)) is None,
                    "Native SetMetaDataForCurrentGarment returned an unexpected value")
        checks, after = self.proj_metadata_checks(metadata, self.api(U, "GetMetaDataForCurrentGarment"))
        # Documented: "Overwrite Meta data for the current Garment" (replace, not merge).
        dropped = sorted(set(before) - set(metadata) - set(after)) if isinstance(before, dict) and isinstance(after, dict) else None
        result = {"metadata_before": before, "metadata_after": after, "checks": checks, "keys_removed_by_overwrite": dropped,
                  "format": "JSON object string (the string format is undocumented; JSON round-trips live)"}
        level = self.settle_checks(checks, result, "Garment metadata readback mismatch")
        return result, self.verification(level, ["native_getter_readback"], "native_readback", [])

    def proj_manage_change_metadata(self, command):
        key, value = command["key"], command["value"]
        before = core._native_json(self.api(U, "GetMetaDataForCurrentGarment"))
        self.verify(self.mutate(U, "ChangeMetaDataValueForCurrentGarment", key, value) is None,
                    "Native ChangeMetaDataValueForCurrentGarment returned an unexpected value")
        checks, after = self.proj_metadata_checks({key: value}, self.api(U, "GetMetaDataForCurrentGarment"))
        result = {"metadata_before": before, "metadata_after": after, "checks": checks}
        level = self.settle_checks(checks, result, "Garment metadata readback mismatch")
        return result, self.verification(level, ["native_getter_readback"], "native_readback", ["whether unknown keys are created"])

    def proj_manage_set_file_api_metadata(self, command):
        """utility_api.SetAPIMetaData(filePath, jsonStr) -> bool stores API metadata IN a CLO file;
        GetAPIMetaData(filePath) reads it back. MD writes into a staged copy; the original file is
        replaced only after the readback matched (atomic, sha256)."""
        target = self.artifact_path(command["path"], METADATA_FILES)
        if not target.is_file() or target.stat().st_size == 0:
            raise core.BridgeError("file_not_found", "Target CLO file is missing or empty")
        metadata = text_map(command["api_metadata"], "api_metadata")
        if not metadata:
            raise core.BridgeError("invalid_arguments", "api_metadata needs at least one entry")
        sha_before = core.file_sha256(target)
        before_raw = self.api(U, "GetAPIMetaData", str(target))
        staged = self.stage_path(target, overwrite=True)
        shutil.copy2(target, staged)
        payload = json.dumps(metadata, ensure_ascii=False)
        returned = self.mutate(U, "SetAPIMetaData", str(staged), payload)
        result = {"path": str(target), "sha256_before": sha_before, "api_metadata_before": api_metadata_map(before_raw), "native_returned": returned,
                  "json_sent": payload, "original_replaced": False}
        self.verify(returned is True, "Native SetAPIMetaData(filePath, jsonStr) returned " + repr(returned) + "; the original file is unchanged")
        after_raw = self.api(U, "GetAPIMetaData", str(staged))
        after = api_metadata_map(after_raw)
        checks = {}
        for key, value in metadata.items():
            self.record_check(checks, key, value, after.get(key) if after is not None and key in after else None, "str",
                              None if after is not None else "GetAPIMetaData did not return a key-value JSON")
            if after is not None and key not in after:
                checks[key] = {"status": "mismatch", "expected": value, "actual": None}
        result.update(api_metadata_after=after if after is not None else core._native_json(after_raw), checks=checks)
        level = self.settle_checks(checks, result, "API metadata readback mismatch; the original file is unchanged")
        artifact = self.promote(staged, target, overwrite=True)
        result.update(artifact=artifact, original_replaced=True, file_changed=artifact["sha256"] != sha_before)
        return result, self.verification(level, ["native_returned_true", "native_getter_readback_of_file", "artifact_size_and_sha256"], "native_readback",
                                         ["replace vs. merge of keys already in the file"])

    # ------------------------------------------------------------------
    # library.manage (MD global library state)
    # ------------------------------------------------------------------
    def proj_library(self, command):
        action = require_action(self, command, LIBRARY)
        scope = "MD global library (user preferences), not the project; recovery saves do not undo it"
        if action in ("create_library", "delete_library", "add_folder", "delete_folder"):
            if action == "create_library":
                returned = self.mutate(U, "CreateUserCustomLibrary")
                self.verify(isinstance(returned, int) and not isinstance(returned, bool) and returned >= 0, "CreateUserCustomLibrary returned an invalid index")
                result = {"library_index": returned}
            else:
                library = int(command["library_index"])
                if action == "delete_library":
                    returned = self.mutate(U, "DeleteUserCustomLibrary", library)
                elif action == "add_folder":
                    folder = self.proj_dir(command["folder_path"])
                    returned = self.mutate(U, "AddUserCustomLibraryFolder", library, str(folder))
                else:
                    returned = self.mutate(U, "DeleteUserCustomLibraryFolder", library, int(command["folder_index"]))
                self.verify(returned is True, "Native library call returned " + repr(returned))
                result = {"library_index": library, "native_returned": returned}
                if action == "add_folder":
                    result["folder_path"] = str(folder)
                if action == "delete_folder":
                    result["folder_index"] = int(command["folder_index"])
            result["scope"] = scope
            return result, self.verification("observed", ["native_return_value"], "native_return_only",
                                             ["library state (MD has no custom-library getter)", "index-to-library mapping"])
        if action in ("add_style", "add_line", "add_block_type"):
            return self.proj_modular(command, action, scope)
        tabs = self.proj_tabs()
        tab = command["tab_name"]
        if action in ("rename_tab", "delete_tab", "rename_item", "delete_item") and tab not in tabs:
            raise core.BridgeError("object_not_found", "No color swatch tab has exactly this name", {"tabs": tabs[:200]})
        result = {"action": action, "tab_name": tab, "tabs_before": tabs, "scope": scope}
        if action == "add_swatch":
            # AddColorSwatch(plmIDtoNameList, plmIDtoColorList, plmIDtoApiMetaDataList, swatchName) -> .aco file name:
            # all three maps are keyed by PLM ID; swatchName is the palette name and the swatch file name.
            if tab in tabs:
                raise core.BridgeError("precondition_failed", "A color swatch tab with this name exists; choose a new swatch name "
                                       "(it is also the .aco file name MD writes)")
            if SWATCH_NAME_FORBIDDEN & set(tab) or tab.strip() != tab or tab.startswith(".") or any(ord(ch) < 32 for ch in tab):
                raise core.BridgeError("invalid_arguments", "tab_name is used as the swatch file name: no path separators, :*?\"<>|, control "
                                       "characters, leading dot or surrounding spaces")
            colors = command["colors"]
            names, rgb, metadata, plm_ids = {}, {}, {}, []
            for color in colors:
                name = color["name"]
                plm = color.get("plm_id") or plm_id_for(tab, name)
                if not isinstance(plm, str) or len(plm) > MAX_PLM_ID or plm.strip() != plm or any(ord(ch) < 32 for ch in plm):
                    raise core.BridgeError("invalid_arguments", "plm_id must be 1..%d printable characters without surrounding spaces" % MAX_PLM_ID)
                if plm in names:
                    raise core.BridgeError("invalid_arguments", "PLM IDs must be unique (colors without plm_id need unique names)", {"plm_id": plm})
                value = self.native_object("CloApiRgb")
                for channel in ("R", "G", "B"):
                    self.set_option(value, channel, int(color[channel.lower()]))
                names[plm], rgb[plm] = name, value
                # Every PLM ID gets an entry in all three maps (live MD 2026.1.219 returned "" when a colour had no metadata entry).
                metadata[plm] = json.dumps(text_map(color.get("api_metadata", {}), "api_metadata"), ensure_ascii=False)
                plm_ids.append({"plm_id": plm, "name": name, "generated": not color.get("plm_id")})
            returned = self.mutate(U, "AddColorSwatch", names, rgb, metadata, tab)
            result.update(native_returned=returned, color_count=len(colors), plm_ids=plm_ids)
            if not isinstance(returned, str) or not returned.strip():
                raise core.BridgeError("verification_failed", "Native AddColorSwatch returned " + repr(returned) + " (documented: the added .aco "
                                       "swatch file name); no swatch was created", None, dict(result, tabs_after=self.proj_tabs()))
            returned_path = Path(returned)
            result.update(swatch_file=returned, swatch_file_is_aco=returned_path.suffix.lower() == ".aco",
                          swatch_file_exists=returned_path.is_file() if returned_path.is_absolute() else None)
        elif action in ("add_swatch_files", "load_swatch_files"):
            paths = [self.path(value, SWATCH_FILES, True) for value in command["paths"]]
            if len(set(paths)) != len(paths):
                raise core.BridgeError("invalid_arguments", "paths must be unique")
            native = "AddLibraryColorSwatchList" if action == "add_swatch_files" else "LoadLibraryColorSwatchList"
            returned = self.mutate(U, native, [str(p) for p in paths], tab)
            result.update(native_returned=returned, paths=[str(p) for p in paths])
            self.verify(returned is (True if action == "add_swatch_files" else None), "Native " + native + " returned " + repr(returned))
        elif action == "rename_tab":
            new = command["new_name"]
            if new in tabs:
                raise core.BridgeError("precondition_failed", "A tab with new_name already exists")
            returned = self.mutate(U, "SetColorSwatchLibraryTabName", tab, new)
            result.update(native_returned=returned, new_name=new)
            self.verify(returned is True, "Native SetColorSwatchLibraryTabName returned " + repr(returned))
        elif action == "delete_tab":
            # Exact name only: never the native case-insensitive match.
            returned = self.mutate(U, "DeleteColorSwatchLibraryTabByName", tab, False)
            result["native_returned"] = returned
            self.verify(returned is True, "Native DeleteColorSwatchLibraryTabByName returned " + repr(returned))
        else:
            item = int(command["item_index"])
            if action == "rename_item":
                returned = self.mutate(U, "SetColorSwatchListItemName", tab, item, command["new_name"])
                result["new_name"] = command["new_name"]
            else:
                returned = self.mutate(U, "DeleteColorSwatchListItem", tab, item)
            result.update(item_index=item, native_returned=returned)
            self.verify(returned is True, "Native swatch item call returned " + repr(returned))
        after = self.proj_tabs()
        result["tabs_after"] = after
        if action in ("rename_item", "delete_item"):
            self.verify(after == tabs, "A swatch item edit changed the tab list")
            return result, self.verification("observed", ["native_returned_true", "tab_list_unchanged"], "native_return_only", ["swatch items (no native getter)"])
        expected = {"add_swatch": tab in after or result.get("swatch_file_exists") is True, "add_swatch_files": tab in after,
                    "load_swatch_files": tab in after, "rename_tab": tab not in after and command.get("new_name") in after,
                    "delete_tab": tab not in after}[action]
        if not expected and action in ("rename_tab", "delete_tab"):
            raise core.BridgeError("verification_failed", "Swatch tab list does not show the " + action.replace("_", " "), None, result)
        checks = ["native_return_value", "native_tab_list_readback"] + (["swatch_file_exists"] if result.get("swatch_file_exists") else [])
        unverified = ["swatch colors (no native getter)"] + ([] if expected else ["swatch not listed as a palette tab and returned file not found"])
        return result, self.verification("verified" if expected else "observed", checks, "native_readback", unverified)

    def proj_modular(self, command, action, scope):
        category = self.proj_dir(command["category_path"], under_artifacts=True, create=True)
        thumbnail = str(self.path(command["thumbnail_path"], IMAGE_SUFFIXES, True)) if "thumbnail_path" in command else ""
        # Documented: _lineName defaults to 'None' and is given only when the category already has lines.
        line = command.get("line_name", "None")
        if action == "add_block_type" and not 0 <= int(command["block_type"]) < len(BLOCK_TYPES):
            raise core.BridgeError("invalid_arguments", "block_type must be 0..%d (CLO block type list)" % (len(BLOCK_TYPES) - 1))
        listing_before = sorted(str(p.relative_to(category)) for p in category.rglob("*"))[:500]
        if action == "add_style":
            returned = self.mutate(U, "AddStyleToCategory", command["style_name"], thumbnail, str(category), line)
        elif action == "add_line":
            # AddLineToCategory(_lineName, _lineThumbnailPath, _categoryPath): without lines in the category it creates
            # a line holding all existing styles.
            returned = self.mutate(U, "AddLineToCategory", command["line_name"], thumbnail, str(category))
        else:
            returned = self.mutate(U, "AddBlockTypeToStyle", command["block_name"], int(command["block_type"]), command["style_name"], str(category), line)
        listing_after = sorted(str(p.relative_to(category)) for p in category.rglob("*"))[:500]
        result = {"action": action, "category_path": str(category), "thumbnail_path": thumbnail or None, "native_returned": returned,
                  "files_added": sorted(set(listing_after) - set(listing_before))[:100], "scope": scope}
        if action == "add_block_type":
            result["block_type_name"] = BLOCK_TYPES[int(command["block_type"])]
        self.verify(returned is True, "Native modular library call returned " + repr(returned))
        changed = bool(result["files_added"])
        return result, self.verification("observed", ["native_returned_true"] + (["category_folder_changed"] if changed else []), "native_return_only",
                                         ["category_path is a filesystem folder (documented only as 'the path where the category is located')"])
