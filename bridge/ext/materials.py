"""Materials extension: fabric management, texture maps / Substance, AOP prints and generic
Object Browser material properties.

Semantics follow the CLO API reference (developer.clo3d.com/list.html, SDK v11, the code base MD
2026.1.219 shares), paraphrased in comments. Where that reference is silent the conservative
interpretation is used and reported as unverified. Module-level helpers take the dispatcher as
`self` so that no helper name can collide with Dispatcher or other extension mixins.
"""
import math
import re
import shutil
import zipfile
from pathlib import Path

BridgeError = core.BridgeError  # noqa: F821  (injected by the dispatcher loader)
_native_json = core._native_json  # noqa: F821
IMAGE_EXTENSIONS = core.IMAGE_EXTENSIONS  # noqa: F821
MAX_TEXTURE_BYTES = core.MAX_TEXTURE_BYTES  # noqa: F821
file_sha256 = core.file_sha256  # noqa: F821
canonical_hash = core.canonical_hash  # noqa: F821
_short = core._short  # noqa: F821

FACES = {"front": 0, "back": 1, "side": 2}
FACE_NAMES = {"front": "Front", "back": "Back", "side": "Side"}
GENERATED_MAPS = {"normal": ("AutoGenerateFabricNormalMap", "DeleteFabricNormalMap"),
                  "displacement": ("AutoGenerateFabricDisplacementMap", "DeleteFabricDisplacementMap"),
                  "opacity": ("AutoGenerateFabricOpacityMap", "DeleteFabricOpacityMap"),
                  "roughness": ("AutoGenerateFabricRoughnessMap", "DeleteFabricRoughnessMap")}
AOP_MODES = {"print": 0, "base_color_map": 1}
OB_TYPES = {"fabric": "OB_TYPE_FABRIC", "graphic": "OB_TYPE_GRAPHIC", "trim": "OB_TYPE_TRIM", "button": "OB_TYPE_BUTTON",
            "buttonhole": "OB_TYPE_BUTTON_HOLE", "puckering": "OB_TYPE_PUCKERING", "zipper": "OB_TYPE_ZIPPER",
            "topstitch": "OB_TYPE_TOPSTITCH", "avatar": "OB_TYPE_AVATAR", "pom": "OB_TYPE_POM", "grading": "OB_TYPE_GRADING",
            "pattern": "OB_TYPE_PATTERN"}
MATERIAL_OB_TYPES = ("fabric", "graphic", "trim", "button", "buttonhole", "puckering", "zipper", "topstitch", "avatar")
COMPONENTS = {"front": "COMPONENT_FRONT", "back": "COMPONENT_BACK", "side": "COMPONENT_SIDE", "button": "COMPONENT_BUTTON",
              "thread": "COMPONENT_THREAD", "none": "COMPONENT_NONE"}
# CLO docs (Get/SetMaterialProperties): fabrics have Front/Back/Side tabs, buttons Button/Thread;
# every other type is single-faced (COMPONENT_NONE) and maps onto the 'front' face stack.
TYPE_COMPONENTS = {"fabric": ("front", "back", "side"), "button": ("button", "thread")}
# CLO docs: subItemIndex = trim mesh / zipper mesh / top-stitch line index, unused for graphic, buttonhole and
# puckering. Avatar is not in the documented type list (binary branch: subItemIndex = avatar mesh).
SUB_ITEM_TYPES = ("trim", "zipper", "topstitch", "avatar")
# CLO docs (GetObjectBrowserItems): other types (avatar) yield {"ObjectType": "", "ObjectNameList": []}.
LISTED_TYPES = ("fabric", "graphic", "button", "buttonhole", "trim", "puckering", "zipper", "topstitch")
TRANSFORM = {"angle": "float", "width_mm": "float", "width_percent": "float", "height_mm": "float", "height_percent": "float",
             "aspect_ratio_on": "bool", "position_x_mm": "float", "position_y_mm": "float"}
FACE_FIELDS = {
    "texture_mapping": "str", "type": "str",
    "base_color": {"color_hex_or_name": "str",
                   "map": {"has_map": "bool", "image_path": "str", "recolor_enabled": "bool", "desaturate_enabled": "bool",
                           "switch_enabled": "bool", "shadow_intensity": "int", "shadow_brightness": "int", "transformation": TRANSFORM}},
    "normal_map": {"has_normal_map": "bool", "image_path": "str", "intensity": "int", "transformation": TRANSFORM},
    "displacement_map": {"has_displacement_map": "bool", "image_path": "str", "amount_mm": "float", "shift_mm": "float",
                         "clipping_mm": "float", "particle_distance_mm": "float", "keep_continuity": "bool"},
    "opacity": {"opacity_value": "int", "map": {"has_map": "bool", "image_path": "str", "mode": "str", "transformation": TRANSFORM}},
    "reflection": {"roughness": {"type": "str", "has_map": "bool", "image_path": "str", "map_intensity": "int", "invert": "bool"},
                   "reflection_intensity": "int", "metalness": "int",
                   "metalness_map": {"has_map": "bool", "image_path": "str", "transformation": TRANSFORM}},
}
PROPERTY_FIELDS = {"material_type": "str", "physical_type": "str", "physical_preset": "str", "physical_thickness_mm": "float",
                   "contextOptions": {"targetComponent": "enum", "textureMappingType": "int", "printType": "int", "materialType": "str"},
                   "front": FACE_FIELDS, "back": FACE_FIELDS, "side": FACE_FIELDS}
TOP_WRITABLE = {"material_type": "str", "physical_type": "str", "physical_preset": "str", "physical_thickness_mm": "float"}
TRANSFORM_FIELDS = (("angle_deg", "angle", "float"), ("width_mm", "widthMm", "float"), ("width_pct", "widthPercent", "float"),
                    ("height_mm", "heightMm", "float"), ("height_pct", "heightPercent", "float"),
                    ("aspect_ratio_fixed", "aspectRatioFixed", "bool"), ("pos_x_mm", "posX", "float"), ("pos_y_mm", "posY", "float"))
INFO_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.\-]{0,127}$")


def _flatten(fields, prefix=""):
    out = {}
    for name, kind in fields.items():
        if isinstance(kind, dict):
            out.update(_flatten(kind, prefix + name + "."))
        else:
            out[prefix + name] = kind
    return out


# Writable face-relative paths: has_* flags are read-only, image paths take workspace images.
FACE_WRITABLE = {path: ("image" if path.endswith("image_path") else kind) for path, kind in _flatten(FACE_FIELDS).items()
                 if not path.rsplit(".", 1)[-1].startswith("has_")}


