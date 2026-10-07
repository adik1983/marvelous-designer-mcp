"""Fixed one-request bridge for Marvelous Designer's embedded Python 3.11.

This module imports only an explicit native-module allowlist and never evaluates
request text. Run through the registered launcher on MD's MainThread. External
unit tests inject contract fakes; they do not prove native host compatibility.
"""
from __future__ import annotations

from array import array
import hashlib
import importlib
import importlib.util
import inspect
import json
import math
import os
from pathlib import Path
from types import SimpleNamespace
import re
import runpy
import shutil
import struct
import sys
import tempfile
import threading
import time
import zipfile
import zlib

ROOT = Path(__file__).resolve().parent.parent
# Single source of truth shared with src/config.ts: bump config/host.json after a live
# re-verification on a new MD build.
HOST_PROFILE = json.loads((ROOT / "config/host.json").read_text())
HOST = {key: HOST_PROFILE[key] for key in ("major", "minor", "patch")}


def _profile_names(profile, key):
    names = profile.get(key, [])
    return frozenset(name for name in names if isinstance(name, str)) if isinstance(names, list) else frozenset()


# Bindings whose native slot in this build is a shared constant no-op stub (config/host.json
# stubbed_api, from a static slot analysis of the MD binaries): refused before any native call.
HOST_STUBBED_API = _profile_names(HOST_PROFILE, "stubbed_api")
OP_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
ARGUMENTS_HASH = re.compile(r"^[0-9a-f]{64}$")
MODULES = ("pattern_api", "fabric_api", "utility_api", "import_api", "export_api", "ApiTypes")
MAX_REQUEST_BYTES = 1024 * 1024
TRACE_LIMIT_BYTES = 2 * 1024 * 1024
# runtime/<this file>: durable count of dispatches that ran a native document mutation. It is part of
# every observation_id, so mutations the observed sections cannot see (3D drape, UV, materials,
# physics, trims) still invalidate guards that other clients hold.
MUTATION_EPOCH_FILE = "mutation-epoch.json"
# MD 2026.1.149 and 2026.1.219 bind GetClothPositions exactly like this: pybind copies the Python list
# into a temporary std::vector, so the caller's list is never filled (live evidence on both builds).
INERT_CLOTH_BINDING = re.compile(r"GetClothPositions\(arg0: [Ll]ist\[float\]\) -> None")
CLOTH_VECTOR_TYPES = ("VectorFloat", "FloatVector", "VectorDouble", "DoubleVector", "FloatList")
CLOTH_UNFILLED_REASON = ("GetClothPositions(List[float]) did not populate its output: pybind copies Python lists, "
                         "returns None and ApiTypes exposes no opaque vector type in MD 2026.1.149 and 2026.1.219")
# Native symbols that crash MD; Dispatcher.api refuses them for every command (core or extension).
HOST_CRASHING_SYMBOLS = {
    "utility_api.GetAvatarOpacityMaps": "MD 2026.1.219 r58919 crashed twice (2026-10-06), reproduced on a fresh scene with the "
                                        "FV2.1 avatar; runtime/trace/native-calls.log named it as the last call",
}
MAX_TEXTURE_BYTES = 256 * 1024 * 1024
# The TypeScript bridge refuses outbox files above 4 MiB; keep a margin.
MAX_RESULT_BYTES = 3 * 1024 * 1024
HASH_CACHE_LIMIT = 4096
# Exceptions whose native progress is exactly known when raised after a mutation.
# Codes raised after native calls that all returned: the progress is exactly known (partial), never unknown.
# export_resources_invalid: the export ran, its files were refused before publication (the scene is unchanged).
KNOWN_PROGRESS_CODES = ("verification_failed", "incomplete", "no_button_style", "host_api_stub", "cancelled", "export_resources_invalid")
TEXTURE_MAPS = {
    "base_color": ("GetBaseTextureMapImageFilePath", "SetBaseTextureMapImageGivenFilePath"),
    "normal": ("GetNormalMapImageFilePath", "SetNormalMapImageGivenFilePath"),
    "displacement": ("GetDisplacementMapImageFilePath", "SetDisplacementMapImageGivenFilePath"),
    "opacity": ("GetOpacityMapImageFilePath", "SetOpacityMapImageGivenFilePath"),
    "roughness": ("GetRoughnessMapImageFilePath", "SetRoughnessMapImageGivenFilePath"),
    "metalness": ("GetMetalnessMapImageFilePath", "SetMetalnessMapImageGivenFilePath"),
}
PROTECTED_ARTIFACT_DIRS = {".git",".agents",".codex",".aws","bridge","src","dist","bin","build","native",
                           "config","capabilities","qa","tests","node_modules","runtime"}


class BridgeError(Exception):
    def __init__(self, code, message, details=None, result=None):
        super().__init__(message)
        # result: exact partial observation returned with a partial status.
        self.code, self.details, self.result = code, details, result


def host_label(host):
    return "%s.%s.%s" % (host.get("major"), host.get("minor"), host.get("patch"))


_BASELINE_ALTERNATIVE = "use internal_line.create (points/offset) or pattern.edit to_internal_line instead"
HOST_STUB_ALTERNATIVES = {
    "AddButtonToPattern": "use button.pairs (place/distribute) instead",
    "AddButtonHoleToPattern": "use button.pairs (place/distribute) instead",
    "TraceBaselineAsInternalShape": _BASELINE_ALTERNATIVE,
    "GetPatternBaselinePoints": _BASELINE_ALTERNATIVE,
    "CutPatternAlongInternalShapes": "no alternative exists in this build",
    "MergeSewnPatterns": "no alternative exists in this build",
    "GetPatternOutlinePoints": "use GetPatternLineInfo (pattern.get line_information) or pattern.json.export instead",
}


def host_stub_message(name):
    """Refusal text for a stubbed binding, naming the working alternative when one is known."""
    alternative = HOST_STUB_ALTERNATIVES.get(name)
    if alternative is None and name.startswith("SetPatternPieceShirring"):
        alternative = "no shirring alternative exists in this build; use pattern.edge.set elastic or fabric shrinkage instead"
    elif alternative is None and ("Grading" in name or "GradeRule" in name):
        alternative = "Marvelous Designer has no grading; grade elsewhere and build one MD project per size"
    return "%s is not implemented in MD %s (constant no-op)%s" % (name, host_label(HOST), "; " + alternative if alternative else "")


def canonical_hash(command):
    return hashlib.sha256(json.dumps(command, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=True, allow_nan=False).encode("utf-8")).hexdigest()


def file_sha256(path):
    digest=hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b""):
            digest.update(chunk)
    return digest.hexdigest()


def _reject_constant(value):
    raise BridgeError("invalid_json", "JSON non-finite numbers are forbidden")


def read_json(path):
    with path.open("r", encoding="utf-8") as stream:
        return json.load(stream, parse_constant=_reject_constant)


def _contained(path, root):
    return path == root or root in path.parents


def _safe_runtime(root, name):
    path = root / "runtime" / name
    resolved = path.resolve()
    if not _contained(resolved, root):
        raise BridgeError("unsafe_path", "Runtime directory escapes the workspace")
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return resolved


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    payload = (json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False) + "\n").encode()
    # The broker watches outbox/: a temp file created there reaches it as a separate FSEvents batch and
    # libuv then holds the rename event back ~50 ms. Results are staged next to it on the same volume.
    staging = path.parent.with_name("outbox-tmp") if path.parent.name == "outbox" else path.parent
    staging.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(prefix=".md-", suffix=".tmp", dir=staging)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def durable_directory(path):
    fd=os.open(path,os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def read_mutation_epoch(root):
    """Current mutation epoch from runtime/mutation-epoch.json.

    A missing, symlinked, oversized or malformed file counts as 0: the epoch only strengthens
    the observation guard and must never make an observation fail."""
    path = Path(root) / "runtime" / MUTATION_EPOCH_FILE
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 4096:
            return 0
        data = read_json(path)
    except (OSError, ValueError, BridgeError):
        return 0
    epoch = data.get("epoch") if isinstance(data, dict) else None
    return epoch if isinstance(epoch, int) and not isinstance(epoch, bool) and epoch >= 0 else 0


def validate_schema(value, schema, field="command"):
    if "const" in schema and value != schema["const"]:
        raise BridgeError("invalid_arguments", field + " has an invalid constant")
    if "enum" in schema and value not in schema["enum"]:
        raise BridgeError("invalid_arguments", field + " is not an allowed value")
    kind = schema.get("type")
    if kind == "object":
        if not isinstance(value, dict):
            raise BridgeError("invalid_arguments", field + " must be an object")
        props = schema.get("properties", {})
        missing = set(schema.get("required", ())) - value.keys()
        extra = value.keys() - props.keys()
        if missing or (extra and schema.get("additionalProperties") is False):
            raise BridgeError("invalid_arguments", field + " contains missing or unknown fields",
                              {"missing": sorted(missing), "unknown": sorted(extra)})
        for key, val in value.items():
            if key in props:
                validate_schema(val, props[key], field + "." + key)
    elif kind == "array":
        if not isinstance(value, list):
            raise BridgeError("invalid_arguments", field + " must be an array")
        if not schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", 100000):
            raise BridgeError("invalid_arguments", field + " has invalid length")
        for i, item in enumerate(value):
            validate_schema(item, schema["items"], field + "[" + str(i) + "]")
        if schema.get("uniqueItems") and len({canonical_hash(item) for item in value}) != len(value):
            raise BridgeError("invalid_arguments", field + " must contain unique items")
    elif kind == "string":
        if not isinstance(value, str) or "\x00" in value:
            raise BridgeError("invalid_arguments", field + " must be a string without NUL")
        if not schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", 100000):
            raise BridgeError("invalid_arguments", field + " has invalid length")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            raise BridgeError("invalid_arguments", field + " does not match the required pattern")
    elif kind in ("number", "integer"):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise BridgeError("invalid_arguments", field + " must be a finite number")
        if kind == "integer" and int(value) != value:
            raise BridgeError("invalid_arguments", field + " must be an integer")
        if not schema.get("minimum", -math.inf) <= value <= schema.get("maximum", math.inf):
            raise BridgeError("invalid_arguments", field + " is outside the allowed range")
    elif kind == "boolean" and not isinstance(value, bool):
        raise BridgeError("invalid_arguments", field + " must be a boolean")


def _native_json(value):
    if isinstance(value, str):
        try:
            return json.loads(value, parse_constant=_reject_constant)
        except (ValueError, BridgeError):
            return {"raw": value}
    return value


def _stable_native(value):
    """Exclude runtime-local material IDs and preview filenames from roundtrips.

    Native UUIDs and all functional properties remain. Preview images and numeric
    object IDs are not stable content identities across a native project reload.
    """
    if isinstance(value,dict):
        return {key:_stable_native(item) for key,item in value.items() if key not in ("id","thumbnail")}
    if isinstance(value,list):
        return [_stable_native(item) for item in value]
    return value


def _jsonable(value, notes):
    """Convert native returns to strict JSON values without silently losing types."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if math.isfinite(value):
            return value
        notes["non_finite_numbers_replaced_with_null"] = notes.get("non_finite_numbers_replaced_with_null", 0) + 1
        return None
    if isinstance(value, dict):
        return {str(key): _jsonable(item, notes) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item, notes) for item in value]
    notes["non_json_values_replaced_with_repr"] = notes.get("non_json_values_replaced_with_repr", 0) + 1
    return repr(value)[:1000]


def _truncate(value, max_items, max_chars, out, path):
    if isinstance(value, dict):
        return {key: _truncate(item, max_items, max_chars, out, path + "." + key) for key, item in value.items()}
    if isinstance(value, list):
        items = [_truncate(item, max_items, max_chars, out, path + "[]") for item in value[:max_items]]
        if len(value) > max_items and len(out) < 10000:
            out.append({"path": path, "total": len(value), "returned": len(items)})
        return items
    if isinstance(value, str) and len(value) > max_chars:
        if len(out) < 10000:
            out.append({"path": path, "total_chars": len(value), "returned_chars": max_chars})
        return value[:max_chars]
    return value


def _json_size(value):
    return len(json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False))


def cap_response(response, limit=MAX_RESULT_BYTES):
    """Bound outbox/journal size; truncation is explicit, never silent."""
    notes = {}
    value = _jsonable(response, notes)
    if notes:
        value["serialization_notes"] = notes
    size = _json_size(value)
    if size <= limit:
        return value
    for max_items, max_chars in ((1000, 262144), (200, 65536), (50, 16384), (10, 4096), (2, 1024), (0, 256)):
        fields = []
        candidate = _truncate(value, max_items, max_chars, fields, "$")
        candidate["truncated"] = True
        candidate["truncation"] = {"limit_bytes": limit, "original_bytes": size, "max_list_items": max_items,
                                   "max_string_chars": max_chars, "field_count": len(fields), "fields": fields[:100]}
        if _json_size(candidate) <= limit:
            return candidate
    minimal = {key: value[key] for key in ("schema_version", "operation_id", "arguments_hash", "status", "error",
                                           "verification", "completed_at") if key in value}
    for key in ("before", "after"):
        if isinstance(value.get(key), dict):
            minimal[key] = {name: value[key][name] for name in ("document_id", "observation_id") if name in value[key]}
    minimal["truncated"] = True
    minimal["truncation"] = {"limit_bytes": limit, "original_bytes": size, "dropped": ["result", "before/after details"]}
    if _json_size(minimal) > limit:
        minimal.pop("error", None)
        minimal.pop("verification", None)
    return minimal


def write_envelope_failure(root, request, code, message):
    """Attribute an envelope rejection to its job outbox when identity is safe.

    Nothing native ran. Existing journals/results are never overwritten, so a
    rejected replay cannot mask an earlier real outcome.
    """
    if not isinstance(request, dict):
        return None
    operation_id, arguments_hash = request.get("operation_id"), request.get("arguments_hash")
    if not isinstance(operation_id, str) or not OP_ID.fullmatch(operation_id):
        return None
    if not isinstance(arguments_hash, str) or not ARGUMENTS_HASH.fullmatch(arguments_hash):
        return None
    root = Path(root).resolve()
    outbox = _safe_runtime(root, "outbox")
    target = outbox / (operation_id + ".json")
    journal = _safe_runtime(root, "dispatcher-journal") / (operation_id + ".json")
    if target.exists() or target.is_symlink() or journal.exists() or journal.is_symlink():
        return None
    failure = {"schema_version": "1", "operation_id": operation_id, "arguments_hash": arguments_hash,
               "status": "failed", "error": {"code": code, "message": message,
                                             "details": {"native_execution": "none", "stage": "envelope"}},
               "verification": {"level": "not_verified", "checks": []}, "completed_at": time.time()}
    atomic_json(target, failure)
    return failure


def png_info(path):
    """Return PNG width/height from the IHDR chunk, or None when not a PNG."""
    with Path(path).open("rb") as stream:
        header = stream.read(33)
    if len(header) < 33 or header[:8] != b"\x89PNG\r\n\x1a\n" or header[12:16] != b"IHDR":
        return None
    width, height = struct.unpack(">II", header[16:24])
    if not (0 < width <= 65535 and 0 < height <= 65535):
        return None
    return {"width": width, "height": height, "bit_depth": header[24], "color_type": header[25]}


def file_magic(path, fmt):
    """Classify an exported scene file by content, not by its extension."""
    with Path(path).open("rb") as stream:
        head = stream.read(4096)
    if fmt == "fbx":
        if head.startswith(b"Kaydara FBX Binary  \x00"):
            version = struct.unpack_from("<I", head, 23)[0] if len(head) >= 27 else None
            return {"format": "fbx", "encoding": "binary", "magic": "Kaydara FBX Binary", "fbx_version": version}
        text = head.decode("utf-8", "replace")
        if text.lstrip().startswith(";") and "FBX" in text[:1024]:
            return {"format": "fbx", "encoding": "ascii", "magic": "; FBX"}
        return None
    if fmt == "alembic":
        if head.startswith(b"Ogawa"):
            return {"format": "alembic", "backend": "ogawa", "magic": "Ogawa"}
        if head.startswith(b"\x89HDF\r\n\x1a\n"):
            return {"format": "alembic", "backend": "hdf5", "magic": "HDF5"}
        return None
    if fmt == "usd":
        if head.startswith(b"PXR-USDC"):
            return {"format": "usd", "encoding": "usdc", "magic": "PXR-USDC"}
        if head.startswith(b"#usda"):
            return {"format": "usd", "encoding": "usda", "magic": "#usda"}
        if head.startswith(b"PK\x03\x04"):
            return {"format": "usd", "encoding": "usdz", "magic": "PK zip"}
        return None
    raise BridgeError("internal_error", "Unknown export format classifier")


def usda_stage_metadata(path, limit=1024 * 1024):
    """Read only the leading stage metadata block of an ASCII USD layer."""
    with Path(path).open("rb") as stream:
        text = stream.read(limit).decode("utf-8", "replace")
    result = {}
    up = re.search(r'\bupAxis\s*=\s*"([A-Za-z])"', text)
    meters = re.search(r"\bmetersPerUnit\s*=\s*([-+0-9.eE]+)", text)
    if up:
        result["up_axis"] = up.group(1).upper()
    if meters:
        try:
            result["meters_per_unit"] = float(meters.group(1))
        except ValueError:
            pass
    return result


FBX_SCALAR = {b"Y": ("<h", 2), b"C": ("<?", 1), b"I": ("<i", 4), b"F": ("<f", 4), b"D": ("<d", 8), b"L": ("<q", 8)}
FBX_ARRAY = {b"f": ("f", 4), b"d": ("d", 8), b"l": ("q", 8), b"i": ("i", 4), b"b": ("b", 1)}
MAX_FBX_PARSE_BYTES = 512 * 1024 * 1024


def _fbx_properties(data, offset, count, end):
    values = []
    for _ in range(count):
        if offset >= end:
            raise ValueError("FBX property list overruns its record")
        code = data[offset:offset + 1]
        offset += 1
        if code in FBX_SCALAR:
            fmt, size = FBX_SCALAR[code]
            values.append(struct.unpack_from(fmt, data, offset)[0])
            offset += size
        elif code in FBX_ARRAY:
            length, encoding, compressed = struct.unpack_from("<III", data, offset)
            offset += 12
            raw = data[offset:offset + compressed]
            offset += compressed
            typecode, size = FBX_ARRAY[code]
            if length * size > MAX_FBX_PARSE_BYTES:
                raise ValueError("FBX array exceeds the parse bound")
            if encoding == 1:
                raw = zlib.decompress(raw, bufsize=max(1, length * size))
            elif encoding != 0:
                raise ValueError("Unknown FBX array encoding")
            if len(raw) != length * size:
                raise ValueError("FBX array length mismatch")
            items = array(typecode)
            items.frombytes(raw)
            if sys.byteorder != "little":
                items.byteswap()
            values.append(items)
        elif code in (b"S", b"R"):
            length = struct.unpack_from("<I", data, offset)[0]
            offset += 4
            values.append(bytes(data[offset:offset + length]))
            offset += length
        else:
            raise ValueError("Unknown FBX property type")
    return values


def fbx_binary_summary(path):
    """Minimal bounded binary FBX scan: geometry counts, bounds and global units.

    Reads only node records; it does not evaluate transforms, deformers or
    animation. Vertex bounds are raw geometry coordinates in file units.
    """
    size = Path(path).stat().st_size
    if size > MAX_FBX_PARSE_BYTES:
        return {"parsed": False, "reason": "file exceeds the 512 MiB parse bound"}
    data = memoryview(Path(path).read_bytes())
    if bytes(data[:21]) != b"Kaydara FBX Binary  \x00":
        return {"parsed": False, "reason": "not a binary FBX"}
    version = struct.unpack_from("<I", data, 23)[0]
    wide = version >= 7500
    summary = {"parsed": True, "fbx_version": version, "geometry_nodes": 0, "vertex_count": 0,
               "polygon_count": 0, "polygon_vertex_index_count": 0, "bounds_file_units": None, "global_settings": {}}
    lows, highs = [math.inf] * 3, [-math.inf] * 3

    def visit(offset, end, depth, parents):
        while offset < end:
            if wide:
                end_offset, count, length = struct.unpack_from("<QQQ", data, offset)
                offset += 24
            else:
                end_offset, count, length = struct.unpack_from("<III", data, offset)
                offset += 12
            name_length = data[offset]
            offset += 1
            if end_offset == 0:
                return
            if end_offset > end or end_offset <= offset or depth > 64:
                raise ValueError("FBX node record is out of bounds")
            name = bytes(data[offset:offset + name_length]).decode("ascii", "replace")
            offset += name_length
            properties_end = offset + length
            if name == "Geometry" and parents[-1:] == ["Objects"]:
                summary["geometry_nodes"] += 1
            if name in ("Vertices", "PolygonVertexIndex") and parents[-1:] == ["Geometry"]:
                values = _fbx_properties(data, offset, count, properties_end)
                items = values[0] if values and isinstance(values[0], array) else None
                if items is None:
                    raise ValueError("FBX geometry array is missing")
                if name == "Vertices":
                    if len(items) % 3:
                        raise ValueError("FBX vertex array is not XYZ triples")
                    summary["vertex_count"] += len(items) // 3
                    for axis in range(3):
                        column = items[axis::3]
                        if column:
                            lows[axis] = min(lows[axis], min(column))
                            highs[axis] = max(highs[axis], max(column))
                else:
                    summary["polygon_vertex_index_count"] += len(items)
                    summary["polygon_count"] += sum(1 for item in items if item < 0)
            elif name == "P" and parents[-2:] == ["GlobalSettings", "Properties70"]:
                values = _fbx_properties(data, offset, count, properties_end)
                if values and isinstance(values[0], bytes):
                    key = values[0].decode("utf-8", "replace")
                    if key in ("UnitScaleFactor", "OriginalUnitScaleFactor", "UpAxis", "UpAxisSign", "FrontAxis", "CoordAxis") and len(values) >= 5:
                        summary["global_settings"][key] = values[4] if not isinstance(values[4], (bytes, array)) else None
            offset = properties_end
            if offset < end_offset:
                visit(offset, end_offset, depth + 1, parents + [name])
            offset = end_offset

    try:
        visit(27, len(data), 0, [])
    except (ValueError, struct.error, zlib.error, IndexError) as exc:
        return {"parsed": False, "reason": "FBX binary parse failed: " + str(exc)[:200]}
    if summary["vertex_count"]:
        summary["bounds_file_units"] = {axis: [lows[i], highs[i]] for i, axis in enumerate(("x", "y", "z"))}
    return summary


def obj_vertices(path, max_vertices=2000000):
    """Read OBJ 'v' records into a flat float array (bounded)."""
    values = array("d")
    with Path(path).open("r", encoding="utf-8", errors="strict") as stream:
        for line in stream:
            if line.startswith("v "):
                fields = line.split()
                if len(fields) < 4:
                    raise ValueError("OBJ vertex record has fewer than three coordinates")
                xyz = [float(item) for item in fields[1:4]]
                if not all(math.isfinite(item) for item in xyz):
                    raise ValueError("OBJ vertex is not finite")
                values.extend(xyz)
                if len(values) > max_vertices * 3:
                    raise ValueError("OBJ probe exceeds the vertex bound")
    return values


# SetCamViewPoint indices (CLO SDK docstring; community-measured on MD 2026.0).
CAMERA_VIEWS = {"bottom": 0, "three_quarter_right": 1, "front": 2, "three_quarter_left": 3, "right": 4,
                "top": 5, "left": 6, "back": 8, "zoom_extents": 9}
SIM_QUALITY = {"normal": 0, "animation": 1, "fitting": 2, "gpu_fast": 3}
SIM_QUALITY_NAMES = {value: key for key, value in SIM_QUALITY.items()}
SIM_MODE = {"cpu": 0, "gpu": 1}
SIM_MODE_NAMES = {value: key for key, value in SIM_MODE.items()}
# (field, native setter, conversion) in application order after an optional quality preset.
SIM_SETTINGS = (("time_step_s", "SetSimulationTimeStep", "float"),
                ("number_of_simulation", "SetSimulationNumberOfSimulation", "int"),
                ("cg_finish_condition", "SetSimulationCGFinishCondition", {"iteration": 0, "residual": 1}),
                ("cg_iteration_count", "SetSimulationCGIterationCount", "int"),
                ("cg_residual", "SetSimulationCGResidual", "float"),
                ("self_collision_iteration_count", "SetSimulationSelfCollisionIterationCount", "int"),
                ("self_collision_avoidance_stiffness", "SetSimulationSelfCollisionAvoidanceStiffness", "float"),
                ("layer_based_collision", "SetSimulationLayerBasedCollisionDetection", "bool"),
                ("nonlinear", "SetSimulationNonlinearSimulation", "bool"),
                ("gravity_mm_s2", "SetSimulationGravity", "float"),
                ("air_damping", "SetSimulationAirDamping", "float"),
                ("ground_collision", "SetSimulationGroundCollision", "bool"),
                ("ground_height_mm", "SetSimulationGroundHeight", "float"),
                ("cpu_count", "SetSimulationNumberOfCPUInUse", "int"))
WELD_NATIVE = {"unwelded": "FULLY_UNWELDED", "welded": "FULLY_WELDED", "fully_unwelded": "FULLY_UNWELDED",
               "default_welded": "DEFAULT_WELDED", "fully_welded": "FULLY_WELDED", "selected_welded": "SELECTED_WELDED"}
BAKE_MAPS = (("diffuse", "bUnifiedDiffuseMap"), ("normal", "bUnifiedNormalMap"), ("metalness", "bUnifiedMetalnessMap"),
             ("roughness", "bUnifiedRoughnessMap"), ("opacity", "bUnifiedOpacityMap"), ("displacement", "bUnifiedDisplacementMap"))
BAKE_MAP_DEFAULTS = {"diffuse": True, "normal": True, "metalness": False, "roughness": False, "opacity": False, "displacement": False}
# MD works in millimetres. Its FBX writer always declares UnitScaleFactor 1 (= centimetres), so
# scale 0.1 writes centimetre values that match the declaration (live MD 2026.1.219: scale 1 imported
# 10x too large in Blender, scale 0.1 at true size).
# Alembic carries no unit metadata: scale 0.001 writes metres (Blender, Houdini, USD convention; live MD 2026.1.219
# scale 1 imported 1000x too large in Blender), 0.1 writes centimetres (Maya, Unreal).
DEFAULT_EXPORT_SCALE = {"fbx": 0.1, "alembic": 0.001}
BAKE_ONLY_FIELDS = ("texture_size", "bake_maps", "bake_margin_native", "bake_margin_relative", "bake_fill_seam_size_native")
EXPORT_EXTENSIONS = {"fbx": (".fbx",), "alembic": (".abc",), "usd": (".usd", ".usda", ".usdc")}
EXPORT_NATIVE = {"fbx": "ExportFBX", "alembic": "ExportAlembic", "usd": "ExportUSD"}
# MD's per-user working folder; exports may reference recoloured textures it writes there (see export_resources.py).
HOST_TEMP_ROOT = Path.home() / "Library" / "Application Support" / "CLO Virtual Fashion"
# Optional ImportExportOption flags (request field -> native field, formats), offered only where a live A/B export on
# MD 2026.1.219 changed the written files (probe 2026-10-07): camera (FBX: 1 -> 12 camera
# entries), inner shapes (OBJ: extra groups and curve entities), metadata (OBJ: <name>_meta_data.xml), opacity map
# (OBJ: map_d), combined diffuse colour (OBJ: recoloured textures, FBX: re-baked texture set). Without a measurable
# effect and therefore not offered: patternList, translationValue*, bExportLight, bSaveColorWays(SingleFile),
# bAvatarUnifiedUVCoordinates, USD strand/scene-prop fields, camera/inner shapes/metadata in FBX/USD/Alembic.
EXPORT_EXTRA_FLAGS = {"include_camera": ("bCreateCamera", ("fbx",)), "include_inner_shapes": ("bIncludeInnerShape", ("obj",)),
                      "metadata": ("bMetaData", ("obj",)), "opacity_map": ("bOpacityMap", ("obj",)),
                      "diffuse_color_combined": ("bDiffuseColorCombined", ("obj", "fbx"))}
TEXTURE_MAP_TARGETS = {"base_color": "TEXTURE_MAP_BASE_COLOR", "normal": "TEXTURE_MAP_NORMAL", "opacity": "TEXTURE_MAP_OPACITY",
                       "roughness": "TEXTURE_MAP_ROUGHNESS", "metalness": "TEXTURE_MAP_METALNESS", "displacement": "TEXTURE_MAP_DISPLACEMENT"}
TRANSFORM_FIELDS = (("angle_deg", "angle", "angle"), ("width_mm", "widthMm", "float"), ("width_pct", "widthPercent", "float"),
                    ("height_mm", "heightMm", "float"), ("height_pct", "heightPercent", "float"),
                    ("aspect_ratio_fixed", "aspectRatioFixed", "bool"), ("pos_x_mm", "posX", "float"), ("pos_y_mm", "posY", "float"))
MATERIAL_FACES = {"front": 0, "back": 1, "side": 2}
MATERIAL_COMPONENTS = {"front": "COMPONENT_FRONT", "back": "COMPONENT_BACK", "side": "COMPONENT_SIDE"}
ROUGHNESS_TYPES = {"intensity": 0, "map": 1}
TEXTURE_MAPPING = {"repeat": 0, "unified": 1}
# Community-measured default reported when solidify strength was never set.
SOLIDIFY_UNSET_SENTINEL = 534070.75
POINT_KINDS = {"corner": 0, "spline": 2}
# (field, native setter, readback kind) in application order; lock is last.
PHYSICS_FIELDS = (("layer", "SetPatternLayer", "int"),
                  ("additional_collision_thickness_mm", "SetAddlThicknessCollision", "float"),
                  ("shrinkage_width_pct", "SetWidthShrinkagePercentage", "float"),
                  ("shrinkage_height_pct", "SetHeightShrinkagePercentage", "float"),
                  ("grain_direction_deg", "SetPatternPieceGrainDirection", "angle"),
                  ("mesh_type", "SetMeshType", "str"),
                  ("particle_distance_mm", "SetParticleDistanceOfPattern", "float"),
                  ("solidify", "SetPatternPieceSolidify", "bool"),
                  ("solidify_strengthen", "SetPatternPieceSolidifyStrengthen", "float"),
                  ("strengthen", "SetPatternStrengthen", "bool"),
                  ("freeze", "SetPatternFreeze", "bool"),
                  ("hide_3d", "SetPatternHide3D", "bool"),
                  ("lock", "SetPatternLock", "bool"))
PHYSICS_WRITE_ONLY = ("strengthen", "freeze", "hide_3d", "lock")
# Readable per-pattern physics that a pattern-JSON round trip restores (the JSON does not carry them).
ROUNDTRIP_RESTORED_PHYSICS = ("layer", "additional_collision_thickness_mm", "shrinkage_width_pct", "shrinkage_height_pct",
                              "particle_distance_mm", "solidify", "solidify_strengthen")
# Pattern-JSON InternalLineList ShapeType of a pattern's own base line (live MD 2026.1.219: CreatePatternWithPoints
# yields one "Base Line" child, exported as one closed ShapeType-2 entry with the outline's points).
JSON_BASE_LINE_SHAPE_TYPE = 2
# GetPatternUVSpace bbox units per UV tile (live: tile (1, 0) starts at x = 1000, tile (0, 0) spans 0..1000).
UV_TILE_UNITS = 1000.0
IMPORT_OBJECT_TYPES = {"avatar": 0, "collision": 0, "trim": 1, "garment": 2}
# Edge construction setters (no native getters in MD 2026.1.149). _lineIndex -1
# means every outline line; it is only sent for an explicit all_lines=true.
EDGE_ALL_LINES = -1
EDGE_FEATURES = {
    "elastic": ("SetPatternPieceElastic", (("strength", "SetPatternPieceElasticStrength", float),
                                           ("strength_ratio", "SetPatternPieceElasticStrengthRatio", int),
                                           ("total_length_mm", "SetPatternPieceElasticTotalLength", float),
                                           ("segment_length_mm", "SetPatternPieceElasticSegmentLength", float))),
    "shirring": ("SetPatternPieceShirring", (("height_mm", "SetPatternPieceShirringHeight", float),
                                             ("interval_mm", "SetPatternPieceShirringInterval", float),
                                             ("extend", "SetPatternPieceShirringExtend", bool))),
    # The width setter name is a typo in MD itself and must be used verbatim.
    "seam_taping": ("SetPatternPieceSeamtaping", (("width_mm", "SetPatternPieceSametapingWidth", float),)),
}
EDGE_JSON_KEYS = re.compile(r"(?i)elastic|shirr|tap(e|ing)")
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff")
GRAPHIC_FACES = {"front": 0, "back": 1, "both": 2}
# GraphicRemoveMode integer values (CLO option-type docs); passed as plain ints so
# the 4-argument RemoveGraphicStyle overload is selected by arity and type.
GRAPHIC_REMOVE_MODES = {"browser_only": 0, "pattern_only": 1, "pattern_and_browser": 2}
ZIPPER_FUNCTION_TYPES = {"one_way": 0, "two_way_bottom_to_bottom": 1, "two_way_head_to_head": 2}
ZIPPER_ASSET_TYPES = {"custom": 0, "plastic_01": 1, "plastic_02": 2, "metal": 3, "nylon": 4, "reverse_nylon": 5, "invisible": 6}
ZIPPER_TEETH_TYPES = {"texture": 0, "obj": 1}
# object type -> (ZipperObjectType member, output extension, number of OBJ inputs)
ZIPPER_OBJECT_TYPES = {"slider": ("ZIPPER_OBJECT_SLIDER", ".zsl", 1), "puller": ("ZIPPER_OBJECT_PULLER", ".zpu", 1),
                       "slider_puller": ("ZIPPER_OBJECT_SLIDER_PULLER", ".zss", 1), "teeth": ("ZIPPER_OBJECT_TEETH", ".zth", 1),
                       "top_stopper": ("ZIPPER_OBJECT_TOP_STOPPER", ".zst", 2),
                       "bottom_open_stopper": ("ZIPPER_OBJECT_BOTTOM_OPEN_STOPPER", ".zst", 2),
                       "bottom_closed_stopper": ("ZIPPER_OBJECT_BOTTOM_CLOSED_STOPPER", ".zst", 1)}
ZIPPER_SCALE_UNITS = {"mm": "ZIPPER_SCALE_MM", "cm": "ZIPPER_SCALE_CM", "inch": "ZIPPER_SCALE_INCH", "feet": "ZIPPER_SCALE_FEET",
                      "m": "ZIPPER_SCALE_M", "auto": "ZIPPER_SCALE_AUTO"}
ZIPPER_PART_FILES = (("slider_file", "SetZipperSliderStyle", (".zsd", ".zsl", ".zss")),
                     ("puller_file", "SetZipperPullerStyle", (".zpl", ".zpu")),
                     ("top_stopper_file", "SetZipperTopStopperStyle", (".zsp", ".zst")),
                     ("bottom_stopper_file", "SetZipperBottomStopperStyle", (".zsp", ".zst")))
ZIPPER_GETTERS = (("name", "GetZipperStyleName", "str"), ("function_type", "GetZipperStyleFunctionType", "int"),
                  ("asset_type", "GetZipperStyleAssetType", "int"), ("teeth_type", "GetZipperStyleTeethType", "int"),
                  ("teeth_width_mm", "GetZipperStyleTeethWidth", "float"), ("weight_g", "GetZipperStyleWeight", "float"),
                  ("tape_thickness_mm", "GetZipperStyleTapeThickness", "float"))
# Read-only bundled MD preset used only when a scene has no button head style.
BUTTON_PRESET = "Button/Basic_Button.btn"
MD_APP_BUNDLES = (Path("/Applications/MarvelousDesigner.app"),)
BUTTON_FAILURE_CAUSES = ["the pattern is not found or is 'curved' (CLO docs; exact meaning unverified)",
                         "no default button head / buttonhole style exists in the scene",
                         "the position (pseudo-bounding-box frame, mm, Y down, item center) does not land on the pattern"]
# Pre-validation for outline edits: an invalid outline makes MD raise a modal
# "Pattern Boundary is intersected while meshing" dialog that blocks the main thread.
OUTLINE_MIN_ANGLE_DEG = 5.0
OUTLINE_MIN_CLEARANCE_MM = 1.0
STANDARD_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def _orient(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _segments_touch(a, b, c, d):
    values = (_orient(a, b, c), _orient(a, b, d), _orient(c, d, a), _orient(c, d, b))
    if values[0] * values[1] < 0 and values[2] * values[3] < 0:
        return True
    for value, p, u, v in ((values[0], c, a, b), (values[1], d, a, b), (values[2], a, c, d), (values[3], b, c, d)):
        if abs(value) < 1e-8 and min(u[0], v[0]) <= p[0] <= max(u[0], v[0]) and min(u[1], v[1]) <= p[1] <= max(u[1], v[1]):
            return True
    return False


def signed_area(points):
    n = len(points)
    return sum(points[i][0] * points[(i + 1) % n][1] - points[(i + 1) % n][0] * points[i][1] for i in range(n)) / 2


def polygon_centroid(points):
    area = signed_area(points)
    if abs(area) < 1e-9:
        return None
    n = len(points)
    cx = cy = 0.0
    for i in range(n):
        x0, y0 = points[i]
        x1, y1 = points[(i + 1) % n]
        cross = x0 * y1 - x1 * y0
        cx += (x0 + x1) * cross
        cy += (y0 + y1) * cross
    return (cx / (6 * area), cy / (6 * area))


def distance_point_segment(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = dx * dx + dy * dy
    t = 0.0 if length == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length))
    return math.dist(p, (a[0] + t * dx, a[1] + t * dy))


def point_in_polygon(p, points):
    inside = False
    n = len(points)
    for i in range(n):
        a, b = points[i], points[(i + 1) % n]
        if (a[1] > p[1]) != (b[1] > p[1]) and p[0] < (b[0] - a[0]) * (p[1] - a[1]) / (b[1] - a[1]) + a[0]:
            inside = not inside
    return inside


def boundary_distance(p, points):
    n = len(points)
    return min(distance_point_segment(p, points[i], points[(i + 1) % n]) for i in range(n))


def corner_angle(prev, point, nxt):
    """Unsigned angle in degrees between the two edges meeting at point."""
    a = (prev[0] - point[0], prev[1] - point[1])
    b = (nxt[0] - point[0], nxt[1] - point[1])
    la, lb = math.hypot(*a), math.hypot(*b)
    if la == 0 or lb == 0:
        return 0.0
    cosine = max(-1.0, min(1.0, (a[0] * b[0] + a[1] * b[1]) / (la * lb)))
    return math.degrees(math.acos(cosine))


def outline_problems(points, min_edge=0.1, min_area=1.0):
    """Non-raising closed-outline validation (same rules as pattern.create)."""
    n = len(points)
    problems = []
    if n < 3:
        return ["an outline needs at least three points"]
    if len(set(points)) != n:
        problems.append("outline points must be distinct")
    if abs(signed_area(points)) < min_area:
        problems.append("outline area is below " + str(min_area) + " mm2 (degenerate)")
    for i in range(n):
        a, b, c = points[i], points[(i + 1) % n], points[(i + 2) % n]
        if math.dist(a, b) < min_edge:
            problems.append("edge " + str(i) + " is shorter than " + str(min_edge) + " mm")
        if abs(_orient(a, b, c)) < 1e-8 and (b[0] - a[0]) * (c[0] - b[0]) + (b[1] - a[1]) * (c[1] - b[1]) < 0:
            problems.append("edges " + str(i) + " and " + str((i + 1) % n) + " overlap (fold back)")
        for j in range(i + 1, n):
            if j == i + 1 or (i == 0 and j == n - 1):
                continue
            if _segments_touch(points[i], points[(i + 1) % n], points[j], points[(j + 1) % n]):
                problems.append("edges " + str(i) + " and " + str(j) + " cross or touch (self-intersection)")
    return problems


def polyline_problems(points, closed, min_edge=0.1):
    """Self-intersection checks for an internal shape polyline."""
    n = len(points)
    segments = [(points[i], points[i + 1]) for i in range(n - 1)] + ([(points[-1], points[0])] if closed else [])
    problems = [("segment " + str(i) + " is shorter than " + str(min_edge) + " mm") for i, (a, b) in enumerate(segments) if math.dist(a, b) < min_edge]
    count = len(segments)
    for i in range(count):
        for j in range(i + 1, count):
            if j == i + 1 or (closed and i == 0 and j == count - 1):
                continue
            if _segments_touch(segments[i][0], segments[i][1], segments[j][0], segments[j][1]):
                problems.append("segments " + str(i) + " and " + str(j) + " cross or touch")
    return problems


def _without_index_keys(value):
    """Drop pattern-index fields so geometry fingerprints survive index shifts."""
    if isinstance(value, dict):
        return {key: _without_index_keys(item) for key, item in value.items()
                if re.sub(r"[^a-z0-9]", "", str(key).lower()) not in ("patternindex", "uuid", "id")}
    if isinstance(value, list):
        return [_without_index_keys(item) for item in value]
    return value


_NUMERIC = re.compile(r"^-?\d+(\.\d+)?([eE][-+]?\d+)?$")


GEOMETRY_SIGNATURE_VERSION = 2


def _geometry_signature_value_v1(value):
    """Signature of snapshots saved before GEOMETRY_SIGNATURE_VERSION 2 (child shape order sensitive)."""
    if isinstance(value, dict):
        kept = {}
        for key, item in value.items():
            norm = re.sub(r"[^a-z0-9]", "", str(key).lower())
            if norm in ("patternindex", "uuid", "id", "thumbnail") or (len(norm) > 2 and (norm.endswith("id") or norm.endswith("uuid"))
                                                                      and norm not in ("valid", "isvalid", "grid", "solid", "void")):
                continue
            kept[key] = _geometry_signature_value_v1(item)
        return kept
    if isinstance(value, list):
        return [_geometry_signature_value_v1(item) for item in value]
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return round(float(value), 2) if math.isfinite(value) else None
    if isinstance(value, str) and _NUMERIC.match(value.strip()):
        return round(float(value), 2)
    return value


def _geometry_signature_value(value):
    """Reload-stable 2D geometry: ids/uuids/pattern indices dropped, numbers rounded to 0.01.

    Live (MD 2026.1.149) the raw GetPatternInputInformation/GetPatternLineInfo JSON
    changed across a ZPRJ save/reload although the pattern geometry did not.
    """
    if isinstance(value, dict):
        kept = {}
        for key, item in value.items():
            norm = re.sub(r"[^a-z0-9]", "", str(key).lower())
            # Live MD 2026.1.219: a ZPRJ reload reorders a pattern's child shapes (base line and inner
            # shapes swap) and renumbers "Shape index"; the geometry itself is unchanged.
            if norm in ("patternindex", "uuid", "id", "thumbnail", "shapeindex") or (len(norm) > 2 and (norm.endswith("id") or norm.endswith("uuid"))
                                                                      and norm not in ("valid", "isvalid", "grid", "solid", "void")):
                continue
            kept[key] = _geometry_signature_value(item)
        return kept
    if isinstance(value, list):
        items = [_geometry_signature_value(item) for item in value]
        if any(isinstance(item, dict) and any(re.sub(r"[^a-z0-9]", "", str(k).lower()) == "shapetype" for k in item) for item in items):
            items.sort(key=lambda item: json.dumps(item, sort_keys=True))
        return items
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return round(float(value), 2) if math.isfinite(value) else None
    if isinstance(value, str) and _NUMERIC.match(value.strip()):
        return round(float(value), 2)
    return value


def parse_style_entries(raw):
    """Normalize a native style-list return (JSON list/map or 'n:name' text)."""
    data = _native_json(raw) if isinstance(raw, str) else raw
    if isinstance(data, dict) and set(data) == {"raw"} and isinstance(data["raw"], str):
        text, rows = data["raw"], []
        for line in text.splitlines():
            match = re.match(r"\s*(\d+)\s*[:.)\-]\s*(\S.*?)\s*$", line)
            if match:
                rows.append({"index": int(match.group(1)), "name": match.group(2)})
        return rows if rows or not text.strip() else None
    if isinstance(data, dict):
        lists = [value for value in data.values() if isinstance(value, list)]
        if len(lists) == 1:
            data = lists[0]
        elif not lists:
            if data and all(re.fullmatch(r"\d+", str(key)) for key in data):
                return [{"index": int(key), "name": value if isinstance(value, str) else None, "native": value} for key, value in data.items()]
            return [] if not data else None
        else:
            return None
    if not isinstance(data, (list, tuple)):
        return None
    rows = []
    for position, entry in enumerate(data):
        if isinstance(entry, str):
            rows.append({"index": position, "name": entry})
            continue
        index, name = Dispatcher.map_field(entry, ("index",)), Dispatcher.map_field(entry, ("name",))
        try:
            index = int(str(index))
        except (TypeError, ValueError):
            index = None
        rows.append({"index": index, "name": name, "native": entry})
    return rows


def _short(value, limit=400):
    text = json.dumps(value, sort_keys=True, default=repr)
    return value if len(text) <= limit else text[:limit] + "...(truncated)"


def max_displacement(before, after):
    """Largest Euclidean move between equally ordered XYZ arrays, or None."""
    if before is None or after is None or len(before) != len(after) or not before:
        return None
    best = 0.0
    for i in range(0, len(before), 3):
        dx, dy, dz = after[i] - before[i], after[i + 1] - before[i + 1], after[i + 2] - before[i + 2]
        distance = dx * dx + dy * dy + dz * dz
        if distance > best:
            best = distance
    return math.sqrt(best)


# Extension command modules (bridge/ext/*.py, files starting with "_" are skipped). Each defines
# `class Commands` (a mixin that uses the Dispatcher helpers) and `HANDLERS = {kind: method_name}`;
# its manifest fragment bridge/ext/<name>.commands.json is merged into bridge/commands.json by
# scripts/build_manifest.py. Module-level helpers of this file reach an extension as `core`.
# Extensions load fresh with every dispatcher load: touch bridge/dispatcher.py after editing one so
# the persistent bridge (which reloads on this file's mtime) picks it up.
def _load_extensions():
    mixins, handlers = [], {}
    core = SimpleNamespace(**{key: value for key, value in globals().items() if not key.startswith("__")})
    for path in sorted((ROOT / "bridge" / "ext").glob("*.py")):
        if path.name.startswith("_"):
            continue
        spec = importlib.util.spec_from_file_location("marvelous_mcp_ext_" + path.stem, path)
        module = importlib.util.module_from_spec(spec)
        module.core = core
        spec.loader.exec_module(module)
        duplicate = set(module.HANDLERS) & set(handlers)
        if duplicate:
            raise RuntimeError("Extension %s redefines commands %s" % (path.name, sorted(duplicate)))
        mixins.append(module.Commands)
        handlers.update(module.HANDLERS)
    return tuple(mixins), handlers


EXT_MIXINS, EXT_HANDLERS = _load_extensions()


class Dispatcher(*EXT_MIXINS):
    def __init__(self, root=None, native=None):
        self.root = (Path(root) if root is not None else ROOT).resolve()
        self.catalog = {v["kind"]: v for v in read_json(ROOT / "bridge" / "commands.json")["commands"]}
        self.native = native
        self.journal_path = None
        self.journal = None
        self.mutated = False
        self.ui_changed = False
        self.native_calls = []
        self.operation_id = None
        self.before = None
        self.expiry = None
        self.state_seconds = 0.0
        self._hash_cache = None
        self._hash_cache_dirty = False
        self.hash_cache_hits = 0
        self.hash_cache_misses = 0
        self._trace_fd = None  # open only for the duration of dispatch()
        self._trace_bytes = 0
        self._mutation_epoch = None
        self._epoch_recorded = False
        self.epoch_problem = None
        self._cloth_binding_inert = None

    def modules(self):
        if self.native is None:
            try:
                self.native = {name: importlib.import_module(name) for name in MODULES}
            except ImportError as exc:
                raise BridgeError("host_api_unavailable", "Run this dispatcher inside Marvelous Designer", str(exc))
        return self.native

    def api(self, module, name, *args):
        if (module + "." + name) in HOST_CRASHING_SYMBOLS:
            raise BridgeError("host_crash_guard", module + "." + name + " crashes Marvelous Designer on this host and is never called",
                              {"symbol": module + "." + name, "evidence": HOST_CRASHING_SYMBOLS[module + "." + name]})
        self.require_host_api(name)
        self.trace_native(module + "." + name)
        return getattr(self.modules()[module], name)(*args)

    @staticmethod
    def host_stub_reason(name):
        """try_api-style reason when `name` is a constant no-op stub in this host build, else None."""
        return "host_api_stub: " + name + " is a no-op in this MD build" if name in HOST_STUBBED_API else None

    @staticmethod
    def require_host_api(*names):
        """Refuse before any native call when a needed binding is a constant no-op stub in this host.

        A stub answers False/[]/-1/None for any arguments, so calling it would only produce fake empty
        readbacks or failures that look like wrong arguments."""
        for name in names:
            if name in HOST_STUBBED_API:
                raise BridgeError("host_api_stub", host_stub_message(name), {"api": name})

    def trace_native(self, call):
        """Append the next native call to runtime/trace/native-calls.log before it runs.

        Each line is handed to the OS with an unbuffered os.write before the native call, so it
        survives a host crash: after a crash or a blocking dialog the broker reports the
        operation's last native call. Live MD 2026.1.219 crashed inside a read-only avatar query
        that the journal (writes only) could not attribute. During dispatch() one append-only
        descriptor stays open (begin_trace/end_trace); reopening the file per call cost ~44 us,
        about three times the Python cost of a whole state() traversal. Outside dispatch() every
        call opens and closes the file."""
        line = ("%.3f %s %s\n" % (time.time(), getattr(self, "operation_id", None) or "-", call)).encode()
        try:
            fd = getattr(self, "_trace_fd", None)
            if fd is None:
                fd = self._open_trace()
                try:
                    os.write(fd, line)
                finally:
                    os.close(fd)
                return
            if self._trace_bytes + len(line) > TRACE_LIMIT_BYTES:
                os.ftruncate(fd, 0)  # O_APPEND: the next write starts the log over
                self._trace_bytes = 0
            os.write(fd, line)
            self._trace_bytes += len(line)
        except (OSError, BridgeError):
            pass

    def _open_trace(self):
        """Append-only trace descriptor; a log already above TRACE_LIMIT_BYTES starts over."""
        fd = os.open(_safe_runtime(self.root, "trace") / "native-calls.log", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            size = os.fstat(fd).st_size
            if size > TRACE_LIMIT_BYTES:
                os.ftruncate(fd, 0)
                size = 0
        except OSError:
            os.close(fd)
            raise
        self._trace_bytes = size
        return fd

    def begin_trace(self):
        """Keep one trace descriptor open until end_trace() (dispatch() pairs them)."""
        if getattr(self, "_trace_fd", None) is None:
            try:
                self._trace_fd = self._open_trace()
            except (OSError, BridgeError):
                self._trace_fd = None  # trace_native falls back to one open per call

    def end_trace(self):
        fd, self._trace_fd = getattr(self, "_trace_fd", None), None
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass

    def mutation_epoch(self):
        """Durable mutation epoch (observation guard input), read once per dispatcher."""
        if getattr(self, "_mutation_epoch", None) is None:
            self._mutation_epoch = read_mutation_epoch(self.root)
        return self._mutation_epoch

    def record_mutation(self):
        """Advance the mutation epoch once for a dispatch that ran a native document mutation.

        dispatch() calls this before it reads the after-state, for succeeded, partial and unknown
        outcomes alike, so every native mutation changes the next observation_id. Never raises:
        when the new epoch cannot be persisted, the in-memory epoch stays unchanged (the reported
        after-state then matches what the next request observes) and epoch_problem says why."""
        if getattr(self, "_epoch_recorded", False):
            return self.epoch_problem
        self._epoch_recorded = True
        epoch = self.mutation_epoch() + 1
        try:
            runtime = (self.root / "runtime").resolve()
            if not _contained(runtime, self.root):
                raise BridgeError("unsafe_path", "Runtime directory escapes the workspace")
            atomic_json(runtime / MUTATION_EPOCH_FILE, {"schema_version": "1", "epoch": epoch, "operation_id": self.operation_id,
                                                        "updated_at": time.time()})
        except (OSError, ValueError, BridgeError) as exc:
            self.epoch_problem = {"code": "mutation_epoch_not_persisted", "message": (type(exc).__name__ + ": " + str(exc))[:300]}
            return self.epoch_problem
        self._mutation_epoch = epoch
        return None

    def version(self):
        return {"major": self.api("utility_api", "GetMajorVersion"),
                "minor": self.api("utility_api", "GetMinorVersion"),
                "patch": self.api("utility_api", "GetPatchVersion")}

    def _write_journal(self, stage, **details):
        if self.journal is not None:
            self.journal.update(state=stage, updated_at=time.time(), **details)
            atomic_json(self.journal_path, self.journal)

    def remaining(self):
        return self.expiry - time.time() if self.expiry is not None else math.inf

    def finish_reserve(self):
        """Seconds kept free for the after-state readback and the outbox write."""
        return min(10.0, 0.5 + 2.0 * self.state_seconds)

    def check_deadline(self, label="native mutation", reserve=None):
        """Refuse the next native call when the request deadline is too close.

        Before any mutation this is a clean failure. After completed mutations
        the native progress is exactly known (every earlier call returned), so
        the outcome is partial, never unknown.
        """
        # Before any mutation keep only the observed state-read time free; after
        # a mutation keep the full after-state/outbox reserve.
        reserve = (self.finish_reserve() if self.mutated else min(2.0, self.state_seconds)) if reserve is None else reserve
        if self.remaining() > reserve:
            return
        if not self.mutated:
            raise BridgeError("expired", "Request expired before the next " + label)
        raise BridgeError("incomplete", "Request deadline reached before the next " + label + "; earlier native calls completed",
                          {"native_calls_completed": len(self.native_calls), "last_native_calls": self.native_calls[-20:],
                           "next_native_call_executed": False})

    def cancel_requested(self):
        """md_job_cancel on a running step writes runtime/cancel/<operation_id>.json.

        Checked only between native chunks/steps (never inside a native call), so a cancelled
        simulation stops with exactly known progress (partial), like a deadline stop.
        """
        if not self.operation_id:
            return False
        path = self.root / "runtime" / "cancel" / (self.operation_id + ".json")
        return path.is_file() and not path.is_symlink()

    def mutate(self, module, name, *args, journal=True):
        self.require_host_api(name)  # before the journal and self.mutated: a stub refusal never ran natively
        self.check_deadline()
        if journal:
            self._write_journal("dispatching", native_call=module + "." + name)
        self.mutated = True
        result = self.api(module, name, *args)
        self.native_calls.append(module + "." + name)
        if journal:
            self._write_journal("native_returned", native_call=module + "." + name)
        return result

    def ui_call(self, module, name, *args):
        """Native UI-state call (camera/view): journaled, never a document mutation."""
        self.require_host_api(name)
        self.check_deadline(reserve=self.finish_reserve() if (self.mutated or self.ui_changed) else 0.0)
        self._write_journal("dispatching_ui", native_call=module + "." + name)
        self.ui_changed = True
        result = self.api(module, name, *args)
        self._write_journal("ui_returned", native_call=module + "." + name)
        return result

    def hash_cache_path(self):
        return _safe_runtime(self.root, "cache") / "texture-hashes.json"

    def hash_cache(self):
        if self._hash_cache is None:
            self._hash_cache = {}
            try:
                path = self.hash_cache_path()
                if path.is_file() and not path.is_symlink() and path.stat().st_size <= 4 * 1024 * 1024:
                    data = read_json(path)
                    if isinstance(data, dict) and data.get("schema_version") == "1" and isinstance(data.get("entries"), dict):
                        self._hash_cache = {key: value for key, value in data["entries"].items()
                                            if isinstance(key, str) and isinstance(value, str) and ARGUMENTS_HASH.fullmatch(value)}
            except (OSError, ValueError, BridgeError):
                self._hash_cache = {}
        return self._hash_cache

    def cached_sha256(self, source):
        """SHA-256 cached by (path, size, mtime_ns, ctime_ns, inode); content changes invalidate."""
        first = source.stat()
        key = "\0".join((str(source), str(first.st_size), str(first.st_mtime_ns), str(first.st_ctime_ns), str(first.st_ino)))
        cache = self.hash_cache()
        digest = cache.get(key)
        if digest is not None:
            self.hash_cache_hits += 1
            return first.st_size, digest
        self.hash_cache_misses += 1
        digest = file_sha256(source)
        second = source.stat()
        # Never cache bytes that changed while being hashed.
        if (first.st_size, first.st_mtime_ns, first.st_ctime_ns, first.st_ino) == (second.st_size, second.st_mtime_ns, second.st_ctime_ns, second.st_ino):
            cache.pop(key, None)
            cache[key] = digest
            while len(cache) > HASH_CACHE_LIMIT:
                cache.pop(next(iter(cache)))
            self._hash_cache_dirty = True
        return first.st_size, digest

    def save_hash_cache(self):
        if not self._hash_cache_dirty or self._hash_cache is None:
            return
        try:
            atomic_json(self.hash_cache_path(), {"schema_version": "1", "key": "path,size,mtime_ns,ctime_ns,inode",
                                                 "entries": self._hash_cache})
            self._hash_cache_dirty = False
        except (OSError, ValueError, BridgeError):
            pass

    def state(self, detailed=True):
        utility = self.modules()["utility_api"]
        state = {"project_name": utility.GetProjectName(), "project_path": utility.GetProjectFilePath(),
                 "pattern_count": self.api("pattern_api", "GetPatternCount"),
                 "sewing_count": self.api("pattern_api", "GetSeamlinePairGroupCount"),
                 "fabric_count": self.api("fabric_api", "GetFabricCount", False),
                 "current_colorway_fabric_count": self.api("fabric_api", "GetFabricCount", True),
                 "fabric_index_scope": "global_object_browser"}
        if state["pattern_count"] > 1000 or state["fabric_count"] > 1000:
            raise BridgeError("scene_limit", "Core observation is bounded to 1000 patterns and fabrics")
        if detailed:
            state["patterns"] = []
            for i in range(state["pattern_count"]):
                geometry = {"input": _native_json(self.api("pattern_api", "GetPatternInputInformation", i)),
                            "lines": _native_json(self.api("pattern_api", "GetPatternLineInfo", i))}
                state["patterns"].append({"index": i, "name": self.api("pattern_api", "GetPatternPieceName", i),
                                          "particle_distance_mm": self.api("pattern_api", "GetParticleDistanceOfPattern", i),
                                          "bounds_native": self.api("pattern_api", "GetBoundingBoxOfPattern", i),
                                          "native_uuid": _native_json(self.api("pattern_api", "GetPatternInformation", i)).get("uuid"),
                                          "geometry_sha256": canonical_hash(geometry),
                                          "geometry_signature": canonical_hash(_geometry_signature_value(geometry)),
                                          "fabric_index": self.api("fabric_api", "GetFabricIndexForPattern", i),
                                          "sewing_groups": self.api("pattern_api", "GetSeamlinePairGroupListInPattern", i)})
            state["fabrics"] = [{"index": i, "name": self.api("fabric_api", "GetFabricName", i),
                                 "information_sha256": canonical_hash(_native_json(self.api("fabric_api", "GetFabricInfo", i)))}
                                for i in range(state["fabric_count"])]
            state["native_scene"] = self.native_scene(state)
        # Counts native mutations run through this bridge, including 3D/UV/material/trim changes
        # the sections above cannot observe; hashed into observation_id (never into core snapshots).
        state["mutation_epoch"] = self.mutation_epoch()
        # These are observation guards, not persistent native document/object UUIDs.
        state["document_id"] = "doc-" + canonical_hash({"pid": os.getpid(), "path": state["project_path"],
                                                       "name": state["project_name"]})[:24]
        state["observation_id"] = "obs-" + canonical_hash(state)[:32]
        state["identity_scope"] = ("document: host process/name/path; patterns: native UUID and geometry; indices may change; "
                                   "native UUIDs are not stable (MD 2026.1.149 and 2026.1.219 rewrites surviving patterns' uuid into short ids after DeletePatternPiece) "
                                   "- use name plus geometry for continuity")
        state["observation_scope"] = ("2D pattern geometry, selected properties, fabric/sewing information and available native_scene sections; "
                                      "unavailable sections and complete solver state are excluded; mutation_epoch changes with every native "
                                      "mutation run through this bridge, so 3D/UV/material/trim edits also invalidate older observation_ids")
        return state

    def texture_file(self, path):
        """Observe only a native-reported texture file; paths are not identities.

        MD extracts project textures to temporary paths when reloading. Compare
        their bytes, never the extraction directory or filename, in snapshots.
        Hashes are cached by path/size/mtime_ns/ctime_ns/inode across requests.
        """
        if not isinstance(path, str):
            raise BridgeError("native_readback_invalid", "Native texture path is not a string")
        # Exact host sentinel observed on MD 2026.1.149 for unassigned maps.
        # Other nonempty strings remain real paths with explicit missing status.
        if not path or path == "NONE":
            return {"assigned": False, "content_available": True}
        result = {"assigned": True, "native_path": path, "content_available": False}
        source = Path(path)
        try:
            if source.is_file() and source.stat().st_size <= MAX_TEXTURE_BYTES:
                size, digest = self.cached_sha256(source)
                result.update(content_available=True, bytes=size, sha256=digest)
            else:
                result["reason"] = "native texture is missing or exceeds the 256 MiB observation limit"
        except OSError as exc:
            result["reason"] = type(exc).__name__
        return result

    def fabric_textures(self, index):
        index = self.index(index, "fabric")
        return {"index": index, "maps": {name: self.texture_file(self.api("fabric_api", symbols[0], index))
                                         for name, symbols in TEXTURE_MAPS.items()}, "colorway_scope": "current"}

    def avatars(self):
        count = self.api("export_api", "GetAvatarCount")
        if isinstance(count, bool) or not isinstance(count, int) or not 0 <= count <= 100:
            raise BridgeError("scene_limit", "Avatar observation is bounded to 100 avatars")
        names = self.api("export_api", "GetAvatarNameList")
        self.verify(isinstance(names, list) and len(names) == count, "Native avatar names do not match the avatar count")
        return [{"index": i, "name": names[i],
                 "visible": self.api("utility_api", "IsShowAvatar", i),
                 "properties": _native_json(self.api("utility_api", "GetAvatarProperties", i)),
                 "subdivision_level": self.api("utility_api", "GetAvatarSubdivisionLevel", i),
                 "soft_body_stiffness": self.api("utility_api", "GetAvatarSoftBodyStiffness", i)} for i in range(count)]

    def read_cloth_positions(self):
        """Return (flat XYZ list, None) or (None, reason).

        Every documented way is tried: the C++-style output argument (a plain
        list, then an opaque vector type if ApiTypes ever exposes one) and a
        list/tuple return value. The MD 2026.1.149 signature is the single
        overload GetClothPositions(List[float]) -> None; pybind11's stl caster
        copies the list into a temporary std::vector, so the caller's list is
        never filled (live evidence) and ApiTypes exposes no opaque vector.
        That binding is recognised from its signature and not called at all:
        the result is exactly what the call produced, without a native call in
        every state() (three per command). Other bindings are still probed.
        """
        if self.cloth_binding_inert():
            return [], CLOTH_UNFILLED_REASON
        values = []
        returned = self.api("utility_api", "GetClothPositions", values)
        if returned is not None:
            if not isinstance(returned, (list, tuple)):
                return None, "unexpected output-argument binding return type"
            values = list(returned)
        if not values:
            types = self.modules().get("ApiTypes")
            for name in ("VectorFloat", "FloatVector", "VectorDouble", "DoubleVector", "FloatList"):
                factory = getattr(types, name, None)
                if factory is None:
                    continue
                try:
                    opaque = factory()
                    self.api("utility_api", "GetClothPositions", opaque)
                    values = [float(item) for item in opaque]
                except Exception:
                    values = []
                if values:
                    break
        if not values:
            return [], CLOTH_UNFILLED_REASON
        if len(values) > 3000000 or len(values) % 3 or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in values):
            return None, "native cloth output is invalid or exceeds one million vertices"
        return values, None

    def cloth_binding_inert(self):
        """True for the known GetClothPositions binding that never fills its output list.

        Decided from the binding's own pybind signature (attribute access, no native call) and
        the absence of every opaque vector type in ApiTypes; cached per dispatcher."""
        if getattr(self, "_cloth_binding_inert", None) is None:
            modules = self.modules()
            function = getattr(modules.get("utility_api"), "GetClothPositions", None)
            doc = getattr(function, "__doc__", None)
            types = modules.get("ApiTypes")
            self._cloth_binding_inert = (isinstance(doc, str) and bool(INERT_CLOTH_BINDING.fullmatch(doc.strip()))
                                         and not any(getattr(types, name, None) is not None for name in CLOTH_VECTOR_TYPES))
        return self._cloth_binding_inert

    def cloth_positions(self, pattern_count):
        # An empty output on a nonempty scene is NOT proof of an empty cloth or
        # a successful 3D roundtrip.
        values, reason = self.read_cloth_positions()
        if values is None or (not values and pattern_count):
            return {"available": False, "reason": reason}
        return {"available": True, "vertex_count": len(values) // 3, "positions_sha256": canonical_hash(values),
                "comparison": "exact native ordered XYZ values; excludes velocities and solver internals",
                "bounds_native": {axis: [min(values[i::3]), max(values[i::3])] for i, axis in enumerate(("x", "y", "z"))} if values else None}

    def native_scene(self, state):
        """Explicit, bounded observations; unavailable native sections stay visible."""
        result = {}
        readers = {
            "arrangement": lambda: [{"index": i, "native": _native_json(self.api("pattern_api", "GetArrangementOfPattern", i))} for i in range(state["pattern_count"])],
            "avatars": self.avatars,
            "fabric_textures": lambda: [self.fabric_textures(i) for i in range(state["fabric_count"])],
        }
        for name, reader in readers.items():
            try:
                result[name] = {"available": True, "data": reader()}
                if name == "fabric_textures":
                    result[name]["content_complete"] = all(value["content_available"] for fabric in result[name]["data"] for value in fabric["maps"].values())
            except Exception as exc:
                result[name] = {"available": False, "reason": getattr(exc, "code", type(exc).__name__)}
        try:
            result["cloth_positions"] = self.cloth_positions(state["pattern_count"])
        except Exception as exc:
            result["cloth_positions"] = {"available": False, "reason": getattr(exc, "code", type(exc).__name__)}
        return result

    @staticmethod
    def comparable_scene(scene):
        # Preserve content status and hashes, drop temporary texture filenames.
        if isinstance(scene, dict):
            return {key: Dispatcher.comparable_scene(value) for key, value in scene.items() if key not in ("native_path", "reason", "note")}
        if isinstance(scene, list):
            return [Dispatcher.comparable_scene(value) for value in scene]
        return scene

    def index(self, value, object_type="pattern"):
        count = self.api("pattern_api", "GetPatternCount") if object_type == "pattern" else self.api("fabric_api", "GetFabricCount", False)
        if not 0 <= value < count:
            raise BridgeError("object_not_found", "Invalid " + object_type + " index")
        return int(value)

    def observation_snapshot(self,state,legacy_fabrics=False):
        """Explicitly bounded comparable subset from a durable state observation."""
        snapshot={key:state[key] for key in ("pattern_count","fabric_count","sewing_count","patterns","fabrics")}
        if legacy_fabrics:
            # Historical adapters used the current-colorway USED count as if it
            # were a global index upper bound. Reproduce that limited view only
            # for old evidence, never for current reads or mutation validation.
            count=self.api("fabric_api","GetFabricCount",True)
            snapshot["fabric_count"]=count
            snapshot["fabrics"]=[{"index":i,"name":self.api("fabric_api","GetFabricName",i),
                "information_sha256":canonical_hash(_native_json(self.api("fabric_api","GetFabricInfo",i)))} for i in range(count)]
        return snapshot

    def core_snapshot(self, state=None, extended=True,legacy_fabrics=False):
        state=state or self.state()
        snapshot=self.observation_snapshot(state,legacy_fabrics)
        snapshot["fabrics"]=[{"index":item["index"],"name":item["name"],
                              "functional_information":_stable_native(_native_json(self.api("fabric_api","GetFabricInfo",item["index"])))}
                             for item in snapshot["fabrics"]]
        snapshot["native_stitch_properties"]=_stable_native(_native_json(self.api("pattern_api","GetAllStitchProperty")))
        if extended:
            snapshot["native_scene"] = self.comparable_scene(state["native_scene"])
            if legacy_fabrics and snapshot["native_scene"]["fabric_textures"].get("available"):
                textures=snapshot["native_scene"]["fabric_textures"]
                textures["data"]=textures["data"][:snapshot["fabric_count"]]
                textures["content_complete"]=all(value["content_available"] for fabric in textures["data"] for value in fabric["maps"].values())
        return snapshot

    def save_snapshot(self,artifact,state):
        snapshot={"schema_version":"1","artifact_sha256":artifact["sha256"],"artifact_path":artifact["path"],
                  "operation_id":self.operation_id,"captured_at":time.time(),"mode":"core_native_snapshot_v2",
                  "geometry_signature_version":GEOMETRY_SIGNATURE_VERSION,
                  "fabric_index_scope":"global_object_browser",
                  "content":self.core_snapshot(state),
                  "scope":"native UUIDs, 2D geometry/properties, fabrics, sewing/stitches and available arrangement/avatar/texture-byte/cloth-position observations; unavailable sections, full solver state and unexposed settings remain excluded"}
        snapshot["content_sha256"]=canonical_hash(snapshot["content"])
        path=_safe_runtime(self.root,"snapshots")/(artifact["sha256"]+".json")
        atomic_json(path,snapshot)
        return {"path":str(path),"content_sha256":snapshot["content_sha256"],"scope":snapshot["scope"]}

    def expected_snapshot(self,path):
        artifact_hash=file_sha256(path)
        directory=_safe_runtime(self.root,"snapshots")
        metadata=directory/(artifact_hash+".json")
        if metadata.is_file():
            snapshot=read_json(metadata)
            if snapshot.get("schema_version")!="1" or snapshot.get("mode") not in ("core_native_snapshot_v1", "core_native_snapshot_v2") or snapshot.get("artifact_sha256")!=artifact_hash or snapshot.get("content_sha256")!=canonical_hash(snapshot.get("content")):
                raise BridgeError("invalid_snapshot","Snapshot metadata does not match its project artifact")
            return snapshot
        # Older saves predate sidecars. Their durable recorded after-observation
        # supports a smaller exact-property comparison, bound to the file hash.
        journal_dir=_safe_runtime(self.root,"dispatcher-journal")
        candidates=sorted(journal_dir.glob("*.json"),key=lambda value:value.stat().st_mtime,reverse=True)[:1000]
        for journal_path in candidates:
            if journal_path.is_symlink():continue
            try:journal=read_json(journal_path)
            except (OSError,ValueError,BridgeError):continue
            response=journal.get("response",{})
            artifact=response.get("result",{}).get("artifact",{})
            if response.get("status")=="succeeded" and artifact.get("sha256")==artifact_hash and response.get("after") is not None:
                content=self.observation_snapshot(response["after"])
                return {"schema_version":"1","artifact_sha256":artifact_hash,"mode":"legacy_observation_subset",
                        "fabric_index_scope":"global_object_browser" if response["after"].get("fabric_index_scope")=="global_object_browser" else "historical_current_colorway_count_view",
                        "operation_id":journal.get("operation_id"),"content":content,"content_sha256":canonical_hash(content),
                        "scope":"durable native pattern UUID/2D geometry/property/fabric-hash observations and sewing membership; excludes complete 3D state and unexposed settings"}
        return None

    @staticmethod
    def fabric_identity(entry):
        if not isinstance(entry, dict):
            return canonical_hash(entry)
        info = entry["functional_information"] if "functional_information" in entry else entry.get("information_sha256")
        return canonical_hash({"name": entry.get("name"), "information": info})

    @staticmethod
    def compare_core_snapshots(expected, actual):
        """Identity-based reload comparison with field-level diffs.

        Live MD 2026.1.149 prunes fabrics no pattern uses when saving a ZPRJ and
        renumbers the rest; it can also rewrite pattern uuids (after deletions).
        Fabrics are therefore matched by name + functional information, pattern
        fabric references through that identity, unused saved fabrics may
        disappear (reported as pruned_unused_fabrics) and a uuid change is
        tolerated when the pattern keeps its name and 2D geometry. Everything
        else - including used fabrics - stays strict.
        """
        diffs, uuid_changes, pruned = [], [], []

        def add(section, path, expected_value, actual_value, reason=None):
            entry = {"section": section, "path": path, "expected": _short(expected_value), "actual": _short(actual_value)}
            if reason:
                entry["reason"] = reason
            diffs.append(entry)
        exp_fabrics = expected.get("fabrics") if isinstance(expected.get("fabrics"), list) else []
        act_fabrics = actual.get("fabrics") if isinstance(actual.get("fabrics"), list) else []
        exp_patterns = expected.get("patterns") if isinstance(expected.get("patterns"), list) else []
        act_patterns = actual.get("patterns") if isinstance(actual.get("patterns"), list) else []
        used = {p.get("fabric_index") for p in exp_patterns if isinstance(p, dict)}
        exp_ids = [Dispatcher.fabric_identity(f) for f in exp_fabrics]
        act_ids = [Dispatcher.fabric_identity(f) for f in act_fabrics]
        fabric_map, unmatched_actual = {}, list(range(len(act_fabrics)))
        for i, identity in enumerate(exp_ids):
            matches = [j for j in unmatched_actual if act_ids[j] == identity]
            if matches:
                fabric_map[i] = matches[0]
                unmatched_actual.remove(matches[0])
            elif i not in used:
                pruned.append({"index": i, "name": exp_fabrics[i].get("name") if isinstance(exp_fabrics[i], dict) else None})
        for i in range(len(exp_fabrics)):
            if i in fabric_map or i not in used:
                continue
            name = exp_fabrics[i].get("name") if isinstance(exp_fabrics[i], dict) else None
            same_name = [j for j in unmatched_actual if isinstance(act_fabrics[j], dict) and act_fabrics[j].get("name") == name]
            if not same_name:
                # Pair by the reloaded patterns that referenced this fabric, for field-level diffs.
                references = {new.get("fabric_index") for old, new in zip(exp_patterns, act_patterns)
                              if isinstance(old, dict) and isinstance(new, dict) and old.get("fabric_index") == i}
                same_name = [j for j in references if j in unmatched_actual and isinstance(act_fabrics[j], dict)] if len(references) == 1 else []
            if same_name:
                j = same_name[0]
                unmatched_actual.remove(j)
                for key in sorted(set(exp_fabrics[i]) | set(act_fabrics[j])):
                    if key != "index" and canonical_hash(exp_fabrics[i].get(key)) != canonical_hash(act_fabrics[j].get(key)):
                        add("fabrics", "fabrics[" + str(i) + "]." + key, exp_fabrics[i].get(key), act_fabrics[j].get(key), "used fabric changed after reload")
            else:
                add("fabrics", "fabrics[" + str(i) + "]", exp_fabrics[i], None, "used fabric missing after reload")
        for j in unmatched_actual:
            add("fabrics", "fabrics[" + str(j) + "] (reloaded)", None, act_fabrics[j], "fabric not present in the saved snapshot")
        if "fabric_count" in expected or "fabric_count" in actual:
            saved = expected.get("fabric_count")
            wanted = saved - len(pruned) if isinstance(saved, int) and not isinstance(saved, bool) else saved
            if wanted != actual.get("fabric_count"):
                add("fabric_count", "fabric_count", wanted, actual.get("fabric_count"), "saved count minus pruned unused fabrics")
        if len(exp_patterns) != len(act_patterns):
            add("patterns", "patterns.length", len(exp_patterns), len(act_patterns))
        for i, (old, new) in enumerate(zip(exp_patterns, act_patterns)):
            if not isinstance(old, dict) or not isinstance(new, dict):
                if canonical_hash(old) != canonical_hash(new):
                    add("patterns", "patterns[" + str(i) + "]", old, new)
                continue
            for key in sorted(set(old) | set(new)):
                if key == "index":
                    continue
                if key == "fabric_index":
                    reference = old.get(key)
                    if isinstance(reference, int) and not isinstance(reference, bool) and 0 <= reference < len(exp_fabrics):
                        same = fabric_map.get(reference, "missing") == new.get(key)
                    else:
                        # Outside the observed fabric list (historical limited
                        # colorway views): compare the raw index strictly.
                        same = reference == new.get(key)
                    if not same:
                        name = exp_fabrics[old[key]].get("name") if isinstance(old.get(key), int) and 0 <= old[key] < len(exp_fabrics) and isinstance(exp_fabrics[old[key]], dict) else None
                        actual_name = act_fabrics[new[key]].get("name") if isinstance(new.get(key), int) and 0 <= new[key] < len(act_fabrics) and isinstance(act_fabrics[new[key]], dict) else None
                        add("patterns", "patterns[" + str(i) + "].fabric_index", {"index": old.get(key), "fabric": name}, {"index": new.get(key), "fabric": actual_name},
                            "pattern references a different fabric identity")
                    continue
                if key == "native_uuid" and old.get(key) != new.get(key):
                    uuid_changes.append({"index": i, "name": old.get("name"), "before": old.get(key), "after": new.get(key)})
                    continue
                if key == "geometry_sha256" and "geometry_signature" in old and "geometry_signature" in new:
                    continue  # raw native JSON is not reload-stable; the normalized signature is compared instead
                if canonical_hash(old.get(key)) != canonical_hash(new.get(key)):
                    add("patterns", "patterns[" + str(i) + "]." + key, old.get(key), new.get(key))
        exp_scene, act_scene = expected.get("native_scene"), actual.get("native_scene")
        if isinstance(exp_scene, dict) or isinstance(act_scene, dict):
            exp_scene, act_scene = exp_scene or {}, act_scene or {}
            for name in sorted(set(exp_scene) | set(act_scene)):
                old, new = exp_scene.get(name), act_scene.get(name)
                if name == "fabric_textures" and isinstance(old, dict) and isinstance(new, dict) and old.get("available") and new.get("available"):
                    old_data = old.get("data") if isinstance(old.get("data"), list) else []
                    new_data = new.get("data") if isinstance(new.get("data"), list) else []
                    for i, j in sorted(fabric_map.items()):
                        if i < len(old_data) and j < len(new_data):
                            a = {k: v for k, v in old_data[i].items() if k != "index"} if isinstance(old_data[i], dict) else old_data[i]
                            b = {k: v for k, v in new_data[j].items() if k != "index"} if isinstance(new_data[j], dict) else new_data[j]
                            if canonical_hash(a) != canonical_hash(b):
                                add("native_scene", "native_scene.fabric_textures[" + str(i) + "]", a, b)
                        elif (i < len(old_data)) != (j < len(new_data)):
                            add("native_scene", "native_scene.fabric_textures[" + str(i) + "]", i < len(old_data), j < len(new_data), "texture observation missing")
                    continue
                if canonical_hash(old) != canonical_hash(new):
                    add("native_scene", "native_scene." + name, old, new)
        for key in sorted(set(expected) | set(actual)):
            if key in ("fabrics", "fabric_count", "patterns", "native_scene"):
                continue
            if canonical_hash(expected.get(key)) != canonical_hash(actual.get(key)):
                add(key, key, expected.get(key), actual.get(key))
        return {"mismatched_sections": sorted({d["section"] for d in diffs}), "field_diffs": diffs[:100], "field_diff_count": len(diffs),
                "pruned_unused_fabrics": pruned, "native_uuid_changes": uuid_changes, "fabric_index_map": {str(k): v for k, v in fabric_map.items()}}

    def path(self, value, extensions, must_exist=False):
        raw = Path(value)
        if not raw.is_absolute():
            raw = self.root / raw
        path = raw.resolve()
        if not _contained(path, self.root) or path == self.root:
            raise BridgeError("unsafe_path", "File must resolve inside the permitted workspace")
        if any(part.casefold() in PROTECTED_ARTIFACT_DIRS for part in path.relative_to(self.root).parts):
            raise BridgeError("unsafe_path", "Protected workspace directories are not artifact paths")
        if path.suffix.lower() not in extensions:
            raise BridgeError("invalid_path", "File extension must be " + ", ".join(extensions))
        if must_exist and (not path.is_file() or path.stat().st_size == 0):
            raise BridgeError("file_not_found", "Input file is missing or empty")
        return path

    def stage_path(self, target, overwrite=False):
        if target.exists() and not overwrite:
            raise BridgeError("file_exists", "Refusing to overwrite existing artifact")
        target.parent.mkdir(parents=True, exist_ok=True)
        stage = _safe_runtime(self.root, "staging") / self.operation_id
        stage.mkdir(mode=0o700, exist_ok=False)
        return stage / target.name

    def promote(self, source, target, overwrite=False):
        if source.is_symlink() or not source.is_file() or source.stat().st_size == 0:
            raise BridgeError("artifact_missing", "Native output is missing, empty or symlinked")
        with source.open("rb") as stream:
            os.fsync(stream.fileno())
        if overwrite:
            os.replace(source, target)
        else:
            # Hard linking in the same workspace makes no-overwrite publication atomic.
            try:
                os.link(source, target)
            except FileExistsError:
                raise BridgeError("file_exists", "Artifact appeared during native export; refusing overwrite")
            source.unlink()
        durable_directory(target.parent)
        return {"path": str(target), "bytes": target.stat().st_size,
                "sha256": file_sha256(target)}

    def pattern(self, index):
        index = self.index(index)
        p = "pattern_api"
        information = _native_json(self.api(p, "GetPatternInformation", index))
        return {"index": index, "native_uuid": information.get("uuid") if isinstance(information,dict) else None,
                "name": self.api(p, "GetPatternPieceName", index),
                "particle_distance_mm": self.api(p, "GetParticleDistanceOfPattern", index),
                "area_native": self.api(p, "GetPatternPieceArea", index),
                "bounds_native": self.api(p, "GetBoundingBoxOfPattern", index),
                "information": information,
                "input_information": _native_json(self.api(p, "GetPatternInputInformation", index)),
                "line_information": _native_json(self.api(p, "GetPatternLineInfo", index)),
                "fabric_index": self.api("fabric_api", "GetFabricIndexForPattern", index),
                "sewing_groups": self.api(p, "GetSeamlinePairGroupListInPattern", index)}

    def arrangement(self, index):
        index = self.index(index)
        native = _native_json(self.api("pattern_api", "GetArrangementOfPattern", index))
        self.verify(isinstance(native, dict), "Native arrangement readback is not a map")
        return {"index": index, "native": native,
                "units": "native arrangement parameters; position/offset units and orientation semantics are not documented",
                "scope": "arrangement metadata; not a general Cartesian 3D transform or simulated mesh"}

    @staticmethod
    def indexed_pattern_points(pattern):
        information=pattern.get("input_information")
        records=information.get("Pattern InputInformation",[]) if isinstance(information,dict) else []
        if len(records)!=1:raise BridgeError("precondition_failed","Flip requires one recognizable native pattern point record")
        points={}
        for record in records[0].get("PointList",[]):
            if "Point index" not in record:continue
            try:
                index=int(record["Point index"])
                point=(float(record["Point positionX"]),float(record["Point positionY"]))
            except (KeyError,ValueError,TypeError):raise BridgeError("precondition_failed","Native flip point data is invalid")
            if index in points or not all(math.isfinite(v) for v in point):raise BridgeError("precondition_failed","Native flip point indices or coordinates are invalid")
            points[index]=point
        if not 3<=len(points)<=128:raise BridgeError("precondition_failed","Flip point observation requires 3..128 indexed boundary points")
        return points

    def flip_pattern(self,command):
        index=self.index(command["index"])
        before=self.pattern(index)
        if not isinstance(before.get("native_uuid"),str) or not before["native_uuid"]:
            raise BridgeError("precondition_failed","Flip requires a native UUID to preserve object identity")
        points=self.indexed_pattern_points(before)
        stitch_before=canonical_hash(_stable_native(_native_json(self.api("pattern_api","GetAllStitchProperty"))))
        horizontal=command["axis"]=="horizontal"
        # Official bool order: horizontally, each-pattern local matrix. The
        # manufacturer's API does not specify the pivot's numeric definition.
        self.mutate("pattern_api","FlipPatternPiece",index,horizontal,True)
        after=self.pattern(index)
        after_points=self.indexed_pattern_points(after)
        self.verify(points.keys()==after_points.keys(),"Flip changed native point identity/count")
        reflected=0 if horizontal else 1;unchanged=1-reflected
        sums=[points[i][reflected]+after_points[i][reflected] for i in points]
        self.verify(all(math.isclose(points[i][unchanged],after_points[i][unchanged],abs_tol=.01,rel_tol=0) for i in points),"Flip changed the coordinate outside its requested axis")
        self.verify(max(sums)-min(sums)<=.02,"Native points do not describe the requested axis reflection")
        self.verify(all(after.get(key)==before.get(key) for key in ("native_uuid","name","particle_distance_mm","fabric_index","sewing_groups")),"Flip changed UUID, name, particle distance, fabric or sewing membership")
        self.verify(self.api("pattern_api","GetPatternCount")==self.before["pattern_count"] and self.api("pattern_api","GetSeamlinePairGroupCount")==self.before["sewing_count"],"Flip changed pattern or sewing group count")
        self.verify(canonical_hash(_stable_native(_native_json(self.api("pattern_api","GetAllStitchProperty"))))==stitch_before,"Flip changed native sewing/stitch properties")
        after.update(axis=command["axis"],local_matrix=True,reflection_axis_coordinate_mm=sum(sums)/(2*len(sums)),
                     points_before_mm={str(i):list(v) for i,v in points.items()},points_after_mm={str(i):list(v) for i,v in after_points.items()},
                     scope="native indexed 2D point reflection and preserved UUID/name/selected properties/sewing; complete 3D arrangement and internal curves are not certified")
        return after

    @staticmethod
    def native_map_field(values, aliases):
        """Match only explicitly described native arrangement/property labels."""
        for key, value in values.items():
            if re.sub(r"[^a-z0-9]", "", str(key).lower()) in aliases:
                return value
        return None

    def set_arrangement(self, command):
        index = self.index(command["index"])
        if not ({"arrangement_index", "shape_style", "position_native", "orientation_native"} & command.keys()):
            raise BridgeError("invalid_arguments", "Provide at least one arrangement property")
        entries = None
        if "arrangement_index" in command:
            entries = self.api("pattern_api", "GetArrangementList")
            if not isinstance(entries, list) or not 0 <= command["arrangement_index"] < len(entries):
                raise BridgeError("object_not_found", "Arrangement index is not in the current avatar arrangement list")
            self.mutate("pattern_api", "SetArrangement", index, int(command["arrangement_index"]))
        if "shape_style" in command:
            self.mutate("pattern_api", "SetArrangementShapeStyle", index, command["shape_style"])
        if "position_native" in command:
            position = command["position_native"]
            self.mutate("pattern_api", "SetArrangementPosition", index, int(position["x"]), int(position["y"]), int(position["offset"]))
        if "orientation_native" in command:
            self.mutate("pattern_api", "SetArrangementOrientation", index, int(command["orientation_native"]))
        result = self.arrangement(index)
        checks = {}
        expected = []
        if entries is not None:
            row = entries[int(command["arrangement_index"])]
            name = self.native_map_field(row, ("arrangementname", "name")) if isinstance(row, dict) else None
            expected.append(("arrangement_name", name, ("arrangementname", "name")))
        if "shape_style" in command:
            expected.append(("shape_style", command["shape_style"], ("arrangementtype", "shapestyle", "type")))
        if "position_native" in command:
            for field, aliases in (("x", ("arrangementoffsetx", "positionx", "offsetx")), ("y", ("arrangementoffsety", "positiony", "offsety")), ("offset", ("arrangementoffsetz", "offset", "offsetz"))):
                expected.append(("position_native." + field, command["position_native"][field], aliases))
        if "orientation_native" in command:
            expected.append(("orientation_native", command["orientation_native"], ("arrangementorientation", "orientation")))
        for field, value, aliases in expected:
            actual = self.native_map_field(result["native"], aliases)
            if actual is None or value is None:
                checks[field] = "not_exposed_by_native_map"
                continue
            try:
                matched = math.isclose(float(actual), float(value), abs_tol=1e-6) if isinstance(value, (int, float)) else str(actual) == value
            except (ValueError, TypeError):
                matched = False
            self.verify(matched, "Arrangement readback mismatch for " + field)
            checks[field] = "matched"
        result["parameter_checks"] = checks
        result["requested"] = {key: value for key, value in command.items() if key not in ("kind", "index")}
        return result, "verified" if checks and all(v == "matched" for v in checks.values()) else "observed"

    def reset_arrangement(self, command):
        """Restore loaded cloth shape; docs do not promise applying new metadata."""
        count = self.before["pattern_count"]
        names = command["expected_arrangement_names"]
        if not 1 <= count <= 128 or len(names) != count:
            raise BridgeError("precondition_failed", "Reset requires 1..128 patterns and a name for every current pattern index")
        if not self.avatars():
            raise BridgeError("precondition_failed", "Reset requires a loaded avatar")
        entries = self.api("pattern_api", "GetArrangementList")
        if not isinstance(entries, list) or not 1 <= len(entries) <= 1000:
            raise BridgeError("precondition_failed", "Reset requires a bounded native avatar arrangement list")
        available = [self.native_map_field(row, ("arrangementname", "name")) for row in entries if isinstance(row, dict)]
        patterns = [self.pattern(i) for i in range(count)]
        for i, pattern in enumerate(patterns):
            if not isinstance(pattern.get("native_uuid"), str) or not pattern["native_uuid"]:
                raise BridgeError("precondition_failed", "Reset requires every native pattern UUID")
            self.indexed_pattern_points(pattern)
            native = self.arrangement(i)["native"]
            actual = self.native_map_field(native, ("arrangementname", "name"))
            if names[i] not in available or actual != names[i]:
                raise BridgeError("precondition_failed", "Reset arrangement names must match each current pattern and avatar list",
                                  {"pattern_index": i, "expected": names[i], "actual": actual})
        stitch_before = canonical_hash(_stable_native(_native_json(self.api("pattern_api", "GetAllStitchProperty"))))
        cloth_before = self.before["native_scene"]["cloth_positions"]
        # Official semantics: restore the cloth shape from load time. This call
        # alone does not certify applying SetArrangement's newer metadata.
        self.mutate("utility_api", "ResetClothArrangement")
        self.verify(self.api("pattern_api", "GetPatternCount") == count and self.api("pattern_api", "GetSeamlinePairGroupCount") == self.before["sewing_count"],
                    "Reset changed pattern or sewing group count")
        fields = ("native_uuid", "name", "particle_distance_mm", "fabric_index", "sewing_groups", "input_information", "line_information", "area_native")
        after = [self.pattern(i) for i in range(count)]
        for old, new in zip(patterns, after):
            self.verify(all(_stable_native(old.get(key)) == _stable_native(new.get(key)) for key in fields),
                        "Reset changed 2D geometry, UUID, name, particle distance, fabric or sewing membership")
        self.verify(canonical_hash(_stable_native(_native_json(self.api("pattern_api", "GetAllStitchProperty")))) == stitch_before,
                    "Reset changed native sewing/stitch properties")
        try:
            cloth_after = self.cloth_positions(count)
        except Exception as exc:
            cloth_after = {"available": False, "reason": getattr(exc, "code", type(exc).__name__)}
        observable = cloth_before["available"] and cloth_after["available"]
        return {"patterns": [{"index": p["index"], "native_uuid": p["native_uuid"], "name": p["name"]} for p in after],
                "preserved_2d_identity_properties_sewing": True, "expected_arrangement_names": names,
                "native_operation": "ResetClothArrangement", "native_semantics": "restore cloth shape from load time",
                "cloth_before": cloth_before, "cloth_after": cloth_after,
                "cloth_positions_changed": cloth_before["positions_sha256"] != cloth_after["positions_sha256"] if observable else None,
                "arrangement_3d_verified": False,
                "scope": "loaded-shape reset requested and 2D identity/properties/sewing preserved; application of current arrangement metadata requires external 3D evidence"}

    @staticmethod
    def verify(condition, message):
        if not condition:
            raise BridgeError("verification_failed", message)

    @staticmethod
    def polygon(outline):
        points = [(float(p["x"]), float(p["y"])) for p in outline]
        n = len(points)
        if len(set(points)) != n:
            raise BridgeError("invalid_polygon", "Polygon vertices must be distinct; omit repeated closing vertex")
        area = abs(sum(points[i][0] * points[(i + 1) % n][1] - points[(i + 1) % n][0] * points[i][1] for i in range(n))) / 2
        if area < 1:
            raise BridgeError("invalid_polygon", "Polygon area must be at least 1 square millimetre")
        def orient(a,b,c):return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
        def touches(a,b,c,d):
            vals=(orient(a,b,c),orient(a,b,d),orient(c,d,a),orient(c,d,b))
            if vals[0]*vals[1]<0 and vals[2]*vals[3]<0:return True
            for value,p,u,v in ((vals[0],c,a,b),(vals[1],d,a,b),(vals[2],a,c,d),(vals[3],b,c,d)):
                if abs(value)<1e-8 and min(u[0],v[0])<=p[0]<=max(u[0],v[0]) and min(u[1],v[1])<=p[1]<=max(u[1],v[1]):return True
            return False
        for i in range(n):
            if math.dist(points[i],points[(i+1)%n])<0.1:
                raise BridgeError("invalid_polygon", "Polygon edges must be at least 0.1 mm")
            a,b,c=points[i],points[(i+1)%n],points[(i+2)%n]
            if abs(orient(a,b,c))<1e-8 and (b[0]-a[0])*(c[0]-b[0])+(b[1]-a[1])*(c[1]-b[1])<0:
                raise BridgeError("invalid_polygon","Adjacent polygon edges must not overlap")
            for j in range(i+1,n):
                if j==i+1 or (i==0 and j==n-1):continue
                if touches(points[i],points[(i+1)%n],points[j],points[(j+1)%n]):
                    raise BridgeError("invalid_polygon", "Polygon must not cross or touch itself")
        return points, area

    def save(self, command, target=None):
        target = target or self.path(command["path"], (".zprj",))
        overwrite = command.get("overwrite", False)
        target.parent.mkdir(parents=True,exist_ok=True)
        reserved=False
        if not overwrite:
            # Reserve the final filename exclusively. MD writes into our placeholder,
            # never an existing user artifact. Native project save is not atomic.
            try:
                fd=os.open(target,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
                os.close(fd)
                reserved=True
            except FileExistsError:
                raise BridgeError("file_exists","Refusing to overwrite existing project artifact")
        try:
            returned = self.mutate("export_api", "ExportZPrj", str(target), False)
            self.verify(bool(returned), "Native project export returned no file")
            self.verify(Path(returned).resolve() == target, "Native project export returned an unexpected path")
            self.verify(zipfile.is_zipfile(target), "Native project output is not a valid ZIP archive")
            with zipfile.ZipFile(target) as archive:
                self.verify(bool(archive.namelist()) and archive.testzip() is None, "Project archive is empty or corrupt")
        except BaseException:
            # Never leave our own untouched 0-byte reservation behind. Bytes MD
            # wrote stay in place as evidence; they block a silent overwrite.
            if reserved:
                try:
                    if target.is_file() and not target.is_symlink() and target.stat().st_size == 0:
                        target.unlink()
                except OSError:
                    pass
            raise
        with target.open("rb") as stream:
            os.fsync(stream.fileno())
        durable_directory(target.parent)
        artifact={"path":str(target),"bytes":target.stat().st_size,"sha256":file_sha256(target)}
        observed=self.state()
        snapshot=self.save_snapshot(artifact,observed)
        return {"artifact": artifact, "format": "zprj", "archive_verified": True,
                "reopen_verified": False, "atomic_project_write": False,
                "current_document_path":self.api("utility_api","GetProjectFilePath"),
                "snapshot":snapshot,
                "side_effect":"Native ExportZPrj changes the current document path (Save As). Further manual Save may update this file.",
                "native_api": "ExportZPrj"}

    # ------------------------------------------------------------------
    # Shared helpers for the extended command set
    # ------------------------------------------------------------------
    @staticmethod
    def verification(level, checks, basis, unverified=(), scope="operation_postconditions; not studio garment quality"):
        return {"level": level, "checks": list(checks) or ["native_readback"], "basis": basis,
                "unverified": list(unverified), "scope": scope}

    def try_api(self, module, name, *args):
        """Read-only native call whose failure is reported, never hidden."""
        stub = self.host_stub_reason(name)
        if stub is not None:
            return None, stub  # a no-op stub's False/[] would read as a real empty value
        try:
            return self.api(module, name, *args), None
        except BridgeError:
            raise
        except Exception as exc:
            return None, type(exc).__name__ + ": " + str(exc)[:200]

    def native_enum(self, name, container=None):
        types = self.modules()["ApiTypes"]
        value = getattr(types, name, None)
        if value is None and container is not None:
            value = getattr(getattr(types, container, None), name, None)
        if value is None:
            raise BridgeError("unsupported_host_option", "ApiTypes does not expose " + name)
        return value

    def native_object(self, type_name):
        factory = getattr(self.modules()["ApiTypes"], type_name, None)
        if factory is None:
            raise BridgeError("unsupported_host_option", "ApiTypes does not expose " + type_name)
        return factory()

    @staticmethod
    def set_option(options, prop, value):
        """Set an exposed native option field; refuse silently missing fields."""
        if not hasattr(options, prop):
            raise BridgeError("unsupported_host_option", "Native option object does not expose " + prop)
        setattr(options, prop, value)

    def artifact_path(self, value, extensions):
        path = self.path(value, extensions)
        artifacts = self.root / "artifacts"
        if not _contained(path, artifacts) or path == artifacts:
            raise BridgeError("unsafe_path", "New exports must be written under <workspace>/artifacts/")
        return path

    def pattern_targets(self, command, limit=1000):
        keys = [key for key in ("index", "indices", "all_patterns") if key in command]
        if len(keys) != 1:
            raise BridgeError("invalid_arguments", "Provide exactly one of index, indices or all_patterns=true")
        count = self.before["pattern_count"]
        if "index" in command:
            values = [command["index"]]
        elif "indices" in command:
            values = list(command["indices"])
            if len(set(values)) != len(values):
                raise BridgeError("invalid_arguments", "indices must be unique")
        else:
            if command["all_patterns"] is not True:
                raise BridgeError("invalid_arguments", "all_patterns must be true when given")
            values = list(range(count))
        if not values:
            raise BridgeError("precondition_failed", "The command requires at least one current pattern")
        if len(values) > limit:
            raise BridgeError("scene_limit", "Pattern target lists are bounded to " + str(limit))
        for value in values:
            if not 0 <= value < count:
                raise BridgeError("object_not_found", "Invalid pattern index", {"index": value, "pattern_count": count})
        return [int(value) for value in values]

    @staticmethod
    def as_int(value):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or int(value) != value:
            raise ValueError("native value is not an integer")
        return int(value)

    @staticmethod
    def as_float(value):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
            raise ValueError("native value is not a finite number")
        return float(value)

    @classmethod
    def as_rgba(cls, value):
        if not isinstance(value, (list, tuple)) or len(value) != 4:
            raise ValueError("native value is not an RGBA tuple")
        return [cls.as_float(item) for item in value]

    @staticmethod
    def as_bool(value):
        if not isinstance(value, bool):
            raise ValueError("native value is not a Boolean")
        return value

    @staticmethod
    def readback_matches(expected, actual, kind):
        try:
            if kind == "bool":
                return isinstance(actual, bool) and actual is expected
            if kind == "int":
                return not isinstance(actual, bool) and float(actual) == int(expected)
            if kind == "angle":
                delta = (float(actual) - float(expected) + 180.0) % 360.0 - 180.0
                return abs(delta) <= 1e-3
            if kind == "color":
                return len(actual) == len(expected) and all(abs(float(a) - float(b)) <= 0.5 / 255 + 1e-6 for a, b in zip(actual, expected))
            if kind == "str":
                return str(actual).strip().lower() == str(expected).strip().lower()
            return math.isclose(float(actual), float(expected), rel_tol=1e-5, abs_tol=1e-3)
        except (TypeError, ValueError):
            return False

    @classmethod
    def record_check(cls, checks, key, expected, actual, kind, reason=None):
        if actual is None:
            checks[key] = {"status": "readback_unavailable", "expected": expected}
            if reason:
                checks[key]["reason"] = reason
            return
        checks[key] = {"status": "matched" if cls.readback_matches(expected, actual, kind) else "mismatch",
                       "expected": expected, "actual": actual}

    @staticmethod
    def settle_checks(checks, result, message):
        mismatched = {key: value for key, value in checks.items() if value["status"] == "mismatch"}
        if mismatched:
            raise BridgeError("verification_failed", message, {"mismatched": mismatched}, result)
        return "verified" if checks and all(value["status"] == "matched" for value in checks.values()) else "observed"

    @staticmethod
    def map_field(mapping, aliases):
        if not isinstance(mapping, dict):
            return None
        for key, value in mapping.items():
            normalized = re.sub(r"[^a-z0-9]", "", str(key).lower())
            if any(alias in normalized for alias in aliases):
                return value
        return None

    def map_number(self, mapping, aliases):
        value = self.map_field(mapping, aliases)
        try:
            return float(str(value).strip().rstrip("%")) if value is not None and not isinstance(value, bool) else None
        except ValueError:
            return None

    def pattern_uuid(self, index):
        info = _native_json(self.api("pattern_api", "GetPatternInformation", index))
        return info.get("uuid") if isinstance(info, dict) else None

    def pattern_uuids(self):
        return [self.pattern_uuid(i) for i in range(self.api("pattern_api", "GetPatternCount"))]

    def require_identity_preserved(self, result):
        """Pattern count/order unchanged. Native UUIDs are preferred, but MD can
        rewrite them (live: short ids after DeletePatternPiece), so a UUID change
        is accepted only when every pattern keeps its name and 2D geometry."""
        before = [p.get("native_uuid") for p in self.before["patterns"]]
        after = self.pattern_uuids()
        if before == after:
            return
        if len(before) == len(after):
            rows = [{"name": self.api("pattern_api", "GetPatternPieceName", i), "geometry_sha256": self.geometry_hash(i)} for i in range(len(after))]
            if all(row["name"] == old.get("name") and row["geometry_sha256"] == old.get("geometry_sha256") for row, old in zip(rows, self.before["patterns"])):
                if isinstance(result, dict):
                    result["identity_note"] = {"native_uuids_changed": [{"index": i, "before": b, "after": a} for i, (b, a) in enumerate(zip(before, after)) if b != a],
                                               "continuity_basis": "unchanged pattern count, names and 2D geometry hashes"}
                return
        raise BridgeError("verification_failed", "Pattern count, order or identity (UUID and name/geometry) changed",
                          {"before_uuids": before, "after_uuids": after}, result)

    def geometry_hash(self, index):
        """Same 2D geometry hash as state()['patterns'][i]['geometry_sha256']."""
        return canonical_hash({"input": _native_json(self.api("pattern_api", "GetPatternInputInformation", index)),
                               "lines": _native_json(self.api("pattern_api", "GetPatternLineInfo", index))})

    def geometry_fingerprint(self, index):
        """Index- and UUID-independent 2D geometry hash (survives index shifts)."""
        return canonical_hash({"input": _without_index_keys(_native_json(self.api("pattern_api", "GetPatternInputInformation", index))),
                               "lines": _without_index_keys(_native_json(self.api("pattern_api", "GetPatternLineInfo", index)))})

    # ------------------------------------------------------------------
    # 2D frames and outline validation
    # ------------------------------------------------------------------
    def pattern_outline(self, index):
        """Outline samples in the absolute pattern_2d frame (mm, Y up, as pattern.create).

        Straight lines contribute their start point; curved lines (native length
        above the chord) also their native mid point. Falls back to the straight
        PointList corners when GetPatternLineInfo carries no coordinates.
        """
        info = _native_json(self.api("pattern_api", "GetPatternLineInfo", index))
        samples, curved, basis = [], False, "GetPatternLineInfo start/mid points"
        lines = info.get("lines") if isinstance(info, dict) and info.get("status") == "success" else None

        def point(value):
            return (float(value["x"]), float(value["y"])) if isinstance(value, dict) and "x" in value and "y" in value else None
        try:
            if isinstance(lines, list) and lines and all(point(line.get("start")) for line in lines if isinstance(line, dict)):
                for line in sorted(lines, key=lambda item: int(item.get("lineIndex", 0))):
                    start, end, mid = point(line.get("start")), point(line.get("end")), point(line.get("mid"))
                    samples.append(start)
                    length = line.get("length")
                    if end and mid and isinstance(length, (int, float)) and not isinstance(length, bool) and length > math.dist(start, end) * 1.0005 + 0.05:
                        samples.append(mid)
                        curved = True
            else:
                raise ValueError("no line coordinates")
        except (KeyError, TypeError, ValueError, AttributeError):
            samples, curved, basis = [], False, "GetPatternInputInformation straight PointList (curves not sampled)"
            pattern = {"input_information": _native_json(self.api("pattern_api", "GetPatternInputInformation", index))}
            points = self.indexed_pattern_points(pattern)
            samples = [points[i] for i in sorted(points)]
        if len(samples) < 3:
            raise BridgeError("precondition_failed", "Pattern outline has fewer than three readable points")
        xs, ys = [p[0] for p in samples], [p[1] for p in samples]
        bbox = {"minX": min(xs), "maxX": max(xs), "minY": min(ys), "maxY": max(ys)}
        native_box = info.get("boundingBox") if isinstance(info, dict) else None
        if isinstance(native_box, dict) and all(isinstance(native_box.get(key), (int, float)) for key in ("minX", "maxX", "minY", "maxY")):
            bbox = {key: float(native_box[key]) for key in ("minX", "maxX", "minY", "maxY")}
        return {"samples": samples, "curved": curved, "basis": basis, "bbox": bbox}

    def pattern_frame(self, index):
        """Absolute pattern_2d (Y up) <-> native pseudo-bounding-box frame.

        CLO docs (GetPatternInternalShapePoints): mm, Y increasing downward,
        origin = mesh centroid minus half the bbox extents; shared by
        AddButtonToPattern, AddButtonHoleToPattern and AddGraphicStyleToPattern
        (items anchored at their center). The mesh centroid is approximated by
        the area centroid of the sampled outline.
        """
        outline = self.pattern_outline(index)
        bbox = outline["bbox"]
        width, height = bbox["maxX"] - bbox["minX"], bbox["maxY"] - bbox["minY"]
        center = ((bbox["minX"] + bbox["maxX"]) / 2, (bbox["minY"] + bbox["maxY"]) / 2)
        centroid = polygon_centroid(outline["samples"])
        basis = "area centroid of the sampled outline (approximates MD's mesh centroid)"
        if centroid is None:
            centroid, basis = center, "bbox center (outline area is zero)"
        return {"origin_x_abs": centroid[0] - width / 2, "origin_top_y_abs": centroid[1] + height / 2,
                "centroid_abs": list(centroid), "centroid_basis": basis, "bbox_abs": bbox,
                "bbox_center_offset_mm": math.dist(centroid, center), "outline": outline["samples"],
                "outline_basis": outline["basis"], "curved_outline": outline["curved"],
                "native_frame": "pseudo-bounding-box: mm, X right, Y down, origin = mesh centroid - half bbox extents (CLO docs)"}

    @staticmethod
    def to_native(frame, x, y):
        return (x - frame["origin_x_abs"], frame["origin_top_y_abs"] - y)

    @staticmethod
    def to_absolute(frame, x, y):
        return (x + frame["origin_x_abs"], frame["origin_top_y_abs"] - y)

    @staticmethod
    def frame_record(frame):
        return {key: value for key, value in frame.items() if key != "outline"}

    def landing(self, frame, point, extra_tolerance=0.0):
        """Whether an absolute point lies on the pattern (inside or within tolerance of the outline)."""
        outline = frame["outline"]
        tolerance = 3.0 + frame["bbox_center_offset_mm"] + extra_tolerance
        if frame["curved_outline"]:
            bbox = frame["bbox_abs"]
            tolerance += 0.02 * max(bbox["maxX"] - bbox["minX"], bbox["maxY"] - bbox["minY"])
        inside = point_in_polygon(point, outline)
        distance = boundary_distance(point, outline)
        return {"inside_outline": inside, "distance_to_outline_mm": distance, "tolerance_mm": tolerance,
                "on_pattern": inside or distance <= tolerance, "point_abs": list(point)}

    def resolve_frame_point(self, index, x, y, frame_name):
        """Return (native_xy, absolute_xy or None, frame or None, frame_error)."""
        try:
            frame = self.pattern_frame(index)
        except BridgeError as exc:
            if frame_name == "absolute":
                raise BridgeError("precondition_failed", "frame=absolute requires readable pattern outline/bounds", {"reason": str(exc)})
            return (x, y), None, None, exc.code + ": " + str(exc)
        if frame_name == "absolute":
            return self.to_native(frame, x, y), (x, y), frame, None
        if frame_name == "absolute_native":
            # Hypothesis probe: some placement calls may take the absolute pattern_2d frame
            # directly (live: MovePatternPoint does). Pass through, check landing in absolute.
            return (x, y), (x, y), frame, None
        return (x, y), self.to_absolute(frame, x, y), frame, None

    def fabric_index(self, value):
        """Global fabric index; GetFabricStyleNameList guards the unreliable count."""
        count = self.api("fabric_api", "GetFabricCount", False)
        names, _ = self.try_api("fabric_api", "GetFabricStyleNameList")
        if isinstance(names, list):
            count = max(count, len(names))
        if not 0 <= value < count:
            raise BridgeError("object_not_found", "Invalid fabric index", {"index": value, "fabric_count": count})
        return int(value)

    def staging_dir(self, suffix=""):
        directory = _safe_runtime(self.root, "staging") / (self.operation_id + suffix)
        directory.mkdir(mode=0o700, exist_ok=bool(suffix))
        return directory

    def promote_tree(self, stage, target, overwrite):
        """Publish every staged file at the same relative layout next to target."""
        files = sorted(item for item in stage.rglob("*") if item.is_file() or item.is_symlink())
        self.verify(not any(item.is_symlink() for item in files), "Native export produced a symlink")
        pairs = [(item, (target.parent / item.relative_to(stage)).resolve()) for item in files]
        self.verify(all(_contained(dest, self.root) for _, dest in pairs), "Export companion destination escaped the workspace")
        self.verify(not any(part.casefold() in PROTECTED_ARTIFACT_DIRS for _, dest in pairs for part in dest.relative_to(self.root).parts),
                    "Export companion destination is a protected adapter directory")
        reused = set()
        if not overwrite:
            # The main file must be new; companions (textures) another export already published
            # byte-identically in the same folder are reused instead of blocking the export.
            existing = []
            for source, dest in pairs:
                if not dest.exists():
                    continue
                if dest != target.resolve() and dest.is_file() and not dest.is_symlink() and file_sha256(dest) == file_sha256(source):
                    reused.add(dest)
                else:
                    existing.append(str(dest))
            self.verify(not existing, "Export output or a differing companion already exists")
            # Reuse covers shared companions only: an export that would write nothing new is a re-export.
            self.verify(len(reused) < len(pairs), "Export output already exists (every file is already published)")
        artifacts = []
        for source, dest in pairs:
            if dest in reused:
                artifacts.append({"path": str(dest), "bytes": dest.stat().st_size, "sha256": file_sha256(dest), "reused_identical_companion": True})
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            artifacts.append(self.promote(source, dest, overwrite))
        return artifacts

    # ------------------------------------------------------------------
    # Simulation
    # ------------------------------------------------------------------
    def simulation_quality(self):
        value, reason = self.try_api("utility_api", "GetSimulationQuality")
        if reason is not None:
            return {"available": False, "reason": reason}
        if not isinstance(value, (list, tuple)) or len(value) != 2:
            return {"available": False, "reason": "unexpected native return shape", "raw": repr(value)[:200]}
        try:
            quality, mode = self.as_int(value[0]), self.as_int(value[1])
        except ValueError:
            return {"available": False, "reason": "native quality pair is not integral", "raw": repr(value)[:200]}
        return {"available": True, "quality": SIM_QUALITY_NAMES.get(quality), "mode": SIM_MODE_NAMES.get(mode), "raw": [quality, mode]}

    def apply_quality(self, command):
        if "quality" not in command and "mode" not in command:
            return None
        current = self.simulation_quality()
        quality = command.get("quality") or (current.get("quality") if current.get("available") else None)
        if quality is None:
            raise BridgeError("invalid_arguments", "quality is required when the current simulation quality cannot be read")
        mode = command.get("mode") or ("gpu" if quality == "gpu_fast" else current.get("mode") if current.get("available") and current.get("mode") else "cpu")
        if quality == "gpu_fast" and mode != "gpu":
            raise BridgeError("invalid_arguments", "quality=gpu_fast requires mode=gpu")
        self.mutate("utility_api", "SetSimulationQuality", SIM_QUALITY[quality], SIM_MODE[mode])
        after = self.simulation_quality()
        checks = {}
        if after.get("available"):
            self.record_check(checks, "mode", SIM_MODE[mode], after["raw"][1], "int")
            if quality == "gpu_fast":
                # CLO docs list readback types 0..2 only; preset 3 echo is unverified.
                checks["quality"] = {"status": "readback_unavailable", "expected": SIM_QUALITY[quality], "actual": after["raw"][0],
                                     "reason": "GetSimulationQuality documents types 0..2; gpu_fast echo semantics unverified"}
            else:
                self.record_check(checks, "quality", SIM_QUALITY[quality], after["raw"][0], "int")
        else:
            checks["quality"] = {"status": "readback_unavailable", "expected": SIM_QUALITY[quality], "reason": after.get("reason")}
            checks["mode"] = {"status": "readback_unavailable", "expected": SIM_MODE[mode], "reason": after.get("reason")}
        applied = {"requested": {"quality": quality, "mode": mode}, "native_arguments": [SIM_QUALITY[quality], SIM_MODE[mode]],
                   "before": current, "after": after, "checks": checks}
        self.settle_checks(checks, {"quality": applied}, "Simulation quality readback mismatch")
        return applied

    def simulation_settings(self, command):
        fields = [entry for entry in SIM_SETTINGS if entry[0] in command]
        if not fields and "quality" not in command and "mode" not in command:
            raise BridgeError("invalid_arguments", "Provide at least one simulation setting")
        if "cpu_count" in command:
            available = os.cpu_count() or 1
            if command["cpu_count"] > available:
                raise BridgeError("invalid_arguments", "cpu_count exceeds the logical CPU count", {"logical_cpus": available})
        quality = self.apply_quality(command)
        applied = {}
        for field, setter, conversion in fields:
            value = command[field]
            native = conversion[value] if isinstance(conversion, dict) else int(value) if conversion == "int" else float(value) if conversion == "float" else bool(value)
            self.mutate("utility_api", setter, native)
            applied[field] = {"requested": value, "native_argument": native, "native_call": "utility_api." + setter,
                              "readback": "unavailable: no native getter in MD 2026.1.149 and 2026.1.219"}
        quality_matched = quality is not None and all(check["status"] == "matched" for check in quality["checks"].values())
        level = "verified" if quality_matched and not applied else "observed"
        unverified = [field for field in applied] + ["solver effect of each setting", "persistence across project reload"]
        if quality is not None and quality["requested"]["quality"] == "gpu_fast":
            unverified.append("gpu_fast quality readback semantics")
            level = "observed"
        result = {"quality": quality, "settings": applied, "current_quality": self.simulation_quality(),
                  "order": "quality preset first (a preset may overwrite parameters), then explicit settings",
                  "scope": "native calls returned; only quality/mode have a native getter"}
        return result, self.verification(level, ["native_setters_returned", "quality_mode_readback" if quality else "no_quality_change"],
                                         "native_readback" if level == "verified" else "native_return_only", unverified)

    # Cheapest garment-only probe: no avatar, fabric/MTL textures, bake, unified
    # UVs, hidden objects, inner shapes, cameras, lights, metadata or colorways.
    PROBE_OPTIONS = {"bExportGarment": True, "bExportAvatar": False, "bExportFabric": False, "bSingleObject": False,
                     "bThin": True, "bSaveInZip": False, "bSaveColorWays": False, "bSaveColorWaysSingleFile": False,
                     "bCreateUnifiedTexture": False, "bUnifiedUVCoordinates": False, "bClothUnifiedUVCoordinates": False,
                     "bAvatarUnifiedUVCoordinates": False, "bIncludeHiddenObject": False, "bIncludeInnerShape": False,
                     "bIncludeAvatarShape": False, "bMetaData": False, "bExportLight": False, "bCreateCamera": False,
                     "bEmbedded": False, "bDiffuseColorCombined": False, "bOpacityMap": False, "bTrace2DPatternsUVMap": False,
                     "bCreateMetallicRoughnessMap": False, "scale": 1.0}

    def probe_export_options(self, overrides=None):
        options = self.native_object("ImportExportOption")
        for prop, value in {**self.PROBE_OPTIONS, **(overrides or {})}.items():
            # Required core flags are always set; optional cost flags only when exposed.
            if prop in ("bExportGarment", "bExportAvatar", "bExportFabric", "bSingleObject", "bThin", "bSaveInZip",
                        "bSaveColorWays", "bCreateUnifiedTexture", "bUnifiedUVCoordinates", "scale") or hasattr(options, prop):
                setattr(options, prop, value)
        options.weldType = self.native_enum("FULLY_UNWELDED", "WELD_TYPE")
        return options

    def obj_probe(self):
        """Export a garment-only OBJ to one reused staging path and read ordered vertex positions."""
        directory = self.staging_dir("-probe")
        self.probe_count = getattr(self, "probe_count", 0) + 1
        target = directory / "probe.obj"
        options = self.probe_export_options()
        self.check_deadline("convergence probe export")
        self._write_journal("probe_export", native_call="export_api.ExportOBJ", probe=self.probe_count)
        try:
            self.api("export_api", "ExportOBJ", str(target), options)
            if not target.is_file() or target.is_symlink():
                return None, "probe OBJ was not written"
            values = obj_vertices(target)
        except BridgeError:
            raise
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            return None, "probe OBJ unreadable: " + str(exc)[:200]
        except Exception as exc:
            return None, "native probe export raised " + type(exc).__name__
        finally:
            for item in directory.iterdir():
                if item.is_file() and not item.is_symlink():
                    item.unlink()
        if not values:
            return None, "probe OBJ contains no vertices"
        return values, None

    def sim_probe(self, method):
        if method == "cloth_positions":
            values, reason = self.read_cloth_positions()
            if not values:
                return None, reason or "GetClothPositions returned no positions"
            return array("d", values), None
        if method == "obj_export":
            return self.obj_probe()
        return None, "no probe requested"

    def simulation_run(self, command):
        if self.before["pattern_count"] == 0:
            raise BridgeError("precondition_failed", "Simulation requires at least one pattern")
        total = int(command["total_steps"])
        chunk = int(command.get("chunk_steps", 100))
        threshold = command.get("settle_threshold_mm")
        requested_probe = command.get("convergence_probe", "auto" if threshold is not None else "none")
        min_steps = int(command.get("min_steps", 0))
        settle_chunks = int(command.get("settle_chunks", 2))
        every = int(command.get("probe_every_chunks", 1))
        if every != 1 and requested_probe == "none":
            raise BridgeError("invalid_arguments", "probe_every_chunks requires a convergence probe")
        if min_steps > total:
            raise BridgeError("invalid_arguments", "min_steps must not exceed total_steps")
        if threshold is not None and requested_probe == "none":
            raise BridgeError("invalid_arguments", "settle_threshold_mm requires a convergence probe")
        started = time.time()
        quality = self.apply_quality(command)
        probe_reasons = {}
        method, previous = "none", None
        candidates = {"auto": ["cloth_positions", "obj_export"], "cloth_positions": ["cloth_positions"],
                      "obj_export": ["obj_export"], "none": []}[requested_probe]
        probe_seconds = 0.0
        calibration = min(10, chunk, total)
        chunks, done, per_step, consecutive = [], 0, None, 0
        stop_reason, converged = None, (False if threshold is not None else None)
        returned_true = True
        probes_run, since_probe, interval_full = 0, 0, True
        for candidate in candidates:
            began = time.time()
            try:
                positions, reason = self.sim_probe(candidate)
            except BridgeError as exc:
                if exc.code != "incomplete":
                    raise
                stop_reason = "deadline"
                break
            if positions is not None:
                method, previous, probe_seconds = candidate, positions, time.time() - began
                probes_run += 1
                break
            probe_reasons[candidate] = reason

        def summary():
            displacements = [c["max_displacement_mm"] for c in chunks if c.get("max_displacement_mm") is not None]
            return {"requested_steps": total, "steps_completed": done, "chunk_steps": chunk,
                    "calibration_chunk_steps": calibration, "chunks": chunks, "chunk_count": len(chunks),
                    "elapsed_seconds": round(time.time() - started, 4), "stop_reason": stop_reason or "in_progress",
                    "converged": converged, "settle_threshold_mm": threshold, "settle_chunks": settle_chunks, "min_steps": min_steps,
                    "convergence_probe_requested": requested_probe, "convergence_probe_used": method,
                    "convergence_observable": bool(displacements), "probe_unavailable_reasons": probe_reasons,
                    "last_max_displacement_mm": displacements[-1] if displacements else None,
                    "probe_every_chunks": every, "probes_run": probes_run,
                    "convergence_rule": ("max vertex displacement between consecutive probes (each probe interval spans probe_every_chunks "
                                         "full chunks, conservative) stays below settle_threshold_mm for settle_chunks probes") if threshold is not None else None,
                    "cloth_positions_binding": "GetClothPositions(List[float]) -> None never fills the caller's list in MD 2026.1.149 and 2026.1.219 (pybind copy); OBJ probe is the fallback",
                    "displacement_units": "cloth_positions: native mm; obj_export: OBJ units at scale 1.0 (expected mm, host unit audit pending)" if method != "none" else None,
                    "quality": quality, "simulate_returned_true_per_chunk": returned_true,
                    "garment_quality_verified": False, "cancellation": "md_job_cancel stops it at the next chunk boundary"}

        while done < total and stop_reason is None:
            if self.cancel_requested():
                stop_reason = "cancelled"
                break
            planned = min(calibration if not chunks else chunk, total - done)
            probe_due = method != "none" and (since_probe + 1 >= every or done + planned >= total)
            budget = self.remaining() - self.finish_reserve() - (1.5 * probe_seconds if probe_due else 0.0)
            if per_step is not None and per_step > 0:
                planned = min(planned, int(budget / (1.5 * per_step)))
            if planned < 1 or budget <= 0:
                stop_reason = "deadline"
                break
            began = time.time()
            try:
                returned = self.mutate("utility_api", "Simulate", planned)
            except BridgeError as exc:
                if exc.code != "incomplete":
                    raise
                stop_reason = "deadline"
                break
            elapsed = time.time() - began
            if returned is not True:
                returned_true = False
                stop_reason = "native_returned_false"
                failed = summary()
                failed["failed_chunk_steps"] = planned
                failed["failed_chunk_progress"] = "unknown: native Simulate did not return True"
                raise BridgeError("verification_failed", "Native Simulate did not return True", {"steps_completed_before_failed_chunk": done}, failed)
            done += planned
            per_step = max(per_step or 0.0, elapsed / planned)
            self._write_journal("chunk_completed", steps_completed=done, requested_steps=total)
            record = {"index": len(chunks), "steps": planned, "seconds": round(elapsed, 4), "steps_completed_total": done}
            since_probe += 1
            # A probe interval is eligible only when every chunk in it was a full,
            # non-calibration chunk.
            interval_full = interval_full and record["index"] > 0 and planned == chunk
            if method != "none" and (since_probe >= every or done >= total):
                began = time.time()
                try:
                    positions, reason = self.sim_probe(method)
                except BridgeError as exc:
                    if exc.code != "incomplete":
                        raise
                    chunks.append(record)
                    stop_reason = "deadline"
                    break
                probe_seconds = time.time() - began
                probes_run += 1
                record["probed"] = True
                record["probe_interval_chunks"] = since_probe
                if positions is None:
                    record["probe_error"] = reason
                    consecutive = 0
                else:
                    distance = max_displacement(previous, positions)
                    record["vertex_count"] = len(positions) // 3
                    record["max_displacement_mm"] = distance
                    if distance is None:
                        record["probe_note"] = "vertex count changed or no baseline; displacement not comparable"
                    previous = positions
                    if threshold is not None:
                        eligible = interval_full and since_probe == every and done >= min_steps and distance is not None
                        consecutive = consecutive + 1 if eligible and distance < threshold else 0
                since_probe, interval_full = 0, True
            elif method != "none":
                record["probed"] = False
            chunks.append(record)
            if threshold is not None and consecutive >= settle_chunks:
                converged, stop_reason = True, "converged"
                break
        if stop_reason is None:
            stop_reason = "completed"
        result = summary()
        if stop_reason == "cancelled":
            raise BridgeError("cancelled", "Cancelled by md_job_cancel after " + str(done) + " of " + str(total) + " simulation steps",
                              {"steps_completed": done, "requested_steps": total}, result)
        if stop_reason == "deadline":
            if not self.mutated:
                raise BridgeError("expired", "Request deadline leaves no time for a simulation chunk")
            raise BridgeError("incomplete", "Request deadline reached after " + str(done) + " completed simulation steps",
                              {"steps_completed": done, "requested_steps": total}, result)
        checks = ["native_simulate_returned_true_per_chunk", "exact_completed_step_count"]
        if result["convergence_observable"]:
            checks.append("max_vertex_displacement_between_chunks_measured_by_" + method)
        if converged:
            checks.append("settle_threshold_met_for_consecutive_chunks")
        unverified = ["garment fit and drape quality", "solver internal residuals"]
        if not result["convergence_observable"]:
            unverified.append("convergence (no cloth position probe available)")
        if method == "obj_export":
            unverified.append("OBJ probe unit scale equals millimetres")
        return result, self.verification("observed", checks, "native_return_and_probe_measurement" if result["convergence_observable"] else "native_return_only", unverified)

    # ------------------------------------------------------------------
    # Pattern physics
    # ------------------------------------------------------------------
    def pattern_physics(self, index):
        values, unavailable = {}, {}
        readers = (("layer", "GetPatternLayer", self.as_int),
                   ("additional_collision_thickness_mm", "GetAddlThicknessCollisionValue", self.as_float),
                   ("solidify", "IsPatternPieceSolidify", self.as_bool),
                   ("solidify_strengthen", "GetPatternPieceSolidifyStrengthen", self.as_float),
                   ("grain_direction_deg", "GetPatternPieceGrainDirection", self.as_float),
                   ("particle_distance_mm", "GetParticleDistanceOfPattern", self.as_float),
                   ("archived", "GetPatternArchiveState", self.as_bool),
                   ("uv_back_expansion", "GetBackUVExpansion", self.as_bool),
                   ("uv_side_expansion", "GetSideUVExpansion", self.as_bool))
        for field, name, convert in readers:
            value, reason = self.try_api("pattern_api", name, index)
            if reason is not None:
                unavailable[field] = reason
                continue
            try:
                values[field] = convert(value)
            except ValueError as exc:
                unavailable[field] = str(exc)
        shrinkage, reason = self.try_api("pattern_api", "GetShrinkagePercentage", index)
        if reason is None and isinstance(shrinkage, dict):
            values["shrinkage_native"] = shrinkage
            values["shrinkage_width_pct"] = self.map_number(shrinkage, ("width", "weft"))
            values["shrinkage_height_pct"] = self.map_number(shrinkage, ("height", "warp"))
        else:
            unavailable["shrinkage"] = reason or "unexpected native return type"
        mesh, reason = self.try_api("pattern_api", "GetMeshCountByType", index)
        if reason is None and isinstance(mesh, dict):
            values["mesh_counts_native"] = mesh
            mesh_type = self.map_field(mesh, ("type",))
            values["mesh_type"] = str(mesh_type) if mesh_type is not None else None
        else:
            unavailable["mesh_counts"] = reason or "unexpected native return type"
        if "solidify_strengthen" in values:
            values["solidify_strengthen_unset_sentinel"] = math.isclose(values["solidify_strengthen"], SOLIDIFY_UNSET_SENTINEL, abs_tol=1e-3)
        values["write_only_without_getter"] = list(PHYSICS_WRITE_ONLY)
        values["unavailable"] = unavailable
        values["units"] = {"additional_collision_thickness_mm": "native value; millimetres assumed (API length convention), unverified",
                           "grain_direction_deg": "degrees"}
        return values

    def set_pattern_physics(self, command):
        targets = self.pattern_targets(command)
        fields = [entry for entry in PHYSICS_FIELDS if entry[0] in command]
        if not fields:
            raise BridgeError("invalid_arguments", "Provide at least one pattern physics property")
        bulk_distance = "particle_distance_mm" in command and command.get("all_patterns") is True
        applied = []
        self._write_journal("dispatching_batch", native_call="pattern_api.physics_batch", targets=len(targets),
                            fields=[entry[0] for entry in fields])
        try:
            if bulk_distance:
                self.mutate("pattern_api", "SetParticleDistanceOfPatterns", float(command["particle_distance_mm"]), journal=False)
                applied.append({"index": "all", "field": "particle_distance_mm", "native_call": "SetParticleDistanceOfPatterns"})
            for index in targets:
                for field, setter, kind in fields:
                    if field == "particle_distance_mm" and bulk_distance:
                        continue
                    value = command[field]
                    native = {"Triangle": "Triangle", "Quad": "Quad"}[value] if field == "mesh_type" else int(value) if kind == "int" else bool(value) if kind == "bool" else float(value)
                    self.mutate("pattern_api", setter, index, native, journal=False)
                    applied.append({"index": index, "field": field, "native_call": setter})
        except BridgeError as exc:
            if exc.code != "incomplete":
                raise
            progress = {"applied": applied, "targets": targets, "next_native_call_executed": False}
            raise BridgeError("incomplete", "Request deadline reached during pattern physics updates", progress, progress)
        self._write_journal("native_returned", native_call="pattern_api.physics_batch", applied=len(applied))
        checks, rows = {}, []
        for index in targets:
            physics = self.pattern_physics(index)
            rows.append({"index": index, "physics": physics})
            for field, _, kind in fields:
                key = str(index) + "." + field
                if field in PHYSICS_WRITE_ONLY:
                    checks[key] = {"status": "readback_unavailable", "expected": command[field], "reason": "no native getter"}
                    continue
                self.record_check(checks, key, command[field], physics.get(field), kind,
                                  physics["unavailable"].get(field) or ("native map does not expose this field" if field in ("mesh_type", "shrinkage_width_pct", "shrinkage_height_pct") else None))
        result = {"targets": targets, "requested": {entry[0]: command[entry[0]] for entry in fields},
                  "bulk_particle_distance": bulk_distance, "native_calls": len(applied), "patterns": rows, "checks": checks,
                  "workflow_note": "Layers above 0 are a build-time aid; collapse trims to layer 0 and re-simulate before final export (community-measured)."}
        level = self.settle_checks(checks, result, "Pattern physics readback mismatch")
        self.require_identity_preserved(result)
        unverified = sorted({field for field, _, _ in fields if field in PHYSICS_WRITE_ONLY})
        if "mesh_type" in command:
            unverified.append("mesh_type changes simulation mesh (CLO docs: 'Set mesh type to get mesh count information')")
        if "additional_collision_thickness_mm" in command:
            unverified.append("additional collision thickness unit (mm assumed)")
        if bulk_distance:
            unverified.append("SetParticleDistanceOfPatterns scope (all vs selected) beyond per-pattern readback")
        unverified.append("simulation effect")
        return result, self.verification(level, ["per_pattern_native_getter_readback", "native_uuid_order_preserved"], "native_readback", unverified)

    # ------------------------------------------------------------------
    # Scene exports (OBJ option builder shared with FBX/Alembic/USD)
    # ------------------------------------------------------------------
    def weld_value(self, weld):
        return self.native_enum(WELD_NATIVE[weld], "WELD_TYPE")

    def export_options(self, command, fmt):
        texture_bake = command.get("texture_bake", False)
        unified = command.get("unified_uv", False)
        if texture_bake and not unified:
            raise BridgeError("invalid_arguments", "texture_bake=true requires unified_uv=true")
        # Schema defaults (texture_size 1024) are echoed by MCP servers/clients; only real values conflict.
        for key in self.explicit(command, BAKE_ONLY_FIELDS):
            if not texture_bake:
                raise BridgeError("invalid_arguments", key + " is only permitted with texture_bake=true")
        options = self.native_object("ImportExportOption")
        requested_maps = command.get("bake_maps", {})
        maps = dict(BAKE_MAP_DEFAULTS)
        maps.update({name: value for name, value in requested_maps.items() if name in maps})
        metallic_roughness = requested_maps.get("metallic_roughness")
        bake_props = {native: maps[name] for name, native in BAKE_MAPS}
        if texture_bake:
            if not any(maps.values()) and not metallic_roughness:
                raise BridgeError("invalid_arguments", "texture_bake requires at least one bake map")
            boolean = ["bCreateUnifiedTexture", *bake_props]
            if metallic_roughness is not None:
                boolean.append("bCreateMetallicRoughnessMap")
            if "bake_margin_relative" in command:
                boolean.append("unifiedTextureBakeRelateive")
            for prop in boolean:
                if not hasattr(options, prop) or type(getattr(options, prop)) is not bool:
                    raise BridgeError("unsupported_host_option", "Native texture bake requires the exposed Boolean option " + prop)
            numeric = ["unifiedTextureSize"] + (["unifiedTextureBakeMargin"] if "bake_margin_native" in command else []) \
                + (["unifiedTextureFillSeamSize"] if "bake_fill_seam_size_native" in command else [])
            for prop in numeric:
                value = getattr(options, prop, None)
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                    raise BridgeError("unsupported_host_option", "Native texture bake requires a finite numeric " + prop + " option")
        core = {"bExportGarment": True, "bExportAvatar": command.get("include_avatar", False), "bExportFabric": True,
                "bSingleObject": command.get("single_object", False), "bThin": command.get("thin", True), "bSaveInZip": False,
                "bSaveColorWays": False, "bCreateUnifiedTexture": texture_bake, "bUnifiedUVCoordinates": unified,
                "scale": command.get("scale", DEFAULT_EXPORT_SCALE.get(fmt, 1.0))}
        for prop, value in core.items():
            setattr(options, prop, value)
        extra = {}
        if texture_bake:
            for prop, value in bake_props.items():
                setattr(options, prop, value)
            options.unifiedTextureSize = float(command.get("texture_size", 1024))
            if metallic_roughness is not None:
                options.bCreateMetallicRoughnessMap = bool(metallic_roughness)
                extra["bCreateMetallicRoughnessMap"] = bool(metallic_roughness)
            if "bake_margin_native" in command:
                options.unifiedTextureBakeMargin = float(command["bake_margin_native"])
                extra["unifiedTextureBakeMargin"] = float(command["bake_margin_native"])
            if "bake_margin_relative" in command:
                options.unifiedTextureBakeRelateive = bool(command["bake_margin_relative"])
                extra["unifiedTextureBakeRelateive"] = bool(command["bake_margin_relative"])
            if "bake_fill_seam_size_native" in command:
                options.unifiedTextureFillSeamSize = int(command["bake_fill_seam_size_native"])
                extra["unifiedTextureFillSeamSize"] = int(command["bake_fill_seam_size_native"])
        weld = command.get("weld", "unwelded" if fmt == "obj" else "fully_unwelded")
        options.weldType = self.weld_value(weld)
        # MD 2026 exposes a separate garment flag. The documented general
        # flag alone had no measurable effect in the first live A/B export.
        cloth_uv_available = hasattr(options, "bClothUnifiedUVCoordinates")
        if cloth_uv_available:
            if type(options.bClothUnifiedUVCoordinates) is not bool:
                raise BridgeError("unsupported_host_option", "MD 2026 garment unified-UV option is not Boolean")
            options.bClothUnifiedUVCoordinates = unified
        elif unified:
            raise BridgeError("unsupported_host_option", "MD 2026 garment unified-UV option is unavailable; refusing an unverified unified export")
        return options, {"bake_props": bake_props, "extra": extra, "cloth_uv_available": cloth_uv_available,
                         "texture_bake": texture_bake, "unified": unified, "maps": maps, "weld": weld,
                         "metallic_roughness": metallic_roughness}

    def apply_extra_export_options(self, options, command, fmt):
        """Optional flags, export translation and a pattern subset; returns {native field: value} as applied."""
        applied = {}
        for field, (prop, formats) in EXPORT_EXTRA_FLAGS.items():
            if field in command:
                if fmt not in formats:
                    raise BridgeError("invalid_arguments", field + " is not available for " + fmt.upper() + " export")
                applied[prop] = bool(command[field])
        for prop, value in applied.items():
            self.set_option(options, prop, value)
        return applied

    def apply_scene_export_options(self, options, command, fmt):
        applied = {"bIncludeHiddenObject": command.get("include_hidden", False)}
        axes = [key for key in ("axis_x", "axis_y", "axis_z") if key in command]
        if axes:
            if len(axes) != 3 or sorted(command[key] for key in ("axis_x", "axis_y", "axis_z")) != [0, 1, 2]:
                raise BridgeError("invalid_arguments", "axis_x, axis_y and axis_z must be given together as a permutation of 0, 1, 2")
            applied.update(axisX=int(command["axis_x"]), axisY=int(command["axis_y"]), axisZ=int(command["axis_z"]))
        for field, prop in (("invert_x", "bInvertX"), ("invert_y", "bInvertY"), ("invert_z", "bInvertZ")):
            if field in command:
                applied[prop] = bool(command[field])
        if fmt == "fbx":
            avatar_animation = [field for field in ("fbx_avatar_joint_animation", "fbx_avatar_cache_animation", "fbx_avatar_blendshape_animation") if command.get(field)]
            if avatar_animation and not command.get("include_avatar", False):
                raise BridgeError("invalid_arguments", "Avatar animation export requires include_avatar=true", {"fields": avatar_animation})
            for field, prop in (("fbx_cloth_cache_animation", "bCreateClothCacheAnimation"), ("fbx_avatar_joint_animation", "bCreateAvatarJointAnimation"),
                                ("fbx_avatar_cache_animation", "bCreateAvatarCacheAnimation"), ("fbx_avatar_blendshape_animation", "bCreateAvatarBlendShapeAnimation"),
                                ("embed_textures", "bEmbedded")):
                if field in command:
                    applied[prop] = bool(command[field])
            if "fbx_sdk_version_native" in command:
                applied["fbxSdkVersion"] = int(command["fbx_sdk_version_native"])
        for prop, value in applied.items():
            self.set_option(options, prop, value)
        applied.update(self.apply_extra_export_options(options, command, fmt))
        return applied

    def usd_options(self, command):
        usd = self.native_object("ExportUSDOption")
        applied = {}
        for field, prop, convert in (("meters_per_unit", "m_metersPerUnit", float), ("up_axis_native", "m_upAxis", int),
                                     ("export_simulation_data", "m_bExportSimulationData", bool), ("assign_garment", "m_bAssignGarment", bool),
                                     ("assign_avatar", "m_bAssignAvatar", bool), ("garment_prim_path", "m_garmentPrimPath", str),
                                     ("avatar_prim_path", "m_avatarPrimPath", str)):
            if field in command:
                applied[prop] = convert(command[field])
        for prop, value in applied.items():
            self.set_option(usd, prop, value)
        observed = {prop: getattr(usd, prop, None) for prop in ("m_metersPerUnit", "m_upAxis", "m_bExportSimulationData", "m_bAssignGarment",
                                                                 "m_bAssignAvatar", "m_garmentPrimPath", "m_avatarPrimPath")}
        return usd, applied, observed

    def option_record(self, options, info, applied):
        props = ["bExportGarment", "bExportAvatar", "bExportFabric", "bSingleObject", "bThin", "bUnifiedUVCoordinates",
                 "bCreateUnifiedTexture", "scale", *applied]
        if info["cloth_uv_available"]:
            props.append("bClothUnifiedUVCoordinates")
        if info["texture_bake"]:
            props += [*info["bake_props"], "unifiedTextureSize", *info["extra"]]
        record = {prop: getattr(options, prop, None) for prop in dict.fromkeys(props)}
        record["weldType"] = info["weld"]
        return record

    def export_scene(self, command, fmt):
        if self.before["pattern_count"] == 0:
            raise BridgeError("precondition_failed", fmt.upper() + " export requires garment patterns")
        target = self.artifact_path(command["path"], EXPORT_EXTENSIONS[fmt])
        overwrite = command.get("overwrite", False)
        options, info = self.export_options(command, fmt)
        applied = self.apply_scene_export_options(options, command, fmt)
        usd, usd_applied, usd_observed = self.usd_options(command) if fmt == "usd" else (None, {}, {})
        source_options = self.option_record(options, info, applied)
        staged = self.stage_path(target, overwrite)
        arguments = (str(staged), options) + ((usd,) if fmt == "usd" else ())
        returned = self.mutate("export_api", EXPORT_NATIVE[fmt], *arguments)
        self.verify(isinstance(returned, (list, tuple)) and all(isinstance(item, str) for item in returned),
                    "Native export did not return a list of file paths")
        returned = [item for item in returned if item]
        self.verify(staged.is_file() and not staged.is_symlink() and staged.stat().st_size > 0,
                    "Expected native export output was not created at the staged path")
        escaped = [item for item in returned if not _contained(Path(item).resolve(), staged.parent)]
        if escaped:
            raise BridgeError("verification_failed", "Native export reported files outside the staging directory", {"files": escaped[:20]})
        magic = file_magic(staged, fmt)
        self.verify(magic is not None, "Exported file content does not match the " + fmt + " format magic bytes")
        suffix = target.suffix.lower()
        if fmt == "usd":
            self.verify(suffix == ".usd" or (suffix == ".usda" and magic["encoding"] == "usda") or (suffix == ".usdc" and magic["encoding"] == "usdc"),
                        "USD extension does not match its encoding")
        content, level, checks = {}, "observed", ["native_returned_file_list_within_staging", "format_magic_bytes", "artifact_size_and_sha256"]
        if fmt == "fbx" and magic["encoding"] == "binary":
            content = fbx_binary_summary(staged)
            if content.get("parsed"):
                self.verify(content["vertex_count"] > 0 and content["polygon_count"] > 0, "Binary FBX contains no geometry vertices or polygons")
                level = "verified"
                checks.append("fbx_binary_geometry_vertices_and_polygons_parsed")
        elif fmt == "usd" and magic["encoding"] == "usda":
            content = {"stage_metadata": usda_stage_metadata(staged)}
            checks.append("usda_stage_metadata_read")
        artifacts = self.promote_tree(staged.parent, target, overwrite)
        main = next(item for item in artifacts if Path(item["path"]) == target)
        unverified = ["axis/unit conventions in the target engine", "texture and material fidelity", "garment quality"]
        if fmt == "fbx" and not content.get("parsed"):
            unverified.append("geometry content (ASCII or unparsed FBX)")
        if fmt in ("alembic",) or (fmt == "usd" and magic["encoding"] != "usda"):
            unverified.append("scene content beyond format magic bytes")
        companions = [item for item in artifacts if item is not main]
        result = {"artifact": main, "artifacts": artifacts, "format": fmt, "file_format": magic,
                  "returned_files": [str(Path(item).resolve().relative_to(staged.parent)) for item in returned],
                  "source_options": source_options, "content_summary": content,
                  "scale": command.get("scale", DEFAULT_EXPORT_SCALE.get(fmt, 1.0)),
                  "units": ("Alembic has no unit metadata: file units = millimetres x scale (0.001 = metres, 0.1 = centimetres)" if fmt == "alembic"
                            else "native export scale; FBX UnitScaleFactor reported when parsed; independent unit audit required"),
                  "companion_files": len(companions),
                  "resource_paths_rewritten": False,
                  "resource_note": "Companion files are published at their staged relative layout; embedded absolute texture paths inside binary formats are not rewritten.",
                  "texture_bake_requested": info["texture_bake"], "texture_bake_maps_requested": info["maps"] if info["texture_bake"] else None}
        bounds = content.get("bounds_file_units") if fmt == "fbx" else None
        unit_cm = content.get("global_settings", {}).get("UnitScaleFactor") if fmt == "fbx" else None
        if bounds and isinstance(unit_cm, (int, float)) and unit_cm > 0:
            dims = [(bounds[axis][1] - bounds[axis][0]) * unit_cm / 100.0 for axis in ("x", "y", "z")]
            result["physical_dimensions_m"] = dims
            # A worn garment spans centimetres to ~2.5 m; anything else means a unit mismatch.
            if not 0.02 <= max(dims) <= 2.5:
                result["unit_warning"] = ("FBX extent %.3f m is implausible for a garment; check scale (MD writes mm values, "
                                          "declares cm: use scale 0.1)" % max(dims))
        if fmt == "usd":
            result["usd_options_applied"] = usd_applied
            result["usd_options_observed"] = usd_observed
            stage_metadata = content.get("stage_metadata", {})
            if "meters_per_unit" in command and "meters_per_unit" in stage_metadata:
                self.verify(math.isclose(stage_metadata["meters_per_unit"], float(command["meters_per_unit"]), rel_tol=1e-6),
                            "USDA metersPerUnit does not match the requested option")
                checks.append("usda_meters_per_unit_matches_request")
        return result, self.verification(level, checks, "file_verified", unverified)

    # ------------------------------------------------------------------
    # UV
    # ------------------------------------------------------------------
    def uv_space(self, index):
        raw, reason = self.try_api("pattern_api", "GetPatternUVSpace", index)
        if reason is not None:
            return {"available": False, "reason": reason}
        data = _native_json(raw)
        if not isinstance(data, dict) or str(data.get("status", "")).lower() in ("failed", "fail", "error"):
            return {"available": False, "native": data}
        result = {"available": True, "native": data, "tile": None, "bbox": None}
        tile, bbox = data.get("tile"), data.get("bbox")
        try:
            if isinstance(tile, dict):
                result["tile"] = [int(float(tile["x"])), int(float(tile["y"]))]
            if isinstance(bbox, dict):
                result["bbox"] = {key: float(bbox[key]) for key in ("x", "y", "width", "height") if key in bbox}
        except (KeyError, TypeError, ValueError):
            result["parse_error"] = "tile/bbox fields are not numeric"
        box = result["bbox"]
        if box and all(key in box for key in ("x", "y", "width", "height")):
            # MD's own tile is the floor of the bbox corner: live (2026-10-07) a piece placed exactly in tile (1, 0) had
            # y = -3e-05 and was reported as tile (1, -1). The tile of the bbox centre is the robust reading.
            result["center_tile"] = [int(math.floor((box["x"] + box["width"] / 2) / UV_TILE_UNITS)),
                                     int(math.floor((box["y"] + box["height"] / 2) / UV_TILE_UNITS))]
        return result

    def uv_rows(self, targets):
        rows = []
        for index in targets:
            back, back_reason = self.try_api("pattern_api", "GetBackUVExpansion", index)
            side, side_reason = self.try_api("pattern_api", "GetSideUVExpansion", index)
            rows.append({"index": index, "uv_space": self.uv_space(index),
                         "back_uv_expansion": back if back_reason is None else None,
                         "side_uv_expansion": side if side_reason is None else None})
        return rows

    def uv_get(self, command):
        targets = self.pattern_targets(command) if any(key in command for key in ("index", "indices", "all_patterns")) else list(range(self.before["pattern_count"]))
        rows = self.uv_rows(targets)
        return {"patterns": rows, "total": len(rows), "coordinate_scope": "native GetPatternUVSpace JSON (tile + bbox); units unverified"}, \
            self.verification("observed", ["native_uv_space_readback"], "native_readback", ["bbox units"])

    def preserved_core(self, before_core, result, message):
        after_core = self.core_snapshot()
        before_hash, after_hash = canonical_hash(before_core), canonical_hash(after_core)
        if before_hash != after_hash:
            raise BridgeError("verification_failed", message, {"before_core_sha256": before_hash, "after_core_sha256": after_hash,
                              "mismatched_sections": [key for key in before_core if before_core[key] != after_core.get(key)]}, result)
        return before_hash

    def uv_pack(self, command):
        count = self.before["pattern_count"]
        if not 1 <= count <= 1000:
            raise BridgeError("precondition_failed", "UV packing requires 1..1000 current patterns")
        rotations = list(command.get("rotation_angles_deg", [0]))
        if len(set(rotations)) != len(rotations):
            raise BridgeError("invalid_arguments", "rotation_angles_deg must be unique")
        before_core = self.core_snapshot(self.before)
        returned = self.mutate("utility_api", "UVPacking", True, bool(command.get("fix_scale_ratio", True)),
                               bool(command.get("advanced_search", False)), float(command.get("padding_native", 0.001)),
                               int(command.get("fidelity", 3)), [int(value) for value in rotations])
        rows = self.uv_rows(range(count))
        result = {"native_operation": "UVPacking", "all_patterns": True, "fix_scale_ratio": command.get("fix_scale_ratio", True),
                  "advanced_search": command.get("advanced_search", False), "padding_native": command.get("padding_native", 0.001),
                  "fidelity": command.get("fidelity", 3), "rotation_angles_deg": rotations, "native_returned": returned, "patterns": rows}
        self.verify(returned is True, "Native UVPacking did not return True")
        result["preserved_core_sha256"] = self.preserved_core(before_core, result, "UV packing changed observed 2D identity/material/sewing content")
        result["uv_space_bbox_check"] = self.uv_bbox_heuristics(rows)
        checks = ["native_uvpacking_returned_true", "observed_core_preserved", "native_uv_space_readback"]
        unverified = ["packing efficiency/texel density", "overlap-free layout",
                      "GetPatternUVSpace bbox units/origin (undocumented; reported as heuristics, not used for pass/fail)"]
        probe, reason = (None, "not requested")
        if command.get("verify_with_obj_probe", True):
            try:
                probe, reason = self.obj_uv_probe()
            except BridgeError as exc:
                if exc.code != "incomplete":
                    raise
                probe, reason = None, "request deadline reached before the UV range probe"
        result["exported_uv_range"] = probe if probe is not None else {"available": False, "reason": reason}
        result["all_uvs_within_unit_tile"] = probe["within_unit_tile"] if probe is not None else None
        result["uv_range_basis"] = ("staged garment-only OBJ export with unified garment UVs (vt records); authoritative for exported UVs"
                                    if probe is not None else "unavailable; GetPatternUVSpace bbox semantics are undocumented")
        if probe is not None:
            checks.append("exported_obj_vt_range_read")
            if probe["within_unit_tile"]:
                checks.append("exported_obj_uvs_within_unit_tile")
            else:
                unverified.append("exported UVs lie outside 0..1 (see exported_uv_range)")
        else:
            unverified.append("exported UV range")
        result["texture_bytes_compared"] = bool(self.before["native_scene"]["fabric_textures"].get("content_complete"))
        return result, self.verification("observed", checks, "native_return_and_readback", unverified)

    @staticmethod
    def uv_bbox_heuristics(rows):
        """Label GetPatternUVSpace bbox readings; the native JSON documents no units or origin."""
        boxes = [(row["index"], row["uv_space"].get("bbox"), row["uv_space"].get("tile")) for row in rows if row["uv_space"].get("available")]
        complete = [(i, box, tile) for i, box, tile in boxes if box and {"x", "y", "width", "height"} <= box.keys()]
        if not complete or len(complete) != len(rows):
            return {"evaluated": False, "reason": "bbox missing or incomplete for some patterns"}
        largest = max(max(abs(box["x"]), abs(box["y"]), abs(box["x"] + box["width"]), abs(box["y"] + box["height"])) for _, box, _ in complete)

        def within(test):
            return all(test(box, tile or [0, 0]) for _, box, tile in complete)
        eps = 1e-6
        return {"evaluated": True, "semantics": "undocumented (GetPatternUVSpace: tile + bbox x/y/width/height); heuristic only",
                "max_abs_value": largest,
                "values_look_normalized": largest <= 1.5,
                "min_corner_within_unit_tile": within(lambda b, t: b["x"] >= -eps and b["y"] >= -eps and b["x"] + b["width"] <= 1 + eps and b["y"] + b["height"] <= 1 + eps),
                "center_within_unit_tile": within(lambda b, t: b["x"] - b["width"] / 2 >= -eps and b["y"] - b["height"] / 2 >= -eps and b["x"] + b["width"] / 2 <= 1 + eps and b["y"] + b["height"] / 2 <= 1 + eps),
                "tile_relative_min_corner_within_unit_tile": within(lambda b, t: b["x"] - t[0] >= -eps and b["y"] - t[1] >= -eps and b["x"] - t[0] + b["width"] <= 1 + eps and b["y"] - t[1] + b["height"] <= 1 + eps)}

    def obj_uv_probe(self):
        """Export a garment-only OBJ with unified garment UVs to staging and read the vt range."""
        directory = self.staging_dir("-uvprobe")
        target = directory / "uv-probe.obj"
        options = self.probe_export_options({"bUnifiedUVCoordinates": True})
        if not hasattr(options, "bClothUnifiedUVCoordinates") or type(getattr(options, "bClothUnifiedUVCoordinates")) is not bool:
            return None, "MD 2026 garment unified-UV export flag is unavailable"
        options.bClothUnifiedUVCoordinates = True
        self.check_deadline("UV range probe export")
        self._write_journal("probe_export", native_call="export_api.ExportOBJ", probe="uv_range")
        count, lows, highs = 0, [math.inf, math.inf], [-math.inf, -math.inf]
        try:
            self.api("export_api", "ExportOBJ", str(target), options)
            if not target.is_file() or target.is_symlink():
                return None, "UV probe OBJ was not written"
            with target.open("r", encoding="utf-8", errors="strict") as stream:
                for line in stream:
                    if line.startswith("vt "):
                        fields = line.split()
                        uv = [float(fields[1]), float(fields[2]) if len(fields) > 2 else 0.0]
                        if not all(math.isfinite(v) for v in uv):
                            return None, "UV probe OBJ contains non-finite texture coordinates"
                        count += 1
                        for axis in (0, 1):
                            lows[axis], highs[axis] = min(lows[axis], uv[axis]), max(highs[axis], uv[axis])
        except BridgeError:
            raise
        except (OSError, ValueError, IndexError, UnicodeDecodeError) as exc:
            return None, "UV probe OBJ unreadable: " + str(exc)[:200]
        except Exception as exc:
            return None, "native UV probe export raised " + type(exc).__name__
        finally:
            for item in directory.iterdir():
                if item.is_file() and not item.is_symlink():
                    item.unlink()
        if not count:
            return None, "UV probe OBJ contains no vt records"
        eps = 1e-6
        return {"available": True, "vt_count": count, "u_range": [lows[0], highs[0]], "v_range": [lows[1], highs[1]],
                "within_unit_tile": lows[0] >= -eps and lows[1] >= -eps and highs[0] <= 1 + eps and highs[1] <= 1 + eps,
                "export_options": "garment only, unwelded, thin, bUnifiedUVCoordinates and bClothUnifiedUVCoordinates true, no fabric/bake"}, None

    def uv_udim(self, command):
        targets = list(command["indices"])
        if len(set(targets)) != len(targets):
            raise BridgeError("invalid_arguments", "indices must be unique")
        count = self.before["pattern_count"]
        for value in targets:
            if not 0 <= value < count:
                raise BridgeError("object_not_found", "Invalid pattern index", {"index": value})
        operation = command["operation"]
        before_core = self.core_snapshot(self.before)
        checks, native = {}, None
        if operation == "fit_to_udim":
            for key in self.explicit(command, ("tile_x", "tile_y", "offset_x", "offset_y", "allow_rotation", "scale", "padding")):
                raise BridgeError("invalid_arguments", key + " is only valid for operation=move_to_tile")
            if "udim" not in command:
                raise BridgeError("invalid_arguments", "operation=fit_to_udim requires udim")
            udim, fill = int(command["udim"]), float(command.get("fill_ratio", 1.0))
            expected = [(udim - 1001) % 10, (udim - 1001) // 10]
            native = []
            for index in targets:
                ok = self.mutate("pattern_api", "FitPatternUVToUDIM", index, udim, fill)
                native.append({"index": index, "returned": ok})
                self.verify(ok is True, "Native FitPatternUVToUDIM returned false for pattern " + str(index))
        elif operation == "move_to_tile":
            for key in self.explicit(command, ("udim", "fill_ratio")):
                raise BridgeError("invalid_arguments", key + " is only valid for operation=fit_to_udim")
            if "tile_x" not in command or "tile_y" not in command:
                raise BridgeError("invalid_arguments", "operation=move_to_tile requires tile_x and tile_y")
            expected = [int(command["tile_x"]), int(command["tile_y"])]
            raw = self.mutate("pattern_api", "MovePatternsToUVSpace", [int(i) for i in targets], expected[0], expected[1],
                              float(command.get("offset_x", 0.0)), float(command.get("offset_y", 0.0)),
                              bool(command.get("allow_rotation", False)), float(command.get("scale", 1.0)), float(command.get("padding", 0.0)))
            native = _native_json(raw)
            items = native.get("results") if isinstance(native, dict) else None
            if isinstance(items, list):
                failed = [item for item in items if isinstance(item, dict) and item.get("ok") is False]
                if failed:
                    raise BridgeError("verification_failed", "Native MovePatternsToUVSpace reported failed items", {"failed": failed[:50]})
        else:
            raise BridgeError("invalid_arguments", "Unknown UDIM operation")
        rows = self.uv_rows(targets)
        for row in rows:
            space = row["uv_space"]
            if space.get("available") and space.get("tile") is not None:
                checks[str(row["index"]) + ".tile"] = {"status": "matched" if space["tile"] == expected else "mismatch", "expected": expected, "actual": space["tile"]}
            else:
                checks[str(row["index"]) + ".tile"] = {"status": "readback_unavailable", "expected": expected}
        result = {"operation": operation, "indices": targets, "expected_tile": expected, "native": native, "patterns": rows, "checks": checks}
        if operation == "fit_to_udim":
            result.update(udim=command["udim"], fill_ratio=command.get("fill_ratio", 1.0))
        level = self.settle_checks(checks, result, "UV tile readback does not match the requested tile")
        result["preserved_core_sha256"] = self.preserved_core(before_core, result, "UDIM operation changed observed 2D identity/material/sewing content")
        return result, self.verification(level, ["native_uv_tile_readback", "observed_core_preserved"], "native_readback",
                                         ["placement within the tile", "fill ratio/padding units"])

    def uv_reset_2d(self, command):
        count = self.before["pattern_count"]
        if not 1 <= count <= 1000:
            raise BridgeError("precondition_failed", "UV reset requires 1..1000 current patterns")
        before_core = self.core_snapshot(self.before)
        before_rows = self.uv_rows(range(count))
        returned = self.mutate("utility_api", "ResetUVTo2DArrangement")
        self.verify(returned is None, "Native ResetUVTo2DArrangement returned an unexpected value")
        result = {"native_operation": "ResetUVTo2DArrangement", "patterns_before": before_rows, "patterns_after": self.uv_rows(range(count))}
        result["preserved_core_sha256"] = self.preserved_core(before_core, result, "UV reset changed observed 2D identity/material/sewing content")
        return result, self.verification("observed", ["native_returned", "observed_core_preserved", "native_uv_space_readback"],
                                         "native_return_and_readback", ["UV islands match the 2D arrangement"])

    def uv_expansion_set(self, command):
        targets = self.pattern_targets(command)
        if "back" not in command and "side" not in command:
            raise BridgeError("invalid_arguments", "Provide back and/or side")
        for index in targets:
            if "back" in command:
                self.mutate("pattern_api", "SetBackUVExpansion", index, bool(command["back"]), journal=len(targets) <= 20)
            if "side" in command:
                self.mutate("pattern_api", "SetSideUVExpansion", index, bool(command["side"]), journal=len(targets) <= 20)
        checks = {}
        for index in targets:
            for field, getter in (("back", "GetBackUVExpansion"), ("side", "GetSideUVExpansion")):
                if field in command:
                    value, reason = self.try_api("pattern_api", getter, index)
                    self.record_check(checks, str(index) + "." + field, command[field], value if reason is None else None, "bool", reason)
        result = {"targets": targets, "requested": {key: command[key] for key in ("back", "side") if key in command}, "checks": checks}
        level = self.settle_checks(checks, result, "UV expansion readback mismatch")
        self.require_identity_preserved(result)
        return result, self.verification(level, ["native_uv_expansion_getter_readback"], "native_readback", ["exported UV layout effect"])

    # ------------------------------------------------------------------
    # 3D view capture (camera is UI state; garment untouched)
    # ------------------------------------------------------------------
    def capture3d(self, command):
        views = list(command["views"])
        if len(set(views)) != len(views):
            raise BridgeError("invalid_arguments", "views must be unique")
        base = self.artifact_path(command["path_prefix"] + ".png", (".png",))
        overwrite = command.get("overwrite", False)
        targets = {view: base.with_name(base.stem + "_" + view + ".png") for view in views}
        if not overwrite:
            existing = [str(path) for path in targets.values() if path.exists()]
            if existing:
                raise BridgeError("file_exists", "Refusing to overwrite existing capture", {"paths": existing})
        method = command.get("capture_method", "thumbnail")
        stage = self.staging_dir()
        captured = []
        for view in views:
            self.ui_call("utility_api", "SetCamViewPoint", CAMERA_VIEWS[view])
            self.ui_call("utility_api", "Refresh3DWindow")
            readback, reason = self.try_api("utility_api", "GetViewPoint")
            staged = stage / targets[view].name
            returned = self.ui_call("export_api", "ExportThumbnail3D", str(staged))
            reported = [returned] if isinstance(returned, str) and returned else []
            relocated = False
            if not staged.is_file():
                source = next((Path(item) for item in reported if Path(item).is_file() and not Path(item).is_symlink()), None)
                if source is None:
                    raise BridgeError("capture_failed", "Native 3D capture produced no image file",
                                      {"view": view, "native_return": repr(returned)[:500], "captured_before_failure": [item["view"] for item in captured]})
                shutil.copyfile(source, staged)
                relocated = True
            info = png_info(staged)
            if info is None:
                raise BridgeError("capture_failed", "Native 3D capture is not a valid PNG", {"view": view})
            captured.append({"view": view, "staged": staged, "info": info, "relocated": relocated, "native_return": reported,
                             "view_point_readback_raw": readback if reason is None else None})
        if "final_view" in command:
            self.ui_call("utility_api", "SetCamViewPoint", CAMERA_VIEWS[command["final_view"]])
            self.ui_call("utility_api", "Refresh3DWindow")
        images = []
        for item in captured:
            targets[item["view"]].parent.mkdir(parents=True, exist_ok=True)
            artifact = self.promote(item["staged"], targets[item["view"]], overwrite)
            images.append({"path": artifact["path"], "view": item["view"], "sha256": artifact["sha256"], "bytes": artifact["bytes"],
                           "width": item["info"]["width"], "height": item["info"]["height"], "mime_type": "image/png",
                           "camera_view_index": CAMERA_VIEWS[item["view"]], "native_output_relocated": item["relocated"],
                           "view_point_readback_raw": item["view_point_readback_raw"]})
        distinct = len({image["sha256"] for image in images}) == len(images)
        result = {"images": images, "capture_method": method, "views_requested": views, "images_distinct": distinct,
                  "camera_state": "changed (UI state only); garment and document untouched",
                  "camera_readback": "GetViewPoint is reported raw; community measurement: it answers -1 regardless of view",
                  "final_view": command.get("final_view")}
        unverified = ["image shows the requested camera view", "camera pose readback"]
        if not distinct and len(images) > 1:
            unverified.append("camera actually moved (identical image bytes across views)")
        return result, self.verification("observed", ["native_camera_calls_returned", "png_magic_and_ihdr_dimensions", "artifact_size_and_sha256"],
                                         "file_verified", unverified)

    # ------------------------------------------------------------------
    # Fabric PBR material
    # ------------------------------------------------------------------
    def fabric_browser_context(self, include_unused=None):
        browser = self.native_object("ObjectBrowserContextOptions")
        browser.type = self.native_enum("OB_TYPE_FABRIC", "ObjectBrowserType")
        if include_unused is not None:
            browser.bIncludeUnusedObjects = bool(include_unused)
        return browser

    def object_browser_names(self, type_name, include_unused=True):
        """GetObjectBrowserItems names for one category, or (None, reason)."""
        try:
            browser = self.native_object("ObjectBrowserContextOptions")
            browser.type = self.native_enum(type_name, "ObjectBrowserType")
            browser.bIncludeUnusedObjects = bool(include_unused)
        except BridgeError as exc:
            return None, exc.code + ": " + str(exc)
        except Exception as exc:
            return None, type(exc).__name__ + ": " + str(exc)[:200]
        raw, reason = self.try_api("utility_api", "GetObjectBrowserItems", browser)
        if reason is not None:
            return None, reason
        data = _native_json(raw)
        names = data.get("ObjectNameList") if isinstance(data, dict) else None
        if not isinstance(names, list):
            return None, "unexpected GetObjectBrowserItems shape"
        return [name if isinstance(name, str) else self.map_field(name, ("name",)) for name in names], None

    def fabric_material_resolution(self, index):
        """Map a global fabric index to the Object Browser object index used by
        GetMaterialPropertiesAsJson / Get|SetMaterialTextureTransformations.

        Live MD 2026.1.149: the Object Browser lists only USED fabrics by
        default, so an unused fabric shifts the object index ("No fabric at
        object index 1 in colorway 0"). Candidates are derived from unique
        fabric names in the include-unused and used-only lists; each is
        confirmed with one material JSON read, otherwise nothing is called.
        """
        cache = getattr(self, "_material_resolution", None)
        if cache is None:
            cache = self._material_resolution = {}
        if index in cache:
            return cache[index]
        global_names, _ = self.try_api("fabric_api", "GetFabricStyleNameList")
        if isinstance(global_names, list) and index < len(global_names):
            name = global_names[index]
        else:
            name, _ = self.try_api("fabric_api", "GetFabricName", index)
        candidates, lists = [], {}
        for include_unused in (True, False):
            names, reason = self.object_browser_names("OB_TYPE_FABRIC", include_unused)
            label = "include_unused" if include_unused else "used_only"
            lists[label] = names[:200] if names is not None else {"available": False, "reason": reason}
            if names is None:
                continue
            positions = [i for i, item in enumerate(names) if item == name]
            if len(positions) == 1:
                candidates.append({"object_index": positions[0], "include_unused": include_unused, "basis": "unique fabric name in the " + label + " Object Browser list"})
            elif include_unused and isinstance(global_names, list) and names == global_names:
                candidates.append({"object_index": index, "include_unused": True, "basis": "include_unused Object Browser list equals GetFabricStyleNameList"})
        if all(isinstance(value, dict) for value in lists.values()):
            candidates = [{"object_index": index, "include_unused": None, "basis": "assumed global fabric index (GetObjectBrowserItems unavailable)"}]
        unique = []
        for candidate in candidates:
            if all((c["object_index"], c["include_unused"]) != (candidate["object_index"], candidate["include_unused"]) for c in unique):
                unique.append(candidate)
        result = {"fabric_index": index, "fabric_name": name, "candidates": unique, "object_browser_lists": lists, "attempts": [], "resolved": None}
        for candidate in unique:
            response = self.material_json_call(candidate, "front")
            attempt = dict(candidate, ok=response.get("available", False))
            if not attempt["ok"]:
                attempt["native"] = _short(response.get("native", response.get("reason")))
            result["attempts"].append(attempt)
            if attempt["ok"]:
                result["resolved"] = candidate
                result["front_json"] = response
                break
        if result["resolved"] is None:
            result["reason"] = ("no Object Browser index confirmed for this fabric" if unique
                                else "fabric name is missing or not unique in the Object Browser lists; native material calls skipped")
        cache[index] = result
        return result

    def material_json_call(self, candidate, face):
        try:
            browser = self.fabric_browser_context(candidate["include_unused"])
            properties = self.native_object("MaterialPropertyOptions")
            context = self.native_object("MaterialContextOptions")
            context.targetComponent = self.native_enum(MATERIAL_COMPONENTS[face], "MaterialTargetComponent")
            properties.contextOptions = context
            raw = self.api("utility_api", "GetMaterialPropertiesAsJson", -1, int(candidate["object_index"]), browser, properties)
        except BridgeError as exc:
            return {"available": False, "reason": exc.code + ": " + str(exc)}
        except Exception as exc:
            return {"available": False, "reason": type(exc).__name__ + ": " + str(exc)[:200]}
        data = _native_json(raw)
        return {"available": isinstance(data, dict) and str(data.get("status", "")).lower() == "success", "native": data}

    @staticmethod
    def resolution_summary(resolution):
        return {key: resolution.get(key) for key in ("fabric_index", "fabric_name", "resolved", "candidates", "attempts", "reason", "object_browser_lists")}

    def material_face(self, index, face):
        side = MATERIAL_FACES[face]
        values, unavailable = {}, {}
        readers = (("base_color_rgba", "GetFabricPBRMaterialBaseColor", self.as_rgba),
                   ("normal_map_intensity_pct", "GetNormalMapIntensity", self.as_float),
                   ("roughness_type", "GetRoughnessType", self.as_int),
                   ("roughness_intensity", "GetRoughnessValueIntensity", self.as_float),
                   ("roughness_map_intensity", "GetRoughnessValueMapIntensity", self.as_float),
                   ("roughness_map_invert", "IsRoughnessValueMapInvert", self.as_bool),
                   ("metalness", "GetMetalness", self.as_float),
                   ("reflection_intensity", "GetReflectionIntensity", self.as_float),
                   ("reflection_roughness", "GetReflectionRoughness", self.as_float),
                   ("opacity_intensity_pct", "GetOpacityIntensity", self.as_float),
                   ("material_type_native", "GetMaterialType", self.as_int))
        if side:
            readers += (("same_color_as_front", "GetUseSameColorAsFront", self.as_bool),
                        ("same_material_as_front", "GetUseSameMaterialAsFront", self.as_bool))
        for field, name, convert in readers:
            value, reason = self.try_api("fabric_api", name, index, side)
            if reason is not None:
                unavailable[field] = reason
                continue
            try:
                values[field] = convert(value)
            except ValueError as exc:
                unavailable[field] = str(exc)
        if "roughness_type" in values:
            values["roughness_type_name"] = {v: k for k, v in ROUGHNESS_TYPES.items()}.get(values["roughness_type"])
        values["unavailable"] = unavailable
        return values

    def material_fabric(self, index):
        values, unavailable = {}, {}
        displacement, reason = self.try_api("fabric_api", "GetPBRMaterialDisplacementMapValue", index)
        if reason is None and isinstance(displacement, (list, tuple)) and len(displacement) == 5:
            values["displacement"] = {"amount_mm": displacement[0], "shift_mm": displacement[1], "clipping_mm": displacement[2],
                                      "particle_distance_mm": displacement[3], "keep_continuity": displacement[4]}
        else:
            unavailable["displacement"] = reason or "unexpected native return shape"
        mapping, reason = self.try_api("fabric_api", "GetFabricTextureMappingType", index)
        if reason is None:
            values["texture_mapping_native"] = mapping
            values["texture_mapping"] = {v: k for k, v in TEXTURE_MAPPING.items()}.get(mapping)
        else:
            unavailable["texture_mapping"] = reason
        values["unavailable"] = unavailable
        return values

    def texture_transform(self, index, map_name, side=0):
        resolution = self.fabric_material_resolution(index)
        resolved = resolution["resolved"]
        if resolved is None:
            raise BridgeError("precondition_failed", "Fabric is not resolvable to a confirmed Object Browser index; texture transformations skipped",
                              self.resolution_summary(resolution))
        context = self.native_object("PropertyEditorContextOptions")
        context.materialSide = side
        context.mapType = self.native_enum(TEXTURE_MAP_TARGETS[map_name], "TextureMapTarget")
        browser = self.fabric_browser_context(resolved["include_unused"])
        object_index = int(resolved["object_index"])
        native = self.api("utility_api", "GetMaterialTextureTransformations", -1, object_index, browser, context)
        values = {}
        for field, prop, _ in TRANSFORM_FIELDS:
            values[field] = getattr(native, prop, None)
        return values, browser, context, object_index

    def material_properties_json(self, index, face, fresh=False):
        resolution = self.fabric_material_resolution(index)
        resolved = resolution["resolved"]
        if resolved is None:
            return {"available": False, "reason": resolution.get("reason"), "object_index_resolution": self.resolution_summary(resolution)}
        response = resolution["front_json"] if face == "front" and "front_json" in resolution and not fresh else self.material_json_call(resolved, face)
        return dict(response, object_index=resolved["object_index"], object_index_basis=resolved["basis"])

    def fabric_material_get(self, command):
        index = self.fabric_index(command["index"])
        faces = list(command.get("faces", ["front"]))
        if len(set(faces)) != len(faces):
            raise BridgeError("invalid_arguments", "faces must be unique")
        result = {"index": index, "faces": {face: self.material_face(index, face) for face in faces},
                  "fabric": self.material_fabric(index), "colorway_scope": "current"}
        maps = list(command.get("texture_transform_maps", ["base_color"]))
        resolution = self.fabric_material_resolution(index) if maps or command.get("include_material_json", True) else None
        transforms = {}
        for map_name in maps:
            try:
                transforms[map_name] = {"available": True, "values": self.texture_transform(index, map_name)[0]}
            except BridgeError as exc:
                transforms[map_name] = {"available": False, "reason": exc.code + ": " + str(exc)}
            except Exception as exc:
                transforms[map_name] = {"available": False, "reason": type(exc).__name__ + ": " + str(exc)[:200]}
        result["texture_transformations_front"] = transforms
        if command.get("include_material_json", True):
            result["material_properties_json"] = {face: self.material_properties_json(index, face) for face in faces}
        checks = ["native_material_getters"]
        if resolution is not None:
            result["object_index_resolution"] = self.resolution_summary(resolution)
            checks.append("object_browser_index_confirmed_by_material_json" if resolution["resolved"] else "object_browser_index_unresolved_native_calls_skipped")
        return result, self.verification("observed", checks, "native_readback",
                                         ["native value scales (percent vs 0..1) of intensity fields",
                                          "whether material calls honour bIncludeUnusedObjects (both Object Browser list variants are tried)"])

    def fabric_material_set(self, command):
        index = self.fabric_index(command["index"])
        if command.get("face", "front") != "front":
            raise BridgeError("invalid_arguments", "Only the front face (0) may be written; side writes crashed MD in community measurements")
        setters = ("base_color", "normal_map_intensity_pct", "roughness_type", "roughness_intensity", "roughness_map_intensity",
                   "roughness_map_invert", "metalness", "reflection_intensity", "reflection_roughness", "opacity_intensity_pct",
                   "displacement", "texture_mapping", "texture_transform")
        fields = [field for field in setters if field in command]
        if not fields:
            raise BridgeError("invalid_arguments", "Provide at least one material property")
        transform = command.get("texture_transform")
        if transform is not None:
            for a, b in (("width_mm", "width_pct"), ("height_mm", "height_pct")):
                if a in transform and b in transform:
                    raise BridgeError("invalid_arguments", "texture_transform accepts " + a + " or " + b + ", not both")
            if len(transform) < 2:
                raise BridgeError("invalid_arguments", "texture_transform requires map and at least one transformation field")
        before = {"front": self.material_face(index, "front"), "fabric": self.material_fabric(index)}
        displacement = None
        if "displacement" in command:
            current = before["fabric"].get("displacement")
            requested = command["displacement"]
            missing = [key for key in ("amount_mm", "shift_mm", "clipping_mm", "particle_distance_mm", "keep_continuity") if key not in requested]
            if missing and current is None:
                raise BridgeError("precondition_failed", "Current displacement values are unreadable; provide all displacement fields", {"missing": missing})
            displacement = {key: requested.get(key, (current or {}).get(key)) for key in ("amount_mm", "shift_mm", "clipping_mm", "particle_distance_mm", "keep_continuity")}
        transform_native = None
        if transform is not None:
            current, browser, context, object_index = self.texture_transform(index, transform["map"])
            new = self.native_object("TransformOptions")
            for field, prop, kind in TRANSFORM_FIELDS:
                value = transform.get(field, current.get(field))
                if value is not None:
                    setattr(new, prop, bool(value) if kind == "bool" else float(value))
            transform_native = (browser, context, new, current, object_index)
        native = []
        if "base_color" in command:
            color = command["base_color"]
            ok = self.mutate("fabric_api", "SetFabricPBRMaterialBaseColor", index, 0, float(color["r"]), float(color["g"]), float(color["b"]), float(color.get("a", 1.0)))
            native.append({"call": "SetFabricPBRMaterialBaseColor", "returned": ok})
            self.verify(ok is True, "Native SetFabricPBRMaterialBaseColor returned false")
        simple = (("normal_map_intensity_pct", "SetNormalMapIntensity", float), ("roughness_type", "SetRoughnessType", lambda v: ROUGHNESS_TYPES[v]),
                  ("roughness_intensity", "SetRoughnessValueIntensity", int), ("roughness_map_intensity", "SetRoughnessValueMapIntensity", int),
                  ("roughness_map_invert", "SetRoughnessValueMapInvert", bool), ("metalness", "SetMetalness", float),
                  ("reflection_intensity", "SetReflectionIntensity", float), ("reflection_roughness", "SetReflectionRoughness", float),
                  ("opacity_intensity_pct", "SetOpacityIntensity", float))
        for field, setter, convert in simple:
            if field in command:
                self.mutate("fabric_api", setter, index, 0, convert(command[field]))
                native.append({"call": setter})
        if displacement is not None:
            ok = self.mutate("fabric_api", "SetPBRMaterialDisplacementMapValue", index, float(displacement["amount_mm"]), float(displacement["shift_mm"]),
                             float(displacement["clipping_mm"]), float(displacement["particle_distance_mm"]), bool(displacement["keep_continuity"]))
            native.append({"call": "SetPBRMaterialDisplacementMapValue", "returned": ok})
            self.verify(ok is True, "Native SetPBRMaterialDisplacementMapValue returned false")
        if "texture_mapping" in command:
            self.mutate("fabric_api", "SetTextureMapping", index, TEXTURE_MAPPING[command["texture_mapping"]])
            native.append({"call": "SetTextureMapping"})
        if transform_native is not None:
            browser, context, new, _, object_index = transform_native
            self.mutate("utility_api", "SetMaterialTextureTransformations", -1, object_index, browser, context, new)
            native.append({"call": "SetMaterialTextureTransformations", "object_index": object_index})
        after = {"front": self.material_face(index, "front"), "fabric": self.material_fabric(index)}
        checks = {}
        face = after["front"]
        if "base_color" in command:
            color = command["base_color"]
            self.record_check(checks, "base_color", [color["r"], color["g"], color["b"], color.get("a", 1.0)], face.get("base_color_rgba"), "color", face["unavailable"].get("base_color_rgba"))
        for field, _, convert in simple:
            if field in command:
                actual_key = field
                expected = ROUGHNESS_TYPES[command[field]] if field == "roughness_type" else command[field]
                kind = "bool" if field == "roughness_map_invert" else "int" if field == "roughness_type" else "float"
                self.record_check(checks, field, expected, face.get(actual_key), kind, face["unavailable"].get(actual_key))
        if displacement is not None:
            actual = after["fabric"].get("displacement") or {}
            for key, value in displacement.items():
                self.record_check(checks, "displacement." + key, value, actual.get(key), "bool" if key == "keep_continuity" else "float",
                                  after["fabric"]["unavailable"].get("displacement"))
        if "texture_mapping" in command:
            self.record_check(checks, "texture_mapping", TEXTURE_MAPPING[command["texture_mapping"]], after["fabric"].get("texture_mapping_native"), "int",
                              after["fabric"]["unavailable"].get("texture_mapping"))
        transform_after = None
        if transform_native is not None:
            transform_after = self.texture_transform(index, transform["map"])[0]
            for field, _, kind in TRANSFORM_FIELDS:
                if field in transform:
                    self.record_check(checks, "texture_transform." + field, transform[field], transform_after.get(field), kind)
        result = {"index": index, "face": "front", "native_calls": native, "before": before, "after": after,
                  "texture_transform_before": transform_native[3] if transform_native else None, "texture_transform_after": transform_after,
                  "checks": checks, "colorway_scope": "current", "material_properties_json": self.material_properties_json(index, "front", fresh=True)}
        result["object_index_resolution"] = self.resolution_summary(self.fabric_material_resolution(index))
        level = self.settle_checks(checks, result, "Fabric material readback mismatch")
        unverified = ["rendered appearance", "native value scales of intensity fields"]
        if transform_native is not None:
            unverified.append("texture transform getter returns identity when unresolved (CLO docs)")
        return result, self.verification(level, ["native_material_getter_readback"], "native_readback", unverified)

    # ------------------------------------------------------------------
    # Construction detail (P1)
    # ------------------------------------------------------------------
    @staticmethod
    def outline_lines(points, kinds):
        """Lines run from corner to corner and absorb spline points (MD convention)."""
        corners = [i for i, kind in enumerate(kinds) if kind == "corner"]
        n = len(points)
        lines = []
        for j, start in enumerate(corners):
            end = corners[(j + 1) % len(corners)]
            span = (end - start) % n or n
            sequence = [points[(start + k) % n] for k in range(span + 1)]
            chord = sum(math.dist(sequence[k], sequence[k + 1]) for k in range(span))
            curved = any(kinds[(start + k) % n] != "corner" for k in range(1, span))
            lines.append({"start_point": start, "end_point": end % n, "chord_mm": chord, "curved": curved})
        return lines

    def internal_shape_children(self, index):
        """Child indices of the non-base shapes listed by GetPatternInputInformation, or None when not exposed."""
        raw, reason = self.try_api("pattern_api", "GetPatternInputInformation", index)
        info = _native_json(raw) if reason is None else None
        records = info.get("Pattern InputInformation") if isinstance(info, dict) else None
        children = records[0].get("Children Information") if isinstance(records, list) and len(records) == 1 and isinstance(records[0], dict) else None
        if not isinstance(children, list):
            return None
        found = []
        for child in children:
            if isinstance(child, dict) and "Shape index" in child and child.get("Shape type") != "Base Line":
                try:
                    found.append(int(child["Shape index"]))
                except (TypeError, ValueError):
                    return None
        return found

    def internal_shape_count(self, index):
        # Live MD 2026.1.219: after ImportPatternJSON, GetInternalShapeInformation lists nothing (also for shapes created
        # afterwards) and the first new shape gets child index 3; the input information still lists every inner shape.
        children = self.internal_shape_children(index)
        shapes, reason = self.try_api("utility_api", "GetInternalShapeInformation", index)
        if reason is None and isinstance(shapes, (list, tuple)):
            if children is not None and len(children) > len(shapes):
                return len(children), "GetPatternInputInformation children (GetInternalShapeInformation lists fewer)"
            return len(shapes), "GetInternalShapeInformation"
        if children is not None:
            return len(children), "GetPatternInputInformation children"
        count = 0
        while count < 512:
            length, failure = self.try_api("pattern_api", "GetLineLength", index, count, 0)
            if failure is not None or not isinstance(length, (int, float)) or isinstance(length, bool) or not length > 0:
                break
            count += 1
        return count, "GetLineLength(pattern, child, 0) probe"

    def validate_internal_points(self, index, points, closed):
        """Reject internal shapes that leave the pattern or cross themselves before any native call."""
        outline = self.pattern_outline(index)
        bbox = outline["bbox"]
        tolerance = 0.5 if not outline["curved"] else max(0.5, 0.02 * max(bbox["maxX"] - bbox["minX"], bbox["maxY"] - bbox["minY"]))
        outside = []
        for i, point in enumerate(points):
            inside = point_in_polygon(point, outline["samples"])
            distance = boundary_distance(point, outline["samples"])
            if not inside and distance > tolerance:
                outside.append({"point": i, "xy_mm": list(point), "distance_outside_mm": distance})
        problems = polyline_problems(points, closed)
        if closed and len(points) >= 3:
            problems += [problem for problem in outline_problems(points) if "cross" in problem or "degenerate" in problem]
        if outside or problems:
            raise BridgeError("invalid_geometry", "Internal shape rejected before the native call: points must lie on the pattern and the shape must not cross itself",
                              {"outside_points": outside[:50], "problems": sorted(set(problems))[:50], "tolerance_mm": tolerance,
                               "outline_basis": outline["basis"], "pattern_bbox_abs": bbox})
        return {"points_on_pattern": True, "self_intersection_free": True, "tolerance_mm": tolerance, "outline_basis": outline["basis"]}

    def explicit(self, command, keys):
        """Keys the caller set to something other than their schema default.

        MCP clients may echo advertised defaults back; a default is never a conflict.
        """
        props = self.catalog[command["kind"]]["input_schema"].get("properties", {})
        return [key for key in keys if key in command and not ("default" in props.get(key, {}) and command[key] == props[key]["default"])]

    def internal_line_create(self, command):
        index = self.index(command["pattern_index"])
        mode = command["mode"]
        before_count, method = self.internal_shape_count(index)
        points_fields, offset_fields = ("points", "closed"), ("line_index", "count", "distance_mm", "reverse", "extend")
        if mode == "points":
            if self.explicit(command, offset_fields) or "points" not in command:
                raise BridgeError("invalid_arguments", "mode=points requires points and accepts only closed")
            raw = command["points"]
            closed = command.get("closed", False)
            kinds = [p.get("kind", "corner") for p in raw]
            if kinds[0] != "corner" or (not closed and kinds[-1] != "corner"):
                raise BridgeError("invalid_arguments", "Internal shapes must start (and, when open, end) with a corner point")
            if closed and len(raw) < 3:
                raise BridgeError("invalid_arguments", "Closed internal shapes need at least three points")
            points = [(float(p["x"]), float(p["y"])) for p in raw]
            if any(math.dist(points[i], points[i + 1]) < 0.1 for i in range(len(points) - 1)):
                raise BridgeError("invalid_polygon", "Internal shape segments must be at least 0.1 mm")
            placement = self.validate_internal_points(index, points, closed)
            child = self.mutate("pattern_api", "CreateInternalShapeWithPoints", index, [(x, y, POINT_KINDS[k]) for (x, y), k in zip(points, kinds)], bool(closed))
            self.verify(isinstance(child, int) and not isinstance(child, bool) and child >= 0, "Native internal shape creation returned an invalid child index")
            after_count, after_method = self.internal_shape_count(index)
            listed = self.internal_shape_children(index) if after_method.startswith("GetPatternInputInformation") else None
            if after_count != before_count + 1 or (listed is not None and child not in listed):
                raise BridgeError("verification_failed", "Internal shape count did not increase by one (or the new child is not listed)",
                                  {"count_before": before_count, "count_after": after_count, "count_method": after_method, "native_child_index": child,
                                   "listed_children": listed})
            method = after_method
            if closed:
                lines = self.outline_lines(points, kinds)
            else:
                corners = [i for i, k in enumerate(kinds) if k == "corner"]
                lines = [{"start_point": a, "end_point": b, "chord_mm": sum(math.dist(points[k], points[k + 1]) for k in range(a, b)),
                          "curved": any(kinds[k] != "corner" for k in range(a + 1, b))} for a, b in zip(corners, corners[1:])]
            checks = {}
            for j, line in enumerate(lines):
                length, reason = self.try_api("pattern_api", "GetLineLength", index, child, j)
                line["native_length_mm"] = length if reason is None else None
                key = "line." + str(j)
                if reason is not None:
                    checks[key] = {"status": "readback_unavailable", "reason": reason}
                elif line["curved"]:
                    ok = isinstance(length, (int, float)) and line["chord_mm"] * (1 - 1e-4) - 0.1 <= length <= line["chord_mm"] * 1.6
                    checks[key] = {"status": "matched" if ok else "mismatch", "expected_min_mm": line["chord_mm"], "actual": length}
                else:
                    ok = isinstance(length, (int, float)) and math.isclose(length, line["chord_mm"], rel_tol=1e-4, abs_tol=0.1)
                    checks[key] = {"status": "matched" if ok else "mismatch", "expected": line["chord_mm"], "actual": length}
            result = {"pattern_index": index, "mode": mode, "child_index": child, "internal_shape_count_before": before_count,
                      "internal_shape_count_after": after_count, "count_method": method, "closed": closed, "lines": lines, "checks": checks,
                      "coordinate_frame": "same absolute 2D frame as pattern.create (live-verified placement); position readback unavailable",
                      "pre_validation": placement,
                      "native_points_readback": "GetPatternInternalShapePoints uses a different index space and frame; not used for verification"}
            self.settle_checks(checks, result, "Internal shape line lengths do not match the requested points")
            return result, self.verification("observed", ["native_child_index", "internal_shape_count_increment", "native_line_lengths_vs_chords"],
                                             "native_readback", ["absolute position of the internal shape inside the pattern"])
        if mode == "offset":
            if self.explicit(command, points_fields):
                raise BridgeError("invalid_arguments", "mode=offset does not accept points or closed")
            for key in ("line_index", "distance_mm"):
                if key not in command:
                    raise BridgeError("invalid_arguments", "mode=offset requires " + key)
            line = int(command["line_index"])
            info = _native_json(self.api("pattern_api", "GetPatternLineInfo", index))
            if not isinstance(info, dict) or info.get("status") != "success" or line not in {v.get("lineIndex") for v in info.get("lines", [])}:
                raise BridgeError("object_not_found", "Offset line index is not in the native outer boundary")
            number = int(command.get("count", 1))
            # Offsets must stay inside the pattern: compare the total offset with the
            # pattern's extent perpendicular to the source line (when coordinates exist).
            source = next((v for v in info.get("lines", []) if isinstance(v, dict) and v.get("lineIndex") == line), {})
            start, end = source.get("start"), source.get("end")
            if isinstance(start, dict) and isinstance(end, dict) and all(isinstance(p.get(k), (int, float)) for p in (start, end) for k in ("x", "y")):
                direction = (end["x"] - start["x"], end["y"] - start["y"])
                length = math.hypot(*direction)
                if length > 0:
                    normal = (-direction[1] / length, direction[0] / length)
                    outline = self.pattern_outline(index)["samples"]
                    extent = max(p[0] * normal[0] + p[1] * normal[1] for p in outline) - min(p[0] * normal[0] + p[1] * normal[1] for p in outline)
                    if number * float(command["distance_mm"]) >= extent:
                        raise BridgeError("invalid_geometry", "Offset lines would leave the pattern: count x distance_mm reaches the pattern extent perpendicular to the line",
                                          {"count": number, "distance_mm": command["distance_mm"], "perpendicular_extent_mm": extent})
            returned = self.mutate("pattern_api", "OffsetAsInternalLine", index, line, number, float(command["distance_mm"]),
                                   bool(command.get("reverse", False)), bool(command.get("extend", False)))
            self.verify(returned is None, "Native OffsetAsInternalLine returned an unexpected value")
            after_count, _ = self.internal_shape_count(index)
            result = {"pattern_index": index, "mode": mode, "line_index": line, "count": number, "distance_mm": command["distance_mm"],
                      "internal_shape_count_before": before_count, "internal_shape_count_after": after_count, "count_method": method}
            self.verify(after_count == before_count + number, "Internal shape count did not increase by the requested offset count")
            return result, self.verification("observed", ["internal_shape_count_increment"], "native_readback",
                                             ["offset distance and side of the created lines"])
        raise BridgeError("invalid_arguments", "Unknown internal line mode")

    def validate_point_move(self, points, point, target, allow_far):
        """Pre-validate a corner move in the absolute frame before any native call.

        An invalid outline makes MD raise a blocking modal dialog ("Pattern
        Boundary is intersected while meshing") and revert the move.
        """
        order = sorted(points)
        old = [points[i] for i in order]
        position = order.index(point)
        new = list(old)
        new[position] = target
        n = len(new)
        problems = outline_problems(new)
        if signed_area(new) * signed_area(old) <= 0:
            problems.append("the move flips or collapses the outline winding")
        for offset in (-1, 0, 1):
            k = (position + offset) % n
            before_angle = corner_angle(old[k - 1], old[k], old[(k + 1) % n])
            after_angle = corner_angle(new[k - 1], new[k], new[(k + 1) % n])
            if after_angle < OUTLINE_MIN_ANGLE_DEG and after_angle < before_angle - 1e-9:
                problems.append("corner " + str(order[k]) + " would become a %.2f degree spike (minimum %.1f)" % (after_angle, OUTLINE_MIN_ANGLE_DEG))
        edges = [((position - 1) % n, position), (position, (position + 1) % n)]
        for a, b in edges:
            for k in range(n):
                if k in (a, b):
                    continue
                if distance_point_segment(new[k], new[a], new[b]) < OUTLINE_MIN_CLEARANCE_MM:
                    problems.append("point " + str(order[k]) + " lies within %.1f mm of a moved edge" % OUTLINE_MIN_CLEARANCE_MM)
        for k in range(n):
            if position in (k, (k + 1) % n):
                continue
            if distance_point_segment(target, new[k], new[(k + 1) % n]) < OUTLINE_MIN_CLEARANCE_MM:
                problems.append("the moved point lies within %.1f mm of edge %d" % (OUTLINE_MIN_CLEARANCE_MM, order[k]))
        xs, ys = [p[0] for p in old], [p[1] for p in old]
        margin = max(25.0, 0.25 * max(max(xs) - min(xs), max(ys) - min(ys)))
        far = not (min(xs) - margin <= target[0] <= max(xs) + margin and min(ys) - margin <= target[1] <= max(ys) + margin)
        if far and not allow_far:
            problems.append("target is more than %.1f mm outside the pattern bounds (set allow_far=true to permit)" % margin)
        return {"problems": sorted(set(problems)), "far_outside_bounds": far, "far_margin_mm": margin,
                "outline_after_abs": [list(p) for p in new], "basis": "straight PointList corners (curves approximated by chords)"}

    def pattern_point_move(self, command):
        index = self.index(command["pattern_index"])
        before = self.pattern(index)
        points = self.indexed_pattern_points(before)
        point = int(command["point_index"])
        if point not in points:
            raise BridgeError("object_not_found", "point_index is not a native straight boundary point", {"available": sorted(points)})
        frame_name = command.get("frame", "absolute")
        x, y = float(command["x_mm"]), float(command["y_mm"])
        frame = self.pattern_frame(index)
        # Live MD 2026.1.149: MovePatternPoint takes the ABSOLUTE pattern_2d frame (mm, Y up), the
        # same frame as pattern.create/pattern.get - sending (210,-10) moved the point to (210,-10).
        # "native" is therefore the same frame; it stays accepted for compatibility.
        target = native = (x, y)
        validation = self.validate_point_move(points, point, target, bool(command.get("allow_far", False)))
        if validation["problems"]:
            raise BridgeError("invalid_geometry", "Point move rejected before the native call: the resulting outline is invalid "
                              "(MD would raise a blocking 'Pattern Boundary is intersected while meshing' dialog)",
                              {"problems": validation["problems"], "target_abs_mm": list(target), "native_arguments": list(native),
                               "frame": frame_name, "frame_conversion": self.frame_record(frame)})
        returned = self.mutate("pattern_api", "MovePatternPoint", index, point, native[0], native[1])
        self.verify(returned is None, "Native MovePatternPoint returned an unexpected value")
        after = self.pattern(index)
        after_points = self.indexed_pattern_points(after)
        actual = after_points.get(point)
        tolerance = 0.5
        checks = {}
        for axis, key in ((0, "x_abs_mm"), (1, "y_abs_mm")):
            if actual is None:
                checks[key] = {"status": "readback_unavailable", "expected": target[axis]}
            else:
                checks[key] = {"status": "matched" if abs(actual[axis] - target[axis]) <= tolerance else "mismatch",
                               "expected": target[axis], "actual": actual[axis], "tolerance_mm": tolerance}
        others = {i: p for i, p in points.items() if i != point}
        moved = [i for i, p in others.items() if i not in after_points or not all(math.isclose(a, b, abs_tol=.01) for a, b in zip(p, after_points[i]))]
        checks["other_points_unchanged"] = {"status": "matched" if not moved else "mismatch", "expected": [], "actual": moved}
        result = {"pattern_index": index, "point_index": point, "frame": frame_name, "requested_mm": [x, y], "target_abs_mm": list(target),
                  "native_arguments": list(native), "native_frame": "absolute pattern_2d frame (mm, Y up); live-verified on MD 2026.1.149 and 2026.1.219", "frame_conversion": self.frame_record(frame),
                  "pre_validation": {key: value for key, value in validation.items() if key != "problems"},
                  "points_before_mm": {str(i): list(p) for i, p in points.items()}, "points_after_mm": {str(i): list(p) for i, p in after_points.items()},
                  "native_uuid": after["native_uuid"], "checks": checks}
        if actual is not None and checks["x_abs_mm"]["status"] == "mismatch" and actual == points[point]:
            result["note"] = "point unchanged: MD reverted the move or interpreted the coordinates in another frame"
        level = self.settle_checks(checks, result, "Moved point readback mismatch (frame hypothesis or MD revert; see native_arguments)")
        return result, self.verification(level, ["outline_pre_validated", "native_point_position_readback", "other_points_unchanged"], "native_readback",
                                         ["curve shape between moved corners", "sewing length effects",
                                          "pseudo-bounding-box origin uses an approximated mesh centroid (exact for symmetric patterns)"])

    def pattern_delete(self, command):
        """Delete one pattern guarded by its current native UUID.

        Live MD 2026.1.149: after DeletePatternPiece every surviving pattern's
        uuid may be rewritten into a short id, so identity is re-read right
        before the call and continuity is verified by name + index-independent
        geometry; the result reports each survivor's new uuid for chaining.
        """
        index = self.index(command["index"])
        count = self.api("pattern_api", "GetPatternCount")
        rows = [{"index": i, "native_uuid": self.pattern_uuid(i), "name": self.api("pattern_api", "GetPatternPieceName", i),
                 "geometry_fingerprint": self.geometry_fingerprint(i)} for i in range(count)]
        current = rows[index]["native_uuid"]
        if not isinstance(current, str) or not current:
            raise BridgeError("precondition_failed", "Delete requires a native UUID at the index")
        if current != command["expected_native_uuid"]:
            raise BridgeError("precondition_failed", "expected_native_uuid does not match the pattern at index; indices or uuids may have changed "
                              "(MD rewrites uuids after deletions) - re-read state.get", {"actual_native_uuid": current, "actual_name": rows[index]["name"]})
        returned = self.mutate("pattern_api", "DeletePatternPiece", index)
        self.verify(returned is None, "Native DeletePatternPiece returned an unexpected value")
        after_count = self.api("pattern_api", "GetPatternCount")
        survivors, broken = [], []
        if after_count == count - 1:
            for old in rows:
                if old["index"] == index:
                    continue
                new_index = old["index"] - (1 if old["index"] > index else 0)
                row = {"index_before": old["index"], "index_after": new_index, "name": old["name"],
                       "native_uuid_before": old["native_uuid"], "native_uuid_after": self.pattern_uuid(new_index)}
                row["uuid_changed"] = row["native_uuid_before"] != row["native_uuid_after"]
                name_after = self.api("pattern_api", "GetPatternPieceName", new_index)
                fingerprint_after = self.geometry_fingerprint(new_index)
                row["continuity"] = "name_and_geometry_matched" if name_after == old["name"] and fingerprint_after == old["geometry_fingerprint"] else "mismatch"
                if row["continuity"] != "name_and_geometry_matched":
                    row["name_after"] = name_after
                    broken.append(row)
                survivors.append(row)
        uuids_after = [row["native_uuid_after"] for row in survivors]
        result = {"deleted_index": index, "deleted_native_uuid": current, "deleted_name": rows[index]["name"],
                  "pattern_count_before": count, "pattern_count_after": after_count,
                  "index_map": {str(old["index"]): (old["index"] if old["index"] < index else old["index"] - 1) for old in rows if old["index"] != index},
                  "survivors": survivors, "native_uuid_format_changed": any(row["uuid_changed"] for row in survivors),
                  "sewing_count_before": self.before["sewing_count"], "sewing_count_after": self.api("pattern_api", "GetSeamlinePairGroupCount"),
                  "note": "Pattern indices above the deleted index shift down by one. Native uuids may change after a deletion; use native_uuid_after for the next guarded delete."}
        self.verify(after_count == count - 1, "Pattern count did not decrease by one")
        if broken:
            raise BridgeError("verification_failed", "Surviving patterns do not keep their names/geometry after the deletion", {"mismatched": broken}, result)
        checks = ["native_pattern_count_decrement", "survivor_name_and_geometry_continuity"]
        if not result["native_uuid_format_changed"]:
            # Rewritten uuids can legitimately reuse an id; only stable ids are compared.
            self.verify(current not in uuids_after, "The deleted pattern uuid is still present")
            checks.append("deleted_uuid_absent")
        return result, self.verification("verified", checks,
                                         "native_readback", ["removal of sewing and trims attached to the deleted pattern",
                                                             "stability of native uuids (MD may rewrite them; reported per survivor)"])

    def pattern_symmetry(self, command):
        index = self.index(command["index"])
        mode = command.get("mode", "copy_and_flip")
        before = [p.get("native_uuid") for p in self.before["patterns"]]
        if any(not isinstance(u, str) or not u for u in before) or len(set(before)) != len(before):
            raise BridgeError("precondition_failed", "Symmetry requires unique native UUIDs for all patterns")
        if mode == "symmetry_linked":
            for key in ("offset_x_mm", "offset_y_mm"):
                # The schema default 0.0 may be sent explicitly by clients; only a real offset is an error.
                if command.get(key, 0.0) != 0.0:
                    raise BridgeError("invalid_arguments", key + " is only valid for mode=copy_and_flip")
            signatures = [(self.api("pattern_api", "GetPatternPieceName", i), self.geometry_fingerprint(i)) for i in range(len(before))]
            returned = self.mutate("pattern_api", "SymmetryPatternPiece", index, bool(command.get("with_sewing", True)))
            self.verify(returned is None, "Native SymmetryPatternPiece returned an unexpected value")
            after = self.pattern_uuids()
            new = [i for i, u in enumerate(after) if u not in before]
            identification = "new native uuid"
            if len(after) == len(before) + 1 and len(new) != 1:
                # MD can rewrite uuids; fall back to name + index-independent geometry.
                remaining = list(signatures)
                new = []
                for i in range(len(after)):
                    signature = (self.api("pattern_api", "GetPatternPieceName", i), self.geometry_fingerprint(i))
                    if signature in remaining:
                        remaining.remove(signature)
                    else:
                        new.append(i)
                identification = "name and geometry (native uuids changed)"
            result = {"mode": mode, "source_index": index, "new_indices": new, "pattern_count_after": len(after), "with_sewing": command.get("with_sewing", True),
                      "new_pattern_identified_by": identification}
            self.verify(len(after) == len(before) + 1 and len(new) == 1, "Symmetry did not create exactly one new pattern")
            result["new_pattern"] = self.pattern(new[0])
            return result, self.verification("observed", ["native_pattern_count_increment", "new_native_uuid_identified"], "native_readback",
                                             ["mirror geometry and linked-edit behaviour", "sewing copied"])
        if command.get("with_sewing") is True:
            raise BridgeError("invalid_arguments", "with_sewing=true is only valid for mode=symmetry_linked (copy_and_flip never copies sewing)")
        native_created = self.mutate("pattern_api", "CopyPatternPieceMove", index, float(command.get("offset_x_mm", 0.0)), float(command.get("offset_y_mm", 0.0)))
        self.verify(isinstance(native_created, int) and not isinstance(native_created, bool) and native_created >= 0, "Native CopyPatternPieceMove returned an invalid index")
        after = self.pattern_uuids()
        self.verify(len(after) == len(before) + 1, "Copy did not create exactly one new pattern")
        # Live MD 2026.1.149: returned indices can count trims (full object list); copies are
        # appended, so the real pattern index is the last one.
        created = len(after) - 1
        copy_before = self.pattern(created)
        points = self.indexed_pattern_points(copy_before)
        self.mutate("pattern_api", "FlipPatternPiece", created, True, True)
        copy_after = self.pattern(created)
        flipped = self.indexed_pattern_points(copy_after)
        self.verify(points.keys() == flipped.keys(), "Flip changed native point identity/count")
        sums = [points[i][0] + flipped[i][0] for i in points]
        self.verify(all(math.isclose(points[i][1], flipped[i][1], abs_tol=.01) for i in points) and max(sums) - min(sums) <= .02,
                    "Copied pattern points do not describe a horizontal reflection")
        result = {"mode": mode, "source_index": index, "new_index": created, "native_returned_index": native_created, "new_native_uuid": after[created],
                  "offset_mm": [command.get("offset_x_mm", 0.0), command.get("offset_y_mm", 0.0)], "new_pattern": copy_after,
                  "reflection_axis_x_mm": sum(sums) / (2 * len(sums))}
        return result, self.verification("verified", ["native_copy_index_returned", "new_native_uuid", "horizontal_point_reflection"], "native_readback",
                                         ["offset semantics of CopyPatternPieceMove (relative move assumed)", "sewing is not copied"])

    def pattern_json_summary(self, document):
        patterns = document.get("PatternList") if isinstance(document, dict) else None
        if not isinstance(patterns, list):
            return None
        def total(key):
            return sum(len(p.get(key) or []) for p in patterns if isinstance(p, dict) and isinstance(p.get(key) or [], list))
        seams = document.get("SeamLinePairGroupList")
        return {"format_version": document.get("formatVersion"), "unit": document.get("Unit"), "pattern_count": len(patterns),
                "pattern_names": [p.get("Name") for p in patterns if isinstance(p, dict)][:1000],
                "seam_group_count": len(seams) if isinstance(seams, list) else None, "notch_count": total("NotchList"),
                "button_count": total("ButtonHeadList"), "buttonhole_count": total("ButtonHoleList"),
                "internal_line_count": total("InternalLineList"), "seam_allowance_count": total("OuterSeamAllowanceList")}

    @staticmethod
    def read_pattern_json(path):
        if path.stat().st_size > 64 * 1024 * 1024:
            raise BridgeError("invalid_arguments", "Pattern JSON exceeds 64 MiB")
        try:
            return json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=_reject_constant)
        except (ValueError, UnicodeDecodeError) as exc:
            raise BridgeError("invalid_pattern_json", "Pattern JSON is not valid UTF-8 JSON: " + str(exc)[:200])

    def pattern_json_probe(self, tag, full=False):
        """Export pattern JSON to staging for a readback (summary or full document); scene unchanged."""
        directory = self.staging_dir("-" + tag)
        path = directory / "patterns.json"
        self.check_deadline("pattern JSON readback")
        try:
            ok = self.api("pattern_api", "ExportPatternJSON", str(path))
            if ok is not True or not path.is_file():
                return None
            document = self.read_pattern_json(path)
            return document if full else self.pattern_json_summary(document)
        except BridgeError as exc:
            if exc.code in ("expired", "incomplete"):
                raise
            return None
        except Exception:
            return None
        finally:
            if path.is_file() and not path.is_symlink():
                path.unlink()

    def pattern_json_export(self, command):
        target = self.artifact_path(command["path"], (".json",))
        staged = self.stage_path(target, command.get("overwrite", False))
        ok = self.mutate("pattern_api", "ExportPatternJSON", str(staged))
        self.verify(ok is True, "Native ExportPatternJSON returned false")
        self.verify(staged.is_file() and staged.stat().st_size > 0, "Pattern JSON was not written")
        summary = self.pattern_json_summary(self.read_pattern_json(staged))
        self.verify(summary is not None, "Pattern JSON has no PatternList")
        self.verify(summary["pattern_count"] == self.before["pattern_count"], "Pattern JSON pattern count does not match the scene")
        artifact = self.promote(staged, target, command.get("overwrite", False))
        return {"artifact": artifact, "summary": summary}, self.verification("verified", ["native_returned_true", "json_parse", "pattern_count_matches_scene", "artifact_size_and_sha256"],
                                                                              "file_verified", ["field-level fidelity of notches, seam allowances and fold data"])

    def pattern_json_import(self, command):
        path = self.path(command["path"], (".json",), True)
        recovery = self.path(command["recovery_path"], (".zprj",))
        document = self.read_pattern_json(path)
        summary = self.pattern_json_summary(document)
        if summary is None:
            raise BridgeError("invalid_pattern_json", "Pattern JSON requires a PatternList array")
        backup = self.save({"path": str(recovery)})
        ok = self.mutate("pattern_api", "ImportPatternJSON", str(path))
        self.verify(ok is True, "Native ImportPatternJSON returned false")
        count = self.api("pattern_api", "GetPatternCount")
        names = sorted(self.api("pattern_api", "GetPatternPieceName", i) for i in range(count))
        expected = sorted(name for name in summary["pattern_names"] if isinstance(name, str))
        result = {"source_path": str(path), "source_sha256": file_sha256(path), "recovery": backup["artifact"], "document_summary": summary,
                  "pattern_count_after": count, "pattern_names_after": names,
                  "warning": "ImportPatternJSON replaces the scene and MD validates nothing; only edit documents MD exported."}
        copies = sum(len(self.base_line_copies(p) or ()) for p in document["PatternList"] if isinstance(p, dict))
        if copies:
            # The source is imported unchanged (its hash is reported); pattern.json.edit drops these copies.
            result["base_line_copies"] = {"count": copies, "warning": "MD re-creates each base line from ShapeInfo and also imports these "
                                          "exported copies, so the contour doubles (live MD 2026.1.219); pattern.json.edit avoids this"}
        self.verify(count == summary["pattern_count"], "Imported pattern count does not match the document")
        level = "verified" if len(expected) == summary["pattern_count"] and names == expected else "observed"
        if level == "verified":
            checks = ["recovery_archive_saved", "native_returned_true", "pattern_count_matches_document", "pattern_names_match_document"]
        else:
            checks = ["recovery_archive_saved", "native_returned_true", "pattern_count_matches_document"]
        return result, self.verification(level, checks, "native_readback", ["seams, notches, seam allowances and fold data fidelity"])

    # ------------------------------------------------------------------
    # Pattern-JSON round trip (export -> edit -> recovery -> import -> readback) shared by
    # sewing.remove and pattern.json.edit.
    # ------------------------------------------------------------------
    @staticmethod
    def json_line_loop(lines):
        """Closed point loop of a pattern-JSON LineList as ((x, y, PointType), ...) in mm, or None."""
        if not isinstance(lines, list) or not lines:
            return None
        loop = []
        for line in lines:
            points = line.get("PointList") if isinstance(line, dict) else None
            if not isinstance(points, list) or len(points) < 2:
                return None
            for point in points[:-1]:  # a line's last point is the next line's first
                position = point.get("Position") if isinstance(point, dict) else None
                try:
                    loop.append((round(float(position["x"]), 3), round(float(position["y"]), 3), point.get("PointType")))
                except (KeyError, TypeError, ValueError):
                    return None
        return tuple(loop)

    @staticmethod
    def json_corner_loop(lines):
        """Corner loop (first point of every line) of a pattern-JSON LineList as ((x, y), ...) in mm, or None."""
        if not isinstance(lines, list) or not lines:
            return None
        corners = []
        for line in lines:
            points = line.get("PointList") if isinstance(line, dict) else None
            first = points[0] if isinstance(points, list) and len(points) >= 2 else None
            position = first.get("Position") if isinstance(first, dict) else None
            try:
                corners.append((float(position["x"]), float(position["y"])))
            except (KeyError, TypeError, ValueError):
                return None
        return tuple(corners)

    @staticmethod
    def same_corners(a, b, tolerance_mm=0.01):
        if a is None or b is None or len(a) != len(b):
            return False
        return any(all(abs(p[0] - q[0]) <= tolerance_mm and abs(p[1] - q[1]) <= tolerance_mm for p, q in zip(a[k:] + a[:k], b))
                   for k in range(len(a)))

    @staticmethod
    def same_loop(a, b):
        return a is not None and b is not None and len(a) == len(b) and any(a[k:] + a[:k] == b for k in range(len(a)))

    @staticmethod
    def json_strings(value, out):
        if isinstance(value, str):
            out.add(value)
        elif isinstance(value, dict):
            for item in value.values():
                Dispatcher.json_strings(item, out)
        elif isinstance(value, list):
            for item in value:
                Dispatcher.json_strings(item, out)
        return out

    @staticmethod
    def json_list_total(document, key):
        return sum(len(p.get(key) or []) for p in document.get("PatternList") or [] if isinstance(p, dict) and isinstance(p.get(key) or [], list))

    def base_line_copies(self, pattern):
        """InternalLineList positions holding a closed ShapeType-2 copy of the pattern outline, or None when unreadable.

        A copy has one line per outline line with the same corners. Its curves are not compared: live MD 2026.1.219
        exports a copy's curved lines as dense polylines (pencil skirt hip curve: 60 points for 5 control points), so a
        point-by-point comparison never recognised the copy of a pattern with curves."""
        shape_info, shapes = pattern.get("ShapeInfo"), pattern.get("InternalLineList")
        outline = self.json_corner_loop(shape_info.get("LineList")) if isinstance(shape_info, dict) else None
        if outline is None or not isinstance(shapes, list):
            return None
        return [n for n, shape in enumerate(shapes) if isinstance(shape, dict) and shape.get("ShapeType") == JSON_BASE_LINE_SHAPE_TYPE
                and shape.get("IsClosed") is True and self.same_corners(self.json_corner_loop(shape.get("LineList")), outline)]

    def base_line_copy_shapes(self, document):
        """The base-line copy shape objects of every pattern, found on the exported (unedited) document."""
        found = []
        for pattern in document.get("PatternList") or []:
            copies = self.base_line_copies(pattern) if isinstance(pattern, dict) else None
            found += [pattern["InternalLineList"][n] for n in copies or ()]
        return found

    @staticmethod
    def closed_base_lines(pattern):
        return sum(1 for shape in pattern.get("InternalLineList") or [] if isinstance(shape, dict)
                   and shape.get("ShapeType") == JSON_BASE_LINE_SHAPE_TYPE and shape.get("IsClosed") is True)

    def drop_base_line_copies(self, document, exported_copies=()):
        """Remove exported base-line copies before ImportPatternJSON, which would otherwise duplicate the contour.

        Live MD 2026.1.219 (2026-10-07, p1 vs p2): the import always re-creates each
        pattern's base line from ShapeInfo and additionally imports the exported copy (then flagged IsLinkable), so
        every round trip added one closed contour per pattern. Without the copy the import yields exactly one, as for
        a freshly created pattern. A copy whose shape or line IDs are referenced elsewhere in the document is kept.

        exported_copies are the copies recognised before an edit changed the outline: live (pencil skirt dart,
        2026-10-07) a copy of the old contour no longer matched the edited outline, was imported as a second closed
        contour across the dart opening and spoiled the drape."""
        report = []
        for pattern in document.get("PatternList") or []:
            if not isinstance(pattern, dict):
                continue
            copies = self.base_line_copies(pattern)
            if copies is not None:
                shapes = pattern["InternalLineList"]
                copies = sorted(set(copies) | {n for n, shape in enumerate(shapes) if any(shape is known for known in exported_copies)})
            removed = kept = 0
            for n in sorted(copies or (), reverse=True):
                shape = pattern["InternalLineList"].pop(n)
                ids = {shape.get("ID")} | {line.get("ID") for line in shape.get("LineList") or [] if isinstance(line, dict)}
                if (ids - {None}) & self.json_strings(document, set()):
                    pattern["InternalLineList"].insert(n, shape)
                    kept += 1
                else:
                    removed += 1
            report.append({"pattern": pattern.get("Name"), "readable": copies is not None, "removed": removed, "kept_referenced": kept,
                           "closed_base_lines_imported": self.closed_base_lines(pattern)})
        return report

    def base_line_readback(self, report, document):
        """Compare closed base lines after the import with the expectation: MD's own one plus those still in the imported
        document (kept referenced copies, base lines made by the user). Any closed contour counts, so a stale copy of an
        earlier outline is caught too."""
        expected = sorted((row["pattern"], row["closed_base_lines_imported"] + 1) for row in report if row["readable"])
        found = sorted((p.get("Name"), self.closed_base_lines(p)) for p in (document or {}).get("PatternList") or []
                       if isinstance(p, dict) and self.base_line_copies(p) is not None)
        status = "unavailable" if not expected or not found else "matched" if found == expected else "mismatch"
        return {"status": status, "expected": expected[:200], "after": found[:200]}

    def graphic_style_inventory(self):
        """Graphic styles in the scene (max of count getter and style list), or None when unreadable."""
        count, reason = self.try_api("utility_api", "GetGraphicStyleCount")
        raw, list_reason = self.try_api("utility_api", "GetGraphicStyleListWithIndex")
        entries = parse_style_entries(raw) if list_reason is None and raw is not None else None
        values = [value for value in (count if reason is None and isinstance(count, int) and not isinstance(count, bool) else None,
                                      len(entries) if isinstance(entries, list) else None) if value is not None]
        return max(values) if values else None

    @staticmethod
    def same_physics_value(kind, expected, actual):
        if actual is None:
            return False
        if kind == "float":
            return math.isclose(float(expected), float(actual), rel_tol=1e-4, abs_tol=1e-3)
        return expected == actual

    def restore_roundtrip_physics(self, physics_before):
        """Re-apply readable pattern physics that ImportPatternJSON reset; returns (restored, readback checks)."""
        setters = {field: (setter, kind) for field, setter, kind in PHYSICS_FIELDS if field in ROUNDTRIP_RESTORED_PHYSICS}
        restored, checks = [], {}
        for index, before in enumerate(physics_before):
            now = self.pattern_physics(index)
            for field in ROUNDTRIP_RESTORED_PHYSICS:
                setter, kind = setters[field]
                if field not in before or field in before["unavailable"] or self.same_physics_value(kind, before[field], now.get(field)):
                    continue
                if field == "solidify_strengthen" and before.get("solidify_strengthen_unset_sentinel"):
                    continue
                value = int(before[field]) if kind == "int" else bool(before[field]) if kind == "bool" else float(before[field])
                self.mutate("pattern_api", setter, index, value)
                restored.append({"index": index, "field": field, "value": value})
                self.record_check(checks, str(index) + "." + field, value, self.pattern_physics(index).get(field), kind)
        return restored, checks

    def roundtrip_fabric_backup(self, stage):
        """Every fabric as a .zfab (textures, physics, colorways) and every pattern's fabric index, before
        ImportPatternJSON replaces the fabric list."""
        backup = []
        for index in range(self.api("fabric_api", "GetFabricCount", False)):
            path = stage / ("fabric-%d.zfab" % index)
            self.ui_call("fabric_api", "ExportZFab", str(path), index)
            if not path.is_file() or path.stat().st_size == 0:
                raise BridgeError("verification_failed", "ExportZFab wrote no backup of fabric %d; nothing was imported" % index)
            backup.append({"index": index, "name": self.api("fabric_api", "GetFabricName", index), "path": path})
        assigned = [self.api("fabric_api", "GetFabricIndexForPattern", i) for i in range(self.before["pattern_count"])]
        return backup, assigned

    def restore_roundtrip_fabrics(self, backup, assigned_before, by_pattern):
        """Put the original fabrics back after ImportPatternJSON.

        Live MD 2026.1.219 (pencil skirt, 2026-10-07): the import replaces the whole fabric list with a default "FABRIC 1"
        plus one copy per used fabric built from name, type, content and base colour only (no textures, physical preset
        Default), and assigns the copies; the originals are gone. Each copy a pattern uses is replaced in place by the
        .zfab of the fabric that pattern had before (by_pattern: no imported button heads, so pattern indices are
        reliable), so assignments stay untouched. Remaining originals take a same-named unused slot (never the import's
        default at index 0 while another candidate exists) or are added again; with by_pattern the import's other unused
        fabrics are deleted. A name-only match would give a used "FABRIC 1" copy's original to the unused default."""
        def valid(value, limit):
            return isinstance(value, int) and not isinstance(value, bool) and 0 <= value < limit
        names = [self.api("fabric_api", "GetFabricName", i) for i in range(self.api("fabric_api", "GetFabricCount", False))]
        taken, replaced, added, conflicts = {}, [], [], []

        def restore(slot, original):
            self.verify(self.mutate("fabric_api", "ReplaceFabric", slot, str(original["path"])) is True,
                        "ReplaceFabric did not restore fabric %r after the JSON import" % original["name"])
            if self.api("fabric_api", "GetFabricName", slot) != original["name"]:
                self.mutate("fabric_api", "SetFabricName", slot, original["name"])
            taken[slot] = original["index"]
            replaced.append({"index": slot, "name": original["name"]})

        if by_pattern:
            for pattern, original in enumerate(assigned_before):
                slot = self.api("fabric_api", "GetFabricIndexForPattern", pattern)
                if not valid(original, len(backup)) or not valid(slot, len(names)):
                    continue
                if slot not in taken:
                    restore(slot, backup[original])
                elif taken[slot] != original:
                    conflicts.append({"pattern": pattern, "slot": slot, "original": original, "slot_restored_as": taken[slot]})
        for original in backup:
            if original["index"] in taken.values():
                continue
            candidates = [i for i, name in enumerate(names) if name == original["name"] and i not in taken]
            if len(candidates) > 1 and candidates[0] == 0:
                candidates = candidates[1:]
            if candidates:
                restore(candidates[0], original)
                continue
            slot = self.mutate("fabric_api", "AddFabric", str(original["path"]))
            self.verify(valid(slot, len(names) + 1) and slot == len(names), "AddFabric did not restore fabric %r after the JSON import" % original["name"])
            if self.api("fabric_api", "GetFabricName", slot) != original["name"]:
                self.mutate("fabric_api", "SetFabricName", slot, original["name"])
            names.append(original["name"])
            taken[slot] = original["index"]
            added.append(original["name"])
        removed = []
        if by_pattern:
            used = {self.api("fabric_api", "GetFabricIndexForPattern", i) for i in range(len(assigned_before))}
            for index in sorted((i for i in range(len(names)) if i not in taken and i not in used), reverse=True):
                removed.append(self.api("fabric_api", "GetFabricName", index))
                self.verify(self.mutate("fabric_api", "DeleteFabric", index) is not False, "Deleting the import's fabric %d failed" % index)
        final = [self.api("fabric_api", "GetFabricName", i) for i in range(self.api("fabric_api", "GetFabricCount", False))]
        before = [original["name"] for original in backup]
        on_copy = []
        if by_pattern:
            # After the deletions every pattern must sit on the restored original it had before.
            slots_now = [self.api("fabric_api", "GetFabricIndexForPattern", i) for i in range(len(assigned_before))]
            on_copy = [{"pattern": i, "fabric_index_before": a, "fabric_index_after": b} for i, (a, b) in enumerate(zip(assigned_before, slots_now))
                       if valid(a, len(backup)) and (not valid(b, len(final)) or final[b] != backup[a]["name"])]
        status = "matched" if final == before and not on_copy and not conflicts else "restored_list_differs"
        return {"status": status, "matched_by": "pattern_assignment" if by_pattern else "name", "replaced": replaced, "added": added,
                "removed_import_fabrics": removed, "names_before": before, "names_after": final,
                **({"patterns_not_on_their_fabric": on_copy} if on_copy else {}), **({"conflicts": conflicts} if conflicts else {})}

    def pattern_json_roundtrip(self, recovery_path, suffix, edit, tag):
        """Export the pattern JSON, apply edit(document), save recovery_path, import the edited copy written next to it
        and read the scene back. edit changes the document in place, returns a summary and raises BridgeError to refuse;
        it runs before any native mutation. The caller adds its own readback checks on the returned "after_document".

        Imported button heads become trims that take the first indices of MD's trim-inclusive pattern index space
        (live MD 2026.1.219, b-json-dialog p3/p5: GetAddlThicknessCollisionValue(0..k-1) read the k heads,
        AddGraphicStyleToPatternV2 on pattern 1 answered "not a real pattern" with two heads, unchanged after save and
        reopen). Index-based physics are therefore restored only when the imported document has no button heads."""
        recovery = self.path(recovery_path, (".zprj",))
        edited_path = recovery.with_name(recovery.stem + suffix + ".json")
        if edited_path.exists():
            raise BridgeError("file_exists", "The edited pattern JSON next to recovery_path already exists", {"path": str(edited_path)})
        count = self.before["pattern_count"]
        names = [self.api("pattern_api", "GetPatternPieceName", i) for i in range(count)]
        physics_before = [self.pattern_physics(i) for i in range(count)]
        document = self.pattern_json_probe(tag, full=True)
        if not isinstance(document, dict) or not isinstance(document.get("PatternList"), list):
            raise BridgeError("verification_failed", "Pattern JSON export failed or has no PatternList")
        # Copies are recognised on the unedited export: an edit that changes the outline would hide them (see drop_base_line_copies).
        exported_copies = self.base_line_copy_shapes(document)
        summary = edit(document)
        base_lines = self.drop_base_line_copies(document, exported_copies)
        heads = self.json_list_total(document, "ButtonHeadList")
        graphics_before = self.graphic_style_inventory()
        stage = _safe_runtime(self.root, "staging") / (self.operation_id + "-roundtrip-fabrics")
        stage.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            fabric_backup, fabric_assigned = self.roundtrip_fabric_backup(stage)
            backup = self.save({"path": str(recovery)})
            edited_path.write_text(json.dumps(document), encoding="utf-8")
            ok = self.mutate("pattern_api", "ImportPatternJSON", str(edited_path))
            self.verify(ok is True, "Native ImportPatternJSON returned false; restore recovery_path with document.open")
            fabrics = self.restore_roundtrip_fabrics(fabric_backup, fabric_assigned, by_pattern=not heads)
        finally:
            # The recovery .zprj (saved before the import) keeps the original fabrics; the .zfab copies are only working files.
            shutil.rmtree(stage, ignore_errors=True)
        after_count = self.api("pattern_api", "GetPatternCount")
        after_names = [self.api("pattern_api", "GetPatternPieceName", i) for i in range(after_count)]
        restored, checks, not_restored = [], {}, []
        if after_names == names and not heads:
            restored, checks = self.restore_roundtrip_physics(physics_before)
        elif after_names == names:
            not_restored = [{"index": index, "field": field, "value_before": before[field]} for index, before in enumerate(physics_before)
                            for field in ROUNDTRIP_RESTORED_PHYSICS if field in before and field not in before["unavailable"]]
        if after_count != count or after_names != names:
            raise BridgeError("verification_failed", "Patterns changed during the JSON round trip; restore recovery_path with document.open",
                              {"before": names, "after": after_names, "recovery": backup["artifact"]})
        after_document = self.pattern_json_probe(tag + "-after", full=True)
        return {"summary": summary, "pattern_names": names, "recovery": backup["artifact"], "document": document,
                "edited_json": {"path": str(edited_path), "sha256": file_sha256(edited_path)}, "after_document": after_document,
                "base_lines": {"dropped_copies": base_lines, "readback": self.base_line_readback(base_lines, after_document)},
                "button_heads_imported": heads, "physics_restored": restored, "physics_checks": checks, "physics_not_restored": not_restored,
                "fabrics": fabrics, "graphic_styles": {"before": graphics_before, "after": self.graphic_style_inventory()}}

    def roundtrip_failure(self, trip, message, details):
        return BridgeError("verification_failed", message + "; restore recovery_path with document.open", dict(details, recovery=trip["recovery"]))

    def line_exists(self, pattern, child, line):
        if child is None:
            info = _native_json(self.api("pattern_api", "GetPatternLineInfo", pattern))
            if not isinstance(info, dict) or info.get("status") != "success":
                raise BridgeError("precondition_failed", "Native line topology is unavailable")
            return line in {v.get("lineIndex") for v in info.get("lines", [])}
        length, reason = self.try_api("pattern_api", "GetLineLength", pattern, child, line)
        return reason is None and isinstance(length, (int, float)) and not isinstance(length, bool) and length > 0

    def sewing_create_segment(self, command):
        a, b = self.index(command["pattern_a"]), self.index(command["pattern_b"])
        ca, cb = command.get("child_a"), command.get("child_b")
        la, lb = int(command["line_a"]), int(command["line_b"])
        da, db = bool(command.get("direction_a", True)), bool(command.get("direction_b", True))
        if ca is not None and cb is None:
            # The 7-argument overload is segment(A) <-> inner shape(B); swap sides.
            a, b, ca, cb, la, lb, da, db = b, a, cb, ca, lb, la, db, da
        if a == b and ca == cb and la == lb:
            raise BridgeError("invalid_arguments", "Cannot sew a line onto itself (MD raises a modal dialog)")
        for pattern, child, line in ((a, ca, la), (b, cb, lb)):
            if not self.line_exists(pattern, child, line):
                raise BridgeError("object_not_found", "Sewing line index does not exist", {"pattern": pattern, "child": child, "line": line})
        prev_a = set(self.api("pattern_api", "GetSeamlinePairGroupListInPattern", a))
        prev_b = set(self.api("pattern_api", "GetSeamlinePairGroupListInPattern", b))
        if ca is None and cb is None:
            overload, ok = 6, self.mutate("pattern_api", "AddSeamlinePairGroup", a, la, b, lb, da, db)
        elif ca is None:
            overload, ok = 7, self.mutate("pattern_api", "AddSeamlinePairGroup", a, la, b, int(cb), lb, da, db)
        else:
            overload, ok = 8, self.mutate("pattern_api", "AddSeamlinePairGroup", a, int(ca), la, b, int(cb), lb, da, db)
        self.verify(ok is True, "Native sewing operation returned false")
        groups_a = set(self.api("pattern_api", "GetSeamlinePairGroupListInPattern", a))
        groups_b = set(self.api("pattern_api", "GetSeamlinePairGroupListInPattern", b))
        new = (groups_a - prev_a) & (groups_b - prev_b) if a != b else (groups_a - prev_a)
        self.verify(self.api("pattern_api", "GetSeamlinePairGroupCount") == self.before["sewing_count"] + 1 and len(new) == 1,
                    "New sewing group was not observed on both patterns")
        result = {"group_index": next(iter(new)), "overload_arguments": overload, "pattern_a": a, "child_a": ca, "line_a": la,
                  "pattern_b": b, "child_b": cb, "line_b": lb, "direction_a": da, "direction_b": db,
                  "segment_ranges": "not exposed by the native call API; use pattern JSON (arc-length fractions)"}
        return result, self.verification("verified", ["native_group_count_increment", "native_group_membership_both_patterns"], "native_readback",
                                         ["seam joins the semantically correct edges", "seam direction/twist"])

    def topstitch_styles(self):
        styles, reason = self.try_api("pattern_api", "GetTopstitchStyleList")
        if reason is not None or not isinstance(styles, list):
            raise BridgeError("host_api_unavailable", "Topstitch style list is unavailable", {"reason": reason})
        rows = []
        for entry in styles:
            index = self.map_field(entry, ("index",))
            try:
                index = int(str(index))
            except (TypeError, ValueError):
                index = None
            rows.append({"index": index, "name": self.map_field(entry, ("name",)), "native": entry})
        return rows

    def topstitch_count(self, pattern):
        value, reason = self.try_api("pattern_api", "GetPatternAssignedTopstitchCount", pattern)
        return value if reason is None and isinstance(value, int) and not isinstance(value, bool) else None

    def topstitch_add(self, command):
        styles = self.topstitch_styles()
        style = int(command["style_index"])
        if style not in {row["index"] for row in styles}:
            raise BridgeError("object_not_found", "Topstitch style index is not in GetTopstitchStyleList", {"styles": styles[:50]})
        mode = command["mode"]
        if mode == "segment":
            for key in self.explicit(command, ("seam_group_index", "start_ratio", "end_ratio")):
                raise BridgeError("invalid_arguments", key + " is only valid for mode=seamline")
            if "pattern_index" not in command or "line_index" not in command:
                raise BridgeError("invalid_arguments", "mode=segment requires pattern_index and line_index")
            pattern, line = self.index(command["pattern_index"]), int(command["line_index"])
            if not self.line_exists(pattern, None, line):
                raise BridgeError("object_not_found", "Topstitch line index is not in the native outer boundary")
            patterns = [pattern]
            before = {p: self.topstitch_count(p) for p in patterns}
            ok = self.mutate("pattern_api", "AddSegmentTopstitch", pattern, line, style)
        elif mode == "seamline":
            for key in ("pattern_index", "line_index"):
                if key in command:
                    raise BridgeError("invalid_arguments", key + " is only valid for mode=segment")
            if "seam_group_index" not in command:
                raise BridgeError("invalid_arguments", "mode=seamline requires seam_group_index")
            group = int(command["seam_group_index"])
            if not 0 <= group < self.before["sewing_count"]:
                raise BridgeError("object_not_found", "Invalid seamline pair group index")
            start, end = float(command.get("start_ratio", 0.0)), float(command.get("end_ratio", 1.0))
            if not start < end:
                raise BridgeError("invalid_arguments", "start_ratio must be below end_ratio")
            patterns = [p["index"] for p in self.before["patterns"] if group in (p.get("sewing_groups") or [])]
            before = {p: self.topstitch_count(p) for p in patterns}
            ok = self.mutate("pattern_api", "AddSeamlineTopstitch", group, start, end, style)
        else:
            raise BridgeError("invalid_arguments", "Unknown topstitch mode")
        self.verify(ok is True, "Native topstitch call returned false")
        after = {p: self.topstitch_count(p) for p in patterns}
        observable = all(before[p] is not None and after[p] is not None for p in patterns) and bool(patterns)
        increased = observable and sum(after.values()) > sum(before.values())
        result = {"mode": mode, "style_index": style, "patterns": patterns, "assigned_topstitch_count_before": before,
                  "assigned_topstitch_count_after": after, "count_increased": increased if observable else None,
                  "geometry_note": "Topstitches export as separate Topstitch_* OBJ groups (community-measured)."}
        if observable:
            self.verify(increased, "Assigned topstitch count did not increase")
        return result, self.verification("verified" if observable else "observed", ["native_returned_true"] + (["assigned_topstitch_count_increment"] if observable else []),
                                         "native_readback" if observable else "native_return_only",
                                         ["stitch placement/length", "start/end ratio scale (fraction vs percent)" if mode == "seamline" else "stitch style appearance"])

    def bundled_preset(self, relative):
        """A read-only preset shipped inside the MD app bundle, or None."""
        roots = list(getattr(self, "preset_roots", None) or ())
        if not roots:
            try:
                roots += [parent for parent in Path(sys.executable).resolve().parents if parent.suffix == ".app"]
            except (OSError, RuntimeError):
                pass
            roots += list(MD_APP_BUNDLES)
        for root in roots:
            try:
                base = (Path(root) / "Contents" / "Resources" / "Preset").resolve()
                candidate = (base / relative).resolve()
                if _contained(candidate, base) and candidate.is_file() and not candidate.is_symlink() and candidate.stat().st_size > 0:
                    return candidate
            except OSError:
                continue
        return None

    def trim_style_inventory(self, category):
        """Style inventory of one trim category; count None means unknown (not empty)."""
        attempts = []

        def done(source, entries):
            return {"available": True, "source": source, "count": len(entries), "entries": entries[:200]}
        if category in ("button", "trim", "graphic"):
            getter = {"button": "GetButtonHeadStyleListWithIndex", "trim": "GetTrimStyleListWithIndex", "graphic": "GetGraphicStyleListWithIndex"}[category]
            raw, reason = self.try_api("utility_api", getter)
            entries = parse_style_entries(raw) if reason is None else None
            if entries is not None:
                return done(getter, entries)
            attempts.append({"source": getter, "reason": reason or "unparseable return", "raw": _short(raw, 300) if reason is None else None})
        if category == "topstitch":
            try:
                rows = self.topstitch_styles()
                return done("GetTopstitchStyleList", rows)
            except BridgeError as exc:
                attempts.append({"source": "GetTopstitchStyleList", "reason": str(exc)})
        browser_type = {"button": "OB_TYPE_BUTTON", "buttonhole": "OB_TYPE_BUTTON_HOLE", "trim": "OB_TYPE_TRIM", "zipper": "OB_TYPE_ZIPPER",
                        "graphic": "OB_TYPE_GRAPHIC", "topstitch": "OB_TYPE_TOPSTITCH"}[category]
        names, reason = self.object_browser_names(browser_type, True)
        if names is not None:
            return done("GetObjectBrowserItems(" + browser_type + ", include unused)", [{"index": i, "name": name} for i, name in enumerate(names)])
        attempts.append({"source": "GetObjectBrowserItems(" + browser_type + ")", "reason": reason})
        unknown = {"available": False, "count": None, "entries": [], "attempts": attempts}
        if category in ("button", "buttonhole"):
            # Informational only (never used to block): the text inventory lists trims by name.
            text, why = self.try_api("pattern_api", "ExportObjectBrowserMaterialsList")
            if why is None and isinstance(text, str):
                word = "buttonhole" if category == "buttonhole" else "button"
                unknown["materials_list_hint"] = [line.strip() for line in text.splitlines()
                                                  if word in line.lower() and (category == "buttonhole" or "buttonhole" not in line.lower())][:20]
        return unknown

    def trim_add(self, command, kind):
        button = kind == "button.add"
        # Before the optional default-style load, which would already change the scene.
        self.require_host_api("AddButtonToPattern" if button else "AddButtonHoleToPattern")
        pattern = self.index(command["pattern_index"])
        frame_name = command.get("frame", "pattern_bbox")
        x, y = float(command["x_mm"]), float(command["y_mm"])
        native, absolute, frame, frame_error = self.resolve_frame_point(pattern, x, y, frame_name)
        landing = None
        if frame is not None:
            landing = self.landing(frame, absolute)
            if not landing["on_pattern"]:
                raise BridgeError("invalid_arguments", "Position does not land on the pattern (MD would return false)",
                                  {"landing": landing, "native_arguments": {"x": native[0], "y": native[1]}, "frame": frame_name,
                                   "frame_conversion": self.frame_record(frame)})
        inventory = self.trim_style_inventory("button" if button else "buttonhole")
        loaded = None
        if inventory["count"] == 0:
            if button and command.get("load_default_style", True):
                preset = self.bundled_preset(BUTTON_PRESET)
                if preset is not None:
                    ok = self.mutate("utility_api", "OpenButtonHeadStyleFileByIndex", str(preset), 0)
                    loaded = {"preset": str(preset), "native_call": "OpenButtonHeadStyleFileByIndex", "index": 0, "returned": ok}
                    inventory = self.trim_style_inventory("button")
                else:
                    loaded = {"preset": None, "reason": "bundled " + BUTTON_PRESET + " not found in the MD app bundle"}
            if inventory["count"] == 0:
                if not button:
                    hint = "The API has no buttonhole style loader: create one buttonhole with MD's 2D Buttonhole tool once, then retry."
                elif loaded and loaded.get("preset"):
                    hint = "Loading MD's bundled Basic_Button.btn did not produce a button head style."
                elif loaded:
                    hint = "MD's bundled Basic_Button.btn was not found."
                else:
                    hint = "load_default_style=false; set it true to load MD's bundled Basic_Button.btn."
                raise BridgeError("no_button_style", "No " + ("button head" if button else "buttonhole") + " style exists in this scene, so "
                                  + ("AddButtonToPattern" if button else "AddButtonHoleToPattern") + " would return false. " + hint,
                                  {"style_inventory": inventory, "default_style_load": loaded})
        before = self.pattern_json_probe("trim-before") if command.get("verify_with_pattern_json", True) else None
        setter = "AddButtonToPattern" if button else "AddButtonHoleToPattern"
        angle = float(command.get("angle_deg", 0.0))
        ok = self.mutate("pattern_api", setter, pattern, float(native[0]), float(native[1]), angle)
        diagnostics = {"documented_causes": BUTTON_FAILURE_CAUSES, "native_call": setter,
                       "native_arguments": {"pattern_index": pattern, "x_mm": native[0], "y_mm": native[1], "angle_deg": angle},
                       "frame": frame_name, "frame_conversion": self.frame_record(frame) if frame else {"available": False, "reason": frame_error},
                       "landing": landing, "pattern_has_curved_lines": frame["curved_outline"] if frame else None,
                       "style_inventory": inventory, "default_style_load": loaded}
        if ok is not True:
            raise BridgeError("verification_failed", "Native " + setter + " returned false; documented causes: " + "; ".join(BUTTON_FAILURE_CAUSES), diagnostics)
        after = self.pattern_json_probe("trim-after") if before is not None else None
        field = "button_count" if button else "buttonhole_count"
        result = {"pattern_index": pattern, "x_mm": command["x_mm"], "y_mm": command["y_mm"], "angle_deg": command.get("angle_deg", 0.0),
                  "native_call": setter, "frame": frame_name, "native_arguments": diagnostics["native_arguments"],
                  "coordinate_frame": "native: pattern pseudo-bounding-box frame, mm, Y down, item center (CLO docs)",
                  "frame_conversion": diagnostics["frame_conversion"], "landing": landing, "style_inventory": inventory, "default_style_load": loaded,
                  "pattern_json_count_before": before.get(field) if before else None, "pattern_json_count_after": after.get(field) if after else None}
        observable = before is not None and after is not None
        if observable:
            self.verify(after[field] == before[field] + 1, "Pattern JSON " + field + " did not increase by one")
        unverified = ["exact placement", "trim style"]
        if frame_name == "absolute":
            unverified.append("absolute->pseudo-bounding-box conversion (mesh centroid approximated; exact for symmetric patterns)")
        return result, self.verification("verified" if observable else "observed", ["native_returned_true"] + (["pattern_json_trim_count_increment"] if observable else []),
                                         "pattern_json_readback" if observable else "native_return_only", unverified)

    def avatar_pose_import(self, command):
        path = self.path(command["path"], (".pos",), True)
        avatars = self.avatars()
        if not avatars:
            raise BridgeError("precondition_failed", "Pose import requires a loaded avatar")
        backup = self.save({"path": str(self.path(command["recovery_path"], (".zprj",)))}) if "recovery_path" in command else None
        ok = self.mutate("import_api", "ImportPose", str(path), bool(command.get("pose_and_translation", False)), bool(command.get("bottom_to_ground", True)))
        self.verify(ok is True, "Native ImportPose returned false")
        after = self.avatars()
        self.verify(len(after) == len(avatars), "Pose import changed the avatar count")
        result = {"source_path": str(path), "source_sha256": file_sha256(path), "pose_and_translation": command.get("pose_and_translation", False),
                  "bottom_to_ground": command.get("bottom_to_ground", True), "avatars": after,
                  "recovery": backup["artifact"] if backup else None, "pose_geometry_verified": False}
        return result, self.verification("observed", ["native_returned_true", "avatar_count_preserved"] + (["recovery_archive_saved"] if backup else []),
                                         "native_return_only", ["avatar joint pose", "garment re-drape after pose change"])

    def animation_record(self, command):
        start, end = float(command["start_frame"]), float(command["end_frame"])
        if not end > start:
            raise BridgeError("invalid_arguments", "end_frame must be greater than start_frame")
        if self.before["pattern_count"] == 0:
            raise BridgeError("precondition_failed", "Animation recording requires garment patterns")
        before = {name: self.try_api("utility_api", getter)[0] for name, getter in (("start_frame", "GetStartAnimationFrame"), ("end_frame", "GetEndAnimationFrame"),
                                                                                    ("total_end_frame", "GetTotalEndAnimationFrame"), ("current_frame", "GetCurrentAnimationFrame"))}
        began = time.time()
        returned = self.mutate("utility_api", "RunAnimationRecording", start, end)
        self.verify(returned is None, "Native RunAnimationRecording returned an unexpected value")
        after = {name: self.try_api("utility_api", getter)[0] for name, getter in (("start_frame", "GetStartAnimationFrame"), ("end_frame", "GetEndAnimationFrame"),
                                                                                   ("total_end_frame", "GetTotalEndAnimationFrame"), ("current_frame", "GetCurrentAnimationFrame"))}
        result = {"requested_frames": [start, end], "frames_before": before, "frames_after": after, "elapsed_seconds": round(time.time() - began, 4),
                  "recorded_cache_verified": False, "note": "RunAnimationRecording blocks MD until it returns; long ranges can exceed the request deadline."}
        return result, self.verification("observed", ["native_returned", "animation_frame_getters_read"], "native_return_only",
                                         ["recorded cloth cache content", "frame-range semantics", "whether SetAnimationRecording is also required"])

    def import_mesh(self, command):
        path = self.path(command["path"], (".obj", ".fbx"), True)
        recovery = self.path(command["recovery_path"], (".zprj",))
        object_type = command["object_type"]
        if object_type == "garment":
            return self.import_mesh_garment(command, path, recovery)
        # Live MD 2026.1.149: a collision import without bAdd REPLACED the loaded
        # avatar. Collision/trim imports therefore append by default.
        append = bool(command.get("append", object_type != "avatar"))
        names_before = self.api("export_api", "GetAvatarNameList")
        avatars_before = self.api("export_api", "GetAvatarCount")
        self.verify(isinstance(names_before, list) and len(names_before) == avatars_before, "Native avatar names do not match the avatar count")
        backup = self.save({"path": str(recovery)})
        options = self.native_object("ImportExportOption")
        options.ImportObjectType = IMPORT_OBJECT_TYPES[object_type]
        options.bAdd = append
        options.bAutoTranslate = bool(command.get("auto_translate", False))
        options.scale = float(command.get("scale", 1.0))
        native = "ImportOBJ" if path.suffix.lower() == ".obj" else "ImportFBX"
        ok = self.mutate("import_api", native, str(path), options)
        self.verify(ok is True, "Native " + native + " returned false")
        avatars_after = self.api("export_api", "GetAvatarCount")
        names_after = self.api("export_api", "GetAvatarNameList")
        result = {"source_path": str(path), "source_sha256": file_sha256(path), "object_type": object_type,
                  "native_import_object_type": IMPORT_OBJECT_TYPES[object_type], "native_call": native, "recovery": backup["artifact"],
                  "append": append, "avatar_count_before": avatars_before, "avatar_count_after": avatars_after,
                  "avatar_names_before": names_before, "avatar_names_after": names_after, "scale": options.scale,
                  "auto_translate": options.bAutoTranslate}
        checks = ["recovery_archive_saved", "native_returned_true"]
        preserved = isinstance(names_after, list) and names_after[:len(names_before)] == names_before
        if object_type in ("avatar", "collision") and append:
            self.verify(avatars_after == avatars_before + 1 and preserved,
                        "Import did not add exactly one avatar/collision object while keeping the existing ones (names " + repr(names_before) + " -> " + repr(names_after) + ")")
            checks += ["avatar_count_increment", "existing_avatar_names_preserved"]
        elif object_type in ("avatar", "collision"):
            self.verify(avatars_after >= 1, "Replace import left no avatar/collision object")
            checks.append("avatar_present_after_replace")
            result["replaced_avatars"] = [name for name in names_before if name not in (names_after or [])]
        else:
            self.verify(avatars_after == avatars_before and preserved, "Trim import changed the avatar/collision objects (names "
                        + repr(names_before) + " -> " + repr(names_after) + ")")
            checks.append("avatars_unchanged_by_trim_import")
        if object_type == "collision" and not append:
            result["warning"] = "append=false replaces the loaded avatar(s) with the collision mesh (live MD 2026.1.149 and 2026.1.219)"
        return result, self.verification("observed", checks, "native_readback" if object_type != "trim" else "native_return_only",
                                         ["imported geometry placement and scale", "ImportObjectType value semantics (0 avatar/collision, 1 trim assumed)",
                                          "collision mesh behaves as a collider (no separate collision getter)"])

    def import_mesh_garment(self, command, path, recovery):
        """OBJ as garment: ImportObjectType 2 with bTrace2DPatternsUVMap traces one 2D pattern per UV island.

        Live MD 2026.1.219 (probe 2026-10-07): a 300 x 400 mm panel with UV 0.3 x 0.4 became
        a 300 x 400 mm pattern (area 120000 mm2); with UV 0.6 x 0.4 the pattern took the UV proportions (471 x 314 mm), so
        the 2D shape comes from the UV island and its size from MD's own scaling. Re-importing a draped pencil skirt exported
        by fit.capture gave both patterns back within +0.7 % / +1.9 % of their original area, the cloth in its draped 3D
        shape and without seams. ImportOBJ returned False although the patterns were added; without
        bTrace2DPatternsUVMap nothing was added. FBX was not probed."""
        if path.suffix.lower() != ".obj":
            raise BridgeError("invalid_arguments", "object_type garment is verified for OBJ files only")
        if command.get("append") is False:
            raise BridgeError("invalid_arguments", "A garment import always adds to the scene (append=false is not supported)")
        count_before = self.before["pattern_count"]
        names_before = self.api("export_api", "GetAvatarNameList")
        backup = self.save({"path": str(recovery)})
        options = self.native_object("ImportExportOption")
        options.ImportObjectType = IMPORT_OBJECT_TYPES["garment"]
        options.bTrace2DPatternsUVMap = True
        options.bAdd = True
        options.bAutoTranslate = bool(command.get("auto_translate", False))
        options.scale = float(command.get("scale", 1.0))
        returned = self.mutate("import_api", "ImportOBJ", str(path), options)
        count_after = self.api("pattern_api", "GetPatternCount")
        names_after = self.api("export_api", "GetAvatarNameList")
        self.verify(count_after > count_before, "The garment import added no pattern (does the OBJ have UV coordinates?); restore recovery_path if needed")
        self.verify(names_after == names_before, "The garment import changed the avatars")
        patterns = []
        for index in range(count_before, count_after):
            patterns.append({"index": index, "name": self.api("pattern_api", "GetPatternPieceName", index),
                             "area_mm2": self.api("pattern_api", "GetPatternPieceArea", index),
                             "bounds_native": self.api("pattern_api", "GetBoundingBoxOfPattern", index)})
        result = {"source_path": str(path), "source_sha256": file_sha256(path), "object_type": "garment", "native_call": "ImportOBJ",
                  "native_import_object_type": IMPORT_OBJECT_TYPES["garment"], "trace_2d_patterns_from_uv": True, "native_returned": returned,
                  "recovery": backup["artifact"], "pattern_count_before": count_before, "pattern_count_after": count_after, "patterns": patterns,
                  "scale": options.scale, "auto_translate": options.bAutoTranslate,
                  "note": "One pattern per UV island, shaped like the island, cloth kept in the OBJ's 3D shape; the patterns are unsewn. Check sizes (area_mm2) against the source, then sew and simulate."}
        return result, self.verification("observed", ["recovery_archive_saved", "pattern_count_increment", "avatars_unchanged"], "native_readback",
                                         ["traced pattern size vs. the 3D mesh (MD scales the UV island)",
                                          "the imported patterns are unsewn and named Pattern_<id>, not after the OBJ groups"])

    # ------------------------------------------------------------------
    # Construction details (P2): edges, graphics, zippers, trim inventory
    # ------------------------------------------------------------------
    @staticmethod
    def json_diff_paths(before, after, path="$", out=None, limit=60):
        out = [] if out is None else out
        if len(out) >= limit:
            return out
        if isinstance(before, dict) and isinstance(after, dict):
            for key in sorted(set(before) | set(after), key=str):
                if len(out) >= limit:
                    break
                if key not in before or key not in after:
                    out.append({"path": path + "." + str(key), "change": "added" if key not in before else "removed",
                                "value": _short(after.get(key, before.get(key)), 200)})
                else:
                    Dispatcher.json_diff_paths(before[key], after[key], path + "." + str(key), out, limit)
        elif isinstance(before, list) and isinstance(after, list) and len(before) == len(after):
            for i, (a, b) in enumerate(zip(before, after)):
                if len(out) >= limit:
                    break
                Dispatcher.json_diff_paths(a, b, path + "[" + str(i) + "]", out, limit)
        elif canonical_hash(before) != canonical_hash(after):
            out.append({"path": path, "change": "changed", "before": _short(before, 200), "after": _short(after, 200)})
        return out

    @staticmethod
    def matching_keys(value, path="$", out=None, limit=40):
        out = [] if out is None else out
        if isinstance(value, dict):
            for key, item in value.items():
                if len(out) >= limit:
                    break
                if EDGE_JSON_KEYS.search(str(key)):
                    out.append({"path": path + "." + str(key), "value": _short(item, 200)})
                Dispatcher.matching_keys(item, path + "." + str(key), out, limit)
        elif isinstance(value, list):
            for i, item in enumerate(value):
                if len(out) >= limit:
                    break
                Dispatcher.matching_keys(item, path + "[" + str(i) + "]", out, limit)
        return out

    def pattern_edge_set(self, command):
        index = self.index(command["pattern_index"])
        keys = [key for key in ("line_index", "all_lines") if key in command]
        if len(keys) != 1:
            raise BridgeError("invalid_arguments", "Provide exactly one of line_index or all_lines=true")
        if "all_lines" in command:
            if command["all_lines"] is not True:
                raise BridgeError("invalid_arguments", "all_lines must be true when given")
            line = EDGE_ALL_LINES
        else:
            line = int(command["line_index"])
            if not self.line_exists(index, None, line):
                raise BridgeError("object_not_found", "line_index is not in the native outer boundary", {"pattern_index": index, "line_index": line})
        features = [name for name in EDGE_FEATURES if name in command]
        if not features:
            raise BridgeError("invalid_arguments", "Provide elastic, shirring and/or seam_taping")
        plan = []
        for name in features:
            spec = command[name]
            toggle, params = EDGE_FEATURES[name]
            given = [(field, setter, convert) for field, setter, convert in params if field in spec]
            if not spec:
                raise BridgeError("invalid_arguments", name + " needs at least one field")
            if spec.get("enabled") is False and given:
                raise BridgeError("invalid_arguments", name + " parameters require enabled=true or enabled omitted")
            if name == "elastic" and "strength_ratio" in spec and "total_length_mm" in spec:
                raise BridgeError("invalid_arguments", "Give elastic strength_ratio or total_length_mm, not both: MD's UI couples elastic ratio and total "
                                  "length, so the effective value would depend on call order")
            if spec.get("enabled") is True:
                plan.append((name, "enabled", toggle, True))
            for field, setter, convert in given:
                plan.append((name, field, setter, convert(spec[field])))
            if spec.get("enabled") is False:
                plan.append((name, "enabled", toggle, False))
        # Refuse the whole request before the first setter when any planned setter is a host stub
        # (MD 2026.1.219: every SetPatternPieceShirring* binding), so nothing is half-applied.
        self.require_host_api(*[setter for _, _, setter, _ in plan])
        before_doc = self.pattern_json_probe("edge-before", full=True) if command.get("verify_with_pattern_json", True) else None
        applied = []
        self._write_journal("dispatching_batch", native_call="pattern_api.edge_batch", calls=len(plan))
        try:
            for feature, field, setter, value in plan:
                returned = self.mutate("pattern_api", setter, index, line, value, journal=False)
                applied.append({"feature": feature, "field": field, "native_call": setter, "native_arguments": [index, line, value], "returned": returned})
        except BridgeError as exc:
            if exc.code != "incomplete":
                raise
            progress = {"applied": applied, "next_native_call_executed": False}
            raise BridgeError("incomplete", "Request deadline reached during edge property updates", progress, progress)
        self._write_journal("native_returned", native_call="pattern_api.edge_batch", applied=len(applied))
        result = {"pattern_index": index, "line_index": line, "all_lines": line == EDGE_ALL_LINES, "native_calls": applied,
                  "requested": {name: command[name] for name in features},
                  "readback": "none: MD 2026.1.149 and 2026.1.219 exposes no getter for elastic, shirring or seam taping (write-only setters)"}
        unexpected = [call for call in applied if call["returned"] is not None]
        if unexpected:
            raise BridgeError("verification_failed", "An edge setter returned an unexpected value (documented: None)", {"calls": unexpected}, result)
        after_doc = self.pattern_json_probe("edge-after", full=True) if before_doc is not None else None
        observation = None
        if isinstance(before_doc, dict) and isinstance(after_doc, dict):
            before_list, after_list = before_doc.get("PatternList"), after_doc.get("PatternList")
            entry_before = before_list[index] if isinstance(before_list, list) and index < len(before_list) else None
            entry_after = after_list[index] if isinstance(after_list, list) and index < len(after_list) else None
            observation = {"document_changed": canonical_hash(before_doc) != canonical_hash(after_doc),
                           "pattern_entry_changes": self.json_diff_paths(entry_before, entry_after),
                           "edge_property_keys_after": self.matching_keys(entry_after),
                           "scope": "staged pattern JSON (PatternList index assumed equal to the pattern index); an observation, not a readback contract"}
        result["pattern_json_observation"] = observation if observation is not None else {"available": False}
        self.require_identity_preserved(result)
        unverified = [feature + "." + field + " (write-only: no native getter)" for feature, field, _, _ in plan]
        unverified += ["simulation/visual effect", "native units of strength, strength_ratio, height and interval (mm assumed for *_mm fields)"]
        if line == EDGE_ALL_LINES:
            unverified.append("_lineIndex -1 applies to every outline line (CLO docs)")
        checks = ["line_index_in_native_outline" if line != EDGE_ALL_LINES else "explicit_all_lines", "native_setters_returned_none", "native_uuid_order_preserved"]
        if observation is not None:
            checks.append("pattern_json_diff_recorded")
        return result, self.verification("observed", checks, "native_return_and_pattern_json_diff" if observation is not None else "native_return_only", unverified)

    # Graphics (prints) -------------------------------------------------
    @staticmethod
    def native_status(value):
        """'success'/'failure'/... from a native JSON(-like) status string, or None if unreadable."""
        if isinstance(value, dict) and "status" in value:
            return str(value["status"]).strip().lower()
        text = value.get("raw") if isinstance(value, dict) else value if isinstance(value, str) else None
        match = re.search(r"(?i)status\W+([a-z]+)", text) if isinstance(text, str) else None
        return match.group(1).lower() if match else None

    def graphic_count(self):
        count = self.api("utility_api", "GetGraphicStyleCount")
        if isinstance(count, bool) or not isinstance(count, int) or not 0 <= count <= 1000:
            raise BridgeError("native_readback_invalid", "GetGraphicStyleCount returned an invalid value", {"value": repr(count)[:200]})
        return count

    def graphic_style_total(self):
        """Graphic styles in the Object Browser list (GetGraphicStyleListWithIndex).

        Live MD 2026.1.149: GetGraphicStyleCount (documented as the current colorway's count)
        stayed 0 after AddGraphicStyleFromImageFile although the style list held the new entry,
        so the list is the inventory for insert positions and index bounds.
        """
        raw, reason = self.try_api("utility_api", "GetGraphicStyleListWithIndex")
        entries = parse_style_entries(raw) if reason is None and raw is not None else None
        count = self.graphic_count()
        return (max(len(entries), count) if isinstance(entries, list) else count), entries

    def graphic_index(self, value):
        count, _ = self.graphic_style_total()
        if not 0 <= value < count:
            raise BridgeError("object_not_found", "Invalid graphic style index", {"index": value, "graphic_style_count": count})
        return int(value), count

    @staticmethod
    def native_xy(value):
        if value is None:
            return None
        if isinstance(value, (list, tuple)) and len(value) >= 2:
            return [float(value[0]), float(value[1])]
        x, y = getattr(value, "x", None), getattr(value, "y", None)
        return [float(x), float(y)] if isinstance(x, (int, float)) and isinstance(y, (int, float)) else None

    @staticmethod
    def native_dims(value):
        width, height = getattr(value, "width", None), getattr(value, "height", None)
        if isinstance(width, (int, float)) and isinstance(height, (int, float)) and not isinstance(width, bool):
            return [float(width), float(height)]
        return None

    @staticmethod
    def native_rgba(value):
        if isinstance(value, (list, tuple)) and len(value) == 4:
            channels = list(value)
        else:
            channels = [getattr(value, key, None) for key in ("R", "G", "B", "A")]
        if not all(isinstance(item, (int, float)) and not isinstance(item, bool) for item in channels):
            return None, None
        if all(item <= 1.0 for item in channels) and any(float(item) != int(item) for item in channels):
            return [float(item) * 255.0 for item in channels], "0..1 scaled to 0..255"
        return [float(item) for item in channels], "0..255"

    def graphic_placement(self, style, pattern, colorway):
        row, unavailable = {"pattern_index": pattern}, {}
        dims, reason = self.try_api("utility_api", "GetGraphicStyleDimensionsOnPattern", colorway, style, pattern)
        row["dimensions_mm"] = self.native_dims(dims) if reason is None else None
        if reason is not None:
            unavailable["dimensions_mm"] = reason
        points, reason = self.try_api("utility_api", "GetGraphicStylePlacementPoints", colorway, style, pattern, True)
        if reason is None:
            row["center_2d"] = self.native_xy(getattr(points, "center", None))
            row["corners_2d"] = [self.native_xy(item) for item in (getattr(points, "corners", None) or [])][:8]
        else:
            unavailable["placement_points"] = reason
        locked, reason = self.try_api("utility_api", "IsGraphicInstanceLocked", pattern, style)
        row["instance_locked"] = locked if reason is None and isinstance(locked, bool) else None
        row["unavailable"] = unavailable
        return row

    def graphic_row(self, style, colorway, include_placements):
        row, unavailable = {"style_index": style}, {}
        for field, getter in (("name", "GetGraphicStyleName"), ("style_locked", "IsGraphicStyleLocked")):
            value, reason = self.try_api("utility_api", getter, style)
            row[field] = value if reason is None else None
            if reason is not None:
                unavailable[field] = reason
        color, reason = self.try_api("utility_api", "GetGraphicStyleColor", style)
        row["color_rgba_255"], row["color_scale"] = self.native_rgba(color) if reason is None else (None, None)
        dims, reason = self.try_api("utility_api", "GetGraphicStyleDimensions", style)
        row["style_dimensions_mm"] = self.native_dims(dims) if reason is None else None
        patterns, reason = self.try_api("utility_api", "GetGraphicStylePatternPieceIndices", style)
        row["pattern_indices"] = [int(i) for i in patterns] if reason is None and isinstance(patterns, (list, tuple)) else None
        if reason is not None:
            unavailable["pattern_indices"] = reason
        if include_placements and row["pattern_indices"]:
            row["placements"] = [self.graphic_placement(style, pattern, colorway) for pattern in row["pattern_indices"][:100]]
            positions, reason = self.try_api("utility_api", "GetGraphicStylePosition", style, True)
            row["positions_2d_native"] = _jsonable(positions, {}) if reason is None else None
        row["unavailable"] = unavailable
        return row

    def graphic_list(self, command):
        colorway = int(command.get("colorway_index", 0))
        count, _ = self.graphic_style_total()
        if "index" in command:
            styles = [self.graphic_index(command["index"])[0]]
        else:
            styles = list(range(min(count, 500)))
        listing, reason = self.try_api("utility_api", "GetGraphicStyleListWithIndex")
        total, total_reason = self.try_api("utility_api", "GetTotalGraphicItemQuantity")
        result = {"graphic_style_count": count, "colorway_index": colorway,
                  "style_list_native": parse_style_entries(listing) if reason is None else {"available": False, "reason": reason},
                  "total_graphic_items": total if total_reason is None else None,
                  "styles": [self.graphic_row(style, colorway, command.get("include_placements", True)) for style in styles],
                  "index_scope": "graphic style list of the current colorway; pattern-local placement frame per CLO docs",
                  "units": "mm (CLO docs); GetGraphicStyleDimensionsOnPattern width/height 'measured from the center outward' (full vs half extent unverified)"}
        if count > len(styles) and "index" not in command:
            result["truncated_to"] = len(styles)
        return result, self.verification("observed", ["native_graphic_getters"], "native_readback",
                                         ["placement frame of GetGraphicStylePlacementPoints", "colorway semantics beyond colorway_index"])

    def graphic_add(self, command):
        path = self.path(command["path"], IMAGE_EXTENSIONS, True)
        if path.stat().st_size > MAX_TEXTURE_BYTES:
            raise BridgeError("invalid_arguments", "Image exceeds 256 MiB")
        readable, reason = self.try_api("utility_api", "IsReadableImageFormat", str(path))
        if reason is None and readable is not True:
            raise BridgeError("invalid_arguments", "Host does not recognize this file as a readable image")
        pattern = self.index(command["pattern_index"])
        colorway = int(command.get("colorway_index", 0))
        frame_name = command.get("frame", "pattern_bbox")
        x, y = float(command["x_mm"]), float(command["y_mm"])
        width, height = float(command["width_mm"]), float(command["height_mm"])
        native, absolute, frame, frame_error = self.resolve_frame_point(pattern, x, y, frame_name)
        landing = None
        if frame is not None:
            landing = self.landing(frame, absolute)
            if not landing["on_pattern"]:
                raise BridgeError("invalid_arguments", "Graphic center does not land on the pattern",
                                  {"landing": landing, "native_arguments": {"x": native[0], "y": native[1]}, "frame": frame_name,
                                   "frame_conversion": self.frame_record(frame)})
        face = GRAPHIC_FACES[command.get("face", "front")]
        angle, z_offset = float(command.get("angle_deg", 0.0)), float(command.get("z_offset_native", 0.0))
        count, _ = self.graphic_style_total()
        source_sha256 = file_sha256(path)
        added = self.mutate("utility_api", "AddGraphicStyleFromImageFile", str(path), count)
        self.verify(added is True, "Native AddGraphicStyleFromImageFile returned false")
        style = count
        progress = {"graphic_style_index": style, "note": "The graphic style may exist in the Object Browser; remove it with graphic.remove mode=browser_only if needed."}
        after_count, after_entries = self.graphic_style_total()
        if after_count != count + 1:
            raise BridgeError("verification_failed", "Graphic style list did not grow by one", {"before": count, "after": after_count,
                              "style_list": after_entries[:20] if isinstance(after_entries, list) else None}, progress)
        arguments = {"pattern_index": pattern, "graphic_style_index": style, "x_mm": native[0], "y_mm": native[1], "width_mm": width,
                     "height_mm": height, "face": face, "z_offset_native": z_offset, "angle_deg": angle}
        raw = self.mutate("utility_api", "AddGraphicStyleToPatternV2", pattern, style, float(native[0]), float(native[1]), width, height, face, z_offset, angle)
        placed = _native_json(raw)
        status = self.native_status(placed)
        if status is not None and status != "success":
            raise BridgeError("verification_failed", "Native AddGraphicStyleToPatternV2 did not report success",
                              {"native": _short(placed, 1000), "native_arguments": arguments, "frame": frame_name, "landing": landing}, progress)
        checks, observations = {}, {}
        indices, reason = self.try_api("utility_api", "GetGraphicStylePatternPieceIndices", style)
        if reason is None and isinstance(indices, (list, tuple)):
            checks["placed_on_pattern"] = {"status": "matched" if pattern in [int(i) for i in indices] else "mismatch", "expected": pattern, "actual": list(indices)}
        else:
            checks["placed_on_pattern"] = {"status": "readback_unavailable", "expected": pattern, "reason": reason}
        if "name" in command:
            # Live MD 2026.1.149: a name set before AddGraphicStyleToPatternV2 was replaced by the
            # image file name, so rename after placing; a name mismatch is cosmetic (observation).
            self.mutate("utility_api", "SetGraphicStyleName", style, command["name"])
            name, reason = self.try_api("utility_api", "GetGraphicStyleName", style)
            observations["name"] = {"status": "matched" if reason is None and name == command["name"] else ("readback_unavailable" if reason else "mismatch"),
                                    "expected": command["name"], "actual": name if reason is None else None}
        placement = self.graphic_placement(style, pattern, colorway)
        dims = placement.get("dimensions_mm")
        if dims is None:
            observations["dimensions_mm"] = {"status": "readback_unavailable"}
        elif abs(dims[0] - width) <= 0.05 and abs(dims[1] - height) <= 0.05:
            observations["dimensions_mm"] = {"status": "matched", "expected": [width, height], "actual": dims}
        elif abs(dims[0] - width / 2) <= 0.05 and abs(dims[1] - height / 2) <= 0.05:
            observations["dimensions_mm"] = {"status": "matched_as_half_extents", "expected": [width, height], "actual": dims}
        else:
            observations["dimensions_mm"] = {"status": "differs", "expected": [width, height], "actual": dims}
        center = placement.get("center_2d")
        if center is None:
            observations["center_2d"] = {"status": "readback_unavailable"}
        else:
            observations["center_2d"] = {"status": "matched" if math.dist(center, native) <= 0.5 else "differs", "expected_native": list(native), "actual": center,
                                         "note": "GetGraphicStylePlacementPoints reports 2D 'pattern-local' coordinates; identity with the pseudo-bounding-box frame is unverified"}
        result = {"graphic_style_index": style, "graphic_style_count": after_count, "source_path": str(path), "source_sha256": source_sha256,
                  "native_calls": ["AddGraphicStyleFromImageFile", "AddGraphicStyleToPatternV2"], "native_arguments": arguments,
                  "native_placement_result": placed, "frame": frame_name,
                  "frame_conversion": self.frame_record(frame) if frame else {"available": False, "reason": frame_error},
                  "landing": landing, "placement": placement, "checks": checks, "observations": observations}
        level = self.settle_checks(checks, result, "Graphic placement readback mismatch")
        if any(item["status"] not in ("matched", "matched_as_half_extents") for item in observations.values()):
            level = "observed"
        unverified = ["rendered print appearance", "AddGraphicStyleToPatternV2 pattern index space (CLO: pattern_api variant counts buttons/bindings)",
                      "z_offset native unit"]
        if frame_name == "absolute":
            unverified.append("absolute->pseudo-bounding-box conversion (mesh centroid approximated)")
        unverified += ["observation " + key + ": " + value["status"] for key, value in observations.items() if value["status"] != "matched"]
        if status is None:
            unverified.append("AddGraphicStyleToPatternV2 status string was unparseable (membership readback decides)")
        return result, self.verification(level, ["native_add_returned_true", "graphic_style_count_increment",
                                                 "native_placement_status_success" if status == "success" else "native_placement_status_unparseable",
                                                 "graphic_pattern_membership_readback"], "native_readback", unverified)

    def graphic_set(self, command):
        style, count = self.graphic_index(command["style_index"])
        colorway = int(command.get("colorway_index", 0))
        fields = [key for key in ("position", "dimensions", "color", "name", "style_locked", "instance_locked") if key in command]
        if not fields:
            raise BridgeError("invalid_arguments", "Provide at least one of position, dimensions, color, name, style_locked or instance_locked")
        if "expected_name" in command:
            name, reason = self.try_api("utility_api", "GetGraphicStyleName", style)
            if reason is not None or name != command["expected_name"]:
                raise BridgeError("precondition_failed", "expected_name does not match the graphic style at style_index", {"actual_name": name, "reason": reason})
        needs_pattern = any(key in command for key in ("position", "dimensions", "instance_locked"))
        pattern = None
        if needs_pattern:
            if "pattern_index" not in command:
                raise BridgeError("invalid_arguments", "position, dimensions and instance_locked require pattern_index")
            pattern = self.index(command["pattern_index"])
            placed, reason = self.try_api("utility_api", "GetGraphicStylePatternPieceIndices", style)
            if reason is None and isinstance(placed, (list, tuple)) and pattern not in [int(i) for i in placed]:
                raise BridgeError("object_not_found", "The graphic style is not placed on this pattern", {"pattern_indices": list(placed)})
        elif "pattern_index" in command:
            raise BridgeError("invalid_arguments", "pattern_index is only valid with position, dimensions or instance_locked")
        native = frame = landing = None
        frame_name = command.get("frame", "pattern_bbox")
        if command.get("frame") == "absolute" and "position" not in command:
            raise BridgeError("invalid_arguments", "frame=absolute is only meaningful with position")
        if "position" in command:
            x, y = float(command["position"]["x_mm"]), float(command["position"]["y_mm"])
            native, absolute, frame, frame_error = self.resolve_frame_point(pattern, x, y, frame_name)
            if frame is not None:
                landing = self.landing(frame, absolute)
                if not landing["on_pattern"]:
                    raise BridgeError("invalid_arguments", "Graphic center does not land on the pattern", {"landing": landing, "frame": frame_name})
        calls = []

        def call(name, *args):
            returned = self.mutate("utility_api", name, *args)
            calls.append({"native_call": name, "returned": returned if isinstance(returned, (bool, type(None))) else _short(returned, 200)})
            return returned
        if command.get("style_locked") is False:
            call("SetGraphicStyleLocked", style, False)
        if command.get("instance_locked") is False:
            call("SetGraphicInstanceLocked", pattern, style, False)
        if "name" in command:
            call("SetGraphicStyleName", style, command["name"])
        if "color" in command:
            color = command["color"]
            # Plain ints select the (int, int, int, int, int) overload by type.
            call("SetGraphicStyleColor", style, int(color["r"]), int(color["g"]), int(color["b"]), int(color.get("a", 255)))
        if "dimensions" in command:
            ok = call("SetGraphicStyleDimensionsOnPattern", colorway, style, pattern, float(command["dimensions"]["width_mm"]), float(command["dimensions"]["height_mm"]))
            self.verify(ok is True, "Native SetGraphicStyleDimensionsOnPattern returned false")
        if "position" in command:
            ok = call("SetGraphicStylePositionOnPattern", colorway, style, pattern, float(native[0]), float(native[1]))
            self.verify(ok is True, "Native SetGraphicStylePositionOnPattern returned false")
        if command.get("instance_locked") is True:
            call("SetGraphicInstanceLocked", pattern, style, True)
        if command.get("style_locked") is True:
            call("SetGraphicStyleLocked", style, True)
        checks = {}
        if "name" in command:
            value, reason = self.try_api("utility_api", "GetGraphicStyleName", style)
            self.record_check(checks, "name", command["name"], value if reason is None else None, "str", reason)
        if "color" in command:
            raw, reason = self.try_api("utility_api", "GetGraphicStyleColor", style)
            actual, scale = self.native_rgba(raw) if reason is None else (None, None)
            expected = [command["color"]["r"], command["color"]["g"], command["color"]["b"], command["color"].get("a", 255)]
            if actual is None:
                checks["color_rgba_255"] = {"status": "readback_unavailable", "expected": expected, "reason": reason}
            else:
                checks["color_rgba_255"] = {"status": "matched" if all(abs(a - e) <= 1.0 for a, e in zip(actual, expected)) else "mismatch",
                                            "expected": expected, "actual": actual, "readback_scale": scale}
        placement = self.graphic_placement(style, pattern, colorway) if pattern is not None else None
        if "dimensions" in command:
            expected = [float(command["dimensions"]["width_mm"]), float(command["dimensions"]["height_mm"])]
            dims = placement.get("dimensions_mm")
            if dims is None:
                checks["dimensions_mm"] = {"status": "readback_unavailable", "expected": expected}
            elif all(abs(a - e) <= 0.05 for a, e in zip(dims, expected)):
                checks["dimensions_mm"] = {"status": "matched", "expected": expected, "actual": dims}
            elif all(abs(a - e / 2) <= 0.05 for a, e in zip(dims, expected)):
                checks["dimensions_mm"] = {"status": "matched", "expected": expected, "actual": dims, "note": "readback equals half extents"}
            else:
                checks["dimensions_mm"] = {"status": "mismatch", "expected": expected, "actual": dims}
        if "position" in command:
            center = placement.get("center_2d")
            if center is None:
                checks["center_2d"] = {"status": "readback_unavailable", "expected_native": list(native)}
            else:
                checks["center_2d"] = {"status": "matched" if math.dist(center, native) <= 0.05 else "mismatch", "expected_native": list(native), "actual": center}
        for field, getter, args in (("style_locked", "IsGraphicStyleLocked", (style,)), ("instance_locked", "IsGraphicInstanceLocked", (pattern, style))):
            if field in command:
                value, reason = self.try_api("utility_api", getter, *args)
                self.record_check(checks, field, command[field], value if reason is None else None, "bool", reason)
        result = {"graphic_style_index": style, "pattern_index": pattern, "colorway_index": colorway, "native_calls": calls,
                  "requested": {key: command[key] for key in fields}, "frame": frame_name if "position" in command else None,
                  "native_position": list(native) if native else None,
                  "frame_conversion": self.frame_record(frame) if frame else None, "landing": landing, "placement_after": placement, "checks": checks}
        level = self.settle_checks(checks, result, "Graphic readback mismatch")
        unverified = ["rendered print appearance"]
        if "position" in command:
            unverified.append("SetGraphicStylePositionOnPattern 'pattern-local' frame equals the pseudo-bounding-box frame (assumed)")
        if "color" in command:
            unverified.append("graphic color channel scale (0..255 int overload used)")
        return result, self.verification(level, ["native_graphic_setters_returned", "native_graphic_getter_readback"], "native_readback", unverified)

    def graphic_remove(self, command):
        style, count = self.graphic_index(command["style_index"])
        name, name_reason = self.try_api("utility_api", "GetGraphicStyleName", style)
        if "expected_name" in command and (name_reason is not None or name != command["expected_name"]):
            raise BridgeError("precondition_failed", "expected_name does not match the graphic style at style_index", {"actual_name": name})
        mode = command.get("mode", "pattern_and_browser")
        colorway = int(command.get("colorway_index", 0))
        placed, reason = self.try_api("utility_api", "GetGraphicStylePatternPieceIndices", style)
        placed = [int(i) for i in placed] if reason is None and isinstance(placed, (list, tuple)) else None
        if mode == "browser_only" and placed:
            raise BridgeError("precondition_failed", "mode=browser_only fails while the graphic is placed on patterns; use pattern_and_browser", {"pattern_indices": placed})
        raw = self.mutate("utility_api", "RemoveGraphicStyle", colorway, style, -1, GRAPHIC_REMOVE_MODES[mode])
        native = _native_json(raw)
        status = self.native_status(native)
        result = {"graphic_style_index": style, "name": name, "mode": mode, "native_mode": GRAPHIC_REMOVE_MODES[mode], "colorway_index": colorway,
                  "pattern_indices_before": placed, "graphic_style_count_before": count, "native": native}
        if status is not None and status != "success":
            raise BridgeError("verification_failed", "Native RemoveGraphicStyle did not report success", {"native": _short(native, 1000)}, result)
        result["native_status"] = status if status is not None else "unparseable (count readback decides)"
        after, _ = self.graphic_style_total()
        result["graphic_style_count_after"] = after
        checks = ["native_status_success" if status == "success" else "native_status_unparseable"]
        level = "verified"
        if mode == "pattern_only":
            self.verify(after == count, "pattern_only removal changed the graphic style count")
            checks.append("graphic_style_count_unchanged")
            remaining, reason = self.try_api("utility_api", "GetGraphicStylePatternPieceIndices", style)
            result["pattern_indices_after"] = list(remaining) if reason is None and isinstance(remaining, (list, tuple)) else None
            if result["pattern_indices_after"] is None:
                level = "observed"
            else:
                self.verify(not result["pattern_indices_after"], "Graphic is still placed on patterns after pattern_only removal")
                checks.append("no_pattern_placements_remaining")
        else:
            self.verify(after == count - 1, "Graphic style count did not decrease by one")
            checks.append("graphic_style_count_decrement")
            result["note"] = "Graphic style indices above the removed index shift down by one."
        return result, self.verification(level, checks, "native_readback", ["other colorways' graphic lists"])

    # Zippers -------------------------------------------------------------
    ZIPPER_NOTE = ("MD 2026.1.149 and 2026.1.219 has no API that creates a zipper along pattern lines (the zipper tool is UI-only); these commands read/edit "
                   "existing zipper styles and register custom part meshes. GenerateZippersFromObj imports OBJ geometry into a part asset; "
                   "it does not export zipper geometry. Zippers already in the scene are exported with the garment (export.obj/fbx; unverified).")

    def zipper_index(self, value):
        names, reason = self.object_browser_names("OB_TYPE_ZIPPER", True)
        if names is not None:
            if not 0 <= value < len(names):
                raise BridgeError("object_not_found", "Invalid zipper style index", {"index": value, "zipper_style_count": len(names), "names": names[:50]})
            return int(value), {"source": "GetObjectBrowserItems(OB_TYPE_ZIPPER, include unused)", "count": len(names), "names": names[:200]}
        name, why = self.try_api("utility_api", "GetZipperStyleName", value)
        if why is not None or not isinstance(name, str) or not name:
            raise BridgeError("object_not_found", "Zipper style index is not readable (no zipper inventory available)", {"inventory_reason": reason, "name_reason": why})
        return int(value), {"source": "GetZipperStyleName probe (inventory unavailable)", "count": None, "inventory_reason": reason}

    def zipper_style(self, index):
        values, unavailable = {"index": index}, {}
        for field, getter, kind in ZIPPER_GETTERS:
            value, reason = self.try_api("utility_api", getter, index)
            if reason is not None:
                unavailable[field] = reason
                continue
            try:
                values[field] = str(value) if kind == "str" else self.as_int(value) if kind == "int" else self.as_float(value)
            except ValueError as exc:
                unavailable[field] = str(exc)
        for field, table in (("function_type", ZIPPER_FUNCTION_TYPES), ("asset_type", ZIPPER_ASSET_TYPES), ("teeth_type", ZIPPER_TEETH_TYPES)):
            if field in values:
                values[field + "_name"] = {v: k for k, v in table.items()}.get(values[field])
        values["part_files"] = "write-only: MD exposes no getter for slider/puller/stopper part files"
        values["unavailable"] = unavailable
        return values

    def zipper_styles_get(self, command):
        if "index" in command:
            index, inventory = self.zipper_index(command["index"])
            rows = [self.zipper_style(index)]
        else:
            names, reason = self.object_browser_names("OB_TYPE_ZIPPER", True)
            if names is None:
                return {"zippers": [], "total": None, "inventory": {"available": False, "reason": reason}, "capability_note": self.ZIPPER_NOTE}, \
                    self.verification("not_verified", ["zipper_inventory_unavailable"], "native_readback", ["zipper style inventory"])
            inventory = {"source": "GetObjectBrowserItems(OB_TYPE_ZIPPER, include unused)", "count": len(names), "names": names[:200]}
            rows = [dict(self.zipper_style(i), object_browser_name=names[i]) for i in range(min(len(names), 200))]
        return {"zippers": rows, "total": inventory["count"], "inventory": inventory, "capability_note": self.ZIPPER_NOTE,
                "units": {"teeth_width_mm": "mm", "weight_g": "g", "tape_thickness_mm": "mm"}}, \
            self.verification("observed", ["native_zipper_getters"], "native_readback", ["object browser order equals zipper style index (assumed)"])

    def zipper_style_set(self, command):
        index, inventory = self.zipper_index(command["index"])
        numeric = (("teeth_width_mm", "SetZipperStyleTeethWidth"), ("weight_g", "SetZipperStyleWeight"), ("tape_thickness_mm", "SetZipperStyleTapeThickness"))
        enums = (("asset_type", "SetZipperStyleAssetType", ZIPPER_ASSET_TYPES), ("function_type", "SetZipperStyleFunctionType", ZIPPER_FUNCTION_TYPES),
                 ("teeth_type", "SetZipperStyleTeethType", ZIPPER_TEETH_TYPES))
        parts = [(field, setter, self.path(command[field], extensions, True)) for field, setter, extensions in ZIPPER_PART_FILES if field in command]
        if not any(key in command for key in ("name", "teeth_width_mm", "weight_g", "tape_thickness_mm", "asset_type", "function_type", "teeth_type")) and not parts:
            raise BridgeError("invalid_arguments", "Provide at least one zipper style property")
        before = self.zipper_style(index)
        calls = []
        # Asset preset first (it may overwrite parameters), then types, numbers, parts, name.
        for field, setter, table in enums:
            if field in command:
                self.mutate("utility_api", setter, index, table[command[field]])
                calls.append(setter)
        for field, setter in numeric:
            if field in command:
                self.mutate("utility_api", setter, index, float(command[field]))
                calls.append(setter)
        for field, setter, path in parts:
            self.mutate("utility_api", setter, index, str(path))
            calls.append(setter)
        if "name" in command:
            self.mutate("utility_api", "SetZipperStyleName", index, command["name"])
            calls.append("SetZipperStyleName")
        after = self.zipper_style(index)
        checks = {}
        for field, _, table in enums:
            if field in command:
                self.record_check(checks, field, table[command[field]], after.get(field), "int", after["unavailable"].get(field))
        for field, _ in numeric:
            if field in command:
                self.record_check(checks, field, command[field], after.get(field), "float", after["unavailable"].get(field))
        if "name" in command:
            self.record_check(checks, "name", command["name"], after.get("name"), "str", after["unavailable"].get("name"))
        for field, setter, path in parts:
            checks[field] = {"status": "readback_unavailable", "expected": str(path), "reason": "no native getter for zipper part files"}
        result = {"index": index, "inventory": inventory, "native_calls": calls, "before": before, "after": after, "checks": checks,
                  "part_files": {field: {"path": str(path), "sha256": file_sha256(path)} for field, _, path in parts},
                  "capability_note": self.ZIPPER_NOTE}
        level = self.settle_checks(checks, result, "Zipper style readback mismatch")
        unverified = ["rendered zipper appearance"] + [field + " applied (write-only)" for field, _, _ in parts]
        if "asset_type" in command:
            unverified.append("asset_type preset side effects on other zipper parameters")
        return result, self.verification(level, ["native_zipper_getter_readback"], "native_readback", unverified)

    def zipper_part_register(self, command):
        object_type = command["object_type"]
        member, extension, inputs = ZIPPER_OBJECT_TYPES[object_type]
        obj = self.path(command["obj_path"], (".obj",), True)
        second = command.get("second_obj_path")
        if inputs == 2 and second is None:
            raise BridgeError("invalid_arguments", "object_type=" + object_type + " requires second_obj_path (dual OBJ)")
        if inputs == 1 and second is not None:
            raise BridgeError("invalid_arguments", "second_obj_path is only valid for top_stopper and bottom_open_stopper")
        second_path = self.path(second, (".obj",), True) if second is not None else None
        for key in ("slider_mesh_names", "puller_mesh_names"):
            if key in command and object_type != "slider_puller":
                raise BridgeError("invalid_arguments", key + " is only valid for object_type=slider_puller")
        axes = [key for key in ("axis_x", "axis_y", "axis_z") if key in command]
        if axes:
            if object_type == "teeth":
                raise BridgeError("invalid_arguments", "Teeth registration ignores axis settings (axes are fixed internally, CLO docs)")
            if len(axes) != 3 or sorted(command[key] for key in ("axis_x", "axis_y", "axis_z")) != [0, 1, 2]:
                raise BridgeError("invalid_arguments", "axis_x, axis_y and axis_z must be given together as a permutation of 0, 1, 2")
        target = self.artifact_path(command["path"], (extension,))
        overwrite = command.get("overwrite", False)
        assign = int(command.get("assign_to_zipper_index", -1))
        inventory = self.zipper_index(assign)[1] if assign >= 0 else None
        referenced = assign >= 0 or bool(command.get("add_to_object_browser", False))
        options = self.native_object("ObjRegisterOptions")
        options.objectType = self.native_enum(member, "ZipperObjectType")
        options.objFilePath = str(obj)
        options.secondObjFilePath = str(second_path) if second_path is not None else ""
        if "slider_mesh_names" in command:
            options.sliderMeshNames = list(command["slider_mesh_names"])
        if "puller_mesh_names" in command:
            options.pullerMeshNames = list(command["puller_mesh_names"])
        options.scaleUnit = self.native_enum(ZIPPER_SCALE_UNITS[command.get("scale_unit", "mm")], "ZipperScaleUnit")
        options.scaleValue = float(command.get("scale_value", 1.0))
        if axes:
            options.axisX, options.axisY, options.axisZ = int(command["axis_x"]), int(command["axis_y"]), int(command["axis_z"])
        for field, prop in (("invert_x", "invertX"), ("invert_y", "invertY"), ("invert_z", "invertZ")):
            if field in command:
                setattr(options, prop, bool(command[field]))
        if "puller_position_mm" in command:
            position = command["puller_position_mm"]
            options.pullerPositionX, options.pullerPositionY, options.pullerPositionZ = float(position["x"]), float(position["y"]), float(position["z"])
        if "teeth_space" in command:
            options.teethSpace = float(command["teeth_space"])
        options.addToObjectBrowser = bool(command.get("add_to_object_browser", False))
        if referenced:
            # MD may keep a reference to the written file, so it is written in place.
            if target.exists() and not overwrite:
                raise BridgeError("file_exists", "Refusing to overwrite existing artifact")
            target.parent.mkdir(parents=True, exist_ok=True)
            output = target
        else:
            output = self.stage_path(target, overwrite)
        ok = self.mutate("utility_api", "GenerateZippersFromObj", str(output), options, assign)
        self.verify(ok is True, "Native GenerateZippersFromObj returned false (validation, OBJ loading or saving failed)")
        self.verify(output.is_file() and not output.is_symlink() and output.stat().st_size > 0, "Zipper part asset was not written")
        if referenced:
            with output.open("rb") as stream:
                os.fsync(stream.fileno())
            durable_directory(output.parent)
            artifact = {"path": str(output), "bytes": output.stat().st_size, "sha256": file_sha256(output)}
        else:
            artifact = self.promote(output, target, overwrite)
        result = {"artifact": artifact, "object_type": object_type, "native_object_type": member, "inputs": [str(obj)] + ([str(second_path)] if second_path else []),
                  "input_sha256": [file_sha256(obj)] + ([file_sha256(second_path)] if second_path else []),
                  "scale_unit": command.get("scale_unit", "mm"), "scale_value": float(command.get("scale_value", 1.0)),
                  "assigned_to_zipper_index": assign if assign >= 0 else None, "zipper_inventory": inventory,
                  "added_to_object_browser": bool(command.get("add_to_object_browser", False)), "written_in_place": referenced,
                  "capability_note": self.ZIPPER_NOTE}
        unverified = ["part asset content/format beyond file existence", "mesh orientation and scale inside MD"]
        if assign >= 0:
            unverified.append("assignment to the zipper style (no part-file getter)")
        return result, self.verification("observed", ["native_returned_true", "artifact_size_and_sha256"], "file_verified", unverified)

    # Trim inventory -------------------------------------------------------
    TRIM_CATEGORIES = {"buttons": "button", "buttonholes": "buttonhole", "trims": "trim", "topstitch": "topstitch", "zippers": "zipper", "graphics": "graphic"}

    INVENTORY_MODULES = ("import_api", "export_api", "pattern_api", "fabric_api", "utility_api", "rest_api", "ApiTypes")
    INVENTORY_BASELINE = "research/final-audit/runtime-details.json"

    def api_inventory(self, command):
        """Read-only static introspection of every MD API module (no API function is called).

        Same procedure as research/final-audit/runtime-detail-probe.py, compared against that
        baseline so new, removed or re-documented symbols of a new MD build become visible."""
        target = self.artifact_path(command["path"], (".json",))
        staged = self.stage_path(target, command.get("overwrite", False))
        report = {"host": self.version(), "purpose": "Read-only static introspection; no target function calls or constructors", "modules": {}}
        for module_name in self.INVENTORY_MODULES:
            try:
                module = importlib.import_module(module_name)
            except ImportError as exc:
                report["modules"][module_name] = {"__unavailable__": str(exc)}
                continue
            items = {}
            for name in sorted(n for n in dir(module) if not n.startswith("_")):
                obj = getattr(module, name)
                item = {"kind": type(obj).__name__, "callable": callable(obj), "doc": getattr(obj, "__doc__", None) if callable(obj) else None}
                if module_name == "ApiTypes" and inspect.isclass(obj):
                    item["members"] = {member: {"kind": type(inspect.getattr_static(obj, member)).__name__,
                                                "doc": getattr(inspect.getattr_static(obj, member), "__doc__", None)}
                                       for member in sorted(n for n in dir(obj) if not n.startswith("_"))}
                items[name] = item
            report["modules"][module_name] = items
        # Other host-provided modules: compiled into MD or loaded from the application bundle.
        stdlib = set(getattr(sys, "stdlib_module_names", ()))
        bundle = "/Applications/MarvelousDesigner.app/"
        extra = sorted(name for name, module in list(sys.modules.items())
                       if name.split(".")[0] not in stdlib and name not in self.INVENTORY_MODULES and "." not in name
                       and (str(getattr(module, "__file__", "") or "").startswith(bundle) or name in sys.builtin_module_names))
        report["other_host_modules"] = extra
        baseline_path = self.root / self.INVENTORY_BASELINE
        comparison = {"baseline": self.INVENTORY_BASELINE, "available": baseline_path.is_file()}
        if comparison["available"]:
            baseline = json.loads(baseline_path.read_text(encoding="utf-8")).get("modules", {})
            for module_name, items in report["modules"].items():
                old = baseline.get(module_name, {})
                added = sorted(set(items) - set(old))
                removed = sorted(set(old) - set(items))
                changed = sorted(name for name in set(items) & set(old) if items[name].get("doc") != old[name].get("doc")
                                 or items[name].get("members", {}).keys() != old[name].get("members", {}).keys())
                comparison[module_name] = {"count": len(items), "baseline_count": len(old), "added": added, "removed": removed,
                                           "signature_or_member_changes": changed}
        report["comparison"] = comparison
        staged.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        artifact = self.promote(staged, target, command.get("overwrite", False))
        summary = {module: {key: value for key, value in data.items()} for module, data in comparison.items() if isinstance(data, dict)}
        result = {"artifact": artifact, "host": report["host"], "counts": {m: len(v) for m, v in report["modules"].items()},
                  "comparison": summary, "baseline_available": comparison["available"], "other_host_modules": extra}
        return result, self.verification("verified", ["static_introspection", "baseline_diff", "artifact_size_and_sha256"], "file_verified",
                                         ["runtime behaviour of new symbols (introspection only)"])

    def trim_styles_list(self, command):
        categories = list(command.get("categories", list(self.TRIM_CATEGORIES)))
        if len(set(categories)) != len(categories):
            raise BridgeError("invalid_arguments", "categories must be unique")
        result = {category: self.trim_style_inventory(self.TRIM_CATEGORIES[category]) for category in categories}
        materials, reason = self.try_api("pattern_api", "ExportObjectBrowserMaterialsList")
        result["object_browser_materials_list"] = materials[:65536] if reason is None and isinstance(materials, str) else {"available": False, "reason": reason}
        result["empty_categories"] = [category for category in categories if result[category]["count"] == 0]
        result["unknown_categories"] = [category for category in categories if result[category]["count"] is None]
        result["note"] = ("button.add needs a button head style and buttonhole.add a buttonhole style; button.add can load MD's bundled "
                          "Basic_Button.btn, buttonhole styles have no API loader")
        return result, self.verification("observed", ["native_style_inventories"], "native_readback", ["object browser order equals style index (assumed)"])

    EXTENDED = {"simulation.run": "simulation_run", "simulation.settings.set": "simulation_settings",
                "pattern.physics.set": "set_pattern_physics", "uv.get": "uv_get", "uv.pack": "uv_pack", "uv.udim": "uv_udim",
                "uv.reset_2d": "uv_reset_2d", "uv.expansion.set": "uv_expansion_set", "view.capture3d": "capture3d",
                "fabric.material.get": "fabric_material_get", "fabric.material.set": "fabric_material_set",
                "internal_line.create": "internal_line_create", "pattern.point.move": "pattern_point_move",
                "pattern.delete": "pattern_delete", "pattern.symmetry": "pattern_symmetry",
                "pattern.json.export": "pattern_json_export", "pattern.json.import": "pattern_json_import",
                "sewing.create_segment": "sewing_create_segment", "topstitch.add": "topstitch_add",
                "avatar.pose.import": "avatar_pose_import", "animation.record": "animation_record", "import.mesh": "import_mesh",
                "pattern.edge.set": "pattern_edge_set", "graphic.add": "graphic_add", "graphic.list": "graphic_list",
                "graphic.set": "graphic_set", "graphic.remove": "graphic_remove", "zipper.styles.get": "zipper_styles_get",
                "zipper.style.set": "zipper_style_set", "zipper.part.register": "zipper_part_register", "trim.styles.list": "trim_styles_list",
                "sys.api_inventory": "api_inventory"}

    def execute(self, command):
        kind = command["kind"]
        checks = []
        level = "verified"
        if kind in self.EXTENDED:
            return getattr(self, self.EXTENDED[kind])(command)
        if kind in EXT_HANDLERS:
            return getattr(self, EXT_HANDLERS[kind])(command)
        if kind in ("export.fbx", "export.alembic", "export.usd"):
            return self.export_scene(command, kind.split(".", 1)[1])
        if kind in ("button.add", "buttonhole.add"):
            return self.trim_add(command, kind)
        if kind == "simulation.settings.get":
            quality = self.simulation_quality()
            return {"quality": quality, "other_settings": {field: "readback unavailable: no native getter" for field, _, _ in SIM_SETTINGS}}, \
                self.verification("observed" if quality.get("available") else "not_verified", ["native_quality_getter"], "native_readback",
                                  [field for field, _, _ in SIM_SETTINGS])
        if kind == "topstitch.styles.list":
            styles = self.topstitch_styles()
            return {"styles": styles, "total": len(styles)}, self.verification("observed", ["native_style_list"], "native_readback")
        if kind == "sys.info":
            result = {"host": self.version(), "python": sys.version, "thread": threading.current_thread().name,
                      "pid": os.getpid(), "root": str(self.root), "modules": list(self.modules()),
                      "commands": list(self.catalog), "transport": "fixed_one_request_mainthread_batch"}
        elif kind == "state.get":
            # Nothing ran since dispatch() read the before-state: reuse it instead of a second traversal.
            result = self.before if self.before is not None and not self.mutated and not self.ui_changed else self.state()
        elif kind == "objects.query":
            offset, limit = int(command.get("offset", 0)), int(command.get("limit", 50))
            typ = command["object_type"]
            total = self.before[{"patterns":"pattern_count","fabrics":"fabric_count","sewing":"sewing_count"}[typ]]
            rows=[]
            for i in range(offset,min(total,offset+limit)):
                if typ == "patterns":rows.append(self.pattern(i))
                elif typ == "fabrics":rows.append({"index":i,"name":self.api("fabric_api","GetFabricName",i),"information":_native_json(self.api("fabric_api","GetFabricInfo",i))})
                else:rows.append({"index":i,"name":self.api("pattern_api","GetSeamlinePairGroupName",i)})
            result={"object_type":typ,"total":total,"offset":offset,"objects":rows,"next_offset":offset+limit if offset+limit<total else None}
        elif kind == "pattern.get":
            result=self.pattern(command["index"])
            result["physics"]=self.pattern_physics(result["index"])
        elif kind == "pattern.flip":
            result=self.flip_pattern(command)
            checks=["native_indexed_2d_axis_reflection","native_uuid_name_property_preservation","native_pattern_and_sewing_count_preservation","native_sewing_membership_and_stitch_properties_preservation"]
        elif kind == "scene.snapshot":
            result={"native_scene":self.before["native_scene"],
                    "available_sections":[name for name, item in self.before["native_scene"].items() if item["available"]],
                    "complete_observation_sections":[name for name,item in self.before["native_scene"].items() if item["available"] and item.get("content_complete",True)],
                    "complete_content_verified":False,
                    "scope":"native arrangement/avatar/texture-file/cloth-position observations; explicit unavailable sections and solver internals excluded"}
            level="observed"
        elif kind == "arrangement.list":
            entries=self.api("pattern_api","GetArrangementList")
            self.verify(isinstance(entries,list) and len(entries)<=1000,"Native arrangement list is invalid or exceeds 1000 entries")
            result={"arrangements":[{"index":i,"native":item} for i,item in enumerate(entries)],"total":len(entries),"index_scope":"current avatar arrangement list"}
        elif kind == "arrangement.get":
            result=self.arrangement(command["index"])
        elif kind == "arrangement.set":
            result,level=self.set_arrangement(command)
            checks=["native_arrangement_readback","explicit_per_parameter_checks"]
        elif kind == "arrangement.reset":
            result=self.reset_arrangement(command)
            checks=["native_2d_geometry_identity_property_preservation","native_pattern_and_sewing_count_preservation","native_sewing_membership_and_stitch_properties_preservation"]
            level="observed"
        elif kind == "uv.fit_all":
            count=self.before["pattern_count"]
            if not 1<=count<=128:
                raise BridgeError("precondition_failed","UV fitting requires 1..128 current patterns")
            identities=[p.get("native_uuid") for p in self.before["patterns"]]
            if any(not isinstance(uuid,str) or not uuid for uuid in identities) or len(set(identities))!=count:
                raise BridgeError("precondition_failed","UV fitting requires unique native UUIDs for all patterns")
            textures=self.before["native_scene"]["fabric_textures"]
            if not textures.get("available") or not textures.get("content_complete"):
                raise BridgeError("precondition_failed","UV fitting requires complete native texture-byte observations for preservation checks")
            before_core=self.core_snapshot(self.before)
            before_hash=canonical_hash(before_core)
            margin=float(command.get("margin_fraction",0.01))
            # The historic field name is retained for exact-request replay.
            # This is a native relative-margin value: live .01 produced an
            # exported 1e-5 edge margin, so a direct unit-tile ratio is unverified.
            returned=self.mutate("utility_api","FitAllUV",0,0,True,margin)
            self.verify(returned is None,"Native FitAllUV returned an unexpected value")
            after_core=self.core_snapshot()
            after_hash=canonical_hash(after_core)
            if before_hash!=after_hash:
                raise BridgeError("verification_failed","UV fit changed observed 2D identity/material/sewing or available native scene content",
                                  {"before_core_sha256":before_hash,"after_core_sha256":after_hash,
                                   "mismatched_sections":[key for key in before_core if before_core[key]!=after_core.get(key)]})
            result={"native_operation":"FitAllUV","target_coordinates":[0,0],"is_relative":True,
                    "margin_fraction":margin,"margin_units":"native relative margin; unit-tile ratio unverified",
                    "margin_unit_tile_ratio_verified":False,
                    "preserved_observed_core":True,"before_core_sha256":before_hash,"after_core_sha256":after_hash,
                    "pattern_bindings":[{"index":p["index"],"native_uuid":p["native_uuid"],"name":p["name"]} for p in self.before["patterns"]],
                    "uv_range_verified":False,"uv_layout_verified":False,"appearance_verified":False,
                    "scope":"relative-margin all-pattern UV fit requested; observed 2D identity/properties/fabrics/sewing and available native scene content preserved; actual UV range/layout and texture appearance require independent export/bake checks"}
            checks=["native_2d_identity_properties_fabric_sewing_preserved","native_available_scene_and_texture_bytes_preserved","relative_margin_bound_checked"]
            level="observed"
        elif kind in ("avatar.list","avatar.get","avatar.set"):
            rows=self.avatars()
            if kind=="avatar.list":
                result={"avatars":rows,"total":len(rows),"scope":"names, visibility, exposed physical properties; pose/mesh geometry excluded"}
            else:
                index=int(command["index"])
                if not 0<=index<len(rows):raise BridgeError("object_not_found","Invalid avatar index")
                if kind=="avatar.set":
                    if not ({"visible","skin_offset_mm","static_friction","kinetic_friction"}&command.keys()):raise BridgeError("invalid_arguments","Provide at least one avatar property")
                    properties={native:format(float(command[field]),".17g") for field,native in (("skin_offset_mm","SkinOffsetMM"),("static_friction","StaticFriction"),("kinetic_friction","KineticFriction")) if field in command}
                    if properties:self.mutate("utility_api","SetAvatarProperties",index,properties)
                    if "visible" in command:self.mutate("utility_api","SetShowHideAvatar",command["visible"],index)
                    result=self.avatars()[index]
                    if "visible" in command:self.verify(result["visible"] is command["visible"],"Avatar visibility readback mismatch")
                    for name,value in properties.items():
                        actual=result["properties"].get(name) if isinstance(result["properties"],dict) else None
                        try:matched=actual is not None and math.isclose(float(actual),float(value),abs_tol=1e-6)
                        except (TypeError,ValueError):matched=False
                        self.verify(matched,"Avatar property readback mismatch for "+name)
                    checks=["native_avatar_properties_and_visibility_readback"]
                else:result=rows[index]
        elif kind == "avatar.import":
            path=self.path(command["path"],(".avt",),True)
            recovery=self.path(command["recovery_path"],(".zprj",))
            previous=self.avatars()
            backup=self.save({"path":str(recovery)})
            options=self.modules()["ApiTypes"].ImportExportOption()
            options.bAdd=command.get("append",True)
            options.bAutoTranslate=False
            options.bMoveGarment=False
            options.bAddArrangementPoints=True
            self.verify(self.mutate("import_api","ImportAvatar",str(path),options) is True,"Native avatar import returned false")
            rows=self.avatars()
            self.verify(bool(rows) and (not options.bAdd or len(rows)>len(previous)),"Native avatar import did not produce the expected avatar count")
            result={"source_path":str(path),"source_sha256":file_sha256(path),"avatars":rows,"append":options.bAdd,
                    "recovery":backup["artifact"],"pose_and_geometry_verified":False,
                    "scope":"native count/name/property readback; AVT append and position behavior require host acceptance"}
            level="observed"
            checks=["recovery_archive_saved","native_avatar_import_returned_true","native_avatar_count_and_properties"]
        elif kind == "fabric.texture.get":
            result=self.fabric_textures(command["index"])
            level="observed"
        elif kind == "fabric.texture.set":
            index=self.index(command["index"],"fabric")
            path=self.path(command["path"],(".png",".jpg",".jpeg",".bmp",".tif",".tiff",".exr"),True)
            if path.stat().st_size>MAX_TEXTURE_BYTES:raise BridgeError("invalid_arguments","Texture exceeds the 256 MiB observation limit")
            self.verify(self.api("utility_api","IsReadableImageFormat",str(path)) is True,"Host does not recognize this texture as a readable image")
            texture_type=command.get("texture_type","base_color")
            symbols=TEXTURE_MAPS[texture_type]
            source_hash=file_sha256(path)
            self.mutate("fabric_api",symbols[1],str(path),index)
            result={"index":index,"texture_type":texture_type,"source_sha256":source_hash,
                    "map":self.texture_file(self.api("fabric_api",symbols[0],index)),"colorway_scope":"current"}
            self.verify(result["map"].get("sha256")==source_hash,"Native texture bytes do not match the supplied image")
            checks=["host_readable_image","native_texture_byte_sha256_readback"]
        elif kind == "pattern.create":
            points,area=self.polygon(command["outline"])
            kinds=[point.get("kind","corner") for point in command["outline"]]
            if kinds[0]!="corner":raise BridgeError("invalid_arguments","The first outline point must be a corner; MD lines run from corner to corner and absorb spline points")
            lines=self.outline_lines(points,kinds)
            curved=any(line["curved"] for line in lines)
            # Native vertex types: 0 straight/corner, 2 spline. Bezier (3) is not
            # exposed: tangent handles cannot be set; type 1 is undocumented.
            native_index=self.mutate("pattern_api","CreatePatternWithPoints",[(x,y,POINT_KINDS[k]) for (x,y),k in zip(points,kinds)])
            self.verify(isinstance(native_index,int) and native_index>=0,"Native polygon creation returned invalid index")
            count_after=self.api("pattern_api","GetPatternCount")
            self.verify(count_after==self.before["pattern_count"]+1,"Pattern count did not increase by one")
            # Live MD 2026.1.149: with a button head in the scene CreatePatternWithPoints returned an
            # index from the full object list (trims count), not the real pattern list. New pieces
            # are appended, so the real index is the last one.
            index=count_after-1
            self.mutate("pattern_api","SetPatternPieceName",index,command["name"])
            result=self.pattern(index)
            lengths=[self.api("pattern_api","GetLineLength",index,i) for i in range(len(lines))]
            self.verify(result["name"]==command["name"],"Pattern name does not match request")
            for line,length in zip(lines,lengths):
                line["native_length_mm"]=length
                if line["curved"]:
                    # A spline through its points is never shorter than their chords.
                    self.verify(isinstance(length,(int,float)) and line["chord_mm"]*(1-1e-4)-0.1<=length<=line["chord_mm"]*1.6,"Native curved line length is outside the bounds implied by its spline points")
                else:
                    self.verify(isinstance(length,(int,float)) and math.isclose(length,line["chord_mm"],rel_tol=1e-4,abs_tol=0.1),"Native edge lengths do not match the requested millimetres")
            native_input=result["input_information"]
            records=native_input.get("Pattern InputInformation",[]) if isinstance(native_input,dict) else []
            self.verify(len(records)==1,"Native polygon input information has an unrecognized shape")
            native_points=[v for v in records[0].get("PointList",[]) if "Point index" in v]
            native_points.sort(key=lambda v:int(v["Point index"]))
            # PointList reports straight points only; spline interiors are not readable.
            corner_points=[point for point,k in zip(points,kinds) if k=="corner"]
            self.verify(len(native_points)==len(corner_points),"Native polygon point count does not match request")
            self.verify(all(math.isclose(p[0],float(v["Point positionX"]),abs_tol=.01) and math.isclose(p[1],float(v["Point positionY"]),abs_tol=.01)
                            for p,v in zip(corner_points,native_points)),"Native polygon point positions do not match requested millimetres")
            result.update(outline_mm=command["outline"],edge_lengths_mm=lengths,expected_area_mm2=area)
            if native_index!=index:result.update(native_returned_index=native_index,index_note="CreatePatternWithPoints returned a full-object-list index (trims such as button heads count); the real pattern index is used")
            checks=["native_pattern_count_increment","native_name_readback","native_boundary_edge_lengths_mm","native_point_positions_mm"]
            if curved:
                result.update(lines=lines,line_count=len(lines),area_basis="control polygon through all outline points",
                              curve_shape_verified=False,curve_note="Spline interiors are not exposed by GetPatternInputInformation; curved lines are verified by chord-length bounds only")
                checks.append("native_curved_line_length_bounds_mm")
                level="observed"
        elif kind == "pattern.set":
            index=self.index(command["index"])
            if not ({"name","particle_distance_mm"}&command.keys()):raise BridgeError("invalid_arguments","Provide name or particle_distance_mm")
            if "name" in command:self.mutate("pattern_api","SetPatternPieceName",index,command["name"])
            if "particle_distance_mm" in command:self.mutate("pattern_api","SetParticleDistanceOfPattern",index,command["particle_distance_mm"])
            result=self.pattern(index)
            if "name" in command:self.verify(result["name"]==command["name"],"Name readback mismatch")
            if "particle_distance_mm" in command:self.verify(math.isclose(result["particle_distance_mm"],command["particle_distance_mm"],abs_tol=.001),"Particle distance readback mismatch")
            checks=["native_property_readback"]
        elif kind == "sewing.create":
            a,b=self.index(command["pattern_a"]),self.index(command["pattern_b"])
            la,lb=int(command["line_a"]),int(command["line_b"])
            if a==b and la==lb:raise BridgeError("invalid_arguments","Cannot sew a line onto itself")
            for index,line in ((a,la),(b,lb)):
                info=_native_json(self.api("pattern_api","GetPatternLineInfo",index))
                if not isinstance(info,dict) or info.get("status")!="success":raise BridgeError("precondition_failed","Native line topology is unavailable")
                if line not in {v.get("lineIndex") for v in info.get("lines",[])}:raise BridgeError("object_not_found","Sewing line index is not in the native outer boundary")
            lengths=[self.api("pattern_api","GetLineLength",a,la),self.api("pattern_api","GetLineLength",b,lb)]
            self.verify(all(math.isfinite(v) and v>0 for v in lengths),"A sewing line is invalid or has no length")
            prev_a=set(self.api("pattern_api","GetSeamlinePairGroupListInPattern",a))
            prev_b=set(self.api("pattern_api","GetSeamlinePairGroupListInPattern",b))
            ok=self.mutate("pattern_api","AddSeamlinePairGroup",a,la,b,lb,command.get("direction_a",True),command.get("direction_b",True))
            self.verify(ok is True,"Native sewing operation returned false")
            groups_a=set(self.api("pattern_api","GetSeamlinePairGroupListInPattern",a))
            groups_b=set(self.api("pattern_api","GetSeamlinePairGroupListInPattern",b))
            new=(groups_a-prev_a)&(groups_b-prev_b)
            self.verify(self.api("pattern_api","GetSeamlinePairGroupCount")==self.before["sewing_count"]+1 and len(new)==1,"New sewing group was not observed on both patterns")
            result={"group_index":next(iter(new)),"pattern_a":a,"line_a":la,"pattern_b":b,"line_b":lb,"line_lengths_mm":lengths}
            checks=["native_group_count_increment","native_group_membership_both_patterns"]
        elif kind in ("fabric.get","fabric.set"):
            index=self.index(command["index"],"fabric")
            if kind=="fabric.set":self.mutate("fabric_api","SetFabricName",index,command["name"])
            result={"index":index,"name":self.api("fabric_api","GetFabricName",index),"information":_native_json(self.api("fabric_api","GetFabricInfo",index))}
            if kind=="fabric.set":self.verify(result["name"]==command["name"],"Fabric name readback mismatch")
        elif kind == "fabric.add":
            path=self.path(command["path"],(".zfab",".jfab"),True)
            index=self.mutate("fabric_api","AddFabric",str(path))
            global_count=self.api("fabric_api","GetFabricCount",False)
            current_count=self.api("fabric_api","GetFabricCount",True)
            if not (isinstance(index,int) and not isinstance(index,bool) and 0<=index<global_count and global_count==self.before["fabric_count"]+1):
                raise BridgeError("verification_failed","New fabric not observed",{
                    "native_api":"fabric_api.AddFabric","returned_index":index,
                    "before_global_fabric_count":self.before["fabric_count"],"after_global_fabric_count":global_count,
                    "before_current_colorway_fabric_count":self.before["current_colorway_fabric_count"],
                    "after_current_colorway_fabric_count":current_count,
                    "scope":"native return/count mismatch; empty scene/current-colorway prerequisites are not inferred"})
            if "name" in command:self.mutate("fabric_api","SetFabricName",index,command["name"])
            result={"index":index,"name":self.api("fabric_api","GetFabricName",index),
                    "fabric_index_scope":"global_object_browser","global_fabric_count":global_count,
                    "current_colorway_fabric_count":current_count}
            if "name" in command:self.verify(result["name"]==command["name"],"Fabric name readback mismatch")
        elif kind == "fabric.assign":
            fi,pi=self.index(command["fabric_index"],"fabric"),self.index(command["pattern_index"])
            self.verify(self.mutate("fabric_api","AssignFabricToPattern",fi,pi,1) is True,"Native assignment returned false")
            actual=self.api("fabric_api","GetFabricIndexForPattern",pi)
            self.verify(actual==fi,"Assigned fabric index readback mismatch")
            result={"pattern_index":pi,"fabric_index":actual,"colorway_scope":"current"}
        elif kind == "simulation.step":
            if self.before["pattern_count"]==0:raise BridgeError("precondition_failed","Simulation requires at least one pattern")
            completed=0
            def progress():
                return {"requested_steps":command["steps"],"completed_steps":completed,"steps_completed":completed,
                        "convergence_verified":False,"cancellation":"md_job_cancel stops it between native steps"}
            for _ in range(int(command["steps"])):
                if self.cancel_requested():
                    raise BridgeError("cancelled","Cancelled by md_job_cancel after "+str(completed)+" completed simulation steps",progress(),progress())
                try:
                    returned=self.mutate("utility_api","Simulate",1)
                except BridgeError as exc:
                    if exc.code!="incomplete":raise
                    raise BridgeError("incomplete","Request deadline reached after "+str(completed)+" completed simulation steps",progress(),progress())
                if returned is not True:
                    completed_before=completed
                    raise BridgeError("verification_failed","Native simulation did not complete",{**progress(),"failed_step":completed_before+1},progress())
                completed+=1
                self._write_journal("step_completed",completed_steps=completed,requested_steps=int(command["steps"]))
            result=progress()
            level="observed"
            checks=["native_simulate_returned_true_per_step"]
        elif kind in ("document.save","checkpoint.create"):
            result=self.save(command)
            checks=["native_returned_expected_path","zprj_zip_crc","artifact_size_and_sha256"]
        elif kind in ("document.open","checkpoint.restore"):
            path=self.path(command["path"],(".zprj",),True)
            recovery=self.path(command["recovery_path"],(".zprj",))
            if path==recovery:raise BridgeError("invalid_arguments","Recovery path must differ from input path")
            self.verify(zipfile.is_zipfile(path),"Input project is not a ZPRJ ZIP archive")
            with zipfile.ZipFile(path) as archive:
                self.verify(bool(archive.namelist()) and archive.testzip() is None,"Input ZPRJ archive is empty or corrupt")
            expected=self.expected_snapshot(path)
            backup=self.save({"path":str(recovery)})
            options=self.modules()["ApiTypes"].ImportZPRJOption()
            options.bAppend=False
            for prop in ("bLoadAvatar","bLoadGarment","bLoadCustomView","bLoadDisplaySettings","bLoadRenderProperties","bLoadSceneAndProps"):setattr(options,prop,True)
            self.verify(self.mutate("import_api","ImportZprj",str(path),options) is True,"Native project import returned false")
            observed=self.state()
            self.verify(bool(observed["project_path"]) and Path(observed["project_path"]).resolve()==path,"Native current document path does not match the opened project")
            snapshot_verified=False
            comparison=None
            if expected is not None:
                legacy_fabrics=expected.get("fabric_index_scope")!="global_object_browser"
                actual=self.core_snapshot(observed,extended=expected["mode"]=="core_native_snapshot_v2",legacy_fabrics=legacy_fabrics) if expected["mode"] in ("core_native_snapshot_v1","core_native_snapshot_v2") else self.observation_snapshot(observed,legacy_fabrics=legacy_fabrics)
                legacy_inner=[]
                if expected.get("geometry_signature_version",1)<GEOMETRY_SIGNATURE_VERSION:
                    # Snapshot hashed with the v1 signature: compare v1 hashes. Live MD 2026.1.219 reorders
                    # child shapes on reload, so v1 cannot verify patterns that carry inner shapes.
                    actual=json.loads(json.dumps(actual))
                    for item in actual.get("patterns",[]):
                        geometry={"input":_native_json(self.api("pattern_api","GetPatternInputInformation",item["index"])),
                                  "lines":_native_json(self.api("pattern_api","GetPatternLineInfo",item["index"]))}
                        item["geometry_signature"]=canonical_hash(_geometry_signature_value_v1(geometry))
                        if "InnerShape" in json.dumps(geometry["input"]):legacy_inner.append(item["index"])
                diff=self.compare_core_snapshots(expected["content"],actual)
                mismatches=diff["mismatched_sections"]
                legacy_unverifiable=bool(mismatches) and bool(legacy_inner) and mismatches==["patterns"] and diff["field_diff_count"]==len(diff["field_diffs"]) and all(
                    re.fullmatch(r"patterns\[(\d+)\]\.geometry_signature",d["path"]) and int(re.fullmatch(r"patterns\[(\d+)\]\.geometry_signature",d["path"]).group(1)) in legacy_inner
                    for d in diff["field_diffs"])
                comparison={"mode":expected["mode"],"expected_sha256":expected["content_sha256"],"actual_sha256":canonical_hash(actual),
                            "fabric_index_scope":expected.get("fabric_index_scope","historical_current_colorway_count_view"),
                            "matched":not mismatches,"mismatched_sections":mismatches,"scope":expected["scope"],
                            "comparison_basis":"identity-based: fabrics by name+functional information, pattern fabric references via fabric identity, "
                                               "pattern native uuids tolerated when name and 2D geometry match; fabrics unused in the saved snapshot may be pruned by MD",
                            "pruned_unused_fabrics":diff["pruned_unused_fabrics"],"native_uuid_changes":diff["native_uuid_changes"],
                            "byte_identical":canonical_hash(expected["content"])==canonical_hash(actual)}
                if legacy_unverifiable:
                    comparison["legacy_inner_shape_patterns_unverified"]=legacy_inner
                    comparison["note"]="Snapshot predates geometry signature v2; MD reorders inner shapes on reload, so these patterns stay unverified (observed)."
                elif mismatches:
                    raise BridgeError("verification_failed","Reopened project does not match its saved native core snapshot",
                                      {"comparison":comparison,"field_diffs":diff["field_diffs"],"field_diff_count":diff["field_diff_count"],
                                       "source_path":str(path),"recovery_artifact":backup["artifact"]})
                snapshot_verified=not legacy_unverifiable
            result={"source_path":str(path),"source_sha256":file_sha256(path),"recovery":backup["artifact"],"state":observed,
                    "source_current_path_verified":True,"core_snapshot_verified":snapshot_verified,"snapshot_comparison":comparison,"content_roundtrip_verified":False}
            result["native_scene_verified_sections"]=[name for name,item in actual["native_scene"].items() if item["available"] and item.get("content_complete",True)] if snapshot_verified and expected["mode"]=="core_native_snapshot_v2" else []
            result["verified_fabric_index_scope"]=expected.get("fabric_index_scope","historical_current_colorway_count_view") if snapshot_verified else None
            result["native_scene_unavailable_sections"]=[name for name,item in observed["native_scene"].items() if not item["available"]]
            level="observed"
            checks=["input_zprj_archive","recovery_archive_saved","native_import_returned_true","native_current_project_path","native_scene_readback"]
            if snapshot_verified:
                level="verified"
                checks.append("hash_bound_saved_core_snapshot_matches_native_reload")
        elif kind == "export.obj":
            # Shared option builder (also FBX/Alembic/USD). Defaults and the
            # recorded source_options stay byte-compatible with earlier jobs.
            options,info=self.export_options(command,"obj")
            extra_options=self.apply_extra_export_options(options,command,"obj")
            texture_bake=info["texture_bake"]
            if self.before["pattern_count"]==0:raise BridgeError("precondition_failed","OBJ export requires garment patterns")
            target=self.path(command["path"],(".obj",))
            subset_names=None
            if "patterns" in command:
                names=[self.api("pattern_api","GetPatternPieceName",i) for i in range(self.before["pattern_count"])]
                chosen=sorted(set(int(i) for i in command["patterns"]))
                missing=[i for i in chosen if not 0<=i<len(names)]
                if missing:raise BridgeError("object_not_found","Pattern indices do not exist",{"missing":missing,"pattern_count":len(names)})
                subset_names=[names[i] for i in chosen]
                duplicated=sorted({name for name in subset_names if names.count(name)>1})
                if duplicated:raise BridgeError("precondition_failed","OBJ groups are matched by pattern name; these names are not unique",{"duplicated_names":duplicated})
            elif "include_trims" in command:
                raise BridgeError("invalid_arguments","include_trims is only used with patterns")
            staged=self.stage_path(target,command.get("overwrite",False))
            bake_maps=info["bake_props"]
            cloth_uv_available=info["cloth_uv_available"]
            source_options={prop:getattr(options,prop) for prop in ("bUnifiedUVCoordinates","bCreateUnifiedTexture")}
            if cloth_uv_available:source_options["bClothUnifiedUVCoordinates"]=options.bClothUnifiedUVCoordinates
            self.verify(all(type(value) is bool for value in source_options.values()),"Native OBJ export UV and no-bake options must remain Boolean")
            self.verify(source_options["bUnifiedUVCoordinates"]==command.get("unified_uv",False) and source_options["bCreateUnifiedTexture"]==texture_bake,"Native OBJ export options did not retain the requested UV and bake settings")
            if cloth_uv_available:self.verify(source_options["bClothUnifiedUVCoordinates"]==command.get("unified_uv",False),"Native OBJ export garment option did not retain the requested UV setting")
            if texture_bake:
                source_options.update({prop:getattr(options,prop) for prop in bake_maps})
                self.verify(all(type(source_options[prop]) is bool and source_options[prop]==value for prop,value in bake_maps.items()),"Native OBJ export options did not retain the requested bake map settings")
                source_options["unifiedTextureSize"]=options.unifiedTextureSize
                self.verify(not isinstance(options.unifiedTextureSize,bool) and isinstance(options.unifiedTextureSize,(int,float)) and math.isfinite(options.unifiedTextureSize) and options.unifiedTextureSize==command.get("texture_size",1024),"Native OBJ export options did not retain the requested bake size")
                for prop,value in info["extra"].items():
                    source_options[prop]=getattr(options,prop)
                    self.verify(source_options[prop]==value,"Native OBJ export options did not retain "+prop)
            source_options.update({prop:getattr(options,prop,value) for prop,value in extra_options.items()})
            returned=self.mutate("export_api","ExportOBJ",str(staged),options)
            self.verify(isinstance(returned,list) and bool(returned),"Native OBJ export returned no files")
            self.verify(staged.is_file(),"Expected OBJ output was not created")
            subset=None
            if subset_names is not None:
                try:
                    subset=runpy.run_path(str(Path(__file__).with_name("obj_subset.py")))["filter_groups"](staged,subset_names,command.get("include_trims",False),names)
                except ValueError as exc:
                    raise BridgeError("verification_failed","Pattern subset could not be applied to the exported OBJ: "+str(exc))
            vertices,faces=0,0
            with staged.open("r",encoding="utf-8",errors="strict") as stream:
                for line in stream:
                    fields=line.split()
                    if fields and fields[0]=="v":
                        self.verify(len(fields)>=4 and all(math.isfinite(float(v)) for v in fields[1:4]),"OBJ contains invalid vertices")
                        vertices+=1
                    elif fields and fields[0]=="f":
                        self.verify(len(fields)>=4,"OBJ contains invalid faces")
                        faces+=1
            self.verify(vertices>0 and faces>0,"OBJ has no geometry")
            for filename in returned:self.verify(_contained(Path(filename).resolve(),staged.parent),"Native output escaped the staging directory")
            # Textures MD wrote into its own working folder (diffuse_color_combined) join the bundle before it is listed.
            try:
                resource_module=runpy.run_path(str(Path(__file__).with_name("export_resources.py")))
                adopted=resource_module["adopt_host_resources"](staged,HOST_TEMP_ROOT)
            except ValueError as exc:
                raise BridgeError(getattr(exc,"code","export_resources_invalid"),str(exc))
            files=sorted(v for v in staged.parent.rglob("*") if v.is_file())
            pairs=[(v,(target.parent/v.relative_to(staged.parent)).resolve()) for v in files]
            self.verify(all(_contained(dest,self.root) for _,dest in pairs),"OBJ companion destination escaped the workspace")
            self.verify(not any(part.casefold() in PROTECTED_ARTIFACT_DIRS for _,dest in pairs for part in dest.relative_to(self.root).parts),"OBJ companion destination is a protected adapter directory")
            if not command.get("overwrite",False):
                self.verify(not any(dest.exists() for _,dest in pairs),"OBJ or companion output already exists")
            # The host emits absolute texture links into its temporary export
            # directory. Normalize only exact known staged resources before
            # promotion, so the published artifact remains self-contained.
            try:
                resources=resource_module["rewrite_export_resources"](staged,target)
                if adopted:resources["adopted_host_resources"]=adopted
            except ValueError as exc:
                raise BridgeError(getattr(exc,"code","export_resources_invalid"),str(exc))
            bake_output_maps=[]
            extra_maps=texture_bake and (any(info["maps"][name] for name in ("metalness","roughness","opacity","displacement")) or bool(info["metallic_roughness"]))
            scanned=("map_kd","map_bump","bump","norm")+(("map_pr","map_pm","map_d","disp","map_disp","map_ns","map_ks","map_refl") if extra_maps else ())
            if texture_bake:
                for file in files:
                    if file.suffix.lower()==".mtl":
                        with file.open("r",encoding="utf-8",errors="strict") as stream:
                            for line in stream:
                                fields=line.split()
                                if fields and fields[0].lower() in scanned:bake_output_maps.append(fields[0].lower())
                if info["maps"]["diffuse"]:self.verify("map_kd" in bake_output_maps,"Native diffuse bake did not produce a portable base-color map reference")
                if info["maps"]["normal"]:self.verify(any(name in bake_output_maps for name in ("map_bump","bump","norm")),"Native normal bake did not produce a portable normal-map reference")
            artifacts=[]
            for source,dest in pairs:
                dest.parent.mkdir(parents=True,exist_ok=True)
                artifacts.append(self.promote(source,dest,command.get("overwrite",False)))
            result={"artifacts":artifacts,"vertices":vertices,"faces":faces,**({"pattern_subset":subset} if subset is not None else {}),"scale":command.get("scale",1.0),"units":"native_obj_export_scale; independent unit audit required","resource_normalization":resources,
                    "requested_uv_mode":"experimental_garment_layout" if command.get("unified_uv",False) else "native","source_options":source_options,
                    "uv_option_evidence":"ImportExportOption values passed to ExportOBJ only; experimental MD 2026 garment flag mapping; exported UV bounds and texture atlas not verified","uv_range_verified":False,
                    "uv_option_profile":{"host":"MD "+host_label(HOST),"experimental":True,"garment_flag_available":cloth_uv_available},
                    "texture_bake_requested":texture_bake,"texture_size_requested":command.get("texture_size",1024) if texture_bake else None,
                    "texture_bake_output_maps_observed":sorted(set(bake_output_maps)),"texture_bake_image_resolution_verified":False,
                    "texture_bake_margin_policy":("requested native values "+json.dumps({k:v for k,v in info["extra"].items() if k!="bCreateMetallicRoughnessMap"},sort_keys=True)+"; API margin and seam-fill units not verified" if any(k!="bCreateMetallicRoughnessMap" for k in info["extra"]) else "native_constructor_defaults; API margin and seam-fill units not verified") if texture_bake else "not_requested"}
            if texture_bake and (extra_maps or "bake_maps" in command):
                result["texture_bake_maps_requested"]={**info["maps"],**({"metallic_roughness":bool(info["metallic_roughness"])} if info["metallic_roughness"] is not None else {})}
                result["texture_bake_image_files"]=sorted(Path(item["path"]).name for item in artifacts if Path(item["path"]).suffix.lower() in (".png",".jpg",".jpeg",".tga",".tif",".tiff",".exr",".bmp"))
                result["texture_bake_extra_map_references_semantics"]="MTL keys for roughness/metalness/opacity/displacement are recorded as observed; MD's key naming is unverified"
            if command.get("weld") not in (None,"unwelded","welded"):result["weld"]=command["weld"]
            checks=["native_obj_export_option_values_recorded","native_outputs_within_staging","obj_finite_vertices_and_nonempty_faces","confined_portable_obj_mtl_resource_references","artifact_size_and_sha256"]
            if texture_bake and info["maps"]["diffuse"] and info["maps"]["normal"]:checks.append("portable_base_color_and_normal_map_references_observed")
            elif texture_bake:checks.append("requested_portable_bake_map_references_observed")
        else:
            raise BridgeError("unsupported_command","Command is not implemented")
        return result,{"level":level,"checks":checks or ["native_readback"],"scope":"operation_postconditions; not studio garment quality"}

    def dispatch(self, request):
        """Run one envelope; the native-call trace descriptor stays open only while it runs."""
        self.begin_trace()
        try:
            return self._dispatch(request)
        finally:
            self.end_trace()

    def _dispatch(self, request):
        if threading.current_thread() is not threading.main_thread():
            # No native call ran; attribute the rejection to the job outbox.
            try:write_envelope_failure(self.root,request,"wrong_thread","Dispatcher must run on MD's MainThread")
            except Exception:pass
            raise BridgeError("wrong_thread","Dispatcher must run on MD's MainThread")
        if not isinstance(request,dict):raise BridgeError("invalid_request","Request must be an object")
        operation_id=request.get("operation_id")
        if not isinstance(operation_id,str) or not OP_ID.fullmatch(operation_id):raise BridgeError("invalid_operation_id","Operation ID is not a safe filename")
        self.operation_id=operation_id
        response={"schema_version":"1","operation_id":operation_id,"arguments_hash":request.get("arguments_hash")}
        journal_dir=_safe_runtime(self.root,"dispatcher-journal")
        outbox=_safe_runtime(self.root,"outbox")
        self.journal_path=journal_dir/(operation_id+".json")
        outpath=outbox/(operation_id+".json")
        if self.journal_path.exists():
            try:
                previous=read_json(self.journal_path)
                if not isinstance(previous,dict):raise ValueError("Journal must be an object")
            except (OSError,ValueError,BridgeError):
                response.update(status="unknown",error={"code":"outcome_unknown","message":"Existing journal is unreadable; refusing duplicate execution"},verification={"level":"not_verified","checks":[]},completed_at=time.time())
                atomic_json(outpath,response)
                return response
            if previous.get("arguments_hash")!=request.get("arguments_hash"):
                conflict={**response,"status":"failed","error":{"code":"operation_id_conflict","message":"Operation ID already belongs to different arguments"},"verification":{"level":"not_verified","checks":[]},"completed_at":time.time()}
                atomic_json(outpath,conflict)
                return conflict
            if previous.get("response") is not None:
                atomic_json(outpath,previous["response"])
                return previous["response"]
            response.update(status="unknown",error={"code":"outcome_unknown","message":"Operation was previously started; refusing duplicate execution"},verification={"level":"not_verified","checks":[]},completed_at=time.time())
            self.journal=previous
            self._write_journal("outcome_unknown",response=response)
            atomic_json(outpath,response)
            return response
        try:
            allowed={"schema_version","operation_id","arguments_hash","expires_at","command","expected_host","allowed_roots","document_id","expected_observation","verification"}
            if set(request)-allowed:raise BridgeError("invalid_request","Unknown envelope fields")
            if request.get("schema_version")!="1":raise BridgeError("invalid_schema","Only schema_version 1 is supported")
            command=request.get("command")
            if not isinstance(command,dict) or command.get("kind") not in self.catalog:raise BridgeError("unsupported_command","Command is not in the fixed allowlist")
            validate_schema(command,self.catalog[command["kind"]]["input_schema"])
            if canonical_hash(command)!=request.get("arguments_hash"):raise BridgeError("hash_mismatch","Command hash does not match request")
            self.expiry=request.get("expires_at")
            if isinstance(self.expiry,bool) or not isinstance(self.expiry,(int,float)) or not math.isfinite(self.expiry) or not self.expiry<=time.time()+3600:raise BridgeError("expired","Request expiry must be within the next hour")
            # An expired request (e.g. claimed while MD's main thread was busy) never reaches MD; its own
            # outbox result lets the broker settle the job as failed instead of leaving it unknown.
            if not time.time()<self.expiry:raise BridgeError("expired","Request expired before dispatch; nothing ran",{"native_execution":"none","stage":"envelope","expires_at":self.expiry})
            roots=request.get("allowed_roots")
            if not isinstance(roots,list) or len(roots)!=1 or not isinstance(roots[0],str) or Path(roots[0]).resolve()!=self.root:raise BridgeError("unsafe_path","Only the fixed workspace root is permitted")
            actual=self.version()
            if request.get("expected_host")!=HOST or actual!=HOST:raise BridgeError("host_mismatch","Expected MD %s host profile, running %s; re-verify and bump config/host.json"%(host_label(HOST),host_label(actual)))
            if self.catalog[command["kind"]]["mutating"] and not all(isinstance(request.get(key),str) and bool(request[key]) for key in ("document_id","expected_observation")):
                raise BridgeError("precondition_required","Mutating commands require document_id and expected_observation from a fresh state.get")
            started=time.time()
            self.before=self.state()
            self.state_seconds=time.time()-started
            if request.get("document_id") is not None and request["document_id"]!=self.before["document_id"]:raise BridgeError("stale_document","Current document does not match request")
            if request.get("expected_observation") is not None and request["expected_observation"]!=self.before["observation_id"]:raise BridgeError("stale_observation","Current scene changed since observation")
            journal={"schema_version":"1","operation_id":operation_id,"arguments_hash":request["arguments_hash"],"state":"started","started_at":time.time(),"kind":command["kind"],"before":self.before}
            # Exclusive durable claim prevents a second process from dispatching this ID.
            try:
                fd=os.open(self.journal_path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            except FileExistsError:
                raise BridgeError("outcome_unknown","Another dispatcher claimed this operation; refusing execution")
            self.journal=journal
            with os.fdopen(fd,"w") as stream:
                json.dump(self.journal,stream,sort_keys=True,allow_nan=False)
                stream.flush();os.fsync(stream.fileno())
            durable_directory(journal_dir)
            result,verification=self.execute(command)
            if self.mutated:self.record_mutation()
            # A read-only command that changed neither the document nor UI state left the observed
            # scene exactly as the before-state read it: reuse it instead of a second full traversal.
            unchanged=not self.mutated and not self.ui_changed and not self.catalog[command["kind"]]["mutating"]
            response.update(status="succeeded",result=result,verification=verification,before=self.before,after=self.before if unchanged else self.state(),completed_at=time.time())
        except Exception as exc:
            code=exc.code if isinstance(exc,BridgeError) else "native_exception"
            # Known progress: verification failures and deadline stops raised
            # between native calls (every earlier call returned). Native
            # exceptions after a mutation stay unknown.
            status="partial" if self.mutated and code in KNOWN_PROGRESS_CODES else "unknown" if self.mutated or code=="outcome_unknown" else "failed"
            response.update(status=status,error={"code":code,"message":str(exc)},verification={"level":"not_verified","checks":[]},completed_at=time.time())
            if isinstance(exc,BridgeError) and exc.details is not None:response["error"]["details"]=exc.details
            if isinstance(exc,BridgeError) and exc.result is not None and status=="partial":response["result"]=exc.result
            if status=="failed" and self.ui_changed:
                response["error"]["ui_state_changed"]=True
                response["error"]["document_unchanged"]=True
            if self.before is not None:response["before"]=self.before
            if self.mutated:
                self.record_mutation()  # partial and unknown outcomes changed (or may have changed) MD too
                try:response["after"]=self.state()
                except Exception:pass
        if self.epoch_problem:response["mutation_epoch_error"]=self.epoch_problem
        response=cap_response(response)
        if self.journal is not None:self._write_journal("completed" if response["status"] in ("succeeded","failed") else "outcome_unknown" if response["status"]=="unknown" else "partial",response=response)
        atomic_json(outpath,response)
        self.save_hash_cache()
        return response


def run_inbox(root=ROOT, factory=None):
    root=Path(root).resolve()
    request=None
    try:
        inbox=_safe_runtime(root,"inbox")
        path=inbox/"request.json"
        if path.is_symlink() or not path.is_file():raise BridgeError("invalid_request_file","Inbox request must be a regular file")
        if path.stat().st_size>MAX_REQUEST_BYTES:raise BridgeError("request_too_large","Request exceeds 1 MiB")
        request=read_json(path)
        response=(factory or Dispatcher)(root).dispatch(request)
        print("Marvelous MCP bridge:",response["operation_id"],response["status"])
        return response
    except Exception as exc:
        # Invalid filename/envelope cannot select an arbitrary response destination.
        code=getattr(exc,"code","bridge_error")
        failure={"schema_version":"1","status":"failed","error":{"code":code,"message":str(exc)},"completed_at":time.time()}
        atomic_json(_safe_runtime(root,"outbox")/"bridge-error.json",failure)
        # A parseable, valid operation ID/hash also receives its own job result
        # so the broker does not time out into unknown. Never overwrites.
        try:
            attributed=write_envelope_failure(root,request,code,str(exc))
        except Exception:
            attributed=None
        print("Marvelous MCP bridge rejected request:",code)
        return attributed or failure


def main():
    return run_inbox(ROOT)


if __name__ == "__main__":
    main()
