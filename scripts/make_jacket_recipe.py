"""Generate acceptance/jacket-recipe.json (unlined chore jacket on the proven T-shirt block).

Usage: python3 scripts/make_jacket_recipe.py [output]  (default: acceptance/jacket-recipe.json)
Run:   bin/node-runtime acceptance/recipe-run.mjs acceptance/jacket-recipe.json <run-name>

v3: open front with a 20 mm button placket on both fronts and six button pairs. button.pairs needs
the two fronts flat and sewn together, so the recipe tacks them at the top button position (a 6 mm
internal line on each front, sewn together: the same point the fastened top pair joins, hidden under
the button), places the pairs, then arranges in 3D. A removable seam (sewing.remove) is not an option:
its pattern-JSON round trip re-creates buttons as index-shifting trims.
"""
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from garments.geometry import line_length, outline_lines  # noqa: E402

OUT = sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).resolve().parents[1] / "acceptance/jacket-recipe.json")

C, S = "corner", "spline"


def pts(seq, dx=0.0, dy=0.0):
    return [{"x": round(x + dx, 2), "y": round(y + dy, 2), "kind": k} for x, y, k in seq]


EXT = 80.0      # body extension below the T-shirt hem (v3: hip length, no hem band; a 130 mm body fell into the crotch gap)
FLARE = 40.0    # side-seam flare at the new hem per side seam and piece (v3: +100 mm hem girth, the 15 mm v2 flare strained the lowest button)
HEM_Y = -EXT
PLACKET = 20.0  # button extension beyond CF on both fronts (buttons and holes sit on CF)

# --- Front_L (wearer's left = T-shirt x>0 half), local CF at x=0, shifted +50 ---------------
front_l_local = [
    (-PLACKET, HEM_Y, C),             # P0 placket hem
    (250 + FLARE, HEM_Y, C),          # P1 side hem
    (250, 430, C),                    # P2 underarm
    (215, 445, S), (200, 480, S), (196, 540, S), (194, 600, S),
    (190, 640, C),                    # P3 shoulder tip
    (90, 660, C),                     # P4 HPS
    (80, 620, S), (55, 590, S), (28, 575, S),
    (0, 570, C),                      # P5 CF neck
    (-PLACKET, 570, C),               # P6 placket neck  (lines: 0 hem .. 4 neck, 5 placket top, 6 placket edge)
]
# --- Front_R (wearer's right = T-shirt x<0 half), shifted -50 --------------------------------
front_r_local = [
    (-250 - FLARE, HEM_Y, C),         # P0 side hem
    (PLACKET, HEM_Y, C),              # P1 placket hem
    (PLACKET, 570, C),                # placket neck  (lines: 0 hem, 1 placket edge, 2 placket top, 3 neck, ...)
    (0, 570, C),                      # P2 CF neck
    (-28, 575, S), (-55, 590, S), (-80, 620, S),
    (-90, 660, C),                    # P3 HPS
    (-190, 640, C),                   # P4 shoulder tip
    (-194, 600, S), (-196, 540, S), (-200, 480, S), (-215, 445, S),
    (-250, 430, C),                   # P5 underarm
]
# --- Back: T-shirt back, hem extended + flared ----------------------------------------------
back = [
    (450 - FLARE, HEM_Y, C), (950 + FLARE, HEM_Y, C), (950, 430, C),
    (925, 445, S), (908, 480, S), (900, 540, S), (896, 600, S),
    (890, 640, C), (790, 660, C),
    (780, 650, S), (745, 642, S), (700, 640, S), (655, 642, S), (620, 650, S),
    (610, 660, C), (510, 640, C),
    (504, 600, S), (500, 540, S), (492, 480, S), (475, 445, S),
    (450, 430, C),
]
# --- Shoulder slope (v2): the T-shirt block drops 20 mm over a 100 mm shoulder (~11 deg); long
#     heavy sleeves turn that into upper-back folds. Lower the shoulder tip to SHOULDER_SLOPE_DEG and
#     rescale the armhole points between underarm and tip so the curve keeps its shape.
SHOULDER_SLOPE_DEG = 20.0
UNDERARM_Y = 430.0


