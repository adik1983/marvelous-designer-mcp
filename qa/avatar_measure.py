#!/usr/bin/env python3
"""Tape-measure style body measurements of a standing avatar OBJ (pure numpy, offline).

Port of qa/blender_avatar_measure.py. Horizontal slices through the largest (body) group; the
cross-section loop around the body axis is followed from slice to slice, arms and legs are tracked
as their own loops, and a girth is the convex-hull perimeter of the loop: the path a taut tape takes
over concavities. Limbs are measured perpendicular to their fitted axis. Lengths are millimetres in
the OBJ frame (MD exports mm with Y up). A value comes from a detected landmark or is null with a
reason; nothing falls back to body-proportion tables.

Usage: avatar_measure.py --avatar A.obj [--output report.json]
Exit codes: 0 all contract measurements found, 1 report with null required keys, 2 usage/input error.
Importable: measure_avatar(mesh), classify_points(points, report["region_model"]) for fit_map.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import json
import math
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mesh_io import ObjMesh, connected_labels, read_obj  # noqa: E402

SCHEMA_VERSION = "1"
STEP = 5.0          # coarse horizontal profile spacing (mm)
FINE = 1.0          # refinement spacing around extrema (mm)
UPPER_STEP = 2.0    # spacing of the shoulder/neck width profile (mm)
ARM_STEP = 4.0      # spacing along the arm axis (mm)
KEYS = (
    "height", "neck_base_height", "shoulder_height", "chest_height", "waist_height", "hip_height",
    "crotch_height", "knee_height", "chest_girth", "waist_girth", "hip_girth", "neck_girth",
    "upper_arm_girth", "wrist_girth", "thigh_girth", "knee_girth", "ankle_girth", "shoulder_width",
    "back_length", "front_length", "arm_length", "inseam", "across_back", "bust_point_distance",
)
OPTIONAL_KEYS = ("across_back", "bust_point_distance")
SIDES = (("left", 1.0), ("right", -1.0))


class MeasureError(ValueError):
    pass


# ---------------------------------------------------------------- geometry primitives

def convex_hull(points: np.ndarray) -> np.ndarray:
    """Counter-clockwise hull (Andrew's monotone chain) of 2D points."""
    pts = np.unique(np.round(np.asarray(points, dtype=float), 6), axis=0)
    if len(pts) < 3:
        return pts

    def chain(seq):
        out = []
        for x, y in seq:
            while len(out) >= 2 and (out[-1][0] - out[-2][0]) * (y - out[-2][1]) - (out[-1][1] - out[-2][1]) * (x - out[-2][0]) <= 0:
                out.pop()
            out.append((x, y))
        return out

    rows = pts.tolist()
    return np.array(chain(rows)[:-1] + chain(rows[::-1])[:-1])


def perimeter(polygon: np.ndarray) -> float:
    if len(polygon) < 2:
        return 0.0
    return float(np.linalg.norm(polygon - np.roll(polygon, 1, axis=0), axis=1).sum())


def polygon_centroid(polygon: np.ndarray) -> np.ndarray:
    x, y = polygon[:, 0], polygon[:, 1]
    cross = x * np.roll(y, -1) - np.roll(x, -1) * y
    area = cross.sum() / 2
    if abs(area) < 1e-9:
        return polygon.mean(axis=0)
    return np.array([((x + np.roll(x, -1)) * cross).sum(), ((y + np.roll(y, -1)) * cross).sum()]) / (6 * area)


def hull_contains(hull: np.ndarray, point: np.ndarray) -> bool:
    if len(hull) < 3:
        return False
    edge = np.roll(hull, -1, axis=0) - hull
    rel = point - hull
    return bool((edge[:, 0] * rel[:, 1] - edge[:, 1] * rel[:, 0] >= -1e-9).all())


def plane_basis(normal: np.ndarray) -> np.ndarray:
    """Rows u, v spanning the plane; for a horizontal plane (normal +y) they are x and z."""
    normal = normal / np.linalg.norm(normal)
    helper = np.array([0.0, 0.0, 1.0]) if abs(normal[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    if abs(normal[1]) > 0.999:
        return np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
    u = np.cross(helper, normal)
    u /= np.linalg.norm(u)
    return np.array([u, np.cross(normal, u)])


@dataclass
class Loop:
    points: np.ndarray            # (N, 3) cut points in the canonical frame
    plane: np.ndarray             # (N, 2) the same points in plane coordinates
    hull: np.ndarray = field(init=False)
    girth: float = field(init=False)
    centre: np.ndarray = field(init=False)   # 2D hull area centroid

    def __post_init__(self):
        self.hull = convex_hull(self.plane)
        self.girth = perimeter(self.hull)
        self.centre = polygon_centroid(self.hull) if len(self.hull) >= 3 else self.plane.mean(axis=0)

    def contains(self, point2) -> bool:
        return hull_contains(self.hull, np.asarray(point2, dtype=float))


def cut_loops(vertices: np.ndarray, tris: np.ndarray, distance: np.ndarray, basis: np.ndarray) -> list[Loop]:
    """Closed cross-section loops of the zero level of `distance` (signed distance per vertex)."""
    # A vertex exactly on the plane would split the loop (its cut point gets one key per incident
    # edge), so the plane is shifted by a negligible amount until no vertex lies on it.
    while (np.abs(distance) < 1e-7).any():
        distance = distance + 1.37e-5
    above = distance[tris] > 0
    count = above.sum(axis=1)
    cut = (count == 1) | (count == 2)
    if not cut.any():
        return []
    tri, above, count = tris[cut], above[cut], count[cut]
    rows = np.arange(len(tri))
    # The vertex alone on its side of the plane shares both crossing edges.
    lone = np.where(count == 1, above.argmax(axis=1), above.argmin(axis=1))
    a = tri[rows, lone]
    others = [tri[rows, (lone + k) % 3] for k in (1, 2)]
    n = len(vertices)
    keys = np.stack([np.minimum(a, b) * n + np.maximum(a, b) for b in others], axis=1)
    points = np.stack([vertices[a] + (vertices[b] - vertices[a]) * (distance[a] / (distance[a] - distance[b]))[:, None]
                       for b in others], axis=1)
    unique, inverse = np.unique(keys.ravel(), return_inverse=True)
    nodes = np.empty((len(unique), 3))
    nodes[inverse.ravel()] = points.reshape(-1, 3)
    labels = connected_labels(inverse.reshape(-1, 2), len(unique))
    order = np.argsort(labels, kind="stable")
    _, starts = np.unique(labels[order], return_index=True)
    return [Loop(group, group @ basis.T) for group in np.split(nodes[order], starts[1:]) if len(group) >= 3]


def containing(loops: list[Loop], point2) -> Loop | None:
    hits = [loop for loop in loops if loop.contains(point2)]
    return max(hits, key=lambda loop: loop.girth) if hits else None


# ---------------------------------------------------------------- body extraction

@dataclass
class Body:
    vertices: np.ndarray      # canonical frame: x = anatomical left, y = up, z = front
    tris: np.ndarray
    rotation: np.ndarray      # canonical = world @ rotation (columns: left, up, front in world)
    group: str
    frame: dict

    def __post_init__(self):
        ys = self.vertices[:, 1][self.tris]
        self.tri_ymin, self.tri_ymax = ys.min(axis=1), ys.max(axis=1)

    def to_world(self, points):
        return np.asarray(points, dtype=float) @ self.rotation.T

    def to_canonical(self, points):
        return np.asarray(points, dtype=float) @ self.rotation

    def horizontal(self, y: float) -> list[Loop]:
        pick = (self.tri_ymin <= y) & (self.tri_ymax >= y)
        return cut_loops(self.vertices, self.tris[pick], self.vertices[:, 1] - y, plane_basis(np.array([0.0, 1.0, 0.0])))

    def section(self, origin, normal, tris=None) -> list[Loop]:
        normal = np.asarray(normal, dtype=float) / np.linalg.norm(normal)
        tris = self.tris if tris is None else tris
        return cut_loops(self.vertices, tris, (self.vertices - origin) @ normal, plane_basis(normal))


def weld(vertices: np.ndarray, tris: np.ndarray, tolerance: float = 1e-3):
    """Merge coincident positions (UV/normal seams split OBJ vertices) so slice loops stay closed."""
    keys = np.round(vertices / tolerance).astype(np.int64)
    _, first, inverse = np.unique(keys, axis=0, return_index=True, return_inverse=True)
    tris = inverse.reshape(-1)[tris]
    keep = (tris[:, 0] != tris[:, 1]) & (tris[:, 1] != tris[:, 2]) & (tris[:, 0] != tris[:, 2])
    return vertices[first], tris[keep]


def _snap_horizontal(vector: np.ndarray) -> tuple[np.ndarray, float]:
    """Nearest of +-X/+-Z to a horizontal direction and the angle between them (degrees)."""
    flat = np.array([vector[0], 0.0, vector[2]])
    norm = np.linalg.norm(flat)
    if norm < 1e-6:
        raise MeasureError("front direction is undefined (no horizontal offset)")
    axis = np.zeros(3)
    k = 0 if abs(flat[0]) > abs(flat[2]) else 2
    axis[k] = math.copysign(1.0, flat[k])
    return axis, math.degrees(math.acos(min(1.0, abs(flat[k]) / norm)))


def _axis_name(axis: np.ndarray) -> str:
    k = int(np.argmax(np.abs(axis)))
    return ("+" if axis[k] > 0 else "-") + "xyz"[k]


def _front_from_eyes(mesh: ObjMesh, verts: np.ndarray):
    eyes = [i for i, name in enumerate(mesh.group_names) if "eye" in name.lower() and not any(t in name.lower() for t in ("lash", "brow", "lid"))]
    if not eyes:
        return None
    eye_points = mesh.vertices[np.unique(mesh.tri_v[np.isin(mesh.tri_group, eyes)])]
    eye_y = eye_points[:, 1].mean()
    band = verts[np.abs(verts[:, 1] - eye_y) < 3.0]
    if len(band) < 10:
        return None
    head = polygon_centroid(convex_hull(band[:, [0, 2]]))
    offset = eye_points.mean(axis=0) - np.array([head[0], eye_y, head[1]])
    names = [mesh.group_names[i] for i in eyes]
    return offset, names


def _front_from_feet(verts: np.ndarray):
    """Soles extend forward of the ankles (toes ahead, heel only slightly behind)."""
    floor, height = verts[:, 1].min(), np.ptp(verts[:, 1])
    sole = verts[verts[:, 1] < floor + 0.015 * height]
    ankle = verts[(verts[:, 1] > floor + 0.06 * height) & (verts[:, 1] < floor + 0.08 * height)]
    if len(sole) < 10 or len(ankle) < 10:
        return None
    offset = sole.mean(axis=0) - ankle.mean(axis=0)
    # Below a few millimetres the feet show no forward direction (e.g. a column without feet).
    return offset if np.hypot(offset[0], offset[2]) > 5.0 else None


def body_mesh(mesh: ObjMesh) -> tuple[np.ndarray, np.ndarray, str]:
    """Welded world-space triangles of the largest group (the body; eyes, teeth, lashes are separate)."""
    counts = np.bincount(mesh.tri_group, minlength=len(mesh.group_names))
    group = int(np.argmax(counts))
    used, compact = np.unique(mesh.tri_v[mesh.tri_group == group], return_inverse=True)
    verts, tris = weld(mesh.vertices[used], compact.reshape(-1, 3))
    return verts, tris, mesh.group_names[group]


def load_body(mesh: ObjMesh, base: tuple | None = None) -> Body:
    verts, tris, name = base if base is not None else body_mesh(mesh)
    eyes, feet = _front_from_eyes(mesh, verts), _front_from_feet(verts)
    if eyes is None and feet is None:
        raise MeasureError("front direction not detectable (no eye groups and no feet near the floor)")
    source = "eye groups ahead of the head-section centroid" if eyes is not None else "soles ahead of the ankles"
    front, deviation = _snap_horizontal(eyes[0] if eyes is not None else feet)
    frame = {"up": "+y", "front": _axis_name(front), "front_method": source, "front_snap_deviation_deg": round(deviation, 1)}
    if eyes is not None:
        frame["eye_groups"] = eyes[1]
    if feet is not None:
        feet_axis, _ = _snap_horizontal(feet)
        frame["feet_check"] = "agrees" if np.allclose(feet_axis, front) else f"disagrees (feet point {_axis_name(feet_axis)})"
    up = np.array([0.0, 1.0, 0.0])
    left = np.cross(up, front)
    frame["anatomical_left"] = _axis_name(left)
    rotation = np.column_stack([left, up, front])
    return Body(verts @ rotation, tris, rotation, name, frame)


# ---------------------------------------------------------------- profile helpers

def _corner(w: np.ndarray, y: np.ndarray, i0: int, i1: int, outward: bool) -> tuple[int, float]:
    """Index of the curve point farthest from the chord i0-i1 (knee point) on the chosen side."""
    lo, hi = min(i0, i1), max(i0, i1)
    chord = np.array([w[i1] - w[i0], y[i1] - y[i0]])
    length = np.linalg.norm(chord)
    if hi - lo < 2 or length < 1e-6:
        return lo, 0.0
    normal = np.array([chord[1], -chord[0]]) / length
    if normal[0] < 0:
        normal = -normal
    dist = (w[lo:hi + 1] - w[i0]) * normal[0] + (y[lo:hi + 1] - y[i0]) * normal[1]
    k = int(np.argmax(dist) if outward else np.argmin(dist))
    return lo + k, float(dist[k] if outward else -dist[k])


def _first_turn(values: np.ndarray, start: int, minimum: bool, rise: float, window: int) -> int | None:
    """First local minimum (or maximum) at or after start that is followed by a relative change of `rise`."""
    sign = 1.0 if minimum else -1.0
    v = sign * values
    for i in range(max(start, 1), len(v) - 1):
        if v[i] <= v[i - 1] and v[i] <= v[i + 1]:
            ahead = v[i + 1:i + 1 + window]
            if len(ahead) and (ahead.max() - v[i]) >= rise * abs(values[i]):
                return i
    return None


def _tape_chain(y: np.ndarray, z: np.ndarray, y0: float, y1: float, outward: float) -> float | None:
    """Length of a taut tape over a sagittal contour between heights y0 < y1 (concavities bridged)."""
    pick = (y >= y0) & (y <= y1)
    if pick.sum() < 3:
        return None
    pts = np.column_stack([y[pick], outward * z[pick]])
    pts = pts[np.argsort(pts[:, 0])]
    chain = []
    for p in pts:
        while len(chain) >= 2 and _cross2(chain[-1] - chain[-2], p - chain[-2]) >= 0:
            chain.pop()
        chain.append(p)
    return float(np.linalg.norm(np.diff(np.array(chain), axis=0), axis=1).sum())


def _cross2(a, b) -> float:
    return float(a[0] * b[1] - a[1] * b[0])


def _r(value, digits=1):
    return None if value is None else round(float(value), digits)


def _point(p):
    return [round(float(c), 1) for c in p]


# ---------------------------------------------------------------- measurement

class _Measurer:
    def __init__(self, body: Body):
        self.body = body
        v = body.vertices
        self.floor, self.top = float(v[:, 1].min()), float(v[:, 1].max())
        self.H = self.top - self.floor
        self.ys = np.arange(self.floor + STEP / 2, self.top, STEP)
        self.levels = [body.horizontal(y) for y in self.ys]
        self.values: dict = {}
        self.confidence: dict = {}
        self.reasons: dict = {}
        self.marks: dict = {}
        self.free: list = []          # (canonical point array, side sign) of loops that are neither legs nor torso
        self.cx_guess = float((v[:, 0].min() + v[:, 0].max()) / 2)

    # -- bookkeeping
    def put(self, key, value, confidence):
        self.values[key] = _r(value)
        self.confidence[key] = confidence if value is not None else None

    def miss(self, key, reason):
        self.values[key] = None
        self.confidence[key] = None
        self.reasons[key] = reason

    def height(self, y):
        return y - self.floor

    def _bisect(self, lo: float, hi: float, inside_upper) -> float:
        """Transition height between lo (predicate false) and hi (true), 1/64 mm resolution."""
        for _ in range(9):
            mid = (lo + hi) / 2
            if inside_upper(mid):
                hi = mid
            else:
                lo = mid
        return hi

    def _refine(self, y0: float, score, pick_point) -> tuple[float, Loop | None]:
        """Best (max score) loop in 1 mm steps within one coarse step of y0."""
        best = (-np.inf, y0, None)
        for y in np.arange(y0 - STEP, y0 + STEP + 1e-9, FINE):
            loop = containing(self.body.horizontal(y), pick_point(y))
            if loop is not None and score(loop) > best[0]:
                best = (score(loop), y, loop)
        return best[1], best[2]

    # -- legs and crotch
    def legs(self) -> bool:
        start = next((i for i, y in enumerate(self.ys) if y >= self.floor + 0.04 * self.H and len(self.levels[i]) >= 2), None)
        if start is None:
            return False
        pair = sorted(self.levels[start], key=lambda loop: -loop.girth)[:2]
        if abs(pair[0].girth - pair[1].girth) > 0.25 * max(pair[0].girth, pair[1].girth):
            return False
        pair.sort(key=lambda loop: -loop.centre[0])
        self.leg_track = {"left": [pair[0]], "right": [pair[1]]}
        self.leg_start = start
        for i in range(start + 1, len(self.ys)):
            prev = {side: track[-1].centre for side, track in self.leg_track.items()}
            found = {side: containing(self.levels[i], p) for side, p in prev.items()}
            if found["left"] is None or found["right"] is None:
                return False
            self._collect_free(self.levels[i - 1], [self.leg_track["left"][-1], self.leg_track["right"][-1]], self.cx_guess)
            if found["left"] is found["right"]:
                def merged(y):
                    loops = self.body.horizontal(y)
                    a, b = containing(loops, prev["left"]), containing(loops, prev["right"])
                    return a is not None and a is b
                self.crotch_y = self._bisect(self.ys[i - 1], self.ys[i], merged)
                self.torso_seed = found["left"].centre
                return True
            for side in self.leg_track:
                self.leg_track[side].append(found[side])
        return False

    def _collect_free(self, loops, taken, cx):
        for loop in loops:
            if not any(loop is t for t in taken):
                self.free.append((loop.points, 1.0 if loop.centre[0] > cx else -1.0))

    # -- torso and armpits
    def torso(self) -> bool:
        first = int(np.searchsorted(self.ys, self.crotch_y + 0.5))
        point, track = self.torso_seed, []
        for i in range(first, len(self.ys)):
            loop = containing(self.levels[i], point)
            if loop is None:
                break
            track.append((i, loop))
            self._collect_free(self.levels[i], [loop], loop.centre[0])
            point = loop.centre
        if len(track) < 10:
            return False
        self.torso_track = track
        self.cx = float(np.median([loop.centre[0] for _, loop in track[: len(track) // 3]]))
        return True

    def armpits(self) -> bool:
        found = {}
        for side, sign in SIDES:
            flags = []
            for i, torso in self.torso_track:
                arms = [l for l in self.levels[i] if l is not torso and sign * (l.centre[0] - torso.centre[0]) > 0]
                flags.append(max(arms, key=lambda l: l.girth) if arms else None)
            runs, k = [], 0
            while k < len(flags):
                if flags[k] is None:
                    k += 1
                    continue
                j = k
                while j + 1 < len(flags) and flags[j + 1] is not None:
                    j += 1
                runs.append((k, j))
                k = j + 1
            runs = [r for r in runs if (r[1] - r[0] + 1) * STEP >= 0.1 * self.H and r[1] + 1 < len(flags)]
            if not runs:
                continue
            top = max(runs, key=lambda r: r[1])[1]
            arm, torso = flags[top], self.torso_track[top][1]

            def separate(y, arm=arm, torso=torso):
                loops = self.body.horizontal(y)
                a, t = containing(loops, arm.centre), containing(loops, torso.centre)
                return not (a is not None and a is not t)
            i = self.torso_track[top][0]
            found[side] = self._bisect(self.ys[i], self.ys[i + 1], separate)
        self.armpit = found
        return len(found) == 2

    def torso_profile(self, below: float):
        rows = [(self.ys[i], loop) for i, loop in self.torso_track if self.ys[i] < below]
        ys = np.array([y for y, _ in rows])
        return ys, [loop for _, loop in rows]

    def _torso_at(self, y: float) -> Loop | None:
        return containing(self.body.horizontal(y), self._nearest_torso(y).centre)

    def _refine_trunk(self, y0: float, score) -> tuple[float, Loop]:
        y, loop = self._refine(y0, score, lambda y: self._nearest_torso(y).centre)
        if loop is None:
            raise MeasureError(f"trunk section lost near height {self.height(y0):.0f} mm")
        return y, loop

    def trunk(self):
        armpit = min(self.armpit.values())
        span = armpit - self.crotch_y
        ys, loops = self.torso_profile(armpit)
        girth = np.array([l.girth for l in loops])
        front = np.array([l.points[:, 2].max() for l in loops])
        back = np.array([l.points[:, 2].min() for l in loops])
        # Waist: narrowest torso section in the middle of the trunk.
        band = (ys >= self.crotch_y + 0.35 * span) & (ys <= armpit - 0.15 * span)
        if band.sum() < 3:
            raise MeasureError("trunk too short for a waist search")
        k = np.flatnonzero(band)[np.argmin(girth[band])]
        self.waist_y, waist = self._refine_trunk(ys[k], lambda l: -l.girth)
        contrast = min(girth[band][0], girth[band][-1]) / waist.girth - 1
        interior = np.flatnonzero(band)[0] < k < np.flatnonzero(band)[-1]
        self.put("waist_girth", waist.girth, "high" if interior and contrast >= 0.03 else "medium")
        self.put("waist_height", self.height(self.waist_y), "high" if interior and contrast >= 0.03 else "medium")
        self.marks["waist"] = {"height": _r(self.height(self.waist_y)), "trunk_contrast_pct": _r(100 * contrast)}
        self.waist_centre = waist.centre
        # Bust/chest: greatest frontal prominence between waist and armpit (arms are separate loops there).
        band = (ys >= self.waist_y) & (ys < armpit)
        if not band.any():
            raise MeasureError("no trunk section between waist and armpit")
        k = np.flatnonzero(band)[np.argmax(front[band])]
        self.bust_y, bust = self._refine_trunk(ys[k], lambda l: l.points[:, 2].max())
        if self.bust_y >= armpit:
            self.miss("chest_girth", "bust level reaches the armpit; arms would be inside the tape")
        else:
            self.put("chest_girth", bust.girth, "high")
        self.put("chest_height", self.height(self.bust_y), "high")
        widest = np.flatnonzero(band)[np.argmax(girth[band])]
        self.marks["bust"] = {"height": _r(self.height(self.bust_y)), "front_z": _r(bust.points[:, 2].max())}
        self.marks["max_girth_below_armpit"] = {"height": _r(self.height(ys[widest])), "girth": _r(girth[widest])}
        self._bust_points(bust)
        # Hip: greatest posterior (buttock) prominence between crotch and waist.
        band = (ys > self.crotch_y + 1) & (ys <= self.waist_y)
        if not band.any():
            raise MeasureError("no trunk section between crotch and waist")
        k = np.flatnonzero(band)[np.argmin(back[band])]
        self.hip_y, hip = self._refine_trunk(ys[k], lambda l: -l.points[:, 2].min())
        neighbours = [self._torso_at(self.hip_y + d) for d in (-10.0, 10.0)]
        smooth = all(n is not None and abs(n.girth / hip.girth - 1) < 0.05 for n in neighbours)
        self.put("hip_girth", hip.girth, "high" if smooth else "low")
        self.put("hip_height", self.height(self.hip_y), "high")
        widest = np.flatnonzero(band)[np.argmax(girth[band])]
        self.marks["hip"] = {"height": _r(self.height(self.hip_y)), "back_z": _r(hip.points[:, 2].min())}
        self.marks["hip_max_girth"] = {"height": _r(self.height(ys[widest])), "girth": _r(girth[widest])}

    def _nearest_torso(self, y: float) -> Loop:
        i = int(np.searchsorted(self.ys, y))
        return min(self.torso_track, key=lambda item: abs(item[0] - i))[1]

    def _bust_points(self, bust: Loop):
        """Most anterior torso point on each side within +-40 mm of the bust level."""
        v = self.body.vertices
        half = (bust.points[:, 0].max() - bust.points[:, 0].min()) / 2
        band = v[(np.abs(v[:, 1] - self.bust_y) < 40) & (np.abs(v[:, 0] - self.cx) < 0.8 * half)]
        tips = {}
        for side, sign in SIDES:
            part = band[sign * (band[:, 0] - self.cx) > 0.1 * half]
            if len(part):
                tips[side] = part[np.argmax(part[:, 2])]
        if len(tips) == 2 and all(abs(tips[s][2] - bust.points[:, 2].max()) < 15 for s in tips):
            self.put("bust_point_distance", np.linalg.norm(tips["left"] - tips["right"]), "medium")
            self.marks["bust_points"] = {s: _point(self.body.to_world(p)) for s, p in tips.items()}
        else:
            self.miss("bust_point_distance", "no distinct left/right frontal prominence near the bust level")

    # -- sagittal contour, neck and shoulders
    def sagittal(self):
        """Front and back midline contours (z per height) from the sagittal section through the waist centre."""
        cz = self.waist_centre[1]
        loops = self.body.section(np.array([self.cx, 0.0, cz]), np.array([1.0, 0.0, 0.0]))
        if not loops:
            raise MeasureError("no sagittal section through the trunk centre")
        p = max(loops, key=lambda l: l.girth).points
        track_y = np.array([self.ys[i] for i, _ in self.torso_track])
        track_z = np.array([loop.centre[1] for _, loop in self.torso_track])
        front_side = p[:, 2] > np.interp(p[:, 1], track_y, track_z)
        self.sag_y = np.arange(self.crotch_y + 1.0, self.top - 1.0, 2.0)
        self.sag_front = self._envelope(p[front_side], max)
        self.sag_back = self._envelope(p[~front_side], min)

    def _envelope(self, points: np.ndarray, pick) -> np.ndarray:
        """Outermost z per 2 mm height bin of sparse contour points, interpolated across empty bins."""
        bins = np.floor((points[:, 1] - self.sag_y[0] + 1.0) / 2.0).astype(int)
        inside = (bins >= 0) & (bins < len(self.sag_y))
        fill = -np.inf if pick is max else np.inf
        values = np.full(len(self.sag_y), fill)
        (np.maximum if pick is max else np.minimum).at(values, bins[inside], points[inside, 2])
        ok = np.isfinite(values)
        return np.interp(self.sag_y, self.sag_y[ok], values[ok])

    def _mid_z(self, y: float) -> float:
        return float(np.interp(y, self.sag_y, (self.sag_front + self.sag_back) / 2))

    def neck_and_shoulders(self):
        top_band = self.bust_y + 0.6 * (self.top - self.bust_y)
        band = (self.sag_y >= self.bust_y) & (self.sag_y <= top_band)
        k = np.flatnonzero(band)[np.argmin(self.sag_front[band])]
        self.fnp = np.array([self.cx, self.sag_y[k], self.sag_front[k]])
        self.marks["front_neck_point"] = {"height": _r(self.height(self.fnp[1])), "world": _point(self.body.to_world(self.fnp)),
                                          "method": "deepest point of the front midline contour between bust and face"}
        inner = lambda y: np.array([self.cx, self._mid_z(y)])  # noqa: E731
        neck_ys = np.arange(self.fnp[1], self.fnp[1] + 0.06 * self.H, UPPER_STEP)
        neck = [(y, containing(self.body.horizontal(y), inner(y))) for y in neck_ys]
        neck = [(y, l) for y, l in neck if l is not None]
        if not neck:
            raise MeasureError("neck not traceable above the front neck point")
        self.neck_narrow_y, narrow = min(neck, key=lambda item: item[1].girth)
        self.marks["neck_narrowest"] = {"height": _r(self.height(self.neck_narrow_y)), "girth": _r(narrow.girth)}
        self.acromion, self.snp = {}, {}
        for side, sign in SIDES:
            if side not in self.armpit:
                continue
            ys = np.arange(self.armpit[side] + UPPER_STEP, self.neck_narrow_y + 1e-9, UPPER_STEP)
            loops = [containing(self.body.horizontal(y), inner(y)) for y in ys]
            keep = [i for i, l in enumerate(loops) if l is not None]
            if len(keep) < 5:
                continue
            ys = ys[keep]
            loops = [loops[i] for i in keep]
            extreme = [l.points[np.argmax(sign * l.points[:, 0])] for l in loops]
            w = np.array([sign * (p[0] - self.cx) for p in extreme])
            top, bottom = len(ys) - 1, 0
            a, a_dist = _corner(w, ys, top, bottom, outward=True)
            s, s_dist = _corner(w, ys, top, a, outward=False)
            if a_dist < 3.0 or s_dist < 3.0 or not bottom < a < s < top:
                continue
            self.acromion[side], self.snp[side] = extreme[a], extreme[s]
            for name, k, dist in (("acromion", a, a_dist), ("side_neck_point", s, s_dist)):
                self.marks[f"{name}_{side}"] = {"height": _r(self.height(ys[k])), "world": _point(self.body.to_world(extreme[k])),
                                                "corner_mm": _r(dist)}

    def shoulder_values(self):
        if len(self.acromion) == 2:
            self.put("shoulder_width", np.linalg.norm(self.acromion["left"] - self.acromion["right"]), "medium")
            self.put("shoulder_height", self.height(np.mean([p[1] for p in self.acromion.values()])), "medium")
        else:
            for key in ("shoulder_width", "shoulder_height"):
                self.miss(key, "acromion corner of the frontal shoulder/arm outline not detected on both sides")
        if len(self.snp) != 2:
            for key in ("neck_base_height", "neck_girth", "back_length", "front_length"):
                self.miss(key, "side neck points not detected on both sides")
            return
        snp_y = float(np.mean([p[1] for p in self.snp.values()]))
        self.neck_base_y = snp_y
        self.put("neck_base_height", self.height(snp_y), "medium")
        left, right = self.snp["left"], self.snp["right"]
        normal = np.cross(right - left, self.fnp - left)
        normal = normal / np.linalg.norm(normal) * (1 if normal[1] > 0 else -1)
        tilt = math.degrees(math.acos(min(1.0, normal[1])))
        loops = self.body.section(self.fnp, normal)
        if not loops:
            self.miss("neck_girth", "neck-base plane does not cut the body")
            return
        basis = plane_basis(normal)
        centre = ((left + right) / 2 + self.fnp) / 2
        loop = containing(loops, basis @ centre) or min(
            loops, key=lambda l: np.linalg.norm(l.points.mean(axis=0) - centre))
        back = loop.points[loop.points[:, 2] < centre[2]]
        bnp = back[np.argmin(np.abs(back[:, 0] - self.cx))]
        self.bnp_y = float(bnp[1])
        self.put("neck_girth", loop.girth, "medium" if tilt < 45 else "low")
        self.marks["neck_base_plane"] = {"tilt_deg": _r(tilt), "through": "both side neck points and the front neck point"}
        self.marks["back_neck_point"] = {"height": _r(self.height(self.bnp_y)), "world": _point(self.body.to_world(bnp)),
                                         "method": "back midline point of the neck-base plane loop"}
        back_len = _tape_chain(self.sag_y, self.sag_back, self.waist_y, self.bnp_y, -1.0)
        front_len = _tape_chain(self.sag_y, self.sag_front, self.waist_y, self.fnp[1], 1.0)
        self.put("back_length", back_len, "medium")
        self.put("front_length", front_len, "medium")
        self.marks["back_length_vertical"] = _r(self.bnp_y - self.waist_y)
        self.marks["front_length_vertical"] = _r(self.fnp[1] - self.waist_y)

    # -- arms
    def arms(self):
        self.arm_model = {}
        results = {}
        for side, sign in SIDES:
            if side not in self.acromion or side not in self.armpit:
                continue
            result = self._arm(side, sign)
            if result is not None:
                results[side] = result
        for key, field_name in (("upper_arm_girth", "upper_arm"), ("wrist_girth", "wrist"), ("arm_length", "length")):
            values = [r[field_name] for r in results.values() if r.get(field_name) is not None]
            if values:
                self.put(key, float(np.mean(values)), "medium" if len(values) == 2 else "low")
            else:
                self.miss(key, "no arm traced from the acromion over a separate elbow to a wrist section (see landmarks arm_left/right)")

    def _arm(self, side: str, sign: float):
        acromion = self.acromion[side]
        candidates = [pts[pts[:, 1] < self.armpit[side]] for pts, s in self.free if s == sign]
        candidates = [c for c in candidates if len(c)]
        if not candidates:
            return None
        pts = np.concatenate(candidates)
        tip = pts[np.argmax(np.linalg.norm(pts - acromion, axis=1))]
        length = np.linalg.norm(tip - acromion)
        axis = (tip - acromion) / length
        centres = []
        for f in (0.3, 0.45, 0.6, 0.75):
            origin = acromion + axis * f * length
            loops = self.body.section(origin, axis)
            if loops:
                centres.append(min((l.points.mean(axis=0) for l in loops), key=lambda c: np.linalg.norm(c - origin)))
        if len(centres) < 3:
            return None
        centres = np.array(centres)
        mean = centres.mean(axis=0)
        direction = np.linalg.svd(centres - mean)[2][0]
        direction *= np.sign(direction @ axis)
        origin = mean + direction * ((acromion - mean) @ direction)
        t_tip = float((tip - origin) @ direction)
        # Sections only need triangles around the arm; the cut near the shoulder still reaches far
        # enough into the trunk for the merge (girth jump) to show.
        rel = self.body.vertices[self.body.tris].mean(axis=1) - origin
        along = rel @ direction
        radial = np.linalg.norm(rel - along[:, None] * direction, axis=1)
        near = self.body.tris[(along > -0.1 * t_tip) & (along < 1.1 * t_tip) & (radial < 0.3 * t_tip)]
        ts = np.arange(ARM_STEP, t_tip, ARM_STEP)
        girth, centre = np.full(len(ts), np.nan), np.zeros((len(ts), 3))
        for k, t in enumerate(ts):
            point = origin + direction * t
            loops = self.body.section(point, direction, near)
            if loops:
                loop = min(loops, key=lambda l: np.linalg.norm(l.points.mean(axis=0) - point))
                girth[k], centre[k] = loop.girth, loop.points.mean(axis=0)
        ok = np.isfinite(girth)
        ts, girth, centre = ts[ok], girth[ok], centre[ok]
        if len(ts) < 10:
            return None
        jumps = [k for k in range(1, len(ts)) if ts[k] < 0.5 * t_tip and girth[k - 1] > 1.4 * girth[k]]
        sep = jumps[-1] if jumps else 0
        wrist = _first_turn(girth, int(np.searchsorted(ts, 0.5 * t_tip)), True, 0.10, int(40 / ARM_STEP))
        if wrist is None:
            return None
        lo, hi = np.searchsorted(ts, max(ts[sep], 0.35 * ts[wrist])), np.searchsorted(ts, 0.7 * ts[wrist])
        if hi - lo < 2:
            return None
        elbow = lo + int(np.argmin(girth[lo:hi]))
        mid = int(np.argmin(np.abs(ts - ts[elbow] / 2)))
        bend = math.degrees(math.acos(np.clip(np.dot(_unit(centre[elbow] - origin), _unit(centre[wrist] - centre[elbow])), -1, 1)))
        out = {"wrist": girth[wrist], "upper_arm": girth[mid] if mid > sep else None,
               "length": np.linalg.norm(centre[elbow] - origin) + np.linalg.norm(centre[wrist] - centre[elbow])}
        self.marks[f"arm_{side}"] = {
            "axis_origin_world": _point(self.body.to_world(origin)),
            "axis_direction_world": [round(float(c), 4) for c in self.body.to_world(direction)],
            "separate_from_torso_at_mm": _r(ts[sep]), "elbow_at_mm": _r(ts[elbow]), "wrist_at_mm": _r(ts[wrist]), "fingertip_at_mm": _r(t_tip),
            "elbow_girth": _r(girth[elbow]), "upper_arm_girth_at_mm": _r(ts[mid]), "elbow_bend_deg": _r(bend),
            "wrist_world": _point(self.body.to_world(centre[wrist])), "fingertip_world": _point(self.body.to_world(tip))}
        # Region radius along the arm: sections merged with the trunk (t < separation) take the first free
        # arm radius; beyond the wrist the widest hand section stands for the whole hand (single finger
        # loops would make the thumb look far from the arm).
        radius = girth / (2 * np.pi)
        radius[:sep] = radius[sep]
        radius[wrist:] = radius[wrist:].max()
        step = max(1, len(ts) // 40)
        self.arm_model[side] = {"origin": origin, "direction": direction, "t_elbow": float(ts[elbow]), "t_wrist": float(ts[wrist]),
                                "t_tip": t_tip, "radius": np.column_stack([ts[::step], radius[::step]])}
        return out

    # -- legs
    def leg_values(self):
        results = {}
        for side, _ in SIDES:
            track = self.leg_track[side]
            ys = self.ys[self.leg_start:self.leg_start + len(track)]
            g = np.array([l.girth for l in track])
            window = int(0.1 * self.H / STEP)
            ankle = _first_turn(g, 1, True, 0.10, window)
            calf = _first_turn(g, ankle + 1, False, 0.03, window) if ankle is not None else None
            knee = _first_turn(g, calf + 1, True, 0.03, window) if calf is not None else None
            out = {}
            for name, k, sign in (("ankle", ankle, -1), ("calf", calf, 1), ("knee", knee, -1)):
                if k is None:
                    continue
                y, loop = self._refine(ys[k], lambda l, s=sign: s * l.girth, lambda y, c=track[k].centre: c)
                if loop is None:
                    continue
                out[name] = (y, loop.girth)
                self.marks[f"{name}_{side}"] = {"height": _r(self.height(y)), "girth": _r(loop.girth)}
            thigh_y = self.crotch_y - 20.0
            loop = containing(self.body.horizontal(thigh_y), track[-1].centre)
            if loop is not None:
                out["thigh"] = (thigh_y, loop.girth)
            results[side] = out
        for key, name, conf in (("ankle_girth", "ankle", "high"), ("knee_girth", "knee", "medium"), ("thigh_girth", "thigh", "medium")):
            vals = [r[name][1] for r in results.values() if name in r]
            if vals:
                self.put(key, float(np.mean(vals)), conf if len(vals) == 2 else "low")
            else:
                self.miss(key, f"{name} level not found in the leg girth profile")
        knees = [r["knee"][0] for r in results.values() if "knee" in r]
        if knees:
            self.knee_y = float(np.mean(knees))
            self.put("knee_height", self.height(self.knee_y), "medium" if len(knees) == 2 else "low")
        else:
            self.miss("knee_height", "knee level not found in the leg girth profile")
        ankles = [r["ankle"][0] for r in results.values() if "ankle" in r]
        self.ankle_y = float(np.mean(ankles)) if ankles else None

    # -- region model for fit maps
    def region_model(self) -> dict:
        # The frame only rotates about the vertical axis, so canonical heights are world heights.
        neck_base = getattr(self, "neck_base_y", self.fnp[1])
        bands = {"head": (self.neck_narrow_y, self.top), "neck": (neck_base, self.neck_narrow_y),
                 "shoulder": (min(self.armpit.values()), neck_base),
                 "chest": ((self.bust_y + self.waist_y) / 2, min(self.armpit.values())),
                 "waist": ((self.waist_y + self.hip_y) / 2, (self.bust_y + self.waist_y) / 2),
                 "hip": (self.crotch_y, (self.waist_y + self.hip_y) / 2)}
        if getattr(self, "knee_y", None) is not None:
            margin = 0.025 * self.H
            bands.update({"thigh": (self.knee_y + margin, self.crotch_y), "knee": (self.knee_y - margin, self.knee_y + margin)})
            if self.ankle_y is not None:
                bands.update({"lower_leg": (self.ankle_y, self.knee_y - margin), "foot": (self.floor, self.ankle_y)})
        torso = [(self.ys[i], loop) for i, loop in self.torso_track]
        armpit = min(self.armpit.values())
        cap = next((l for y, l in reversed(torso) if y < armpit), torso[0][1])
        table = [[y, l.centre[0], l.centre[1], (l.girth if y < armpit else cap.girth) / (2 * np.pi)] for y, l in torso[::2]]
        return {"rotation": self.body.rotation.round(6).tolist(), "centre_x": round(self.cx, 2), "crotch_y": round(self.crotch_y, 2),
                "neck_band_from": "side neck points" if hasattr(self, "neck_base_y") else "front neck point",
                "bands": {k: [round(float(a), 1), round(float(b), 1)] for k, (a, b) in bands.items()},
                "torso": np.round(np.array(table), 2).tolist(),
                "arms": {side: {"origin": np.round(m["origin"], 2).tolist(), "direction": np.round(m["direction"], 5).tolist(),
                                "t_elbow": round(m["t_elbow"], 1), "t_wrist": round(m["t_wrist"], 1), "t_tip": round(m["t_tip"], 1),
                                "radius": np.round(m["radius"], 1).tolist()} for side, m in self.arm_model.items()}}


def _unit(v):
    n = np.linalg.norm(v)
    return v / n if n > 0 else v


def measure_body(body: Body) -> dict:
    m = _Measurer(body)
    m.put("height", m.H, "high")
    if not m.legs():
        raise MeasureError("two legs could not be traced from the feet to a single trunk loop (crotch)")
    m.put("crotch_height", m.height(m.crotch_y), "high")
    m.put("inseam", m.height(m.crotch_y), "high")
    if not m.torso() or not m.armpits():
        raise MeasureError("trunk or armpits not traceable (arms must hang free of the trunk below the armpit)")
    m.trunk()
    m.sagittal()
    m.neck_and_shoulders()
    m.shoulder_values()
    m.arms()
    m.leg_values()
    m.miss("across_back", "posterior armpit folds are not detectable from slices; not measured")
    values = {key: m.values.get(key) for key in KEYS}
    for key in KEYS:
        if values[key] is None and key not in m.reasons:
            m.reasons[key] = "not determined"
    model = m.region_model()
    marks = {"floor_y_world": _r(m.floor), "top_y_world": _r(m.top), "crotch": {"height": _r(m.height(m.crotch_y))},
             "armpit": {side: {"height": _r(m.height(y))} for side, y in m.armpit.items()}, **m.marks}
    return {
        **values,
        "confidence": {key: m.confidence.get(key) for key in KEYS},
        "null_reasons": {key: m.reasons[key] for key in KEYS if values[key] is None},
        "landmarks": marks,
        "region_bands": model["bands"],
        "region_model": model,
        "frame": body.frame,
        "method": METHOD_NOTES,
    }


METHOD_NOTES = [
    "Body = largest OBJ group, positions welded at 0.001 mm; Y up; front from eye groups (feet cross-check); "
    "anatomical left = up x front. Heights are measured from the lowest body vertex (sole).",
    "Girths are convex-hull perimeters of one cross-section loop (taut tape bridging concavities).",
    "Trunk girths are horizontal: waist = narrowest trunk section between 35 % and 85 % of crotch-armpit; "
    "chest = section at the greatest frontal (bust) prominence between waist and armpit; hip = section at the "
    "greatest posterior (buttock) prominence between crotch and waist (the overall widest section is listed in landmarks).",
    "Crotch and armpits are topological transitions (two leg loops merge / arm loop joins the trunk), refined by bisection.",
    "Acromion and side neck point are knee points (max chord distance) of the frontal half-width profile of the "
    "trunk loop between armpit and narrowest neck; shoulder_width is the straight distance between both acromions.",
    "neck_girth lies on the plane through both side neck points and the front neck point (deepest front midline "
    "point between bust and face); neck_base_height is the mean side-neck-point height.",
    "back_length/front_length: taut-tape length along the sagittal midline contour from the back/front neck point "
    "down to the waist level (vertical distances are in landmarks).",
    "Arms are sliced perpendicular to an axis fitted through arm-section centres: wrist = first girth minimum "
    "before the hand widens, elbow = narrowest section between upper arm and forearm, upper_arm_girth at the "
    "acromion-elbow midpoint; arm_length = acromion projection -> elbow centre -> wrist centre. Left/right are averaged.",
    "Legs use horizontal sections: ankle = first girth minimum above the foot, knee = first minimum above the calf "
    "maximum (narrowest knee section, not the patella midpoint), thigh_girth 20 mm below the crotch.",
]


def measure_avatar(mesh: ObjMesh) -> dict:
    body = load_body(mesh)
    report = measure_body(body)
    report["body_group"] = body.group
    return report


def classify_points(points_world: np.ndarray, model: dict) -> list[str]:
    """Body region name per world point from the region model of measure_body (nearest-segment rules)."""
    p = np.asarray(points_world, dtype=float) @ np.array(model["rotation"])
    band_edges = model["bands"]
    torso = np.array(model["torso"])
    cx_t = np.interp(p[:, 1], torso[:, 0], torso[:, 1])
    cz_t = np.interp(p[:, 1], torso[:, 0], torso[:, 2])
    radius_t = np.interp(p[:, 1], torso[:, 0], torso[:, 3])
    torso_score = np.hypot(p[:, 0] - cx_t, p[:, 2] - cz_t) / radius_t
    names = np.where(p[:, 1] < model["crotch_y"], "leg", "head").astype(object)
    for name, (lo, hi) in band_edges.items():
        names[(p[:, 1] >= lo) & (p[:, 1] < hi)] = name
    names[p[:, 1] < band_edges.get("foot", [model["crotch_y"]])[0]] = "foot" if "foot" in band_edges else "leg"
    best_arm = np.full(len(p), np.inf)
    for side, arm in model["arms"].items():
        rel = p - np.array(arm["origin"])
        t = rel @ np.array(arm["direction"])
        radial = np.linalg.norm(rel - t[:, None] * np.array(arm["direction"]), axis=1)
        table = np.array(arm["radius"])
        score = radial / np.interp(t, table[:, 0], table[:, 1])
        hit = (t >= 0) & (t <= arm["t_tip"] + 20) & (score < torso_score) & (score < best_arm)
        best_arm[hit] = score[hit]
        segment = np.where(t < arm["t_elbow"], "upper_arm", np.where(t < arm["t_wrist"], "forearm", "hand"))
        names[hit] = [f"{s}_{side}" for s in segment[hit]]
    legs = np.isin(names, ["thigh", "knee", "lower_leg", "foot", "leg"])
    side = np.where(p[:, 0] > model["centre_x"], "left", "right")
    names[legs] = [f"{n}_{s}" for n, s in zip(names[legs], side[legs])]
    return [str(n) for n in names]


def facing(points_world: np.ndarray, model: dict) -> list[str]:
    p = np.asarray(points_world, dtype=float) @ np.array(model["rotation"])
    torso = np.array(model["torso"])
    return ["front" if z >= c else "back" for z, c in zip(p[:, 2], np.interp(p[:, 1], torso[:, 0], torso[:, 2]))]


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise MeasureError(f"usage: {message}")


def main(argv=None) -> int:
    parser = _Parser(description=__doc__.splitlines()[0])
    parser.add_argument("--avatar", required=True, type=Path, help="avatar OBJ (mm, Y up)")
    parser.add_argument("--output", type=Path, help="also write the JSON report here")
    try:
        args = parser.parse_args(argv)
        report = {"schema_version": SCHEMA_VERSION, "tool": "avatar-measure-v1", "source": str(args.avatar.resolve()), "units": "mm",
                  **measure_avatar(read_obj(args.avatar))}
    except (MeasureError, ValueError, OSError) as error:
        print(json.dumps({"schema_version": SCHEMA_VERSION, "tool": "avatar-measure-v1", "passed": False, "error": str(error)}, indent=2))
        return 2
    required_missing = [key for key in KEYS if key not in OPTIONAL_KEYS and report[key] is None]
    report["complete"] = not required_missing
    report["passed"] = report["complete"]
    report["missing_required"] = required_missing
    payload = json.dumps(report, indent=2, allow_nan=False) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload, encoding="utf-8")
    print(payload, end="")
    return 0 if report["complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