# ---------------------------------------------------------------------------
# Shared helpers (module level: never collide with Dispatcher/mixin methods)
# ---------------------------------------------------------------------------
def checked_action(self, command, table):
    """Validate the action's required/allowed properties; defaults are never a conflict."""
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
    """(value, None) or (None, reason): read failures are reported, never hidden."""
    value, reason = self.try_api(module, name, *args)
    return (value, None) if reason is None else (None, reason)


def fabric_names(self):
    names, _ = self.try_api("fabric_api", "GetFabricStyleNameList")
    return list(names) if isinstance(names, (list, tuple)) else None


def fabric_total(self):
    count = self.api("fabric_api", "GetFabricCount", False)
    names = fabric_names(self)
    return max(count, len(names)) if names is not None else count, names


def fabric_users(self, index):
    users = []
    for pattern in range(self.api("pattern_api", "GetPatternCount")):
        self.check_deadline("fabric usage read")
        if self.api("fabric_api", "GetFabricIndexForPattern", pattern) == index:
            users.append(pattern)
    return users


def guard_name(self, index, command):
    name = self.api("fabric_api", "GetFabricName", index)
    if "expected_name" in command and name != command["expected_name"]:
        raise BridgeError("precondition_failed", "expected_name does not match the fabric at fabric_index", {"actual_name": name})
    return name


def image_input(self, value, extensions=IMAGE_EXTENSIONS, gate=True):
    """Workspace image. CLO docs: IsReadableImageFormat tells whether the Library Windows can show the file as a
    thumbnail (<= 8 bit per channel), so it gates colour images only; gate=False for 16-bit height maps."""
    path = self.path(value, extensions, True)
    if path.stat().st_size > MAX_TEXTURE_BYTES:
        raise BridgeError("invalid_arguments", "Image exceeds 256 MiB")
    if gate and path.suffix.lower() in IMAGE_EXTENSIONS:
        readable, reason = self.try_api("utility_api", "IsReadableImageFormat", str(path))
        if reason is None and readable is not True:
            raise BridgeError("invalid_arguments", "Host reports this file is not a readable 8-bit image (IsReadableImageFormat)", {"path": str(path)})
    return path


def adopt_native_output(staged, returned):
    """Native writers may report a different file (e.g. MD's temp folder); copy it into staging."""
    if staged.is_file():
        return False
    candidates = [returned] if isinstance(returned, str) else [item for item in returned or [] if isinstance(item, str)]
    for item in candidates:
        source = Path(item)
        if item and source.is_file() and not source.is_symlink() and 0 < source.stat().st_size <= 1024 * 1024 * 1024:
            shutil.copyfile(source, staged)
            return True
    raise BridgeError("verification_failed", "Native export produced no file", {"native_return": repr(returned)[:500]})


def check(checks, key, expected, actual, matched, reason=None):
    if actual is None and reason is not None:
        checks[key] = {"status": "readback_unavailable", "expected": expected, "reason": reason}
    else:
        checks[key] = {"status": "matched" if matched else "mismatch", "expected": expected, "actual": actual}


def enum_int(value):
    try:
        return int(getattr(value, "value", value))
    except (TypeError, ValueError):
        return None


def serialize(obj, fields, notes, path=""):
    out = {}
    for name, kind in fields.items():
        try:
            value = getattr(obj, name)
        except Exception as exc:  # pragma: no cover - native attribute errors
            notes[path + name] = type(exc).__name__
            continue
        if isinstance(kind, dict):
            out[name] = serialize(value, kind, notes, path + name + ".") if value is not None else None
        elif kind == "enum":
            out[name] = enum_int(value)
        elif isinstance(value, (bool, int, float, str)) or value is None:
            out[name] = value if not (isinstance(value, float) and not math.isfinite(value)) else None
        else:
            out[name] = repr(value)[:200]
    return out


def get_path(data, dotted):
    for part in dotted.split("."):
        if not isinstance(data, dict) or part not in data:
            return None
        data = data[part]
    return data


def assign_path(obj, parts, value):
    """Copy-modify-assign through nested native structs (works for by-value and by-reference members)."""
    if len(parts) == 1:
        self_set_option(obj, parts[0], value)
        return
    child = getattr(obj, parts[0])
    assign_path(child, parts[1:], value)
    setattr(obj, parts[0], child)


def self_set_option(obj, prop, value):
    if not hasattr(obj, prop):
        raise BridgeError("unsupported_host_option", "Native option object does not expose " + prop)
    setattr(obj, prop, value)


def material_context(self, object_type, component, sub_item, include_unused, colorway=-1):
    browser = self.native_object("ObjectBrowserContextOptions")
    self.set_option(browser, "type", self.native_enum(OB_TYPES[object_type], "ObjectBrowserType"))
    self.set_option(browser, "bIncludeUnusedObjects", bool(include_unused))
    if sub_item is not None:
        self.set_option(browser, "subItemIndex", int(sub_item))
    properties = self.native_object("MaterialPropertyOptions")
    context = self.native_object("MaterialContextOptions")
    context.targetComponent = self.native_enum(COMPONENTS[component], "MaterialTargetComponent")
    properties.contextOptions = context
    return browser, properties


def material_status(self, colorway, index, browser, properties):
    """GetMaterialPropertiesAsJson status: GetMaterialProperties silently returns defaults on a bad context."""
    raw, reason = self.try_api("utility_api", "GetMaterialPropertiesAsJson", colorway, index, browser, properties)
    if reason is not None:
        return None, reason
    data = _native_json(raw)
    status = str(data.get("status", "")).lower() if isinstance(data, dict) else ""
    return status == "success", data if status != "success" else None


def read_material(self, colorway, index, browser, properties):
    notes = {}
    native = self.api("utility_api", "GetMaterialProperties", colorway, index, browser, properties)
    return native, serialize(native, PROPERTY_FIELDS, notes), notes


def aop_transform_read(self, index, side, colorway):
    """Base color map transformation of the colorway TransformAOPOnFabric targets. CLO docs:
    GetMaterialTextureTransformations colorway 0..n-1 (-1 = current; TransformAOPOnFabric -1 = all colorways, which
    include the current one); an unresolvable target returns an identity transform."""
    resolution = self.fabric_material_resolution(index)
    resolved = resolution["resolved"]
    if resolved is None:
        raise BridgeError("precondition_failed", "Fabric is not resolvable to a confirmed Object Browser index; texture transformations skipped",
                          self.resolution_summary(resolution))
    context = self.native_object("PropertyEditorContextOptions")
    context.materialSide = side
    context.mapType = self.native_enum("TEXTURE_MAP_BASE_COLOR", "TextureMapTarget")
    browser = self.fabric_browser_context(resolved["include_unused"])
    native = self.api("utility_api", "GetMaterialTextureTransformations", colorway, int(resolved["object_index"]), browser, context)
    return {field: getattr(native, prop, None) for field, prop, _ in TRANSFORM_FIELDS}