def slope_shoulder(points, hps, tip):
    (hx, hy, _), (tx, ty, _) = points[hps], points[tip]
    new_ty = hy - abs(tx - hx) * math.tan(math.radians(SHOULDER_SLOPE_DEG))
    factor = (new_ty - UNDERARM_Y) / (ty - UNDERARM_Y)
    out = list(points)
    out[tip] = (tx, new_ty, points[tip][2])
    for i, (x, y, k) in enumerate(points):
        if k == S and UNDERARM_Y < y < ty and i != tip and abs(x - tx) < 80:   # armhole splines only
            out[i] = (x, UNDERARM_Y + (y - UNDERARM_Y) * factor, k)
    return out


front_l_local = slope_shoulder(front_l_local, 8, 7)
front_r_local = slope_shoulder(front_r_local, 7, 8)
back = slope_shoulder(slope_shoulder(back, 8, 7), 14, 15)

# --- Sleeves: T-shirt cap unchanged, underarm extended and tapered ---------------------------
SLEEVE_HEM_Y = -200.0
SLEEVE_HEM_W = 250.0


CAP_BASE_Y = 200.0
FRONT_CAP_EASE, BACK_CAP_EASE = 0.02, 0.04


def cap_points(x0, cap_height):
    """Right half of the symmetric T-shirt cap, its inner spline heights scaled to cap_height."""
    k = cap_height / 110.0
    return [(x0 + 400, CAP_BASE_Y), (x0 + 370, CAP_BASE_Y + 40 * k), (x0 + 320, CAP_BASE_Y + 80 * k),
            (x0 + 260, CAP_BASE_Y + 103 * k), (x0 + 200, CAP_BASE_Y + cap_height)]


def armhole_length(points, start, end):
    return line_length([(x, y) for x, y, _ in points[start:end + 1]])


def solve_cap_height(target):
    lo, hi = 40.0, 200.0
    for _ in range(60):
        mid = (lo + hi) / 2
        if line_length(cap_points(0, mid)) < target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def sleeve(x0, cap_height):
    cx = x0 + 200  # cap top x (T-shirt: 1400 for x0=1200)
    hl, hr = cx - SLEEVE_HEM_W / 2, cx + SLEEVE_HEM_W / 2
    right = cap_points(x0, cap_height)
    return [
        (hl, SLEEVE_HEM_Y, C), (hr, SLEEVE_HEM_Y, C), (right[0][0], right[0][1], C),
        *[(x, y, S) for x, y in right[1:4]],
        (right[4][0], right[4][1], C),
        *[(2 * cx - x, y, S) for x, y in reversed(right[1:4])],
        (x0, CAP_BASE_Y, C),
    ]


# Armhole lengths of the sloped block (Front_L lines: 2 = armhole; Back: 2 and 6 = armholes).
_front_lines = outline_lines(front_l_local)
_back_lines = outline_lines(back)
ARMHOLE_FRONT = _front_lines[2]["length"]
ARMHOLE_BACK = _back_lines[6]["length"]
CAP_TARGET = (ARMHOLE_FRONT * (1 + FRONT_CAP_EASE) + ARMHOLE_BACK * (1 + BACK_CAP_EASE)) / 2
CAP_HEIGHT = solve_cap_height(CAP_TARGET)
sleeve_l = sleeve(1200, CAP_HEIGHT)
sleeve_r = sleeve(1700, CAP_HEIGHT)
assert abs(_front_lines[3]["length"] - _back_lines[5]["length"]) < 0.01, "front/back shoulder lengths differ"

# --- Native/predicted line lengths for the sewn neck & hem edges -----------------------------
# Natural cubic spline, chord-length parameterisation reproduces all five T-shirt native curve
# lengths within 0.003 %; it predicts 140.324 mm for each half neckline (T-shirt full/2 = 140.387).
HALF_NECK = 140.32
BACK_NECK = 191.27   # native, T-shirt run tshirt-219b (unchanged curve)

# --- Collar: straight neck edge with corners at both shoulder seams and CF ends ---------------
COLLAR_H, COLLAR_INSET = 40.0, 10.0
cx0, cy0 = -250.0, 720.0
n1 = HALF_NECK
n2 = HALF_NECK + BACK_NECK
n3 = 2 * HALF_NECK + BACK_NECK
collar = [
    (cx0, cy0, C),                         # P0 CF (Front_L side)
    (cx0 + n1, cy0, C),                    # P1 left shoulder seam
    (cx0 + n2, cy0, C),                    # P2 right shoulder seam
    (cx0 + n3, cy0, C),                    # P3 CF (Front_R side)
    (cx0 + n3 - COLLAR_INSET, cy0 + COLLAR_H, C),
    (cx0 + COLLAR_INSET, cy0 + COLLAR_H, C),
]

