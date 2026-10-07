"""Fabric physics and render-face parameters through MD's JSON fabric (.jfab) round trip (fabric.physics).

MD 2026.1.219 has no setter for stretch, shear, bending, buckling, damping, density or friction; material.properties only
switches physical presets and thickness. ExportFabric writes the complete fabric as JSON (mapPhysical: 46 values; fWidth;
production shrinkage; the render faces), and AddFabric/ReplaceFabric load an edited file.

Live MD 2026.1.219 (probe 2026-10-07):
- AddFabric(edited .jfab) applied every changed physical value (readback differs only by float32 rounding), fWidth and
  fProductionWarpPercent; GetFabricInformation then reported the new Thickness/Weight. The fabric name comes from the file
  stem, not from qsName.
- ExportFabric(.jfab) of a fabric downloaded from CLO-SET / CLOSET CONNECT (e.g. the bundled V2_Woven_Poplin_1) opens a
  blocking "can't be exported to Json Fabric" notice and returns "". Such fabrics carry a CLO-SET id (qsClosetId) in their
  .fab record, which ExportZFab writes without any dialog, and GetFabricInformation reports Owner/SupplierName "CLO".
  They are refused before ExportFabric. Their content stays protected; create can combine own physics with their look
  through MD's CombineZfab.
- "_v2" twins (fBuK_v2 = pi*fBuK, fLeftShearK_v2 = 2*fLeftShearK in the default fabric) are kept proportional when the base
  value changes; their exact role in the solver is undocumented.
"""
import json
import math
from pathlib import Path
import re
import shutil
import zipfile

BridgeError = core.BridgeError  # noqa: F821  (injected by the dispatcher loader)
file_sha256 = core.file_sha256  # noqa: F821
_safe_runtime = core._safe_runtime  # noqa: F821

# MD's default fabric ("FABRIC 1", exported from MD 2026.1.219, user/time fields cleared); shipped with the bridge.
TEMPLATE = Path(__file__).resolve().parent.parent / "templates" / "default-fabric.jfab"
CLOSET_ID = re.compile(rb"qsClosetId(?:UTF8)?([0-9a-fA-F]{32})")
# Friendly name -> (mapPhysical key, factor from the friendly unit to the stored value, (min, max) in the friendly unit).
# Only keys whose meaning is unambiguous (S = stretch, B = bending, u = weft, v = warp). Shear and bias bending have
# inconsistent v1/v2 sets in MD's file (fLeftShearK + _v2, fRightShearK_v2 only, fHK, fBhK): raw_physical only.
NAMED = {
    "weight_gsm": ("fDensity", 1e-6, (1.0, 3000.0)),
    "thickness_mm": ("fThickness", 1.0, (0.01, 50.0)),
    "friction": ("fFriction", 1.0, (0.0, 10.0)),
    "internal_damping": ("fIDS", 1.0, (0.0, 10.0)),
    "stretch_weft": ("fSuK", 1.0, (0.0, 1e9)),
    "stretch_warp": ("fSvK", 1.0, (0.0, 1e9)),
    "bending_weft": ("fBuK", 1.0, (0.0, 1e9)),
    "bending_warp": ("fBvK", 1.0, (0.0, 1e9)),
    "buckling_ratio_weft": ("fBuLR", 1.0, (0.0, 1.0)),
    "buckling_ratio_warp": ("fBvLR", 1.0, (0.0, 1.0)),
    "buckling_stiffness_weft": ("fBucklingStiffnessU", 1.0, (0.0, 1e9)),
    "buckling_stiffness_warp": ("fBucklingStiffnessV", 1.0, (0.0, 1e9)),
}
TOP_LEVEL = {"width_mm": ("fWidth", (10.0, 100000.0)), "shrinkage_warp_pct": ("fProductionWarpPercent", (-50.0, 50.0)),
             "shrinkage_weft_pct": ("fProductionWeftPercent", (-50.0, 50.0))}
RAW_LIMIT = 1e12


def scalar(value):
    return isinstance(value, (int, float)) and math.isfinite(value)