# ---------------------------------------------------------------------------
# fabric.manage
# ---------------------------------------------------------------------------
MANAGE = {
    "get": ((), ("fabric_index",)),
    "find": (("name",), ()),
    "delete": (("fabric_index",), ("expected_name", "force", "recovery_path")),
    "replace": (("fabric_index", "path"), ("expected_name", "recovery_path")),
    "export": (("fabric_index", "path"), ("overwrite",)),
    "create_from_textures": (("path", "textures"), ("overwrite",)),
    "combine": (("path", "physical_zfab", "image_zfab"), ("overwrite",)),
    "set_current": (("fabric_index",), ()),
    "set_info": (("fabric_index", "information"), ()),
    "set_item_no": (("fabric_index", "item_no"), ()),
}
MAPS = {
    "get": (("fabric_index",), ()),
    "generate": (("fabric_index", "map"), ("colorway_index",)),
    "delete": (("fabric_index", "map"), ("colorway_index",)),
    "desaturate": (("fabric_index", "enabled"), ("colorway_index",)),
    "custom_image": (("fabric_index", "path"), ()),
    "displacement_map": (("fabric_index", "path"), ()),
    "material_type": (("fabric_index", "material_type"), ()),
    "same_as_front": (("fabric_index", "face"), ("same_color", "same_material")),
    "substance_import": (("fabric_index", "path"), ("face",)),
    "substance_preset": (("fabric_index", "face", "preset_index"), ()),
    "substance_resolution": (("fabric_index", "face", "resolution_index"), ()),
}
AOP = {
    "add_texture": (("fabric_index", "path"), ("colorway_index", "style_chip_index", "mode", "face")),
    "transform": (("fabric_index", "transform"), ("colorway_index", "style_chip_index", "mode", "face")),
}
MATERIAL = {
    "get": (("object_type", "object_index"), ("colorway_index", "component", "sub_item_index", "include_unused", "expected_name")),
    "set": (("object_type", "object_index", "values"), ("colorway_index", "component", "sub_item_index", "include_unused", "expected_name")),
    "browser_context": (("object_type",), ("include_unused", "show_all_colorways", "folder_name")),
}


