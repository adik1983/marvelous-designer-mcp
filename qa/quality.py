#!/usr/bin/env python3
"""Independent bounded file checks; this does not certify garment or studio quality."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path, PurePosixPath
import re
import stat
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from uv_metrics import uv_quality  # noqa: E402

SCHEMA_VERSION = "1"
DEFAULT_MAX_BYTES = 256 * 1024 * 1024
PROFILE_KEYS = {
    "units", "require_triangles", "require_uvs", "require_material_resources", "require_uv_unit_square", "require_base_color_map", "max_triangles", "max_vertices",
    "max_degenerate_triangles", "max_nonmanifold_edges", "max_boundary_edges",
    "expected_bounds", "bounds_tolerance", "max_artifact_bytes", "max_archive_members",
    "max_uncompressed_bytes", "max_compression_ratio", "max_obj_records",
    "preset", "uv_raster_resolution", "max_uv_overlap_ratio", "max_uv_flipped_faces", "max_texel_density_group_spread",
    "max_sliver_triangles", "min_uv_utilization", "max_texel_density_outlier_ratio",
}
# Game-asset review thresholds (explicit profile values override them).
PRESETS = {
    "aaa_game_asset": {"require_uvs": True, "max_degenerate_triangles": 0, "max_uv_overlap_ratio": 0.001,
                       "max_uv_flipped_faces": 0, "max_texel_density_group_spread": 1.5,
                       "max_texel_density_outlier_ratio": 0.02, "max_sliver_triangles": 0.001, "min_uv_utilization": 0.45},
}


def _sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _profile(profile):
    if not isinstance(profile, dict):
        raise ValueError("quality profile must be a JSON object")
    unknown = set(profile) - PROFILE_KEYS
    if unknown:
        raise ValueError(f"Unknown quality profile fields: {sorted(unknown)}")
    if "preset" in profile and profile["preset"] not in PRESETS:
        raise ValueError(f"preset must be one of {sorted(PRESETS)}")
    if "uv_raster_resolution" in profile and (isinstance(profile["uv_raster_resolution"], bool) or not isinstance(profile["uv_raster_resolution"], int)
                                              or not 64 <= profile["uv_raster_resolution"] <= 2048):
        raise ValueError("uv_raster_resolution must be an integer 64..2048")
    if "min_uv_utilization" in profile and (isinstance(profile["min_uv_utilization"], bool) or not isinstance(profile["min_uv_utilization"], (int, float))
                                            or not 0 <= profile["min_uv_utilization"] <= 1):
        raise ValueError("min_uv_utilization must be 0..1")
    for key, value in profile.items():
        if key.startswith("max_") or key == "bounds_tolerance":
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                raise ValueError(f"{key} must be a finite nonnegative number")
        if key in {"require_uvs", "require_triangles", "require_material_resources", "require_uv_unit_square", "require_base_color_map"} and not isinstance(value, bool):
            raise ValueError(f"{key} must be boolean")
        if key == "units" and (not isinstance(value, str) or not value or len(value) > 32):
            raise ValueError("units must be a nonempty short string")
    if "expected_bounds" in profile:
        value = profile["expected_bounds"]
        if not isinstance(value, dict) or set(value) != {"min", "max"}:
            raise ValueError("expected_bounds requires min and max coordinate arrays")
        for key in ("min", "max"):
            if not isinstance(value[key], list) or len(value[key]) != 3 or any(
                isinstance(v, bool) or not isinstance(v, (float, int)) or not math.isfinite(v) for v in value[key]
            ):
                raise ValueError("expected_bounds must contain finite xyz coordinates")
        if any(a > b for a, b in zip(value["min"], value["max"])):
            raise ValueError("expected_bounds min must not exceed max")


def _float_tokens(values, line_number):
    numbers = [float(token) for token in values]
    if not all(math.isfinite(value) for value in numbers):
        raise ValueError(f"line {line_number}: nonfinite coordinate")
    return numbers


def _index(token, count, line_number):
    value = int(token)
    if value == 0:
        raise ValueError(f"line {line_number}: OBJ indices are never zero")
    # Negative OBJ references are relative to the number defined at this line.
    index = value - 1 if value > 0 else count + value
    if index < 0:
        raise ValueError(f"line {line_number}: relative index out of range")
    return index


# '#' starts a comment at the line start or after whitespace; inside a name it is a character.
_COMMENT = re.compile(r"(?:^|(?<=\s))#.*$")


def _record(line):
    """Split an OBJ/MTL record into (tag, remainder) without shell quoting rules.

    Material names and file references are written verbatim by MD and may contain spaces and
    apostrophes (shlex rejected "Men's" and split "my jacket.mtl"). Returns (None, "") for blank
    or comment-only lines."""
    parts = _COMMENT.sub("", line).strip().split(None, 1)
    if not parts:
        return None, ""
    return parts[0], parts[1].strip() if len(parts) > 1 else ""


def _unquote(text):
    """Accept one optional pair of surrounding quotes some exporters put around a name or path."""
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        return text[1:-1]
    return text


def _library_references(folder, rest):
    """mtllib may list several files; one file name may also contain spaces (MD uses the OBJ stem)."""
    name = _unquote(rest)
    tokens = rest.split()
    if len(tokens) > 1 and not (folder / name).is_file() and all((folder / token).is_file() for token in tokens):
        return tokens
    return [name] if name else []


def _material_resources(path, libraries, used_materials, profile, report):
    """Check the declared local library links; texture options remain explicit limits."""
    root = path.parent.resolve()
    reports, known_materials, resource_errors, base_color_materials = [], set(), [], set()
    texture_directives = {"map_Ka", "map_Kd", "map_Ks", "map_Ke", "map_Ns", "map_d", "bump", "map_bump", "disp", "decal", "norm", "map_Pr", "map_Pm", "map_Ps", "map_Pc", "map_Pcr", "map_aniso", "map_anisor"}
    for reference in libraries:
        library = (root / reference).resolve()
        item = {"reference": reference, "texture_maps": [], "defined_materials": [], "errors": []}
        reports.append(item)
        if not library.is_relative_to(root):
            item["errors"].append("material library resolves outside artifact folder")
        elif not library.is_file():
            item["errors"].append("referenced material library does not exist")
        elif library.stat().st_size > 10 * 1024 * 1024:
            item["errors"].append("material library exceeds ten MiB budget")
        else:
            current_material = None
            item.update({"path": str(library), "size_bytes": library.stat().st_size, "sha256": _sha256(library)})
            for line_number, line in enumerate(library.read_text(encoding="utf-8-sig").splitlines(), 1):
                tag, rest = _record(line)
                if tag is None:
                    continue
                values = rest.split()
                if tag == "newmtl":
                    material_name = _unquote(rest)
                    if not material_name:
                        item["errors"].append(f"line {line_number}: empty material name")
                    else:
                        known_materials.add(material_name)
                        item["defined_materials"].append(material_name)
                        current_material = material_name
                elif tag in {"Ka", "Kd", "Ks", "Ke", "Tf", "Ns", "Ni", "d", "Tr", "Pr", "Pm", "Ps", "Pc", "Pcr", "aniso", "anisor"}:
                    try:
                        numbers = values[1:] if tag == "d" and values[:1] == ["-halo"] else values
                        if not numbers:
                            raise ValueError("missing values")
                        _float_tokens(numbers, line_number)
                    except ValueError as error:
                        item["errors"].append(f"MTL {tag}: {error}")
                elif tag in texture_directives:
                    reference = _unquote(rest)
                    options = not reference or reference.startswith("-")
                    texture = {"directive": tag, "arguments": values if options else [reference]}
                    item["texture_maps"].append(texture)
                    if options:
                        texture["status"] = "options_or_path_not_resolved"
                        item["errors"].append(f"line {line_number}: texture option parsing is unsupported")
                    else:
                        texture_path = (library.parent / reference).resolve()
                        if not texture_path.is_relative_to(root) or not texture_path.is_file():
                            texture["status"] = "missing_or_outside_artifact_folder"
                            item["errors"].append(f"line {line_number}: texture reference is unavailable")
                        elif texture_path.stat().st_size > profile.get("max_artifact_bytes", DEFAULT_MAX_BYTES):
                            texture["status"] = "byte_budget_exceeded"
                            item["errors"].append(f"line {line_number}: texture byte budget exceeded")
                        else:
                            texture.update({"status": "file_exists", "path": str(texture_path), "size_bytes": texture_path.stat().st_size, "sha256": _sha256(texture_path)})
                            if tag == "map_Kd" and current_material:
                                base_color_materials.add(current_material)
        resource_errors.extend(f"{reference}: {error}" for error in item["errors"])
    missing = sorted(used_materials - known_materials)
    if missing:
        resource_errors.append(f"OBJ references undefined material names: {missing}")
    missing_base_color = sorted(used_materials - base_color_materials)
    if profile.get("require_base_color_map"):
        if not used_materials:
            resource_errors.append("quality profile requires used materials with local base-color maps")
        elif missing_base_color:
            resource_errors.append(f"used materials lack a resolved local map_Kd: {missing_base_color}")
    report["metrics"]["material_resource_checks"] = {
        "libraries": reports, "used_materials_resolved": not missing,
        "missing_material_names": missing, "local_reference_integrity_passed": not resource_errors,
        "missing_base_color_map_materials": missing_base_color,
        "all_used_materials_have_local_base_color_map": bool(used_materials) and not missing_base_color,
        "scope": "local declared MTL/material/texture file references; no shader or appearance validation",
    }
    if resource_errors:
        report["errors" if profile.get("require_material_resources") or profile.get("require_base_color_map") else "warnings"].extend(resource_errors)


def _obj(path, profile, report):
    vertices, uvs, normals, faces = [], [], [], []
    ignored = Counter()
    materials, objects, libraries = set(), set(), []
    current_group = current_material = None
    record_limit = int(profile.get("max_obj_records", 2_000_000))
    record_count = 0
    continued = ""
    with path.open("r", encoding="utf-8-sig", errors="strict") as stream:
        for line_number, source_line in enumerate(stream, 1):
            if len(source_line) > 1024 * 1024:
                raise ValueError(f"line {line_number}: line exceeds one MiB")
            line = continued + source_line.rstrip("\r\n")
            if line.endswith("\\"):
                continued = line[:-1] + " "
                if len(continued) > 1024 * 1024:
                    raise ValueError("continued OBJ record exceeds one MiB")
                continue
            continued = ""
            parts = line.partition("#")[0].split()
            if not parts:
                continue
            record_count += 1
            if record_count > record_limit:
                raise ValueError("OBJ record budget exceeded")
            tag, values = parts[0], parts[1:]
            if tag == "v":
                # Three coordinates, optional homogeneous w, or common RGB/RGBA extensions.
                if len(values) not in {3, 4, 6, 7}:
                    raise ValueError(f"line {line_number}: vertex needs xyz, optional w or RGB")
                nums = _float_tokens(values, line_number)
                xyz = nums[:3]
                if len(nums) == 4:
                    if nums[3] == 0:
                        raise ValueError(f"line {line_number}: homogeneous w is zero")
                    xyz = [value / nums[3] for value in xyz]
                    if not all(math.isfinite(value) for value in xyz):
                        raise ValueError(f"line {line_number}: homogeneous coordinate overflow")
                vertices.append(tuple(xyz))
            elif tag == "vt":
                if not 1 <= len(values) <= 3:
                    raise ValueError(f"line {line_number}: texture coordinate needs one to three values")
                uvs.append(_float_tokens(values, line_number))
            elif tag == "vn":
                if len(values) != 3:
                    raise ValueError(f"line {line_number}: normal needs xyz")
                normals.append(_float_tokens(values, line_number))
            elif tag == "f":
                if len(values) < 3:
                    raise ValueError(f"line {line_number}: face has fewer than three corners")
                if len(values) > 10000:
                    raise ValueError(f"line {line_number}: face exceeds 10000 corner budget")
                corners = []
                for token in values:
                    refs = token.split("/")
                    if not 1 <= len(refs) <= 3 or not refs[0]:
                        raise ValueError(f"line {line_number}: invalid face reference {token!r}")
                    # Missing vt is legal only in v//vn form, not in v/ or v//.
                    if (len(refs) == 2 and not refs[1]) or (len(refs) == 3 and not refs[2]):
                        raise ValueError(f"line {line_number}: incomplete face reference")
                    corners.append(tuple(
                        _index(refs[position], count, line_number) if position < len(refs) and refs[position] else None
                        for position, count in enumerate((len(vertices), len(uvs), len(normals)))
                    ))
                faces.append((line_number, corners, (current_group, current_material)))
            elif tag in {"o", "g"}:
                objects.add(" ".join(values))
                current_group = " ".join(values)
            elif tag == "usemtl":
                current_material = _unquote(_record(line)[1])
                materials.add(current_material)
            elif tag == "mtllib":
                libraries.extend(_library_references(path.parent, _record(line)[1]))
            else:
                ignored[tag] += 1
    if continued:
        raise ValueError("unterminated continued OBJ record")
    if not vertices or not faces:
        raise ValueError("OBJ contains no mesh vertices or faces")
    counts = (len(vertices), len(uvs), len(normals))
    for line_number, face, _ in faces:
        for corner in face:
            for index, count in zip(corner, counts):
                if index is not None and index >= count:
                    raise ValueError(f"line {line_number}: face index out of range")

    bounds = {"min": [min(v[i] for v in vertices) for i in range(3)],
              "max": [max(v[i] for v in vertices) for i in range(3)]}
    edges, face_signatures = Counter(), Counter()
    parent = list(range(len(vertices)))

    def find(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(a, b):
        a, b = find(a), find(b)
        if a != b:
            parent[b] = a

    degenerate, triangles, uv_missing, repeated_corners = 0, 0, 0, 0
    used_vertices = set()
    for _, face, _ in faces:
        indices = [corner[0] for corner in face]
        used_vertices.update(indices)
        uv_missing += sum(corner[1] is None for corner in face)
        repeated_corners += len(indices) != len(set(indices))
        face_signatures[tuple(sorted(indices))] += 1
        for a, b in zip(indices, indices[1:] + indices[:1]):
            edges[tuple(sorted((a, b)))] += 1
            union(a, b)
        triangles += len(indices) - 2
        for i in range(1, len(indices) - 1):
            a, b, c = (vertices[j] for j in (indices[0], indices[i], indices[i + 1]))
            ab, ac = [y - x for x, y in zip(a, b)], [y - x for x, y in zip(a, c)]
            cross = (ab[1] * ac[2] - ab[2] * ac[1], ab[2] * ac[0] - ab[0] * ac[2], ab[0] * ac[1] - ab[1] * ac[0])
            if not all(math.isfinite(value) for value in cross):
                raise ValueError("OBJ geometric calculation overflow")
            if math.hypot(*cross) <= 1e-12:
                degenerate += 1
    boundary = sum(count == 1 for count in edges.values())
    nonmanifold = sum(count > 2 for count in edges.values())
    metrics = {
        "vertices": len(vertices), "faces": len(faces), "fan_triangles": triangles,
        "triangular_faces": sum(len(face) == 3 for _, face, _ in faces),
        "uv_coordinates": len(uvs), "normals": len(normals),
        "missing_uv_corners": uv_missing, "bounds": bounds,
        "coordinate_units": profile.get("units", "unspecified_by_OBJ"),
        "degenerate_fan_triangles": degenerate, "faces_with_repeated_vertices": repeated_corners,
        "boundary_edges": boundary, "nonmanifold_edges": nonmanifold,
        "duplicate_faces": sum(count - 1 for count in face_signatures.values()),
        "connected_components": len({find(v) for v in used_vertices}),
        "unreferenced_vertices": len(vertices) - len(used_vertices),
        "objects_and_groups": sorted(objects), "materials": sorted(materials),
        "material_libraries": libraries, "unexamined_records": dict(ignored),
    }
    if uvs:
        uv_pairs = [(uv[0], uv[1] if len(uv) > 1 else 0.0) for uv in uvs]
        metrics["uv_bounds"] = {"min": [min(uv[i] for uv in uv_pairs) for i in range(2)],
                                "max": [max(uv[i] for uv in uv_pairs) for i in range(2)]}
        metrics["uv_coordinates_outside_unit_square"] = sum(not (0 <= uv[0] <= 1 and 0 <= uv[1] <= 1) for uv in uv_pairs)
        metrics["uv_unit_square_tolerance"] = 1e-6
        metrics["uv_coordinates_outside_unit_square_tolerance"] = sum(not (-1e-6 <= uv[0] <= 1+1e-6 and -1e-6 <= uv[1] <= 1+1e-6) for uv in uv_pairs)
        if metrics["uv_coordinates_outside_unit_square"]:
            report["warnings"].append("UV coordinates extend beyond 0..1; intended scale, wrapping or UDIM/padding must be reviewed for the target pipeline")
    if normals:
        normal_lengths = [math.hypot(*normal) for normal in normals]
        metrics["normal_length_range"] = {"min": min(normal_lengths), "max": max(normal_lengths)}
        metrics["zero_length_normals"] = sum(length == 0 for length in normal_lengths)
    if uvs:
        metrics["uv_layout"] = uv_quality(vertices, uvs, [(tag[0], tag[1], face) for _, face, tag in faces],
                                          resolution=profile.get("uv_raster_resolution", 512))
        _uv_limits(metrics["uv_layout"], profile, report)
    report["metrics"] = metrics
    limits = {
        "max_triangles": triangles, "max_vertices": len(vertices),
        "max_degenerate_triangles": degenerate, "max_nonmanifold_edges": nonmanifold,
        "max_boundary_edges": boundary,
    }
    for key, count in limits.items():
        if key in profile and count > profile[key]:
            report["errors"].append(f"{key} exceeded: {count} > {profile[key]}")
    if repeated_corners:
        report["errors"].append(f"{repeated_corners} faces repeat a vertex")
    if "max_degenerate_triangles" not in profile and degenerate:
        report["errors"].append(f"{degenerate} degenerate fan triangles")
    if profile.get("require_triangles") and any(len(face) != 3 for _, face, _ in faces):
        report["errors"].append("quality profile requires triangular faces")
    if profile.get("require_uvs") and uv_missing:
        report["errors"].append("quality profile requires UV references on every face corner")
    if profile.get("require_uv_unit_square"):
        if not uvs or uv_missing:
            report["errors"].append("unit-square UV profile requires UV references on every face corner")
        if metrics.get("uv_coordinates_outside_unit_square_tolerance", 0):
            report["errors"].append("UV coordinates exceed 0..1 beyond the fixed 1e-6 tolerance")
    if nonmanifold and "max_nonmanifold_edges" not in profile:
        report["warnings"].append(f"{nonmanifold} edges belong to more than two faces")
    if "expected_bounds" in profile:
        tolerance = profile.get("bounds_tolerance", 1e-6)
        for side in ("min", "max"):
            if any(abs(a - b) > tolerance for a, b in zip(bounds[side], profile["expected_bounds"][side])):
                report["errors"].append(f"{side} bounds differ from profile beyond tolerance {tolerance}")
    if any(len(face) > 3 for _, face, _ in faces):
        report["warnings"].append("Fan triangle counts for polygons are diagnostics; target triangulation is not verified")
    if libraries or materials or profile.get("require_base_color_map"):
        _material_resources(path, libraries, materials, profile, report)
        report["warnings"].append("Material shader semantics, image content and appearance require target application review")
    report["warnings"].append("OBJ units, cloth collision, sewing correctness, material physics and appearance require separate evidence")


def _uv_limits(layout, profile, report):
    if not layout.get("available"):
        return
    checks = (
        ("max_uv_overlap_ratio", layout.get("max_uv_overlap_ratio"), "UV overlap ratio within one material"),
        ("max_uv_flipped_faces", layout.get("uv_flipped_faces"), "mirrored UV triangles"),
        ("max_texel_density_group_spread", layout.get("max_texel_density_group_spread"), "texel density spread between pieces of one material"),
        ("max_sliver_triangles", layout.get("sliver_ratio"), "share of sliver triangles in cloth groups (min angle < 5 deg)"),
        ("max_texel_density_outlier_ratio", layout.get("max_texel_density_outlier_ratio"), "share of faces outside 0.5x-2x of the material's median texel density"),
    )
    for key, value, label in checks:
        if key in profile and value is not None and value > profile[key]:
            report["errors"].append(f"{key} exceeded: {label} {value:.6g} > {profile[key]}")
    if "max_sliver_triangles" in profile and (layout.get("trim_sliver_ratio") or 0) > profile["max_sliver_triangles"]:
        report["warnings"].append(f"trim meshes (MD library buttons, zipper parts, thread geometry) carry {layout['trim_sliver_triangles']} sliver "
                                  f"triangles ({layout['trim_sliver_ratio']:.3g} of {layout['trim_triangles']}); replace them with game-ready trim models "
                                  "for close-up use")
    if "min_uv_utilization" in profile and layout.get("min_best_tile_utilization") is not None and layout["min_best_tile_utilization"] < profile["min_uv_utilization"]:
        report["errors"].append(f"min_uv_utilization not met: a material's best UV tile uses {layout['min_best_tile_utilization']:.3f} < {profile['min_uv_utilization']}")
    if layout.get("overlap_unmeasured_materials") and "max_uv_overlap_ratio" in profile:
        report["errors"].append("UV overlap could not be measured within the raster budget for " + ", ".join(layout["overlap_unmeasured_materials"]))


def _zprj(path, profile, report):
    if not zipfile.is_zipfile(path):
        raise ValueError("ZPRJ is not a readable ZIP container; other native encodings are unsupported")
    max_members = int(profile.get("max_archive_members", 10000))
    max_bytes = int(profile.get("max_uncompressed_bytes", 512 * 1024 * 1024))
    ratio = profile.get("max_compression_ratio", 1000)
    with zipfile.ZipFile(path) as archive:
        members = archive.infolist()
        if not members or len(members) > max_members:
            raise ValueError("archive is empty or exceeds member budget")
        total_bytes = sum(member.file_size for member in members)
        if total_bytes > max_bytes:
            raise ValueError("archive uncompressed byte budget exceeded")
        names = set()
        readable_bytes = 0
        nonempty_files = 0
        for member in members:
            clean = member.filename.replace("\\", "/")
            name = PurePosixPath(clean)
            if name.is_absolute() or ".." in name.parts or (name.parts and ":" in name.parts[0]):
                raise ValueError("archive contains an unsafe member path")
            if member.filename in names:
                raise ValueError("archive has duplicate member names")
            names.add(member.filename)
            if member.flag_bits & 1:
                raise ValueError("encrypted archive member is unsupported")
            if stat.S_ISLNK(member.external_attr >> 16):
                raise ValueError("archive symbolic links are unsupported")
            if member.file_size > ratio * max(member.compress_size, 1):
                raise ValueError("archive compression ratio budget exceeded")
            if member.is_dir():
                continue
            nonempty_files += member.file_size > 0
            with archive.open(member) as stream:
                while chunk := stream.read(1024 * 1024):
                    readable_bytes += len(chunk)
                    if readable_bytes > max_bytes:
                        raise ValueError("archive byte budget exceeded while checking CRC")
        if not nonempty_files:
            raise ValueError("archive contains no nonempty project data")
        report["metrics"] = {
            "members": len(members), "nonempty_files": nonempty_files,
            "uncompressed_bytes": total_bytes, "crc_read_bytes": readable_bytes,
            "crc_checked": True, "member_names_sample": sorted(names)[:100],
            "format_verification": "ZIP_container_only",
        }
    report["warnings"].append("ZIP/CRC integrity does not prove native project semantics, editability, linked resources or successful MD reopen")


def validate_artifact(path, profile=None):
    path = Path(path).expanduser().resolve()
    profile = {} if profile is None else profile
    report = {
        "schema_version": SCHEMA_VERSION,
        "validator": "marvelous-local-file-sanity-v1",
        "artifact": {"path": str(path), "format": path.suffix.lower().lstrip(".")},
        "profile": profile, "passed": False, "errors": [], "warnings": [], "metrics": {},
        "claims": {"studio_quality": False, "native_reopen": False,
                   "garment_construction": False, "target_application_import": False},
    }
    try:
        _profile(profile)
        if "preset" in profile:
            profile = {**PRESETS[profile["preset"]], **profile}
            report["effective_profile"] = profile
        if path.suffix.lower() not in {".obj", ".zprj"}:
            raise ValueError("supported artifact formats are .obj and .zprj")
        before = path.stat()
        size = before.st_size
        if not path.is_file() or size <= 0:
            raise ValueError("artifact is not a nonempty regular file")
        if size > profile.get("max_artifact_bytes", DEFAULT_MAX_BYTES):
            raise ValueError("artifact exceeds byte budget")
        report["artifact"].update({"size_bytes": size, "sha256": _sha256(path)})
        if path.suffix.lower() == ".obj":
            _obj(path, profile, report)
        else:
            _zprj(path, profile, report)
        after = path.stat()
        if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
            after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns
        ):
            raise ValueError("artifact changed while being checked; rerun against a stable file")
        report["passed"] = not report["errors"]
    except (OSError, ValueError, UnicodeError, zipfile.BadZipFile, NotImplementedError, OverflowError) as error:
        report["errors"].append(str(error))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        profile = json.loads(args.profile.read_text(encoding="utf-8")) if args.profile else None
        result = validate_artifact(args.path, profile)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    payload = json.dumps(result, indent=2, ensure_ascii=False) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload, encoding="utf-8")
    print(payload, end="")
    raise SystemExit(0 if result["passed"] else 1)


if __name__ == "__main__":
    main()
