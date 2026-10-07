"""Confined OBJ/MTL resource-path normalization; no MD imports or execution."""
import hashlib
import os
from pathlib import Path
import re
import tempfile


class ExportResourceError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _fail(message):
    raise ExportResourceError("export_resources_invalid", message)


def _no_symlinks(path):
    for entry in (path, *path.parents):
        if entry.is_symlink():
            _fail("Symlink export paths are not supported: " + str(entry))


def _absolute(value):
    result = Path(value)
    if not result.is_absolute() or ".." in result.parts:
        _fail("Export paths must be absolute and contain no parent traversal")
    _no_symlinks(result)
    return result


def _reference(raw, owner, source_root, known):
    value = raw.strip(" \t")
    quoted = len(value) >= 2 and value[0] in ('"', "'") and value[-1] == value[0]
    if quoted:
        value = value[1:-1]
    if not value or any(c in value for c in ("\0", "\r", "\n", "\\", '"', "'")):
        _fail("Unsupported empty, escaped or quoted resource path in " + str(owner))
    resource = Path(value)
    if ".." in resource.parts:
        _fail("Parent traversal in resource path: " + value)
    candidate = resource if resource.is_absolute() else owner.parent / resource
    try:
        relative = candidate.relative_to(source_root)
    except ValueError:
        _fail("Resource path escapes the export staging directory: " + value)
    _no_symlinks(candidate)
    if candidate not in known:
        _fail("Resource is not an exact known staging file; options and multiple/ambiguous paths are unsupported: " + value)
    return candidate, relative, resource.is_absolute(), quoted, value


def _plan(file, source_root, destination_root, known):
    replacements, rewrites = {}, []
    before, after = hashlib.sha256(), hashlib.sha256()
    references = 0
    with file.open("rb") as stream:
        for line_number, original in enumerate(stream, 1):
            if len(original) > 1024 * 1024:
                _fail("OBJ/MTL line exceeds 1 MiB")
            before.update(original)
            try:
                text = original.decode("utf-8")
            except UnicodeDecodeError:
                _fail("OBJ/MTL must contain valid UTF-8: " + str(file))
            match = re.match(r"^([ \t]*)(\S+)([ \t]+)([^\r\n]*)(\r?\n)?$", text)
            changed = original
            bare = text.strip()
            if not match and (bare.lower() == "mtllib" or bare.lower().startswith("map_") or bare.lower() in ("bump", "disp", "decal", "norm", "refl")):
                _fail("Resource directive has no canonical filename: " + str(file))
            if match:
                keyword = match.group(2).lower()
                is_mtl = file.suffix.lower() == ".mtl"
                is_map = is_mtl and (keyword.startswith("map_") or keyword in ("bump", "disp", "decal", "norm", "refl"))
                is_library = file.suffix.lower() == ".obj" and keyword == "mtllib"
                if is_map or is_library:
                    candidate, relative, absolute, quoted, value = _reference(match.group(4), file, source_root, known)
                    if is_library and candidate.suffix.lower() != ".mtl":
                        _fail("OBJ mtllib must reference an exact known MTL file")
                    references += 1
                    destination_owner = destination_root / file.relative_to(source_root)
                    destination_resource = destination_root / relative
                    portable = Path(os.path.relpath(destination_resource, destination_owner.parent)).as_posix()
                    if portable.startswith("-"):
                        portable = "./" + portable
                    # Already portable exact references keep their original bytes.
                    if absolute or value.startswith("-"):
                        if quoted:
                            portable = match.group(4).strip()[0] + portable + match.group(4).strip()[0]
                        trailing = match.group(4)[len(match.group(4).rstrip(" \t")):]
                        replacement = match.group(1) + match.group(2) + match.group(3) + portable + trailing + (match.group(5) or "")
                        changed = replacement.encode("utf-8")
                        replacements[line_number] = changed
                        rewrites.append({"line": line_number, "directive": match.group(2), "before": match.group(4).strip(), "after": portable, "source_relative": relative.as_posix()})
            after.update(changed)
    return {"file": file, "replacements": replacements, "rewrites": rewrites,
            "before_sha256": before.hexdigest(), "after_sha256": after.hexdigest(), "references_checked": references}