class Commands:
    # ------------------------------------------------------------------ fabric.manage
    def materials_fabric_manage(self, command):
        action = checked_action(self, command, MANAGE)
        f = "fabric_api"
        if action == "get":
            total, names = fabric_total(self)
            result = {"fabric_count": total, "used_in_current_colorway": self.api(f, "GetFabricCount", True),
                      "names": names[:200] if names is not None else None, "unavailable": {}}
            for field, name in (("current_index", "GetCurrentFabricIndex"), ("primary_index", "GetPrimaryFabric"),
                                ("first_texture_name", "GetFirstFabricTextureName")):
                result[field], reason = read(self, f, name)
                if reason:
                    result["unavailable"][field] = reason
            if "fabric_index" in command:
                index = self.fabric_index(command["fabric_index"])
                fabric = {"index": index, "name": self.api(f, "GetFabricName", index), "used_by_patterns": fabric_users(self, index)}
                for field, name in (("information", "GetFabricInformation"), ("item_no", "GetFabricItemNo"), ("length_mm", "GetFabricLength")):
                    value, reason = read(self, f, name, index)
                    fabric[field] = dict(value) if field == "information" and isinstance(value, dict) else value
                    if reason:
                        result["unavailable"][field] = reason
                result["fabric"] = fabric
            # CLO docs: GetFabricLength "Fabric Length (mm)"; GetPrimaryFabric = fabric used by most patterns.
            return result, self.verification("observed", ["native_fabric_getters"], "native_readback",
                                             ["what GetFabricLength measures (CLO docs only say 'Fabric Length (mm)')"])
        if action == "find":
            index = self.api(f, "GetFabricIndex", command["name"])
            result = {"name": command["name"], "fabric_index": index if isinstance(index, int) and index >= 0 else None, "found": isinstance(index, int) and index >= 0}
            if not result["found"]:
                return result, self.verification("observed", ["native_returned_not_found"], "native_readback", ["-1 means not found (CLO docs)"])
            actual = self.api(f, "GetFabricName", index)
            result["name_at_index"] = actual
            self.verify(actual == command["name"], "GetFabricIndex returned an index whose name differs")
            return result, self.verification("verified", ["name_readback_at_index"], "native_readback")
        if action in ("create_from_textures", "combine"):
            return fabric_file_create(self, command, action)
        index = self.fabric_index(command["fabric_index"])
        if action == "delete":
            return fabric_delete(self, command, index)
        if action == "replace":
            return fabric_replace(self, command, index)
        if action == "export":
            return fabric_export(self, command, index)
        if action == "set_current":
            ok = self.mutate(f, "SetCurrentFabricIndex", index)
            self.verify(ok is True, "Native SetCurrentFabricIndex returned false")
            checks = {}
            actual, reason = read(self, f, "GetCurrentFabricIndex")
            check(checks, "current_index", index, actual, actual == index, reason)
            result = {"fabric_index": index, "checks": checks}
            level = self.settle_checks(checks, result, "Current fabric readback mismatch")
            return result, self.verification(level, ["native_returned_true", "current_fabric_index_readback"], "native_readback",
                                             ["Object Browser selection highlight in the UI"])
        if action == "set_info":
            info = command["information"]
            if not 1 <= len(info) <= 64:
                raise BridgeError("invalid_arguments", "information needs 1..64 entries")
            for key, value in info.items():
                if not INFO_KEY.match(key) or not isinstance(value, str) or len(value) > 1024 or "\x00" in value:
                    raise BridgeError("invalid_arguments", "information keys must be short names and values strings up to 1024 characters", {"key": key})
            before, _ = read(self, f, "GetFabricInformation", index)
            before = dict(before) if isinstance(before, dict) else None
            self.mutate(f, "SetFabricInformation", index, {str(k): str(v) for k, v in info.items()})
            after, reason = read(self, f, "GetFabricInformation", index)
            after = dict(after) if isinstance(after, dict) else None
            checks = {}
            for key, value in info.items():
                actual = after.get(key) if after is not None else None
                check(checks, "information." + key, value, actual, actual == value, reason or ("key missing in readback" if after is not None and key not in after else None))
            kept = None
            if before is not None and after is not None:
                kept = {key: after.get(key) == value for key, value in before.items() if key not in info}
            result = {"fabric_index": index, "information_before": before, "information_after": after, "other_keys_preserved": kept, "checks": checks}
            level = self.settle_checks(checks, result, "Fabric information readback mismatch")
            return result, self.verification(level, ["fabric_information_readback"], "native_readback",
                                             ["merge vs replace semantics of SetFabricInformation (see other_keys_preserved)"])
        # set_item_no
        ok = self.mutate(f, "SetFabricItemNo", index, command["item_no"])
        self.verify(ok is True, "Native SetFabricItemNo returned false")
        checks = {}
        actual, reason = read(self, f, "GetFabricItemNo", index)
        check(checks, "item_no", command["item_no"], actual, actual == command["item_no"], reason)
        result = {"fabric_index": index, "checks": checks}
        level = self.settle_checks(checks, result, "Fabric item number readback mismatch")
        return result, self.verification(level, ["native_returned_true", "item_no_readback"], "native_readback")

    # ------------------------------------------------------------------ fabric.maps
    def materials_fabric_maps(self, command):
        action = checked_action(self, command, MAPS)
        f = "fabric_api"
        index = self.fabric_index(command["fabric_index"])
        colorway = int(command.get("colorway_index", 0))
        if action == "get":
            result = {"fabric_index": index, "maps": self.fabric_textures(index)["maps"], "faces": {}, "unavailable": {}}
            for face, side in FACES.items():
                row = {}
                row["material_type"], reason = read(self, f, "GetMaterialType", index, side)
                if reason:
                    result["unavailable"][face + ".material_type"] = reason
                if side:
                    for field, getter in (("same_color_as_front", "GetUseSameColorAsFront"), ("same_material_as_front", "GetUseSameMaterialAsFront")):
                        row[field], reason = read(self, f, getter, index, side)
                        if reason:
                            result["unavailable"][face + "." + field] = reason
                result["faces"][face] = row
            displacement, reason = read(self, f, "GetPBRMaterialDisplacementMapValue", index)
            result["displacement_values"] = list(displacement) if isinstance(displacement, (list, tuple)) else None
            if reason:
                result["unavailable"]["displacement_values"] = reason
            # CLO docs: displacement_values = [Amount, Shift, Clipping, Particle Distance, Keep]; [0, 0, 0, 0, false] on failure.
            return result, self.verification("observed", ["native_texture_and_material_getters"], "native_readback",
                                             ["maps are read for the current colorway",
                                              "displacement_values [0, 0, 0, 0, false] is also the documented failure value"])
        if action in ("generate", "delete"):
            name = command["map"]
            before = self.fabric_textures(index)["maps"]
            if action == "generate" and not before["base_color"]["assigned"]:
                raise BridgeError("precondition_failed", "The fabric has no base color texture; auto-generation would have no effect (CLO docs)",
                                  {"maps": before})
            native = GENERATED_MAPS[name][0 if action == "generate" else 1]
            self.mutate(f, native, index, colorway)
            after = self.fabric_textures(index)["maps"]
            checks = {}
            expected = action == "generate"
            check(checks, name + ".assigned", expected, after[name]["assigned"], after[name]["assigned"] is expected)
            result = {"fabric_index": index, "map": name, "colorway_index": colorway, "native_call": native,
                      "map_before": before[name], "map_after": after[name], "checks": checks}
            level = self.settle_checks(checks, result, "Fabric " + name + " map readback mismatch")
            unverified = ["generated map content quality", "readback reads the current colorway"]
            if action == "generate" and before[name]["assigned"] and before[name].get("sha256") == after[name].get("sha256"):
                unverified.append("map was already assigned and its bytes did not change")
            return result, self.verification(level, [name + "_map_assignment_readback"], "native_readback", unverified)
        if action == "desaturate":
            maps = self.fabric_textures(index)["maps"]
            if not maps["base_color"]["assigned"]:
                raise BridgeError("precondition_failed", "The fabric has no base color texture to desaturate")
            self.mutate("utility_api", "SetBaseTextureMapImageDesaturation", index, colorway, bool(command["enabled"]))
            checks, observed = {}, fabric_desaturation(self, index, colorway)
            if observed["value"] is not None:
                check(checks, "desaturate_enabled", command["enabled"], observed["value"], observed["value"] is command["enabled"])
            result = {"fabric_index": index, "colorway_index": colorway, "enabled": command["enabled"], "readback": observed, "checks": checks}
            level = self.settle_checks(checks, result, "Base texture desaturation readback mismatch")
            return result, self.verification(level, ["material_properties_desaturate_readback" if checks else "native_call_returned"],
                                             "native_readback" if checks else "native_return_only",
                                             [] if checks else ["desaturation state (material readback unavailable: " + str(observed.get("reason")) + ")"])
        if action == "custom_image":
            path = image_input(self, command["path"], (".png", ".jpg", ".jpeg"))
            self.mutate(f, "SetCustomImage", index, str(path))
            result = {"fabric_index": index, "source_path": str(path), "source_sha256": file_sha256(path)}
            return result, self.verification("observed", ["native_call_returned"], "native_return_only",
                                             ["custom image assignment (no native getter)", "purpose of the fabric Custom Image (CLO docs name only)"])
        if action == "displacement_map":
            path = image_input(self, command["path"], gate=False)
            source = file_sha256(path)
            ok = self.mutate(f, "SetPBRMaterialDisplacementMap", index, str(path))
            self.verify(ok is True, "Native SetPBRMaterialDisplacementMap returned false")
            texture = self.texture_file(self.api(f, "GetDisplacementMapImageFilePath", index))
            checks = {}
            check(checks, "displacement_map_sha256", source, texture.get("sha256"), texture.get("sha256") == source,
                  None if texture.get("content_available") else texture.get("reason", "texture bytes unavailable"))
            result = {"fabric_index": index, "source_sha256": source, "map": texture, "checks": checks}
            level = self.settle_checks(checks, result, "Displacement map bytes do not match the supplied image")
            return result, self.verification(level, ["native_returned_true", "displacement_texture_byte_sha256_readback"], "native_readback",
                                             ["displacement amount values (use fabric.material.set displacement)"])
        if action == "material_type":
            value = int(command["material_type"])
            before, _ = read(self, f, "GetMaterialType", index, 0)
            self.mutate(f, "SetMaterialType", index, 0, value)
            actual, reason = read(self, f, "GetMaterialType", index, 0)
            checks = {}
            check(checks, "material_type", value, actual, actual == value, reason)
            result = {"fabric_index": index, "face": "front", "before": before, "checks": checks}
            level = self.settle_checks(checks, result, "Material type readback mismatch")
            return result, self.verification(level, ["material_type_readback"], "native_readback",
                                             ["meaning of material type numbers (CLO docs list no names)"])
        if action == "same_as_front":
            face = command["face"]
            if face == "front":
                raise BridgeError("invalid_arguments", "face must be back or side (CLO docs: 1 Back, 2 Side)")
            # CLO docs: (fabricIndex, materialFace 1 Back / 2 Side, bool) for all four calls; the docs are silent on how the
            # flags interact. Live MD 2026.1.219: colour-then-material left same_color false while same_material read
            # true, so the material flag is written first and the explicit colour flag last.
            fields = [(key, setter, getter) for key, setter, getter in (("same_material", "SetUseSameMaterialAsFront", "GetUseSameMaterialAsFront"),
                                                                        ("same_color", "SetUseSameColorAsFront", "GetUseSameColorAsFront")) if key in command]
            if not fields:
                raise BridgeError("invalid_arguments", "Provide same_color and/or same_material")
            side = FACES[face]
            # Live MD 2026.1.219: with same_material on, the colour flag reads false whatever is sent (the material link
            # includes the colour), while same_color alone works. Colour is then implied, not a separate flag.
            implied = command.get("same_material") is True and command.get("same_color") is True
            if implied:
                fields = [field for field in fields if field[0] == "same_material"]
            for key, setter, _ in fields:
                self.mutate(f, setter, index, side, bool(command[key]))
            checks, readback = {}, {}
            for key, _, getter in fields:
                actual, reason = read(self, f, getter, index, side)
                readback[key] = actual
                check(checks, key, command[key], actual, actual is command[key], reason)
            material_on = readback["same_material"] if "same_material" in readback else read(self, f, "GetUseSameMaterialAsFront", index, side)[0]
            result = {"fabric_index": index, "face": face, "native_order": [setter for _, setter, _ in fields],
                      "same_material_after": material_on, "checks": checks,
                      **({"same_color": "implied by same_material (MD keeps the colour flag off while the material is linked)"} if implied else {})}
            message = "Same-as-front readback mismatch"
            if checks.get("same_color", {}).get("status") == "mismatch" and material_on is True:
                message += " (same_color did not hold while same_material_as_front is on; the host may tie the colour flag to the material link)"
            level = self.settle_checks(checks, result, message)
            return result, self.verification(level, ["same_as_front_getter_readback"], "native_readback")
        # Substance
        before = self.fabric_textures(index)["maps"]
        if action == "substance_import":
            path = self.path(command["path"], (".sbsar",), True)
            face = command.get("face")
            if face is None:
                ok = self.mutate(f, "ImportSubstanceFile", index, str(path))
                native = "ImportSubstanceFile"
            else:
                ok = self.mutate(f, "ImportSubstanceFileAsFaceType", index, str(path), FACE_NAMES[face])
                native = "ImportSubstanceFileAsFaceType"
            self.verify(ok is True, "Native " + native + " returned false")
            extra = {"source_path": str(path), "source_sha256": file_sha256(path), "native_call": native}
        else:
            setter = "SetSubstancePreset" if action == "substance_preset" else "SetSubstanceResolution"
            value = int(command["preset_index" if action == "substance_preset" else "resolution_index"])
            self.mutate(f, setter, index, FACES[command["face"]], value)
            extra = {"native_call": setter, "value": value, "face": command["face"]}
        after = self.fabric_textures(index)["maps"]
        changed = sorted(name for name in after if (before[name].get("sha256"), before[name]["assigned"]) != (after[name].get("sha256"), after[name]["assigned"]))
        result = {"fabric_index": index, "maps_changed": changed, "maps_after": after, **extra}
        front_import = action == "substance_import" and command.get("face", "front") == "front"
        level = "verified" if front_import and changed else "observed"
        unverified = ["Substance parameter values (no native getter)"]
        if not changed:
            unverified.append("no front texture map changed in the current-colorway readback")
        return result, self.verification(level, ["native_returned_true" if action == "substance_import" else "native_call_returned",
                                                 "front_texture_maps_diff"], "native_readback" if level == "verified" else "native_return_only", unverified)

    # ------------------------------------------------------------------ fabric.aop
    def materials_fabric_aop(self, command):
        action = checked_action(self, command, AOP)
        index = self.fabric_index(command["fabric_index"])
        mode = command.get("mode", "print")
        face = command.get("face", "front")
        chip = int(command.get("style_chip_index", -1))
        # CLO docs: AddTextureToPatterns colorway -1 = current colorway; TransformAOPOnFabric -1 = all colorways
        # (only with "Show all Colorways"), so transform defaults to colorway 0.
        colorway = int(command.get("colorway_index", -1 if action == "add_texture" else 0))
        # CLO docs: only TransformAOPOnFabric limits the style chip to Print mode; AddTextureToPatterns takes it in both modes.
        if action == "transform" and chip >= 0 and mode != "print":
            raise BridgeError("invalid_arguments", "transform: style_chip_index is only used in mode=print (CLO docs)")
        if action == "add_texture":
            path = image_input(self, command["path"], IMAGE_EXTENSIONS + (".sbsar",))
            source = file_sha256(path)
            raw = self.mutate("fabric_api", "AddTextureToPatterns", str(path), colorway, index, chip, AOP_MODES[mode], FACES[face])
            native = _native_json(raw)
            status = self.native_status(native)
            result = {"fabric_index": index, "mode": mode, "face": face, "colorway_index": colorway, "style_chip_index": chip,
                      "source_sha256": source, "native": native}
            if status is not None and status != "done":
                raise BridgeError("verification_failed", "Native AddTextureToPatterns reported an error", {"native": _short(native, 1000)}, result)
            checks, unverified = {}, []
            if mode == "base_color_map" and face == "front" and path.suffix.lower() in IMAGE_EXTENSIONS:
                texture = self.fabric_textures(index)["maps"]["base_color"]
                result["base_color_map"] = texture
                matched = texture.get("sha256") == source
                if chip >= 0:
                    unverified.append("base color of style chip " + str(chip) + " (readback shows the fabric's base color map)")
                elif colorway == -1:
                    check(checks, "base_color_sha256", source, texture.get("sha256"), matched,
                          None if texture.get("content_available") else "texture bytes unavailable")
                elif not matched:
                    unverified.append("base color readback (current colorway) differs; colorway_index may not be current")
            else:
                unverified.append("print layer placement (no native print getter)")
            if status is None:
                unverified.append("native status string unparseable")
            level = self.settle_checks(checks, result, "AOP base color map bytes do not match the supplied image")
            if unverified:
                level = "observed"
            return result, self.verification(level, ["native_status_done" if status == "done" else "native_status_unparseable"] +
                                             (["base_color_texture_sha256_readback"] if checks else []),
                                             "native_readback" if checks else "native_return_only", unverified)
        # transform
        transform = command["transform"]
        for a, b in (("width_mm", "width_pct"), ("height_mm", "height_pct")):
            if a in transform and b in transform:
                raise BridgeError("invalid_arguments", "transform accepts " + a + " or " + b + ", not both")
        if not transform:
            raise BridgeError("invalid_arguments", "transform needs at least one field")
        options = self.native_object("TransformOptions")
        defaults = {prop: getattr(options, prop, None) for _, prop, _ in TRANSFORM_FIELDS}
        current = None
        if mode == "base_color_map":
            try:
                current = aop_transform_read(self, index, FACES[face], colorway)
            except BridgeError:
                current = None
        if current is None:
            missing = [name for name in ("angle_deg", "pos_x_mm", "pos_y_mm") if name not in transform]
            missing += [a + "|" + b for a, b in (("width_mm", "width_pct"), ("height_mm", "height_pct")) if a not in transform and b not in transform]
            if missing:
                raise BridgeError("invalid_arguments", "Without a readable current transformation (print mode, or unresolved base color map) the "
                                  "transform must be complete; missing " + ", ".join(missing))
        applied = {}
        for field, prop, kind in TRANSFORM_FIELDS:
            value = transform.get(field, (current or {}).get(field))
            if value is None:
                continue
            value = bool(value) if kind == "bool" else float(value)
            self.set_option(options, prop, value)
            applied[prop] = value
        raw = self.mutate("fabric_api", "TransformAOPOnFabric", AOP_MODES[mode], colorway, index, chip, options, FACES[face])
        native = _native_json(raw)
        status = self.native_status(native)
        result = {"fabric_index": index, "mode": mode, "face": face, "colorway_index": colorway, "style_chip_index": chip,
                  "native_transform": applied, "native_transform_defaults": defaults, "current_before": current, "native": native}
        if status is not None and status != "success":
            raise BridgeError("verification_failed", "Native TransformAOPOnFabric reported failure", {"native": _short(native, 1000)}, result)
        checks, unverified = {}, []
        if mode == "base_color_map" and current is not None:
            after = aop_transform_read(self, index, FACES[face], colorway)
            result["current_after"] = after
            result["readback_colorway_index"] = colorway
            for field, _, kind in TRANSFORM_FIELDS:
                if field in transform:
                    self.record_check(checks, field, transform[field], after.get(field), "angle" if field == "angle_deg" else kind)
        else:
            unverified.append("print transformation (no native print transform getter)")
        if status is None:
            unverified.append("native status string unparseable")
        level = self.settle_checks(checks, result, "AOP transformation readback mismatch")
        if unverified:
            level = "observed"
        # CLO docs name width/height units (mm or percent) but not those of angle and position (degrees / mm assumed).
        return result, self.verification(level, ["native_status_success" if status == "success" else "native_status_unparseable"] +
                                         (["texture_transformation_readback"] if checks else []),
                                         "native_readback" if checks else "native_return_only",
                                         unverified + ["documented units of angle and position (degrees / mm assumed)"])

    # ------------------------------------------------------------------ material.properties
    def materials_material_properties(self, command):
        action = checked_action(self, command, MATERIAL)
        object_type = command["object_type"]
        if action == "browser_context":
            return browser_context(self, command, object_type)
        if object_type not in MATERIAL_OB_TYPES:
            raise BridgeError("invalid_arguments", "object_type " + object_type + " has no material properties", {"allowed": list(MATERIAL_OB_TYPES)})
        allowed = TYPE_COMPONENTS.get(object_type, ("none",))
        component = command.get("component", allowed[0])
        if component not in allowed:
            raise BridgeError("invalid_arguments", "component " + component + " is not valid for object_type " + object_type, {"allowed": list(allowed)})
        if "sub_item_index" in command and object_type not in SUB_ITEM_TYPES:
            raise BridgeError("invalid_arguments", "sub_item_index is only used for " + ", ".join(SUB_ITEM_TYPES) + " (CLO docs: unused otherwise)")
        include = bool(command.get("include_unused", True))
        index = int(command["object_index"])
        if object_type in LISTED_TYPES:
            names, reason = self.object_browser_names(OB_TYPES[object_type], include)
        else:
            names, reason = None, "GetObjectBrowserItems does not list " + object_type + " (CLO docs); index checked by GetMaterialPropertiesAsJson"
        if names is not None and not 0 <= index < len(names):
            raise BridgeError("object_not_found", "object_index is outside the Object Browser list", {"count": len(names), "names": names[:50]})
        name = names[index] if names is not None else None
        if "expected_name" in command and name != command["expected_name"]:
            raise BridgeError("precondition_failed", "expected_name does not match the Object Browser entry", {"actual_name": name, "list_reason": reason})
        colorway = int(command.get("colorway_index", -1))
        browser, properties = material_context(self, object_type, component, command.get("sub_item_index"), include)
        resolved, failure = material_status(self, colorway, index, browser, properties)
        if resolved is False:
            raise BridgeError("object_not_found", "Material context did not resolve (GetMaterialPropertiesAsJson)", {"native": _short(failure, 1000)})
        if action == "set" and resolved is not True:
            # CLO docs: GetMaterialProperties returns a default struct on an unresolved context; writing that copy back
            # through SetMaterialProperties would reset the material.
            raise BridgeError("precondition_failed", "set needs a context confirmed by GetMaterialPropertiesAsJson; it was unavailable",
                              {"reason": _short(failure, 1000)})
        face = component if component in ("front", "back", "side") else "front"
        locator = {"object_type": object_type, "object_index": index, "object_name": name, "component": component, "face_stack": face,
                   "colorway_index": colorway, "include_unused": include, "sub_item_index": command.get("sub_item_index"),
                   "context_check": "GetMaterialPropertiesAsJson success" if resolved else "unavailable: " + str(failure)}
        native, data, notes = read_material(self, colorway, index, browser, properties)
        if action == "get":
            result = {**locator, "material_type": data.get("material_type"), "physical": {k: data.get(k) for k in ("physical_type", "physical_preset", "physical_thickness_mm")},
                      "face": data.get(face), "context": data.get("contextOptions"), "serialization_notes": notes}
            unverified = ["value scales of intensity fields", "context resolution" if not resolved else "face stack mapping of single-faced types (CLO docs)"]
            if object_type in ("avatar", "zipper"):
                unverified.append(object_type + " is not in the documented GetMaterialProperties type list")
            return result, self.verification("observed", ["native_material_properties_read"], "native_readback", unverified)
        values = command["values"]
        if not 1 <= len(values) <= 64:
            raise BridgeError("invalid_arguments", "values needs 1..64 entries")
        plan, expected = [], {}
        for key, value in values.items():
            kind = TOP_WRITABLE.get(key) or FACE_WRITABLE.get(key)
            if kind is None:
                raise BridgeError("invalid_arguments", "Unknown or read-only material property path " + key,
                                  {"writable_face_paths": sorted(FACE_WRITABLE), "writable_top_level": sorted(TOP_WRITABLE)})
            native_value = material_value(self, key, kind, value)
            parts = key.split(".") if key in TOP_WRITABLE else [face] + key.split(".")
            plan.append((parts, native_value))
            expected[".".join(parts)] = (kind, native_value)
        for parts, value in plan:
            assign_path(native, parts, value)
        raw = self.mutate("utility_api", "SetMaterialProperties", colorway, index, browser, properties, native)
        reply = _native_json(raw)
        status = self.native_status(reply)
        result = {**locator, "requested": values, "native": reply}
        if status is not None and status != "success":
            raise BridgeError("verification_failed", "Native SetMaterialProperties reported an error", {"native": _short(reply, 1000)}, result)
        _, after, notes = read_material(self, colorway, index, browser, properties)
        checks = {}
        for dotted, (kind, value) in expected.items():
            actual = get_path(after, dotted)
            if kind == "image":
                texture = self.texture_file(actual) if isinstance(actual, str) else {}
                source = file_sha256(value)
                check(checks, dotted, source, texture.get("sha256"), texture.get("sha256") == source,
                      None if texture.get("content_available") else "image bytes unavailable")
            else:
                self.record_check(checks, dotted, value, actual, kind, "path missing in readback" if actual is None else None)
        result.update(face_after=after.get(face), checks=checks, serialization_notes=notes)
        level = self.settle_checks(checks, result, "Material property readback mismatch")
        if status is None:
            level = "observed"
        return result, self.verification(level, ["native_status_success" if status == "success" else "native_status_unparseable",
                                                 "material_properties_readback"], "native_readback", ["rendered appearance"])