# --- Cuffs: 60 mm high, width = sleeve hem ---------------------------------------------------
CUFF_H = 60.0


def cuff(sleeve_pts):
    (hl, hy, _), (hr, _, _) = sleeve_pts[0], sleeve_pts[1]
    y0 = hy - 100.0 - CUFF_H
    return [(hl, y0, C), (hr, y0, C), (hr, y0 + CUFF_H, C), (hl, y0 + CUFF_H, C)]


cuff_l, cuff_r = cuff(sleeve_l), cuff(sleeve_r)

# --- Pockets: 140 (bottom) / 150 (top) x 160, slight flare so all four line lengths are not
#     interchangeable (a rotated/reversed internal-shape line order fails the native length check)
PKT_W_TOP, PKT_W_BOT, PKT_H = 150.0, 140.0, 160.0
inset = (PKT_W_TOP - PKT_W_BOT) / 2


def pocket_shape(x_left_top, y_bottom):
    return [
        (x_left_top + inset, y_bottom, C),
        (x_left_top + PKT_W_TOP - inset, y_bottom, C),
        (x_left_top + PKT_W_TOP, y_bottom + PKT_H, C),
        (x_left_top, y_bottom + PKT_H, C),
    ]


DX_L, DX_R = 50.0, -50.0
POCKET_BOTTOM_Y = -40.0
# Internal rectangle on the fronts: 50 mm from CF and side seam, 40 mm above the hem edge
shape_l = pocket_shape(50 + DX_L, POCKET_BOTTOM_Y)        # x 100..250 (abs)
shape_r = pocket_shape(-200 + DX_R, POCKET_BOTTOM_Y)      # x -250..-100 (abs)
pocket_l = pocket_shape(500, 720)
pocket_r = pocket_shape(700, 720)

patterns = [
    ("front-l", "Jacket_Front_L", pts(front_l_local, DX_L)),
    ("front-r", "Jacket_Front_R", pts(front_r_local, DX_R)),
    ("back", "Jacket_Back", pts(back)),
    ("sleeve-l", "Jacket_Sleeve_L", pts(sleeve_l)),
    ("sleeve-r", "Jacket_Sleeve_R", pts(sleeve_r)),
    ("collar", "Jacket_Collar", pts(collar)),
    ("cuff-l", "Jacket_Cuff_L", pts(cuff_l)),
    ("cuff-r", "Jacket_Cuff_R", pts(cuff_r)),
    ("pocket-l", "Jacket_Pocket_L", pts(pocket_l)),
    ("pocket-r", "Jacket_Pocket_R", pts(pocket_r)),
]
IDX = {pid: i for i, (pid, _, _) in enumerate(patterns)}

# Front line indices (see the point comments above)
FL = {"hem": 0, "side": 1, "armhole": 2, "shoulder": 3, "neck": 4, "placket_top": 5, "placket": 6}
FR = {"hem": 0, "placket": 1, "placket_top": 2, "neck": 3, "shoulder": 4, "armhole": 5, "side": 6}
PLACKET_EDGE = 570.0 - HEM_Y
assert abs(outline_lines(front_l_local)[FL["placket"]]["length"] - PLACKET_EDGE) < 1e-6
assert abs(outline_lines(front_r_local)[FR["placket"]]["length"] - PLACKET_EDGE) < 1e-6
# Six pairs on CF (edge offset = placket width), measured from the neck end of the placket edge.
BUTTON_DISTANCES = [20.0, 132.0, 244.0, 356.0, 468.0, 580.0]   # 112 mm spacing (140 mm gaped), lowest pair 70 mm above the hem
assert max(BUTTON_DISTANCES) < PLACKET_EDGE

steps = []


def step(tool, sid, args=None, mutating=True, coe=False):
    s = {"tool": tool}
    if mutating:
        s["mutating"] = True
    s["id"] = sid
    if args is not None:
        s["args"] = args
    if coe:
        s["continue_on_error"] = True
    steps.append(s)


