"""Measure a standing avatar from an FBX/OBJ export in background Blender (tape-measure style).

Run: Blender --background --factory-startup --python qa/blender_avatar_measure.py -- <source> <report.json> [avatar-name-substring]
Slices the avatar mesh horizontally, keeps the cross-section loop around the body centre (arms
excluded), and reports convex-hull girths (what a tape measure follows) plus heights and widths in
millimetres: height, neck base, chest (bust), waist, hip, shoulder width, arm length, upper arm and
wrist girth. Garment authoring uses these to size pattern blocks.
"""
import json
import math
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector

args = sys.argv[sys.argv.index("--") + 1:]
source, report = Path(args[0]).resolve(), Path(args[1]).resolve()
hint = args[2].lower() if len(args) > 2 else "avatar"
bpy.ops.wm.read_factory_settings(use_empty=True)
if source.suffix.lower() == ".fbx":
    bpy.ops.import_scene.fbx(filepath=str(source))
else:
    bpy.ops.wm.obj_import(filepath=str(source), global_scale=0.001, up_axis="Y", forward_axis="NEGATIVE_Z")
meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
named = [o for o in meshes if hint in o.name.lower()]
avatar = max(named or meshes, key=lambda o: len(o.data.vertices))
depsgraph = bpy.context.evaluated_depsgraph_get()
mesh = avatar.evaluated_get(depsgraph).to_mesh()
world = [avatar.matrix_world @ v.co for v in mesh.vertices]
zmin, zmax = min(v.z for v in world), max(v.z for v in world)
height = zmax - zmin
cx = sum(v.x for v in world) / len(world)
cy = sum(v.y for v in world) / len(world)


def hull_perimeter(points):
    pts = sorted(set((round(p[0], 6), round(p[1], 6)) for p in points))
    if len(pts) < 3:
        return 0.0
    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    hull = lower[:-1] + upper[:-1]
    return sum(math.dist(hull[i], hull[(i + 1) % len(hull)]) for i in range(len(hull)))


def slice_loops(z):
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bm.transform(avatar.matrix_world)
    geom = bm.verts[:] + bm.edges[:] + bm.faces[:]
    result = bmesh.ops.bisect_plane(bm, geom=geom, plane_co=(0, 0, z), plane_no=(0, 0, 1))
    cut = [e for e in result["geom_cut"] if isinstance(e, bmesh.types.BMEdge)]
    # Group cut edges into connected loops.
    adjacency = {}
    for e in cut:
        a, b = e.verts
        adjacency.setdefault(a, []).append(b)
        adjacency.setdefault(b, []).append(a)
    loops, seen = [], set()
    for start in adjacency:
        if start in seen:
            continue
        stack, group = [start], []
        while stack:
            v = stack.pop()
            if v in seen:
                continue
            seen.add(v)
            group.append((v.co.x, v.co.y))
            stack.extend(adjacency[v])
        loops.append(group)
    bm.free()
    return loops


def torso_girth(z, x_window=None):
    loops = slice_loops(z)
    if not loops:
        return None, 0
    def centre(loop):
        return (sum(p[0] for p in loop) / len(loop), sum(p[1] for p in loop) / len(loop))
    body = [loop for loop in loops if abs(centre(loop)[0] - cx) < (x_window or 0.12)]
    if not body:
        return None, len(loops)
    points = [p for loop in body for p in loop]
    return hull_perimeter(points), len(loops)


profile = []
for k in range(40, 96):
    z = zmin + height * k / 100.0
    girth, loops = torso_girth(z)
    profile.append({"pct": k, "z": z, "girth": girth, "loops": loops})
def pick(lo, hi, fn):
    rows = [r for r in profile if lo <= r["pct"] <= hi and r["girth"]]
    return fn(rows, key=lambda r: r["girth"]) if rows else None
# Bust/chest: widest torso section below the armpit, where arms still form separate loops.
merge = next((r["pct"] for r in profile if r["pct"] >= 68 and r["loops"] == 1), 78)
chest = pick(68, merge - 1, max)
waist = pick(58, 66, min)
hip = pick(46, 54, max)
neck = pick(82, 86, min)
# Shoulder width: widest x extent at the shoulder level (just below the neck base), torso loop only.
shoulder_z = zmin + height * 0.81
xs = [p[0] for loop in slice_loops(shoulder_z) for p in loop]
shoulder_width = (max(xs) - min(xs)) if xs else None
# Arm: fingertip = outermost-lowest arm vertex above the crotch (legs/feet excluded); the wrist
# sits one hand length (~10.8 % of height, anthropometric) back along the arm.
hip_half = (hip["girth"] / math.pi / 2) if hip else 0.15
arm_points = [v for v in world if v.x - cx > hip_half + 0.04 and v.z > zmin + 0.45 * height]
shoulder_point = Vector((cx + (shoulder_width or 0) / 2, cy, shoulder_z))
fingertip = max(arm_points, key=lambda v: (v - shoulder_point).length) if arm_points else None
arm_total = (fingertip - shoulder_point).length if fingertip else None
arm_length = arm_total - 0.108 * height if arm_total else None
arm_angle = math.degrees(math.acos(max(-1.0, min(1.0, (shoulder_point.z - fingertip.z) / arm_total)))) if fingertip else None
mm = lambda value: round(value * 1000.0, 1) if value is not None else None
data = {
    "schema_version": "1", "probe": "blender-avatar-measure-v1", "source": str(source), "avatar_object": avatar.name,
    "units": "mm", "method": "horizontal slices, body-centre loops, convex-hull girth (tape measure)",
    "height": mm(height),
    "neck_base_girth": mm(neck["girth"]) if neck else None, "neck_base_height_pct": neck["pct"] if neck else None,
    "chest_girth": mm(chest["girth"]) if chest else None, "chest_height_pct": chest["pct"] if chest else None,
    "waist_girth": mm(waist["girth"]) if waist else None, "waist_height_pct": waist["pct"] if waist else None,
    "hip_girth": mm(hip["girth"]) if hip else None, "hip_height_pct": hip["pct"] if hip else None,
    "shoulder_width_at_81pct": mm(shoulder_width), "arm_length_shoulder_to_wrist": mm(arm_length),
    "arm_length_shoulder_to_fingertip": mm(arm_total), "arm_angle_from_vertical_deg": round(arm_angle, 1) if arm_angle is not None else None,
    "arm_torso_merge_height_pct": merge,
    "profile": [{"pct": r["pct"], "girth_mm": mm(r["girth"]), "loops": r["loops"]} for r in profile],
}
report.parent.mkdir(parents=True, exist_ok=True)
report.write_text(json.dumps(data, indent=2))
print("AVATAR_MEASURE_DONE", report)
