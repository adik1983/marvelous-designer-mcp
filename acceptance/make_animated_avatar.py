"""Build an animated avatar fixture in background Blender for animation-record tests.

Run: Blender --background --factory-startup --python acceptance/make_animated_avatar.py -- <avatar.fbx> <out-prefix>
Keeps the tallest mesh ('body') of an MD avatar export (export.fbx include_avatar), removes garments and animates a rigid
turn (0 -> 25 degrees about the vertical axis) with a small forward step over frames 1..30.
Writes <out-prefix>.abc (mesh cache) and <out-prefix>.fbx (object animation) in metres, standing (height along Z in
Blender, Y up in the Alembic file): import the cache with unit "m".
"""
import math
import sys
from pathlib import Path

import bpy

source, prefix = (Path(a).resolve() for a in sys.argv[sys.argv.index("--") + 1:][:2])
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.fbx(filepath=str(source))
meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
def height(obj):
    zs = [(obj.matrix_world @ v.co)[2] for v in obj.data.vertices]
    return max(zs) - min(zs) if zs else 0.0
body = max(meshes, key=height)   # the avatar is the tallest mesh (a garment can have more vertices)
# The MD avatar is skinned: its raw vertices are the bind pose, the displayed pose comes from the armature.
# Bake the evaluated (posed) mesh before the armature is removed.
bpy.ops.object.select_all(action="DESELECT")
bpy.context.view_layer.objects.active = body
body.select_set(True)
bpy.ops.object.convert(target="MESH")
for obj in list(bpy.context.scene.objects):
    if obj is not body:
        bpy.data.objects.remove(obj, do_unlink=True)
bpy.context.view_layer.objects.active = body
body.select_set(True)
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
# Normalise the rest pose: height along Blender Z (the Alembic exporter writes Y up) and metres. An MD avatar FBX
# from before the export scale fix arrives 10x large and, depending on its axis settings, lying on its back.
coords = [v.co.copy() for v in body.data.vertices]
extent = [max(c[i] for c in coords) - min(c[i] for c in coords) for i in range(3)]
up = extent.index(max(extent))
if up == 1:
    body.rotation_euler = (math.radians(90.0), 0.0, 0.0)
elif up == 0:
    body.rotation_euler = (0.0, math.radians(-90.0), 0.0)
height, factor = max(extent), 1.0
while height * factor > 2.5:   # a standing human is 1..2.5 m: drop powers of ten until it fits
    factor /= 10.0
body.scale = (factor,) * 3
bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
coords = [v.co for v in body.data.vertices]
lowest = min(c[2] for c in coords)
body.location = (0.0, 0.0, -lowest)   # feet on the ground
bpy.ops.object.transform_apply(location=True, rotation=False, scale=False)
print("REST_POSE_HEIGHT_M", max(v.co[2] for v in body.data.vertices) - min(v.co[2] for v in body.data.vertices))
scene = bpy.context.scene
scene.frame_start, scene.frame_end = 1, 30
scene.render.fps = 30
for frame, angle, step in ((1, 0.0, 0.0), (30, 25.0, 0.08)):
    scene.frame_set(frame)
    body.rotation_euler = (0.0, 0.0, math.radians(angle))
    body.location = (0.0, -step, 0.0)
    body.keyframe_insert("rotation_euler")
    body.keyframe_insert("location")
prefix.parent.mkdir(parents=True, exist_ok=True)
bpy.ops.wm.alembic_export(filepath=str(prefix.with_suffix(".abc")), start=1, end=30, selected=False, as_background_job=False)
bpy.ops.export_scene.fbx(filepath=str(prefix.with_suffix(".fbx")), use_selection=False, bake_anim=True, add_leaf_bones=False)
print("ANIMATED_AVATAR_DONE", prefix)