def _apply(plan):
    file = plan["file"]
    fd, temporary = tempfile.mkstemp(prefix="." + file.name + ".", suffix=".tmp", dir=file.parent)
    try:
        observed = hashlib.sha256()
        with os.fdopen(fd, "wb") as output, file.open("rb") as source:
            for line_number, line in enumerate(source, 1):
                observed.update(line)
                output.write(plan["replacements"].get(line_number, line))
            output.flush()
            os.fsync(output.fileno())
        if observed.hexdigest() != plan["before_sha256"]:
            _fail("Staging file changed during resource normalization: " + str(file))
        os.replace(temporary, file)
        directory_fd = os.open(file.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


ADOPTABLE_IMAGES = (".png", ".jpg", ".jpeg", ".tga", ".bmp", ".tif", ".tiff", ".exr")
MAX_ADOPTED_BYTES = 64 * 1024 * 1024
MAP_DIRECTIVE = re.compile(r"^([ \t]*)(map_\S+|bump|disp|decal|norm|refl)([ \t]+)(/[^\r\n]*?)([ \t]*)(\r?\n)?$", re.IGNORECASE)


def adopt_host_resources(staged_obj, host_root):
    """Copy images that MTL files reference inside MD's own temporary folder into the staging folder.

    Live MD 2026.1.219: with bDiffuseColorCombined the OBJ export writes recoloured textures (e.g.
    Buttonhole_Eyelet_Square_R48_G54_B24.png) into ~/Library/Application Support/CLO Virtual Fashion/<edition>/<pid>/...
    and references them by absolute path. Only regular image files below host_root are adopted (copied next to the
    MTL, reference rewritten to the bare file name); every other outside reference still fails the normalization.
    """
    staged_obj, host_root = Path(staged_obj), Path(host_root).resolve()
    adopted = []
    for mtl in sorted(staged_obj.parent.rglob("*.mtl")):
        lines, changed = mtl.read_bytes().decode("utf-8").splitlines(keepends=True), False
        for number, line in enumerate(lines):
            match = MAP_DIRECTIVE.match(line)
            if not match:
                continue
            source = Path(match.group(4))
            if ".." in source.parts or source.is_symlink() or not source.is_file():
                continue
            resolved = source.resolve()
            try:
                resolved.relative_to(host_root)
            except ValueError:
                continue
            if resolved.suffix.lower() not in ADOPTABLE_IMAGES or resolved.stat().st_size > MAX_ADOPTED_BYTES:
                continue
            copy = mtl.parent / resolved.name
            if copy.exists() and copy.read_bytes() != resolved.read_bytes():
                _fail("Adopted host texture would overwrite a different staged file: " + resolved.name)
            copy.write_bytes(resolved.read_bytes())
            lines[number] = match.group(1) + match.group(2) + match.group(3) + resolved.name + (match.group(6) or "")
            adopted.append({"mtl": mtl.name, "source": str(resolved), "copied_as": resolved.name})
            changed = True
        if changed:
            mtl.write_bytes("".join(lines).encode("utf-8"))
    return adopted


def rewrite_export_resources(staged_obj, destination_obj):
    """Validate the entire bundle, then rewrite staged references before promotion.

    Layout below staged_obj.parent is preserved below destination_obj.parent.
    Destination files are never written here. Unsupported MTL options, multiple
    mtllib paths, traversal and symlinks fail closed before any staged rewrite.
    """
    staged_obj, destination_obj = _absolute(staged_obj), _absolute(destination_obj)
    if staged_obj.suffix.lower() != ".obj" or destination_obj.suffix.lower() != ".obj" or not staged_obj.is_file():
        _fail("Resource normalization requires a regular staged OBJ and an OBJ destination")
    source_root, destination_root = staged_obj.parent, destination_obj.parent
    known = set()
    for entry in source_root.rglob("*"):
        _no_symlinks(entry)
        if entry.is_file():
            known.add(entry)
        elif not entry.is_dir():
            _fail("Export staging contains a nonregular resource: " + str(entry))
    plans = [_plan(file, source_root, destination_root, known)
             for file in sorted(known) if file.suffix.lower() in (".obj", ".mtl")]
    # All reference validation completes before the first write.
    for plan in plans:
        if plan["replacements"]:
            _apply(plan)
    return {
        "schema_version": "1", "scope": "portable_confined_obj_mtl_resource_paths",
        "resource_count": len(known), "references_checked": sum(p["references_checked"] for p in plans),
        "rewrite_count": sum(len(p["rewrites"]) for p in plans),
        "files": [{"source_relative": p["file"].relative_to(source_root).as_posix(),
                   "before_sha256": p["before_sha256"], "after_sha256": p["after_sha256"], "rewrites": p["rewrites"]}
                  for p in plans],
    }