def close(expected, actual):
    """Readback tolerance: MD stores single-precision floats."""
    if isinstance(expected, bool) or isinstance(actual, bool):
        return expected == actual
    return scalar(actual) and abs(actual - expected) <= 1e-5 * max(1.0, abs(expected))


def closet_id_in_zfab(path):
    """True/False whether the exported .zfab's fabric record carries a CLO-SET id; None when unreadable."""
    try:
        with zipfile.ZipFile(path) as archive:
            records = [name for name in archive.namelist() if name.lower().endswith(".fab")]
            if not records:
                return None
            return any(CLOSET_ID.search(archive.read(name)) for name in records)
    except (OSError, zipfile.BadZipFile):
        return None


def physical_view(physical):
    named = {name: (physical[key] / factor if scalar(physical.get(key)) else None) for name, (key, factor, _) in NAMED.items()}
    raw = {key: value for key, value in physical.items() if isinstance(value, (bool, int, float))}
    return named, raw


def face_scalars(fabric):
    faces = ((fabric.get("mapMaterial2D") or {}).get("listFaceMaterial") or [])
    return {key: value for key, value in (faces[0] if faces else {}).items() if isinstance(value, (bool, int, float))}


VALUE_KEYS = ("physical", "raw_physical", "render", "width_mm", "shrinkage_warp_pct", "shrinkage_weft_pct")