W = "${WORKSPACE}/artifacts/${RUN}"
step("md_document_open", "new-scene", {"path": "${WORKSPACE}/artifacts/private-fixtures/empty-project.zprj",
                                       "recovery_path": W + "/recovery-before-jacket.zprj"}, coe=True)
step("md_avatar_import", "avatar", {"path": "${WORKSPACE}/artifacts/private-fixtures/FV2.1_Mannequin.avt",
                                     "recovery_path": W + "/recovery-before-avatar.zprj"})
step("md_arrangement_list", "arrangements", mutating=False)
for pid, name, outline in patterns:
    step("md_pattern_create", pid, {"name": name, "outline": outline})

# --- Button placket (flat phase): button.pairs refuses Curved patterns and unsewn pairs -------
for pid in ("front-l", "front-r"):
    step("md_arrangement_set", "flat-" + pid, {"index": IDX[pid], "shape_style": "Flat"})
TACK_Y, TACK_HALF = 570.0 - BUTTON_DISTANCES[0], 3.0   # top pair position on CF (local x = 0)
for pid, dx in (("front-l", DX_L), ("front-r", DX_R)):
    step("md_internal_line_create", "tack-" + pid, {"pattern_index": IDX[pid], "mode": "points", "closed": False,
                                                    "points": [{"x": dx - TACK_HALF, "y": TACK_Y}, {"x": dx + TACK_HALF, "y": TACK_Y}]})
step("md_sewing_create_segment", "sew-tack", {"pattern_a": IDX["front-l"], "child_a": "${STEP:tack-front-l.child_index}", "line_a": 0,
                                              "pattern_b": IDX["front-r"], "child_b": "${STEP:tack-front-r.child_index}", "line_b": 0,
                                              "direction_a": True, "direction_b": True})
step("md_button_pairs", "buttons", {"action": "place", "button_pattern": IDX["front-l"], "button_line": FL["placket"],
                                    "hole_pattern": IDX["front-r"], "hole_line": FR["placket"], "edge_offset_mm": PLACKET,
                                    "distances_mm": BUTTON_DISTANCES})
step("md_button_pairs", "buttons-info", {"action": "info"})

# Internal pocket placement shapes (the tack line took the first free child index; use the returned one).
step("md_internal_line_create", "pocket-l-shape", {"pattern_index": IDX["front-l"], "mode": "points", "closed": True,
                                                    "points": [{"x": x, "y": y, "kind": k} for x, y, k in shape_l]})
step("md_internal_line_create", "pocket-r-shape", {"pattern_index": IDX["front-r"], "mode": "points", "closed": True,
                                                    "points": [{"x": x, "y": y, "kind": k} for x, y, k in shape_r]})

ARR = [
    # Level 3 body points, as CLO's own block mapping (Preset/Modular/PatternerBlockArrangement.json).
    ("front-l", 53), ("front-r", 54), ("back", 44), ("sleeve-l", 20), ("sleeve-r", 21), ("collar", 77),
    ("cuff-l", 30), ("cuff-r", 31), ("pocket-l", 55), ("pocket-r", 56),
]
for pid, ai in ARR:
    step("md_arrangement_set", "arr-" + pid, {"index": IDX[pid], "arrangement_index": ai, "shape_style": "Curved"})
# Start positions without interpenetration: the hole side (Front_R) laps over the button side, so it
# starts 25 mm further out than Body_Front_3_R's 50 (both placket extensions cross CF); the pockets keep
# Body_Front_4's X/Y (60/35) and start outside both fronts. SetArrangementPosition only stores the
# values; ReDrape3DArrangement re-places the pieces.
step("md_arrangement_set", "arr-front-r-offset", {"index": IDX["front-r"], "position_native": {"x": 60, "y": 55, "offset": 75}})
for pid in ("pocket-l", "pocket-r"):
    step("md_arrangement_set", "arr-" + pid + "-offset", {"index": IDX[pid], "position_native": {"x": 60, "y": 35, "offset": 80}})
step("md_arrangement_tools", "redrape", {"action": "redrape"})