def material_value(self, key, kind, value):
    if kind == "image":
        if not isinstance(value, str):
            raise BridgeError("invalid_arguments", key + " must be a workspace image path")
        return str(image_input(self, value, gate=not key.startswith("displacement_map.")))
    if kind == "bool":
        if not isinstance(value, bool):
            raise BridgeError("invalid_arguments", key + " must be a boolean")
        return value
    if kind in ("int", "float"):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or abs(value) > 100000:
            raise BridgeError("invalid_arguments", key + " must be a finite number within +-100000")
        if kind == "int" and int(value) != value:
            raise BridgeError("invalid_arguments", key + " must be an integer")
        return int(value) if kind == "int" else float(value)
    if not isinstance(value, str) or len(value) > 256 or "\x00" in value:
        raise BridgeError("invalid_arguments", key + " must be a string up to 256 characters")
    return value


def browser_context(self, command, object_type):
    current = self.api("utility_api", "GetObjectBrowserContext")
    before = serialize(current, {"type": "enum", "folderName": "str", "bIncludeUnusedObjects": "bool", "bShowAllColorways": "bool"}, {})
    self.set_option(current, "type", self.native_enum(OB_TYPES[object_type], "ObjectBrowserType"))
    for field, prop in (("include_unused", "bIncludeUnusedObjects"), ("show_all_colorways", "bShowAllColorways"), ("folder_name", "folderName")):
        if field in command:
            self.set_option(current, prop, command[field])
    # Object Browser tab state: persisted per tab, no garment change (CLO docs).
    self.ui_call("utility_api", "SetObjectBrowserContext", current)
    after = serialize(self.api("utility_api", "GetObjectBrowserContext"), {"type": "enum", "folderName": "str", "bIncludeUnusedObjects": "bool", "bShowAllColorways": "bool"}, {})
    checks = {}
    expected_type = enum_int(self.native_enum(OB_TYPES[object_type], "ObjectBrowserType"))
    check(checks, "type", expected_type, after.get("type"), after.get("type") == expected_type)
    for field, prop in (("include_unused", "bIncludeUnusedObjects"), ("show_all_colorways", "bShowAllColorways"), ("folder_name", "folderName")):
        if field in command:
            check(checks, field, command[field], after.get(prop), after.get(prop) == command[field])
    result = {"object_type": object_type, "before": before, "after": after, "checks": checks}
    level = self.settle_checks(checks, result, "Object Browser context readback mismatch")
    return result, self.verification(level, ["object_browser_context_readback"], "native_readback", ["visible Object Browser tab in the UI"])


