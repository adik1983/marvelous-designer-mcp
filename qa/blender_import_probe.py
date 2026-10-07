"""Import a garment export into a fresh Blender (background) and report what a DCC/engine pipeline sees.

Run: Blender --background --factory-startup --python qa/blender_import_probe.py -- <source> <report.json>

Supported sources: .obj (MD writes millimetres, Y up: imported with global_scale 0.001,
up_axis Y), .fbx (the file's UnitScaleFactor is honoured by Blender), .usd/.usda/.usdc
(metersPerUnit honoured) and .abc. The report lists every mesh object with counts, bounds in
metres, UV layers, material slots and image textures (file presence, colour space, normal-map
wiring), and scene-level plausibility checks for a garment worn by a human-sized avatar.
Nothing is saved; the probe only reads the source and writes the JSON report.
"""
import json
import math
import sys
from pathlib import Path

import bpy

args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
if len(args) != 2:
    raise SystemExit("usage: -- <source> <report.json>")
SOURCE, REPORT = Path(args[0]).resolve(), Path(args[1]).resolve()
suffix = SOURCE.suffix.lower()

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.unit_settings.system = "METRIC"
scene.unit_settings.scale_length = 1.0

importer = {}
if suffix == ".obj":
    importer = {"operator": "wm.obj_import", "global_scale": 0.001, "up_axis": "Y", "forward_axis": "NEGATIVE_Z",
                "use_split_objects": True, "use_split_groups": True, "validate_meshes": True}
    result = bpy.ops.wm.obj_import(filepath=str(SOURCE), global_scale=0.001, up_axis="Y", forward_axis="NEGATIVE_Z",
                                   use_split_objects=True, use_split_groups=True, validate_meshes=True)
elif suffix == ".fbx":
    importer = {"operator": "import_scene.fbx", "global_scale": 1.0, "use_custom_normals": True}
    result = bpy.ops.import_scene.fbx(filepath=str(SOURCE), use_custom_normals=True)
elif suffix in (".usd", ".usda", ".usdc"):
    importer = {"operator": "wm.usd_import"}
    result = bpy.ops.wm.usd_import(filepath=str(SOURCE))
elif suffix == ".abc":
    importer = {"operator": "wm.alembic_import", "as_background_job": False}
    result = bpy.ops.wm.alembic_import(filepath=str(SOURCE), as_background_job=False)
else:
    raise SystemExit("unsupported source format " + suffix)
bpy.context.view_layer.update()


def image_info(node, links_to_normal):
    image = node.image
    if image is None:
        return {"node": node.name, "image": None}
    size = list(image.size)  # forces the lazy load before has_data is read
    path = Path(bpy.path.abspath(image.filepath)).resolve() if image.filepath else None
    return {"node": node.name, "name": image.name, "packed": bool(image.packed_file), "file": str(path) if path else None,
            "file_exists": bool(path and path.is_file()), "has_data": image.has_data, "size": size,
            "colorspace": image.colorspace_settings.name, "feeds_normal_map": links_to_normal}


objects, all_min, all_max = [], [math.inf] * 3, [-math.inf] * 3
missing_images, meshes_without_uv, total_tris = [], [], 0
for obj in sorted(scene.objects, key=lambda o: o.name):
    if obj.type != "MESH":
        continue
    mesh = obj.data
    coords = [obj.matrix_world @ v.co for v in mesh.vertices]
    if not coords:
        continue
    mn = [min(c[i] for c in coords) for i in range(3)]
    mx = [max(c[i] for c in coords) for i in range(3)]
    for i in range(3):
        all_min[i], all_max[i] = min(all_min[i], mn[i]), max(all_max[i], mx[i])
    tris = sum(len(p.vertices) - 2 for p in mesh.polygons)
    total_tris += tris
    materials = []
    for slot in obj.material_slots:
        material = slot.material
        entry = {"name": material.name if material else None, "images": []}
        if material and material.use_nodes and material.node_tree:
            normal_inputs = {link.from_node.name for link in material.node_tree.links if link.to_node.type == "NORMAL_MAP"}
            for node in material.node_tree.nodes:
                if node.type == "TEX_IMAGE":
                    info = image_info(node, node.name in normal_inputs)
                    entry["images"].append(info)
                    if info.get("image") is not False and info.get("file") and not info["file_exists"] and not info.get("packed"):
                        missing_images.append(info["file"])
            entry["has_normal_map_node"] = any(node.type == "NORMAL_MAP" for node in material.node_tree.nodes)
        materials.append(entry)
    if not mesh.uv_layers:
        meshes_without_uv.append(obj.name)
    objects.append({"name": obj.name, "vertices": len(mesh.vertices), "triangles": tris, "polygons": len(mesh.polygons),
                    "uv_layers": [layer.name for layer in mesh.uv_layers],
                    "has_custom_normals": bool(getattr(mesh, "has_custom_normals", False)),
                    "bounds_m": {"min": mn, "max": mx}, "dimensions_m": [mx[i] - mn[i] for i in range(3)],
                    "scale": list(obj.scale), "materials": materials})

dims = [all_max[i] - all_min[i] for i in range(3)] if objects else [0, 0, 0]
checks = {
    "imported_meshes": len(objects) > 0,
    # A worn garment is between a few centimetres (trim) and ~2.5 m (long coat on a tall avatar).
    "plausible_metric_size": bool(objects) and 0.02 <= max(dims) <= 2.5,
    # Blender is Z up: a standing garment's height (Z) should not be its smallest extent.
    "z_up_orientation": bool(objects) and dims[2] >= min(dims[0], dims[1]),
    "all_meshes_have_uvs": not meshes_without_uv,
    "all_image_files_present": not missing_images,
}
# Informational: Blender's FBX importer converts centimetre files through object scale (0.01).
info = {"unit_object_scale": all(all(abs(s - 1.0) < 1e-6 for s in o["scale"]) for o in objects)}
report = {
    "schema_version": "1", "probe": "blender-import-probe-v1", "blender_version": bpy.app.version_string,
    "source": {"path": str(SOURCE), "bytes": SOURCE.stat().st_size, "format": suffix.lstrip(".")},
    "importer": importer, "operator_result": sorted(result),
    "scene": {"mesh_objects": len(objects), "triangles": total_tris, "bounds_m": {"min": all_min, "max": all_max} if objects else None,
              "dimensions_m": dims},
    "checks": checks, "info": info, "passed": all(checks.values()),
    "meshes_without_uv": meshes_without_uv, "missing_image_files": sorted(set(missing_images)),
    "objects": objects[:200], "objects_truncated": len(objects) > 200,
}
REPORT.parent.mkdir(parents=True, exist_ok=True)
REPORT.write_text(json.dumps(report, indent=2))
print("BLENDER_IMPORT_PROBE_DONE", REPORT)