TF = (True, False)
SEAMS = [
    ("sew-shoulder-l", "front-l", FL["shoulder"], "back", 5),
    ("sew-shoulder-r", "front-r", FR["shoulder"], "back", 3),
    ("sew-side-l", "front-l", FL["side"], "back", 7),
    ("sew-side-r", "front-r", FR["side"], "back", 1),
    ("sew-armhole-front-l", "front-l", FL["armhole"], "sleeve-l", 3),
    ("sew-armhole-back-l", "back", 6, "sleeve-l", 2),
    ("sew-underarm-l", "sleeve-l", 1, "sleeve-l", 4),
    ("sew-armhole-front-r", "front-r", FR["armhole"], "sleeve-r", 2),
    ("sew-armhole-back-r", "back", 2, "sleeve-r", 3),
    ("sew-underarm-r", "sleeve-r", 1, "sleeve-r", 4),
    ("sew-collar-front-l", "front-l", FL["neck"], "collar", 0),
    ("sew-collar-back", "back", 4, "collar", 1),
    ("sew-collar-front-r", "front-r", FR["neck"], "collar", 2),
    ("sew-cuff-l", "sleeve-l", 0, "cuff-l", 2),
    ("sew-cuff-l-seam", "cuff-l", 1, "cuff-l", 3),
    ("sew-cuff-r", "sleeve-r", 0, "cuff-r", 2),
    ("sew-cuff-r-seam", "cuff-r", 1, "cuff-r", 3),
]
for sid, pa, la, pb, lb in SEAMS:
    step("md_sewing_create", sid, {"pattern_a": IDX[pa], "line_a": la, "pattern_b": IDX[pb], "line_b": lb,
                                   "direction_a": TF[0], "direction_b": TF[1]})
# Patch pockets: pocket outline line j <-> internal shape line j (bottom 0, right 1, left 3); top (2) open.
for side, front in (("l", "front-l"), ("r", "front-r")):
    for name, j in (("bottom", 0), ("right", 1), ("left", 3)):
        step("md_sewing_create_segment", "sew-pocket-%s-%s" % (side, name),
             {"pattern_a": IDX["pocket-" + side], "line_a": j, "pattern_b": IDX[front],
              "child_b": "${STEP:pocket-%s-shape.child_index}" % side, "line_b": j,
              "direction_a": True, "direction_b": True})

step("md_view_capture3d", "cap-0", {"views": ["front", "left", "three_quarter_left"], "path_prefix": W + "/arranged"})
step("md_fabric_add", "fabric", {"path": "${WORKSPACE}/artifacts/private-fixtures/V2_Woven_Poplin_1.zfab"})
for i in range(len(patterns)):
    step("md_fabric_assign", "fab-%d" % i, {"fabric_index": "${STEP:fabric.index}", "pattern_index": i})
step("md_pattern_physics_set", "pd-coarse", {"all_patterns": True, "particle_distance_mm": 20})
step("md_pattern_physics_set", "pocket-layer", {"indices": [IDX["pocket-l"], IDX["pocket-r"]], "layer": 1})
step("md_pattern_physics_set", "strengthen-trims", {"indices": [IDX["collar"], IDX["cuff-l"], IDX["cuff-r"]],
                                                    "strengthen": True}, coe=True)
step("md_simulation_run", "sim-1", {"total_steps": 1500, "chunk_steps": 100, "settle_threshold_mm": 1.5, "probe_every_chunks": 2,
                                    "min_steps": 500, "quality": "normal", "timeout_ms": 120000})
step("md_view_capture3d", "cap-1", {"views": ["front", "back", "left", "three_quarter_left"], "path_prefix": W + "/sim1"})
# Button up from the top like a person would: the open drape leaves the pairs 35-220 mm apart (the tacked
# top pair closest), so fasten with a growing reach and drape briefly in between while the hole side
# (Front_R, women's closure) laps over on layer 1. Fastening everything at once let the lower fronts cross;
# fastening before the first drape hid the button heads under Front_R.
step("md_pattern_physics_set", "pocket-layer-0", {"indices": [IDX["pocket-l"], IDX["pocket-r"]], "layer": 0})
step("md_pattern_physics_set", "overlap-layer", {"indices": [IDX["front-r"]], "layer": 1})
for reach in (60, 120, 200, 400):
    step("md_button_pairs", "fasten-%d" % reach, {"action": "fasten", "max_distance_mm": reach})
    step("md_simulation_run", "close-%d" % reach, {"total_steps": 400, "chunk_steps": 100, "timeout_ms": 120000})