def fabric_desaturation(self, index, colorway):
    """Base color map desaturation via GetMaterialProperties on the resolved Object Browser fabric index."""
    resolution = self.fabric_material_resolution(index)
    resolved = resolution.get("resolved")
    if resolved is None:
        return {"value": None, "reason": resolution.get("reason") or "fabric not resolvable to an Object Browser index"}
    try:
        browser, properties = material_context(self, "fabric", "front", None, resolved["include_unused"] if resolved["include_unused"] is not None else True)
        _, data, _ = read_material(self, colorway, int(resolved["object_index"]), browser, properties)
    except BridgeError as exc:
        return {"value": None, "reason": exc.code + ": " + str(exc)}
    except Exception as exc:
        return {"value": None, "reason": type(exc).__name__ + ": " + str(exc)[:200]}
    value = get_path(data, "front.base_color.map.desaturate_enabled")
    return {"value": value if isinstance(value, bool) else None, "object_index": resolved["object_index"],
            "reason": None if isinstance(value, bool) else "desaturate_enabled not readable"}


def fabric_delete(self, command, index):
    f = "fabric_api"
    name = guard_name(self, index, command)
    total, names = fabric_total(self)
    if total <= 1:
        raise BridgeError("precondition_failed", "Refusing to delete the only fabric in the scene")
    users = fabric_users(self, index)
    force = bool(command.get("force", False))
    if users and not force:
        raise BridgeError("precondition_failed", "The fabric is assigned to patterns; set force=true (with recovery_path) to delete it anyway "
                          "(CLO docs: those patterns get the default fabric)", {"used_by_patterns": users, "fabric_name": name})
    if users and "recovery_path" not in command:
        raise BridgeError("invalid_arguments", "Deleting a fabric that is assigned to patterns requires recovery_path (.zprj)")
    backup = self.save({"path": command["recovery_path"]}) if "recovery_path" in command else None
    ok = self.mutate(f, "DeleteFabric", index)
    self.verify(ok is True, "Native DeleteFabric returned false")
    total_after, names_after = fabric_total(self)
    result = {"fabric_index": index, "fabric_name": name, "used_by_patterns_before": users, "fabric_count_before": total,
              "fabric_count_after": total_after, "recovery": backup["artifact"] if backup else None,
              "note": "Fabric indices above the deleted index shift down by one."}
    checks = ["native_returned_true", "fabric_count_decrement"]
    self.verify(total_after == total - 1, "Fabric count did not decrease by one")
    if names is not None and names_after is not None:
        self.verify(names_after == names[:index] + names[index + 1:], "Fabric name list after delete is not the list without the deleted entry")
        checks.append("fabric_name_list_without_entry")
    if users:
        result["reassigned_patterns"] = {str(p): self.api(f, "GetFabricIndexForPattern", p) for p in users}
    return result, self.verification("verified", checks + (["recovery_archive_saved"] if backup else []), "native_readback",
                                     ["which fabric the formerly assigned patterns received (reported in reassigned_patterns)"] if users else [])