class Commands:
    def fabric_physics_get(self, command):
        return self.fp_get(command)

    def fabric_physics(self, command):
        action = command["action"]
        allowed = {"set": {"fabric_index", "expected_name", "recovery_path", *VALUE_KEYS},
                   "create": {"name", "base_fabric_index", "look_from_fabric_index", *VALUE_KEYS}}[action]
        foreign = sorted(set(command) - allowed - {"kind", "action"})
        if foreign:
            raise BridgeError("invalid_arguments", "Arguments not used by action " + action, {"not_allowed": foreign, "allowed": sorted(allowed)})
        missing = sorted({"set": {"fabric_index"}, "create": {"name"}}[action] - set(command))
        if missing:
            raise BridgeError("invalid_arguments", "Action " + action + " requires " + ", ".join(missing))
        if action == "set" and not any(key in command for key in VALUE_KEYS):
            raise BridgeError("invalid_arguments", "set changes nothing: give physical, raw_physical, render, width_mm or shrinkage_*_pct")
        return self.fp_set(command) if action == "set" else self.fp_create(command)

    # -- helpers (prefixed: all extension mixins share one class namespace) --
    def fp_stage(self):
        stage = _safe_runtime(self.root, "staging") / (self.operation_id + "-fabric")
        stage.mkdir(mode=0o700, parents=True, exist_ok=True)
        return stage

    def fp_index(self, value):
        count = self.api("fabric_api", "GetFabricCount", False)
        index = int(value)
        if not 0 <= index < count:
            raise BridgeError("object_not_found", "fabric index does not exist", {"fabric_index": index, "fabric_count": count})
        return index

    def fp_guard(self, index, command):
        name = self.api("fabric_api", "GetFabricName", index)
        if "expected_name" in command and name != command["expected_name"]:
            raise BridgeError("precondition_failed", "expected_name does not match the fabric at fabric_index", {"actual_name": name})
        return name

    def fp_protection(self, index):
        """CLO-SET fabrics refuse JSON export with a blocking dialog: decide before ExportFabric is ever called."""
        info = self.api("fabric_api", "GetFabricInformation", index) or {}
        probe = self.fp_stage() / ("protection-%d.zfab" % index)
        self.ui_call("fabric_api", "ExportZFab", str(probe), index)
        closet = closet_id_in_zfab(probe) if probe.is_file() else None
        probe.unlink(missing_ok=True)
        owner, supplier = info.get("Owner"), info.get("SupplierName")
        protected = closet is not False or owner == "CLO" or supplier == "CLO"
        return {"protected": protected, "closet_id": {True: "present", False: "absent", None: "unreadable"}[closet],
                "owner": owner, "supplier": supplier}

    def fp_require_editable(self, index):
        protection = self.fp_protection(index)
        if protection["protected"]:
            raise BridgeError("protected_fabric", "This fabric came from CLO-SET/CLOSET CONNECT (or its protection could not be ruled out): MD refuses "
                              "its JSON export, so its physics cannot be read or edited. Use fabric.physics create with look_from_fabric_index to "
                              "combine own physics with its look, or material.properties physical_preset.", protection)
        return protection

    def fp_export(self, index, name):
        target = self.fp_stage() / name
        returned = self.ui_call("fabric_api", "ExportFabric", str(target), index)
        if not isinstance(returned, str) or not returned or not target.is_file():
            raise BridgeError("verification_failed", "Native ExportFabric wrote no JSON fabric", {"native_return": repr(returned)[:200]})
        try:
            return json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise BridgeError("verification_failed", "Exported .jfab is not JSON: " + str(exc)[:200])

    def fp_apply(self, fabric, command):
        """Apply requested values to a fabric document; returns {stored key: expected stored value} for the readback."""
        physical = fabric.get("mapPhysical")
        if not isinstance(physical, dict):
            raise BridgeError("verification_failed", "Fabric JSON has no mapPhysical")
        expected = {}

        def set_physical(key, value):
            current = physical.get(key)
            if key not in physical or isinstance(current, (dict, list, str)):
                raise BridgeError("invalid_arguments", "Unknown or non-scalar physical key " + key, {"known": sorted(k for k, v in physical.items() if isinstance(v, (bool, int, float)))})
            if isinstance(current, bool) != isinstance(value, bool):
                raise BridgeError("invalid_arguments", key + " must be " + ("a boolean" if isinstance(current, bool) else "a number"))
            twin = key + "_v2"
            if not isinstance(value, bool) and scalar(physical.get(twin)) and scalar(current) and current != 0:
                physical[twin] = physical[twin] * value / current
                expected["mapPhysical." + twin] = physical[twin]
            physical[key] = value
            expected["mapPhysical." + key] = value

        for name, value in (command.get("physical") or {}).items():
            key, factor, (low, high) = NAMED[name]
            if not low <= value <= high:
                raise BridgeError("invalid_arguments", "%s must be within %g..%g" % (name, low, high))
            set_physical(key, value * factor)
        for key, value in (command.get("raw_physical") or {}).items():
            if not isinstance(value, bool) and not (scalar(value) and abs(value) <= RAW_LIMIT):
                raise BridgeError("invalid_arguments", "raw_physical." + key + " must be a finite number or boolean")
            set_physical(key, value)
        for name, (key, (low, high)) in TOP_LEVEL.items():
            if name in command:
                if not low <= command[name] <= high:
                    raise BridgeError("invalid_arguments", "%s must be within %g..%g" % (name, low, high))
                fabric[key] = float(command[name])
                expected[key] = float(command[name])
        render = command.get("render") or {}
        if render:
            faces = [face for face in ((fabric.get("mapMaterial2D") or {}).get("listFaceMaterial") or [])]
            for colorway in ((fabric.get("mapColorwayInfo") or {}).get("listColorwayInfo") or []):
                faces += list(colorway.get("listFaceMaterial") or [])
            if not faces:
                raise BridgeError("verification_failed", "Fabric JSON has no render face")
            for key, value in render.items():
                current = faces[0].get(key)
                if key not in faces[0] or isinstance(current, (dict, list, str)):
                    raise BridgeError("invalid_arguments", "Unknown or non-scalar render key " + key, {"known": sorted(face_scalars(fabric))})
                if isinstance(current, bool) != isinstance(value, bool) or (not isinstance(value, bool) and not scalar(value)):
                    raise BridgeError("invalid_arguments", "render." + key + " must be " + ("a boolean" if isinstance(current, bool) else "a finite number"))
                if isinstance(current, int) and not isinstance(current, bool) and not float(value).is_integer():
                    raise BridgeError("invalid_arguments", "render." + key + " is an integer field")
                stored = int(value) if isinstance(current, int) and not isinstance(current, bool) else value
                for face in faces:
                    if key in face:
                        face[key] = stored
                expected["render." + key] = stored
        return expected

    def fp_readback(self, fabric, expected):
        checks, mismatched = {}, {}
        faces = ((fabric.get("mapMaterial2D") or {}).get("listFaceMaterial") or [{}])
        for path, value in expected.items():
            head, _, key = path.partition(".")
            actual = (fabric.get("mapPhysical") or {}).get(key) if head == "mapPhysical" else faces[0].get(key) if head == "render" else fabric.get(path)
            ok = close(value, actual)
            checks[path] = {"expected": value, "actual": actual, "status": "matched" if ok else "mismatch"}
            if not ok:
                mismatched[path] = checks[path]
        return checks, mismatched

    def fp_get(self, command):
        index = self.fp_index(command["fabric_index"])
        name = self.fp_guard(index, command)
        protection = self.fp_require_editable(index)
        fabric = self.fp_export(index, "read.jfab")
        named, raw = physical_view(fabric.get("mapPhysical") or {})
        shutil.rmtree(self.fp_stage(), ignore_errors=True)
        result = {"fabric_index": index, "name": name, "physical": named, "raw_physical": raw,
                  "width_mm": fabric.get("fWidth"), "shrinkage_warp_pct": fabric.get("fProductionWarpPercent"),
                  "shrinkage_weft_pct": fabric.get("fProductionWeftPercent"), "render": face_scalars(fabric),
                  "information": self.api("fabric_api", "GetFabricInformation", index), "protection": protection,
                  "units": "raw MD solver values except weight_gsm (g/m2) and thickness_mm; _v2 twins are kept proportional on set"}
        return result, self.verification("verified", ["protection_checked_before_json_export", "native_json_export_parsed"], "file_verified",
                                         ["semantics of raw keys beyond the named ones", "role of _v2 twins in the solver"])

    def fp_set(self, command):
        index = self.fp_index(command["fabric_index"])
        name = self.fp_guard(index, command)
        protection = self.fp_require_editable(index)
        fabric = self.fp_export(index, "before.jfab")
        expected = self.fp_apply(fabric, command)
        backup = self.save({"path": command["recovery_path"]}) if "recovery_path" in command else None
        edited = self.fp_stage() / ((re.sub(r"[^A-Za-z0-9_-]+", "_", name)[:60] or "fabric") + ".jfab")
        edited.write_text(json.dumps(fabric, ensure_ascii=False), encoding="utf-8")
        # ReplaceFabric accepts only .zfab (live: False for .jfab, fabric unchanged). The edited JSON is loaded as a temporary
        # last fabric, exported as .zfab and that file replaces the target in place; the temporary fabric is then deleted
        # (it is the last index, so no other index shifts).
        total = self.api("fabric_api", "GetFabricCount", False)
        temporary = self.mutate("fabric_api", "AddFabric", str(edited))
        self.verify(temporary == total and self.api("fabric_api", "GetFabricCount", False) == total + 1, "AddFabric did not append the edited fabric")
        converted = self.fp_stage() / "converted.zfab"
        self.ui_call("fabric_api", "ExportZFab", str(converted), temporary)
        replaced = converted.is_file() and converted.stat().st_size > 0 and self.mutate("fabric_api", "ReplaceFabric", index, str(converted)) is True
        self.mutate("fabric_api", "DeleteFabric", temporary)
        self.verify(self.api("fabric_api", "GetFabricCount", False) == total, "The temporary fabric was not removed")
        if not replaced:
            raise BridgeError("verification_failed", "Native ReplaceFabric did not accept the converted fabric; the target is unchanged")
        if self.api("fabric_api", "GetFabricName", index) != name:
            self.mutate("fabric_api", "SetFabricName", index, name)
        after = self.fp_export(index, "after.jfab")
        checks, mismatched = self.fp_readback(after, expected)
        shutil.rmtree(self.fp_stage(), ignore_errors=True)
        if mismatched:
            raise BridgeError("verification_failed", "Fabric values were not applied", {"mismatched": mismatched},
                              {"fabric_index": index, "checks": checks})
        result = {"fabric_index": index, "name": self.api("fabric_api", "GetFabricName", index), "checks": checks,
                  "information": self.api("fabric_api", "GetFabricInformation", index), "protection": protection,
                  "recovery": backup["artifact"] if backup else None,
                  "note": "Replaced in place: index and pattern assignments are kept; simulate again to see the effect."}
        return result, self.verification("verified", ["protection_checked_before_json_export", "native_replace_returned_true",
                                                      "fabric_count_unchanged", "per_value_json_readback"], "native_readback",
                                         ["drape effect (simulate and compare, e.g. md_fit_map)"])

    def fp_create(self, command):
        name = command["name"]
        # Checked before AddFabric: a bad index after the mutation left an orphan fabric and an unknown job.
        source = self.fp_index(command["look_from_fabric_index"]) if "look_from_fabric_index" in command else None
        if "base_fabric_index" in command:
            base = self.fp_index(command["base_fabric_index"])
            self.fp_require_editable(base)
            fabric = self.fp_export(base, "base.jfab")
            base_source = {"fabric_index": base}
        else:
            fabric = json.loads(TEMPLATE.read_text(encoding="utf-8"))
            base_source = {"template": "bridge/templates/default-fabric.jfab", "sha256": file_sha256(TEMPLATE)}
        expected = self.fp_apply(fabric, command)
        for key in ("qsName", "qsNameUTF8", "qsFabricName", "qsFabricNameUTF8"):
            if key in fabric:
                fabric[key] = name
        stem = re.sub(r"[^A-Za-z0-9_-]+", "_", name)[:60] or "fabric"
        edited = self.fp_stage() / (stem + ".jfab")
        edited.write_text(json.dumps(fabric, ensure_ascii=False), encoding="utf-8")
        total = self.api("fabric_api", "GetFabricCount", False)
        index = self.mutate("fabric_api", "AddFabric", str(edited))
        self.verify(isinstance(index, int) and not isinstance(index, bool) and index == total
                    and self.api("fabric_api", "GetFabricCount", False) == total + 1, "AddFabric did not append exactly one fabric")
        look = None
        if source is not None:
            physical_zfab, image_zfab, combined = (self.fp_stage() / item for item in ("physical.zfab", "image.zfab", stem + ".zfab"))
            self.ui_call("fabric_api", "ExportZFab", str(physical_zfab), index)
            self.ui_call("fabric_api", "ExportZFab", str(image_zfab), source)
            self.ui_call("fabric_api", "CombineZfab", str(combined), str(physical_zfab), str(image_zfab))
            if not combined.is_file() or combined.stat().st_size == 0:
                raise BridgeError("verification_failed", "Native CombineZfab wrote no fabric")
            self.verify(self.mutate("fabric_api", "ReplaceFabric", index, str(combined)) is True, "Native ReplaceFabric rejected the combined fabric")
            look = {"from_fabric_index": source, "from_name": self.api("fabric_api", "GetFabricName", source)}
        self.mutate("fabric_api", "SetFabricName", index, name)
        info = self.api("fabric_api", "GetFabricInformation", index)
        checks, mismatched = {}, {}
        if look is None or not self.fp_protection(index)["protected"]:
            checks, mismatched = self.fp_readback(self.fp_export(index, "after.jfab"), expected)
        shutil.rmtree(self.fp_stage(), ignore_errors=True)
        if mismatched:
            raise BridgeError("verification_failed", "Fabric values were not applied", {"mismatched": mismatched}, {"fabric_index": index, "checks": checks})
        result = {"fabric_index": index, "name": self.api("fabric_api", "GetFabricName", index), "base": base_source, "look": look,
                  "checks": checks, "information": info,
                  "note": "New fabric appended (global Object Browser index); assign it with md_fabric_assign."}
        unverified = ["drape effect (simulate and compare)"]
        if look is not None and not checks:
            unverified.append("physical values of the combined fabric (protected look: no JSON readback; see information Weight/Thickness)")
        return result, self.verification("verified" if checks else "observed", ["fabric_count_increment", "name_set"] +
                                         (["per_value_json_readback"] if checks else []), "native_readback", unverified)


HANDLERS = {"fabric.physics.get": "fabric_physics_get", "fabric.physics": "fabric_physics"}