step("md_pattern_physics_set", "pd-fine", {"all_patterns": True, "particle_distance_mm": 10})
for sid, pid, line in (("hem-l-ts", "front-l", FL["hem"]), ("hem-r-ts", "front-r", FR["hem"]), ("hem-back-ts", "back", 0),
                       ("placket-l-ts", "front-l", FL["placket"]), ("placket-r-ts", "front-r", FR["placket"]),
                       ("pocket-l-ts", "pocket-l", 2), ("pocket-r-ts", "pocket-r", 2)):
    step("md_topstitch_add", sid, {"mode": "segment", "style_index": 0, "pattern_index": IDX[pid], "line_index": line})
step("md_fabric_material_set", "color", {"index": "${STEP:fabric.index}", "face": "front", "base_color": {"r": 0.22, "g": 0.25, "b": 0.1, "a": 1.0},
                                         "roughness_type": "intensity", "roughness_intensity": 85}, coe=True)
step("md_button_pairs", "button-color", {"action": "set_style_color", "style_target": "button_all", "style_index": 0,
                                         "color": {"r": 58, "g": 40, "b": 28, "a": 255}}, coe=True)
step("md_button_pairs", "buttonhole-color", {"action": "set_style_color", "style_target": "buttonhole", "style_index": 0,
                                             "color": {"r": 48, "g": 54, "b": 24, "a": 255}}, coe=True)
# Multi-piece jackets settle only after ~5,000 steps at 10 mm: stop on convergence, not a step count.
step("md_simulation_run", "sim-2", {"total_steps": 5000, "chunk_steps": 150, "settle_threshold_mm": 0.5, "probe_every_chunks": 2,
                                    "min_steps": 900, "timeout_ms": 120000})
# Collapse the build-time layer, then a second convergence pass (stops early when already settled).
step("md_pattern_physics_set", "overlap-layer-0", {"indices": [IDX["front-r"]], "layer": 0})
step("md_simulation_run", "sim-3", {"total_steps": 3000, "chunk_steps": 150, "settle_threshold_mm": 0.5, "probe_every_chunks": 2,
                                    "min_steps": 300, "timeout_ms": 120000})
step("md_button_pairs", "buttons-final", {"action": "info"})
# MD tints strengthened pieces orange in the 3D view; switch the colour coding off for the final captures
# (live MD 2026.1.219: hiding "strengthen" alone leaves the tint, "all" removes it).
step("md_view_display", "hide-color-coding", {"action": "toggle", "color_option": "all", "show": False}, coe=True)
step("md_view_capture3d", "cap-2", {"views": ["front", "back", "left", "three_quarter_left", "three_quarter_right"],
                                    "path_prefix": W + "/final"})
step("md_uv_reset_2d", "uv-reset")
step("md_uv_pack", "uv-pack", {"padding_native": 0.004, "rotation_angles_deg": [0, 90], "advanced_search": True})
step("md_checkpoint_create", "master", {"path": W + "/jacket-master.zprj"})
step("md_export_obj", "obj", {"path": W + "/export/jacket.obj", "thin": True, "unified_uv": True, "weld": "fully_welded"})
step("md_export_fbx", "fbx", {"path": W + "/export/jacket.fbx", "thin": True, "unified_uv": True, "weld": "fully_welded",
                              "single_object": True}, coe=True)
# Without baking (user policy) a unified-UV FBX carries no texture maps; the fabric-UV variant references
# MD's tiling fabric maps (base colour, normal) copied next to it.
step("md_export_fbx", "fbx-fabric-uv", {"path": W + "/export-fabric-uv/jacket.fbx", "thin": True, "unified_uv": False,
                                        "weld": "fully_welded", "single_object": True}, coe=True)
step("md_export_usd", "usd", {"path": W + "/export/jacket.usd", "thin": True, "meters_per_unit": 0.001}, coe=True)

step("md_quality_check", "qa", {"path": W + "/export/jacket.obj"}, mutating=False)

with open(OUT, "w") as fh:
    json.dump(steps, fh, indent=1)
    fh.write("\n")
print("wrote", OUT, len(steps), "steps")