def fabric_replace(self, command, index):
    f = "fabric_api"
    path = self.path(command["path"], (".zfab",), True)
    name = guard_name(self, index, command)
    total, _ = fabric_total(self)
    info_before = canonical_hash(_native_json(self.api(f, "GetFabricInfo", index)))
    backup = self.save({"path": command["recovery_path"]}) if "recovery_path" in command else None
    ok = self.mutate(f, "ReplaceFabric", index, str(path))
    self.verify(ok is True, "Native ReplaceFabric returned false")
    total_after, _ = fabric_total(self)
    self.verify(total_after == total, "ReplaceFabric changed the fabric count")
    name_after = self.api(f, "GetFabricName", index)
    info_after = canonical_hash(_native_json(self.api(f, "GetFabricInfo", index)))
    result = {"fabric_index": index, "source_path": str(path), "source_sha256": file_sha256(path),
              "name_before": name, "name_after": name_after, "information_changed": info_before != info_after,
              "recovery": backup["artifact"] if backup else None}
    unverified = ["replaced fabric content equals the .zfab (no content getter)"]
    if info_before == info_after and name == name_after:
        unverified.append("no readable fabric property changed")
    return result, self.verification("observed", ["native_returned_true", "fabric_count_unchanged", "fabric_info_hash_compared"] +
                                     (["recovery_archive_saved"] if backup else []), "native_readback", unverified)


