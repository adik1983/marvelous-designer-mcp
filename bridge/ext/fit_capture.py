"""Fit capture (fit.capture): garment and avatar meshes for md_fit_map and md_pattern_block, written to artifacts/.

MD 2026.1.219 has no Python binding for its strain/stress/fit maps or avatar measurements of the FV2.1 mannequin
(GetAvatarMeasurements returns no rows). Both are computed outside MD from these two OBJ files (qa/fit_map.py,
qa/avatar_measure.py), so MD's main thread is busy only for the two native exports.

Live MD 2026.1.219 (probe 2026-10-07, ten-piece jacket): with both unified-UV flags the garment
OBJ packs every pattern into one 0..1 layout at one uniform scale (3D/UV edge ratio 1.2275 in all ten pieces, p5..p95
1.21..1.25 after draping); the per-pattern scale is calibrated from GetPatternPieceArea (mm^2), which turns UVs into
2D pattern lengths. Groups are named after the patterns ("g <pattern name>"); button heads are extra groups. Without
unified UVs the UVs are texture-scaled per axis and centred per piece (not usable as pattern lengths).
"""
import shutil

BridgeError = core.BridgeError  # noqa: F821  (injected by the dispatcher loader)
_safe_runtime = core._safe_runtime  # noqa: F821

# The same option set as export.obj with unified_uv=true. Live: without bExportFabric the unified layout is not
# applied (3D/UV ratio 0.030 instead of 1.2275); the MTL and texture copies it writes stay in the staging folder.
GARMENT_LAYOUT = {"bExportGarment": True, "bExportAvatar": False, "bExportFabric": True, "bSingleObject": False, "bThin": True,
                  "bSaveInZip": False, "bSaveColorWays": False, "bCreateUnifiedTexture": False, "bUnifiedUVCoordinates": True,
                  "bClothUnifiedUVCoordinates": True, "scale": 1.0}
AVATAR_ONLY = {"bExportGarment": False, "bExportAvatar": True}


def obj_groups(path):
    """Group names in file order and the face count per group (cheap line scan, no geometry)."""
    order, faces, current = [], {}, None
    with path.open("r", encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if line.startswith("g "):
                current = line[2:].strip()
                if current not in faces:
                    order.append(current)
                    faces[current] = 0
            elif line.startswith("f ") and current is not None:
                faces[current] += 1
    return order, faces


class Commands:
    def fit_capture(self, command):
        garment, avatar = command.get("include_garment", True), command.get("include_avatar", True)
        if not (garment or avatar):
            raise BridgeError("invalid_arguments", "include_garment and include_avatar are both false: nothing to capture")
        overwrite = command.get("overwrite", False)
        prefix = command["path_prefix"]
        targets = {}
        if garment:
            if self.before["pattern_count"] == 0:
                raise BridgeError("precondition_failed", "The scene has no patterns to capture")
            targets["garment"] = self.artifact_path(prefix + "-garment.obj", (".obj",))
        avatar_names = self.api("export_api", "GetAvatarNameList") or []
        avatar_count = self.api("export_api", "GetAvatarCount")
        if avatar and avatar_count < 1:
            if not garment:
                raise BridgeError("precondition_failed", "The scene has no avatar to capture")
            avatar = False
        if avatar:
            targets["avatar"] = self.artifact_path(prefix + "-avatar.obj", (".obj",))
        for target in targets.values():
            if target.exists() and not overwrite:
                raise BridgeError("file_exists", "Refusing to overwrite existing artifact", {"path": str(target)})
        stage = _safe_runtime(self.root, "staging") / self.operation_id
        stage.mkdir(mode=0o700, exist_ok=False)
        files, checks, unverified = {}, ["native_export_returned"], []
        for part, target in targets.items():
            staged = stage / target.name
            if part == "garment":
                options = self.native_object("ImportExportOption")
                for prop, value in GARMENT_LAYOUT.items():
                    self.set_option(options, prop, value)
                options.weldType = self.weld_value("fully_unwelded")
            else:
                options = self.probe_export_options(AVATAR_ONLY)
            self.check_deadline(part + " OBJ export")
            # File export only: the document is untouched (same native path as the simulation OBJ probe).
            returned = self.api("export_api", "ExportOBJ", str(staged), options)
            if not staged.is_file() or staged.is_symlink() or staged.stat().st_size == 0:
                raise BridgeError("verification_failed", "Native ExportOBJ wrote no " + part + " OBJ", {"native_return": repr(returned)[:200]})
            target.parent.mkdir(parents=True, exist_ok=True)
            artifact = self.promote(staged, target, overwrite)
            files[part] = artifact
        patterns = []
        for index in range(self.before["pattern_count"]):
            patterns.append({"index": index, "name": self.api("pattern_api", "GetPatternPieceName", index),
                             "area_mm2": self.api("pattern_api", "GetPatternPieceArea", index)})
        result = {"files": files, "patterns": patterns, "avatar_names": avatar_names, "units": "mm",
                  "garment_uv": "unified layout: one uniform scale for all patterns; calibrate per pattern with area_mm2",
                  "weld": "fully_unwelded", "thin": True}
        if "garment" in files:
            order, faces = obj_groups(targets["garment"])
            names = [item["name"] for item in patterns]
            duplicated = sorted({name for name in names if names.count(name) > 1})
            missing = [name for name in names if name not in faces]
            result["garment_groups"] = [{"name": name, "faces": faces[name], "pattern": name in names} for name in order]
            if duplicated:
                result["duplicate_pattern_names"] = duplicated
                unverified.append("mapping of identically named patterns to OBJ groups")
            if missing:
                raise BridgeError("verification_failed", "Patterns without a group in the garment OBJ", {"missing": missing})
            checks.append("every_pattern_has_an_obj_group")
        if garment and not avatar:
            result["avatar_skipped"] = "no avatar in the scene"
        # Only this operation's own staging folder (MTL and texture copies of the garment export).
        shutil.rmtree(stage, ignore_errors=True)
        return result, self.verification("verified" if not unverified else "observed", checks + ["artifact_size_and_sha256"],
                                         "file_verified", unverified + ["drape quality", "avatar pose and collision offset"])


HANDLERS = {"fit.capture": "fit_capture"}