def fabric_export(self, command, index):
    target = self.artifact_path(command["path"], (".zfab", ".jfab"))
    overwrite = command.get("overwrite", False)
    staged = self.stage_path(target, overwrite)
    native = "ExportZFab" if target.suffix.lower() == ".zfab" else "ExportFabric"
    # File export only; the document is untouched (UI-state call path, never a document mutation).
    returned = self.ui_call("fabric_api", native, str(staged), index)
    if isinstance(returned, str) and not returned:
        raise BridgeError("verification_failed", "Native " + native + " returned an empty path (CLO docs: error)")
    relocated = adopt_native_output(staged, returned)
    checks = ["native_returned_path", "artifact_size_and_sha256"]
    level, unverified = "observed", []
    if target.suffix.lower() == ".zfab":
        if zipfile.is_zipfile(staged):
            checks.append("zip_container_valid")
            level = "verified"
        else:
            unverified.append(".zfab container format (not a ZIP archive)")
    else:
        try:
            self.read_pattern_json(staged)  # strict UTF-8 JSON parse
            checks.append("json_parse")
            level = "verified"
        except BridgeError:
            unverified.append(".jfab content format (not JSON)")
    artifact = self.promote(staged, target, overwrite)
    return {"fabric_index": index, "artifact": artifact, "native_call": native, "native_return": returned if isinstance(returned, str) else repr(returned)[:300],
            "native_output_relocated": relocated}, self.verification(level, checks, "file_verified", unverified + ["fabric content fidelity"])


def fabric_file_create(self, command, action):
    target = self.artifact_path(command["path"], (".zfab",))
    overwrite = command.get("overwrite", False)
    total_before, _ = fabric_total(self)
    if action == "create_from_textures":
        textures = command["textures"]
        # CLO docs argument order: base, normal, displacement, opacity, roughness, metalness.
        inputs = {key: (str(image_input(self, textures[key], gate=key != "displacement")) if key in textures else "")
                  for key in ("base_color", "normal", "displacement", "opacity", "roughness", "metalness")}
        staged = self.stage_path(target, overwrite)
        ok = self.ui_call("fabric_api", "CreateZfabFromTextures", str(staged), *inputs.values())
        self.verify(ok is True, "Native CreateZfabFromTextures returned false")
        sources = {key: file_sha256(value) for key, value in inputs.items() if value}
    else:
        physical = self.path(command["physical_zfab"], (".zfab",), True)
        image = self.path(command["image_zfab"], (".zfab",), True)
        staged = self.stage_path(target, overwrite)
        self.ui_call("fabric_api", "CombineZfab", str(staged), str(physical), str(image))
        sources = {"physical_zfab": file_sha256(physical), "image_zfab": file_sha256(image)}
    if not staged.is_file() or staged.stat().st_size == 0:
        raise BridgeError("verification_failed", "Native " + ("CreateZfabFromTextures" if action == "create_from_textures" else "CombineZfab") + " wrote no file")
    zip_ok = zipfile.is_zipfile(staged)
    artifact = self.promote(staged, target, overwrite)
    total_after, _ = fabric_total(self)
    result = {"artifact": artifact, "source_sha256": sources, "zip_container_valid": zip_ok, "scene_fabric_count_before": total_before,
              "scene_fabric_count_after": total_after}
    if total_after != total_before:
        result["warning"] = "The native call changed the scene fabric count; this was not expected for a file-only operation."
    unverified = ["fabric content (load it with fabric.add to inspect)"]
    if not zip_ok:
        unverified.append(".zfab container format (not a ZIP archive)")
    return result, self.verification("verified" if zip_ok else "observed",
                                     ["native_wrote_file", "artifact_size_and_sha256"] + (["zip_container_valid"] if zip_ok else []),
                                     "file_verified", unverified)


HANDLERS = {"fabric.manage": "materials_fabric_manage", "fabric.maps": "materials_fabric_maps",
            "fabric.aop": "materials_fabric_aop", "material.properties": "materials_material_properties"}
