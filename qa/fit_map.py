#!/usr/bin/env python3
"""Garment fit map from a draped MD OBJ: strain against the 2D pattern rest shape, signed clearance
to the avatar body, and PNG heatmaps (numpy + Pillow, offline).

MD 2026.1.219 exposes no strain/stress/fit map through its API. The draped OBJ carries one `g` group
per pattern and a packed UV layout with one uniform scale, so the rest shape of every pattern is its
UV island scaled to the pattern area MD reports. Each draped triangle's deformation gradient against
that rest triangle gives the principal stretches.

Usage: fit_map.py --garment G.obj [--avatar A.obj] --patterns patterns.json --out-prefix /abs/prefix
       [--profile gates.json] [--hotspot-threshold 6] [--hotspots 10] [--tight-mm 3] [--loose-mm 50]
Exit codes: 0 report produced and all gates passed (or no gates), 1 a gate failed, 2 usage/input error.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import sys
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
import avatar_measure  # noqa: E402
from mesh_io import ObjMesh, connected_labels, read_obj  # noqa: E402

SCHEMA_VERSION = "1"
STRETCH_LEVELS = (3.0, 6.0, 10.0)
COMPRESSION_PCT = -3.0
PENETRATION_MM = -1.0
SCALE_FLAG_PCT = 3.0
IMAGE_WIDTH = 1600
MAX_IMAGE_HEIGHT = 4000
GATES = {
    "max_p95_strain_pct": "worst pattern p95 of the major principal strain",
    "max_strain_pct": "largest major principal strain of any triangle",
    "max_scale_deviation_pct": "largest per-pattern UV scale deviation from the median",
    "max_penetration_area_mm2": "total garment area more than 1 mm inside the body",
    "max_penetration_vertices": "garment vertices more than 1 mm inside the body",
    "min_clearance_mm": "smallest signed garment-to-body distance",
}
AVATAR_GATES = {"max_penetration_area_mm2", "max_penetration_vertices", "min_clearance_mm"}
LIMITS = [
    "Strain is the geometric principal stretch of each draped triangle against the pattern's 2D shape; there is no "
    "fabric model, so no stress in N/m, no pressure on the body and no comfort judgement.",
    "Rest shape = UV island x per-pattern scale, assumed equal to MD's particle rest geometry; shrinkage, pre-stretch, "
    "pressure, fold/internal-line angles, fusing and seam allowances are not modelled.",
    "The per-pattern scale forces each rest area to MD's reported pattern area, so a uniform size error of one piece is "
    "visible only through the cross-pattern scale consistency check; non-uniform UV scaling of a piece would read as strain.",
    "Clearance is measured from single-layer garment vertices (no cloth thickness) to the avatar's largest group: nearest "
    "vertex by hash grid, refined over the two-ring of its triangles, signed by angle-weighted pseudo-normals. Accuracy is "
    "bounded by the avatar mesh resolution; holes in the body surface (e.g. the open mouth) can mis-sign nearby points.",
    "Body region names come from avatar_measure height bands and fitted arm axes and are approximate near band borders.",
    "Trim groups (buttons, topstitch geometry, any group not in the pattern list) are excluded and listed.",
    "Images: every piece is drawn as in MD's 2D window and turned so that its draped rising direction points up; pieces "
    "lying nearly flat keep their packed UV orientation.",
    "One static drape state; no motion, no MD collision/skin-offset settings and no visual fit approval.",
]


class InputError(ValueError):
    pass


# ---------------------------------------------------------------- inputs and calibration

def load_patterns(path: Path) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    patterns = data.get("patterns") if isinstance(data, dict) else data
    if not isinstance(patterns, list) or not patterns:
        raise InputError("patterns JSON must be a nonempty list or an object with a 'patterns' list")
    names = set()
    for item in patterns:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"]:
            raise InputError("every pattern needs a nonempty 'name'")
        area = item.get("area_mm2")
        if isinstance(area, bool) or not isinstance(area, (int, float)) or not math.isfinite(area) or area <= 0:
            raise InputError(f"pattern {item['name']!r} needs a positive finite 'area_mm2'")
        if item["name"] in names:
            raise InputError(f"duplicate pattern name {item['name']!r}")
        names.add(item["name"])
    return patterns


def load_profile(path: Path | None) -> dict:
    if path is None:
        return {}
    profile = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(profile, dict):
        raise InputError("profile must be a JSON object of gate limits")
    unknown = set(profile) - set(GATES)
    if unknown:
        raise InputError(f"unknown profile gates {sorted(unknown)}; known: {sorted(GATES)}")
    for key, value in profile.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise InputError(f"profile gate {key} must be a finite number")
    return profile


def _signed_area2(p: np.ndarray) -> np.ndarray:
    """Signed area of 2D triangles (T, 3, 2)."""
    e1, e2 = p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]
    return 0.5 * (e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0])


def calibrate(mesh: ObjMesh, patterns: list[dict]) -> dict:
    """Per-pattern UV-to-mm scale s_p = sqrt(pattern area / UV area) and its consistency across patterns."""
    if mesh.tri_vt is None or not len(mesh.uvs):
        raise InputError("garment OBJ has no UV references; the pattern rest shape is read from the UV layout")
    rows, missing = {}, []
    for pattern in patterns:
        group = mesh.group_index(pattern["name"])
        tris = np.flatnonzero(mesh.tri_group == group) if group is not None else np.zeros(0, int)
        if not len(tris):
            missing.append(pattern["name"])
            continue
        uv_area = float(np.abs(_signed_area2(mesh.uvs[mesh.tri_vt[tris]])).sum())
        if uv_area <= 0:
            raise InputError(f"pattern {pattern['name']!r} has zero UV area")
        rows[pattern["name"]] = {"index": pattern.get("index"), "triangles": tris, "pattern_area_mm2": float(pattern["area_mm2"]),
                                 "uv_area": uv_area, "scale_mm_per_uv": math.sqrt(pattern["area_mm2"] / uv_area)}
    if not rows:
        raise InputError("no pattern name matches an OBJ group")
    median = float(np.median([r["scale_mm_per_uv"] for r in rows.values()]))
    for row in rows.values():
        row["deviation_pct"] = 100 * (row["scale_mm_per_uv"] / median - 1)
        row["flagged"] = abs(row["deviation_pct"]) > SCALE_FLAG_PCT
    return {"patterns": rows, "missing": missing, "median_scale": median}


# ---------------------------------------------------------------- strain

def principal_stretches(rest: np.ndarray, world: np.ndarray):
    """Singular values (lambda1 >= lambda2) of F = Ds Dm^-1 per triangle, plus rest and draped areas.

    rest: (T, 3, 2) mm, world: (T, 3, 3) mm. Mirrored rest triangles have det < 0; singular values ignore it."""
    e1, e2 = rest[:, 1] - rest[:, 0], rest[:, 2] - rest[:, 0]
    det = e1[:, 0] * e2[:, 1] - e2[:, 0] * e1[:, 1]
    rest_area = 0.5 * np.abs(det)
    valid = rest_area > 1e-9
    safe = np.where(valid, det, 1.0)
    d1, d2 = world[:, 1] - world[:, 0], world[:, 2] - world[:, 0]
    f1 = (d1 * e2[:, 1:2] - d2 * e1[:, 1:2]) / safe[:, None]
    f2 = (d2 * e1[:, 0:1] - d1 * e2[:, 0:1]) / safe[:, None]
    a, b, c = (f1 * f1).sum(1), (f1 * f2).sum(1), (f2 * f2).sum(1)
    root = np.sqrt(((a - c) / 2) ** 2 + b * b)
    lam1 = np.sqrt((a + c) / 2 + root)
    lam2 = np.sqrt(np.maximum((a + c) / 2 - root, 0.0))
    world_area = 0.5 * np.linalg.norm(np.cross(d1, d2), axis=1)
    return lam1, lam2, rest_area, world_area, valid


def weighted_quantile(values: np.ndarray, weights: np.ndarray, q: float) -> float:
    order = np.argsort(values)
    cumulative = np.cumsum(weights[order])
    return float(values[order][min(np.searchsorted(cumulative, q * cumulative[-1]), len(values) - 1)])


def strain_stats(s1: np.ndarray, s2: np.ndarray, rest_area: np.ndarray, world_area: np.ndarray) -> dict:
    total = rest_area.sum()
    stats = {"rest_area_mm2": _r(total), "draped_area_mm2": _r(world_area.sum()),
             "area_change_pct": _r(100 * (world_area.sum() / total - 1), 3),
             "stretch_mean_pct": _r((s1 * rest_area).sum() / total, 3),
             "stretch_p50_pct": _r(weighted_quantile(s1, rest_area, 0.5), 3),
             "stretch_p95_pct": _r(weighted_quantile(s1, rest_area, 0.95), 3),
             "stretch_max_pct": _r(s1.max(), 3),
             "compression_p5_pct": _r(weighted_quantile(s2, rest_area, 0.05), 3)}
    for level in STRETCH_LEVELS:
        stats[f"area_fraction_stretch_above_{level:g}pct"] = _r(rest_area[s1 > level].sum() / total, 5)
    stats["area_fraction_compressed_below_3pct"] = _r(rest_area[s2 < COMPRESSION_PCT].sum() / total, 5)
    return stats


def _r(value, digits=2):
    return None if value is None else round(float(value), digits)


def _point(p):
    return [round(float(c), 1) for c in p]


# ---------------------------------------------------------------- clusters (hotspots)

def _clusters(tri_v: np.ndarray, selected: np.ndarray) -> np.ndarray:
    """Cluster label per selected triangle; triangles sharing a vertex are connected."""
    picked = tri_v[selected]
    vertices, compact = np.unique(picked, return_inverse=True)
    compact = compact.reshape(-1, 3)
    pairs = np.concatenate([compact[:, [0, 1]], compact[:, [1, 2]]])
    return connected_labels(pairs, len(vertices))[compact[:, 0]]


def _vertex_clusters(tri_v: np.ndarray, selected_vertices: np.ndarray) -> np.ndarray:
    """Cluster label per vertex (-1 if unselected); edges of tri_v with both ends selected connect."""
    labels = np.full(len(selected_vertices), -1)
    edges = np.concatenate([tri_v[:, [0, 1]], tri_v[:, [1, 2]], tri_v[:, [2, 0]]])
    edges = edges[selected_vertices[edges].all(axis=1)]
    picked = np.flatnonzero(selected_vertices)
    if not len(picked):
        return labels
    lookup = np.full(len(selected_vertices), -1)
    lookup[picked] = np.arange(len(picked))
    labels[picked] = connected_labels(lookup[edges], len(picked))
    return labels


class Regions:
    """Body region lookup from avatar_measure; absent when no avatar or measurement failed."""

    def __init__(self, model: dict | None, reason: str | None = None):
        self.model, self.reason = model, reason

    def describe(self, points: np.ndarray) -> list[dict]:
        if self.model is None:
            return [{"region": None, "facing": None} for _ in points]
        names = avatar_measure.classify_points(points, self.model)
        sides = avatar_measure.facing(points, self.model)
        return [{"region": n, "facing": f} for n, f in zip(names, sides)]


def strain_hotspots(mesh: ObjMesh, analysis: dict, threshold: float, regions: Regions, limit: int):
    found = []
    for name, row in analysis.items():
        hot = row["s1"] > threshold
        if not hot.any():
            continue
        tris = row["triangles"][hot]
        _, group = np.unique(_clusters(mesh.tri_v, tris), return_inverse=True)
        rest, world, s1 = row["rest_area"][hot], row["world_area"][hot], row["s1"][hot]
        centres = mesh.vertices[mesh.tri_v[tris]].mean(axis=1)
        area = np.bincount(group, rest)
        peak = np.full(len(area), -np.inf)
        np.maximum.at(peak, group, s1)
        # Weighted by rest area: a cluster of triangles that drape to (near) zero area must not divide by zero.
        centroid = np.stack([np.bincount(group, centres[:, k] * rest) for k in range(3)], axis=1) / np.maximum(area, 1e-12)[:, None]
        mean = np.bincount(group, s1 * rest) / area
        count = np.bincount(group)
        found += [{"pattern": name, "area_mm2": float(area[g]), "triangles": int(count[g]), "max_strain_pct": float(peak[g]),
                   "mean_strain_pct": float(mean[g]), "centroid": centroid[g]} for g in range(len(area))]
    found.sort(key=lambda h: -h["area_mm2"])
    top = found[:limit]
    for hotspot, place in zip(top, regions.describe(np.array([h["centroid"] for h in top]).reshape(-1, 3))):
        hotspot.update(place)
        hotspot["centroid"] = _point(hotspot["centroid"])
        for key in ("area_mm2", "max_strain_pct", "mean_strain_pct"):
            hotspot[key] = _r(hotspot[key])
    return top, len(found)


# ---------------------------------------------------------------- clearance

def _grid_nearest(points: np.ndarray, verts: np.ndarray, cell: float, budget: int = 2_000_000):
    """Nearest vertex per point within the 27-cell block of a uniform grid; exact when distance <= cell."""
    origin = verts.min(axis=0) - cell
    vk = np.floor((verts - origin) / cell).astype(np.int64)
    dims = vk.max(axis=0) + 2
    key = (vk[:, 0] * dims[1] + vk[:, 1]) * dims[2] + vk[:, 2]
    order = np.argsort(key, kind="stable")
    sorted_key = key[order]
    offsets = np.array([(i, j, k) for i in (-1, 0, 1) for j in (-1, 0, 1) for k in (-1, 0, 1)])
    cells = np.floor((points - origin) / cell).astype(np.int64)[:, None, :] + offsets[None, :, :]
    inside = ((cells >= 0) & (cells < dims)).all(axis=2)
    ck = (cells[..., 0] * dims[1] + cells[..., 1]) * dims[2] + cells[..., 2]
    lo = np.searchsorted(sorted_key, ck, "left")
    counts = np.where(inside, np.searchsorted(sorted_key, ck, "right") - lo, 0)
    per_point = counts.sum(axis=1)
    best_d = np.full(len(points), np.inf)
    best_i = np.full(len(points), -1)
    # Split the points so no chunk expands to more than `budget` candidate pairs.
    cuts = np.searchsorted(np.cumsum(per_point), np.arange(budget, per_point.sum() + budget, budget), "right")
    for chunk in np.split(np.arange(len(points)), np.unique(np.clip(cuts, 1, len(points)))[:-1]):
        n = counts[chunk].ravel()
        if not n.sum():
            continue
        slot = np.repeat(np.arange(n.size), n)
        local = np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n)
        cand = order[lo[chunk].ravel()[slot] + local]
        row = slot // len(offsets)
        dist = np.linalg.norm(points[chunk][row] - verts[cand], axis=1)
        filled = per_point[chunk] > 0
        starts = (np.cumsum(per_point[chunk]) - per_point[chunk])[filled]
        minimum = np.minimum.reduceat(dist, starts)
        row_min = np.full(len(chunk), np.inf)
        row_min[filled] = minimum
        hit = np.flatnonzero(dist == row_min[row])
        rows, first = np.unique(row[hit], return_index=True)
        best_d[chunk[rows]] = row_min[rows]
        best_i[chunk[rows]] = cand[hit[first]]
    return best_i, best_d


def nearest_vertices(points: np.ndarray, verts: np.ndarray, cell: float) -> np.ndarray:
    """Exact nearest vertex: grid passes with doubling cells, brute force for anything still unresolved."""
    index = np.full(len(points), -1)
    todo = np.arange(len(points))
    extent = float(np.ptp(verts, axis=0).max())
    while len(todo) and cell <= extent:
        found, dist = _grid_nearest(points[todo], verts, cell)
        done = dist <= cell
        index[todo[done]] = found[done]
        todo = todo[~done]
        cell *= 2
    for chunk in np.array_split(todo, max(1, len(todo) // 256)) if len(todo) else []:
        index[chunk] = np.linalg.norm(points[chunk, None, :] - verts[None, :, :], axis=2).argmin(axis=1)
    return index


def _incidence(tris: np.ndarray, count: int):
    """CSR vertex -> incident triangles."""
    owner = tris.ravel()
    order = np.argsort(owner, kind="stable")
    starts = np.concatenate(([0], np.cumsum(np.bincount(owner, minlength=count))))
    return starts, (order // 3)


def _expand(starts, items, keys):
    counts = starts[keys + 1] - starts[keys]
    slot = np.repeat(np.arange(len(keys)), counts)
    local = np.arange(counts.sum()) - np.repeat(np.cumsum(counts) - counts, counts)
    return slot, items[starts[keys][slot] + local]


def closest_on_triangles(p, a, b, c):
    """Closest points (Ericson, Real-Time Collision Detection 5.1.5) and their Voronoi region:
    0/1/2 vertex a/b/c, 3 edge ab, 4 edge bc, 5 edge ca, 6 face interior."""
    dot = lambda u, v: (u * v).sum(axis=1)  # noqa: E731
    ab, ac = b - a, c - a
    d1, d2 = dot(ab, p - a), dot(ac, p - a)
    d3, d4 = dot(ab, p - b), dot(ac, p - b)
    d5, d6 = dot(ab, p - c), dot(ac, p - c)
    va, vb, vc = d3 * d6 - d5 * d4, d5 * d2 - d1 * d6, d1 * d4 - d3 * d2
    with np.errstate(divide="ignore", invalid="ignore"):
        total = va + vb + vc
        v, w = vb / total, vc / total
        point = a + ab * v[:, None] + ac * w[:, None]
        region = np.full(len(p), 6)
        cases = [  # applied in reverse priority so the earlier Ericson tests win
            (4, (va <= 0) & (d4 - d3 >= 0) & (d5 - d6 >= 0), lambda: b + (c - b) * ((d4 - d3) / ((d4 - d3) + (d5 - d6)))[:, None]),
            (5, (vb <= 0) & (d2 >= 0) & (d6 <= 0), lambda: a + ac * (d2 / (d2 - d6))[:, None]),
            (2, (d6 >= 0) & (d5 <= d6), lambda: c),
            (3, (vc <= 0) & (d1 >= 0) & (d3 <= 0), lambda: a + ab * (d1 / (d1 - d3))[:, None]),
            (1, (d3 >= 0) & (d4 <= d3), lambda: b),
            (0, (d1 <= 0) & (d2 <= 0), lambda: a),
        ]
        for code, mask, make in cases:
            point = np.where(mask[:, None], make(), point)
            region[mask] = code
    return point, region


class BodySurface:
    """Avatar body triangles with outward pseudo-normals (face, edge, angle-weighted vertex)."""

    def __init__(self, verts: np.ndarray, tris: np.ndarray):
        self.verts, self.tris = verts, tris
        a, b, c = (verts[tris[:, k]] for k in range(3))
        normal = np.cross(b - a, c - a)
        self.volume = float((a * np.cross(b, c)).sum() / 6)
        orientation = 1.0 if self.volume >= 0 else -1.0
        self.face = orientation * normal / np.maximum(np.linalg.norm(normal, axis=1), 1e-12)[:, None]
        self.vertex = np.zeros_like(verts)
        for k in range(3):
            u = verts[tris[:, (k + 1) % 3]] - verts[tris[:, k]]
            v = verts[tris[:, (k + 2) % 3]] - verts[tris[:, k]]
            cos = (u * v).sum(1) / np.maximum(np.linalg.norm(u, axis=1) * np.linalg.norm(v, axis=1), 1e-12)
            np.add.at(self.vertex, tris[:, k], self.face * np.arccos(np.clip(cos, -1, 1))[:, None])
        edges = np.stack([np.sort(tris[:, [k, (k + 1) % 3]], axis=1) for k in range(3)], axis=1)
        keys = edges[..., 0] * len(verts) + edges[..., 1]
        unique, inverse = np.unique(keys, return_inverse=True)
        self.edge_of = inverse.reshape(-1, 3)
        self.edge = np.zeros((len(unique), 3))
        np.add.at(self.edge, self.edge_of.ravel(), np.repeat(self.face, 3, axis=0))
        self.starts, self.incident = _incidence(tris, len(verts))
        self.cell = float(2 * np.median(np.linalg.norm(b - a, axis=1)))

    def signed_distance(self, points: np.ndarray) -> np.ndarray:
        nearest = nearest_vertices(points, self.verts, self.cell)
        # Candidate triangles: two-ring around each distinct nearest vertex.
        seeds = np.unique(nearest)
        slot, ring1 = _expand(self.starts, self.incident, seeds)
        ring_vertices = self.tris[ring1].ravel()
        slot2, ring2 = _expand(self.starts, self.incident, ring_vertices)
        owner = np.repeat(slot, 3)[slot2]
        pairs = np.unique(owner * len(self.tris) + ring2)
        owner, tri = pairs // len(self.tris), pairs % len(self.tris)
        csr = np.concatenate(([0], np.cumsum(np.bincount(owner, minlength=len(seeds)))))
        q_slot, q_tri = _expand(csr, tri, np.searchsorted(seeds, nearest))
        p = points[q_slot]
        t = self.tris[q_tri]
        closest, region = closest_on_triangles(p, self.verts[t[:, 0]], self.verts[t[:, 1]], self.verts[t[:, 2]])
        dist = np.linalg.norm(p - closest, axis=1)
        pick = np.lexsort((dist, q_slot))
        first = np.ones(len(pick), bool)
        first[1:] = q_slot[pick][1:] != q_slot[pick][:-1]
        best = pick[first]
        normal = self._pseudo_normal(q_tri[best], region[best])
        side = np.where(((p[best] - closest[best]) * normal).sum(axis=1) < 0, -1.0, 1.0)
        out = np.empty(len(points))
        out[q_slot[best]] = side * dist[best]
        return out

    def _pseudo_normal(self, tri: np.ndarray, region: np.ndarray) -> np.ndarray:
        normal = self.face[tri].copy()
        for k in range(3):
            at_vertex = region == k
            normal[at_vertex] = self.vertex[self.tris[tri[at_vertex], k]]
            on_edge = region == 3 + k
            normal[on_edge] = self.edge[self.edge_of[tri[on_edge], k]]
        return normal


def clearance_report(mesh: ObjMesh, calibration: dict, surface: BodySurface, regions: Regions, limit: int,
                     tight_mm: float = 3.0, loose_mm: float = 50.0):
    pattern_tris = np.concatenate([row["triangles"] for row in calibration["patterns"].values()])
    tri_v = mesh.tri_v[pattern_tris]
    used = np.unique(tri_v)
    distance = np.full(len(mesh.vertices), np.nan)
    distance[used] = surface.signed_distance(mesh.vertices[used])
    corners = mesh.vertices[tri_v]
    area3 = 0.5 * np.linalg.norm(np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]), axis=1)
    vertex_area = np.bincount(tri_v.ravel(), np.repeat(area3 / 3, 3), minlength=len(mesh.vertices))
    patterns = {}
    for name, row in calibration["patterns"].items():
        verts = np.unique(mesh.tri_v[row["triangles"]])
        patterns[name] = _clearance_stats(distance[verts], vertex_area[verts], tight_mm, loose_mm)
    every = _clearance_stats(distance[used], vertex_area[used], tight_mm, loose_mm)
    hotspots = []
    for kind, limit_mm in (("penetration", PENETRATION_MM), ("tight", tight_mm)):
        hotspots += _clearance_clusters(mesh, tri_v, distance, vertex_area, kind, limit_mm)
    hotspots.sort(key=lambda h: (h["kind"] != "penetration", -h["area_mm2"]))
    top = [h for h in hotspots if h["kind"] == "penetration"][:limit] + [h for h in hotspots if h["kind"] == "tight"][:limit]
    for hotspot, place in zip(top, regions.describe(np.array([h["centroid"] for h in top]).reshape(-1, 3))):
        hotspot.update(place)
        hotspot["centroid"] = _point(hotspot["centroid"])
    return {"available": True, "global": every, "patterns": patterns, "hotspots": top,
            "hotspot_clusters_total": {k: sum(h["kind"] == k for h in hotspots) for k in ("penetration", "tight")},
            "definitions": {"distance": "signed distance garment vertex -> avatar body surface (negative = inside)",
                            "weighting": "vertex area = one third of the incident draped triangle areas",
                            "tight": f"distance < {tight_mm:g} mm (includes penetration)", "loose": f"distance > {loose_mm:g} mm",
                            "penetration": f"distance < {PENETRATION_MM:g} mm"},
            "body_surface": {"triangles": int(len(surface.tris)), "signed_volume_l": _r(abs(surface.volume) / 1e6, 2),
                             "winding": "outward" if surface.volume >= 0 else "inward (normals flipped)",
                             "grid_cell_mm": _r(surface.cell, 2)}}, distance


def _clearance_stats(d: np.ndarray, area: np.ndarray, tight_mm: float, loose_mm: float) -> dict:
    total = area.sum()
    inside = d < PENETRATION_MM
    return {"vertices": int(len(d)), "min_mm": _r(d.min()), "p5_mm": _r(weighted_quantile(d, area, 0.05)),
            "p50_mm": _r(weighted_quantile(d, area, 0.5)),
            "tight_area_fraction": _r(area[d < tight_mm].sum() / total, 4), "loose_area_fraction": _r(area[d > loose_mm].sum() / total, 4),
            "penetration_vertices": int(inside.sum()), "penetration_area_mm2": _r(area[inside].sum())}


def _clearance_clusters(mesh, tri_v, distance, vertex_area, kind, limit_mm):
    selected = np.zeros(len(mesh.vertices), bool)
    used = np.unique(tri_v)
    selected[used] = distance[used] < limit_mm
    labels = _vertex_clusters(tri_v, selected)
    members = np.flatnonzero(labels >= 0)
    if not len(members):
        return []
    _, first, group = np.unique(labels[members], return_index=True, return_inverse=True)
    owner = np.full(len(mesh.vertices), -1)
    owner[mesh.tri_v.ravel()] = np.repeat(mesh.tri_group, 3)
    weight = vertex_area[members]
    area = np.bincount(group, weight)
    closest = np.full(len(area), np.inf)
    np.minimum.at(closest, group, distance[members])
    centroid = np.stack([np.bincount(group, mesh.vertices[members, k] * weight) for k in range(3)], axis=1) / np.maximum(area, 1e-12)[:, None]
    count = np.bincount(group)
    return [{"kind": kind, "pattern": mesh.group_names[owner[members[first[g]]]], "vertices": int(count[g]), "area_mm2": _r(area[g]),
             "min_distance_mm": _r(closest[g]), "centroid": centroid[g]} for g in range(len(area))]


# ---------------------------------------------------------------- heatmaps

STRAIN_STOPS = [(-10, (33, 84, 160)), (-3, (125, 175, 220)), (0, (238, 238, 232)), (3, (252, 214, 110)),
                (6, (240, 130, 50)), (10, (190, 25, 40)), (15, (110, 0, 25))]
CLEARANCE_STOPS = [(-10, (90, 0, 90)), (-1, (200, 30, 120)), (0, (230, 60, 50)), (3, (245, 150, 60)), (10, (250, 220, 110)),
                   (25, (130, 200, 120)), (50, (60, 150, 170)), (100, (40, 70, 160))]


def colormap(values: np.ndarray, stops) -> np.ndarray:
    xs = [s[0] for s in stops]
    return np.stack([np.interp(values, xs, [s[1][k] for s in stops]) for k in range(3)], axis=-1).astype(np.uint8)


def rasterize(px: np.ndarray, width: int, height: int):
    """Triangle index and barycentric weights per pixel centre for (T, 3, 2) pixel-space triangles."""
    tri_map = np.full((height, width), -1, np.int32)
    bary = np.zeros((height, width, 2), np.float32)
    x0 = np.clip(np.floor(px[..., 0].min(1)), 0, width - 1).astype(np.int64)
    x1 = np.clip(np.ceil(px[..., 0].max(1)), 0, width - 1).astype(np.int64)
    y0 = np.clip(np.floor(px[..., 1].min(1)), 0, height - 1).astype(np.int64)
    y1 = np.clip(np.ceil(px[..., 1].max(1)), 0, height - 1).astype(np.int64)
    w, h = x1 - x0 + 1, y1 - y0 + 1
    a, b, c = px[:, 0], px[:, 1], px[:, 2]
    denom = (b[:, 1] - c[:, 1]) * (a[:, 0] - c[:, 0]) + (c[:, 0] - b[:, 0]) * (a[:, 1] - c[:, 1])
    ok = np.flatnonzero(np.abs(denom) > 1e-12)
    budget = np.cumsum((w * h)[ok])
    for chunk in np.array_split(ok, max(1, int(budget[-1] // 3_000_000) + 1) if len(ok) else 1):
        if not len(chunk):
            continue
        n = w[chunk] * h[chunk]
        tri = np.repeat(chunk, n)
        local = np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n)
        x = x0[tri] + local % w[tri]
        y = y0[tri] + local // w[tri]
        sx, sy = x + 0.5 - c[tri, 0], y + 0.5 - c[tri, 1]
        l0 = ((b[tri, 1] - c[tri, 1]) * sx + (c[tri, 0] - b[tri, 0]) * sy) / denom[tri]
        l1 = ((c[tri, 1] - a[tri, 1]) * sx + (a[tri, 0] - c[tri, 0]) * sy) / denom[tri]
        inside = (l0 >= -1e-6) & (l1 >= -1e-6) & (l0 + l1 <= 1 + 1e-6)
        tri_map[y[inside], x[inside]] = tri[inside]
        bary[y[inside], x[inside]] = np.stack([l0[inside], l1[inside]], axis=1)
    return tri_map, bary


UPRIGHT_MIN_SLOPE = 0.2  # mm of world height per mm along the piece; flatter pieces keep their packed orientation


def upright_islands(mesh: ObjMesh, calibration: dict, names: list) -> list:
    """Per pattern its rest triangles in mm, drawn like MD's 2D window (UV v downward) and turned in-plane so that the
    direction in which the draped piece rises points up. MD's UV packing rotates islands freely (live: the jacket came
    out upright, the pencil skirt upside down), so the packed layout alone gives no consistent orientation."""
    islands = []
    for name in names:
        row = calibration["patterns"][name]
        tris = row["triangles"]
        points = (mesh.uvs[mesh.tri_vt[tris]] * row["scale_mm_per_uv"]).reshape(-1, 2)
        height = mesh.vertices[mesh.tri_v[tris]][..., 1].reshape(-1)
        (a, b, _), *_ = np.linalg.lstsq(np.column_stack([points, np.ones(len(points))]), height, rcond=None)
        turned = bool(math.hypot(a, b) >= UPRIGHT_MIN_SLOPE)
        if turned:
            angle = math.atan2(-1.0, 0.0) - math.atan2(b, a)  # image y grows downward: rising direction -> (0, -1)
            c, s_ = math.cos(angle), math.sin(angle)
            points = points @ np.array([[c, s_], [-s_, c]])
        points = points - points.min(0)
        islands.append({"name": name, "points": points.reshape(-1, 3, 2), "size": points.max(0), "turned": turned})
    return islands


def shelf_pack(islands: list, gap_ratio: float = 0.04):
    """Rows of islands, tallest first; returns per island its offset (mm) and the packed width and height (mm)."""
    total = sum(float(i["size"][0] * i["size"][1]) for i in islands)
    row_width = max(max(float(i["size"][0]) for i in islands), math.sqrt(total * 1.8))
    gap = gap_ratio * row_width
    x = y = row_height = width = 0.0
    for island in sorted(islands, key=lambda i: -float(i["size"][1])):
        if x > 0 and x + island["size"][0] > row_width:
            x, y, row_height = 0.0, y + row_height + gap, 0.0
        island["offset"] = np.array([x, y])
        x += float(island["size"][0]) + gap
        row_height = max(row_height, float(island["size"][1]))
        width = max(width, x - gap)
    return width, y + row_height


class Canvas:
    """Rest shapes of the analysed patterns, each upright (see upright_islands) and shelf-packed, scaled to the image,
    with header and legend strips."""
    HEADER, LEGEND, MARGIN = 70, 110, 30

    def __init__(self, mesh: ObjMesh, calibration: dict):
        self.names = list(calibration["patterns"])
        self.tris = np.concatenate([calibration["patterns"][n]["triangles"] for n in self.names])
        islands = upright_islands(mesh, calibration, self.names)
        width_mm, height_mm = shelf_pack(islands)
        scale = (IMAGE_WIDTH - 2 * self.MARGIN) / max(width_mm, 1e-9)
        # A single long, narrow piece would otherwise make a huge image (40 x 1500 mm: 1600 x 58000 px).
        scale = min(scale, (MAX_IMAGE_HEIGHT - 2 * self.MARGIN - self.HEADER - self.LEGEND) / max(height_mm, 1e-9))
        self.width = IMAGE_WIDTH
        self.height = int(math.ceil(height_mm * scale)) + 2 * self.MARGIN + self.HEADER + self.LEGEND
        px = np.concatenate([(i["points"] + i["offset"]) * scale for i in islands]) + [self.MARGIN, self.MARGIN + self.HEADER]
        self.tri_map, self.bary = rasterize(px, self.width, self.height)
        self.covered = self.tri_map >= 0
        self.pixel_tri = self.tri_map[self.covered]
        area = np.abs(_signed_area2(px))
        offsets = np.cumsum([0] + [len(calibration["patterns"][n]["triangles"]) for n in self.names])
        self.labels = []
        for name, start, stop in zip(self.names, offsets[:-1], offsets[1:]):
            centre = (px[start:stop].mean(axis=1) * area[start:stop, None]).sum(0) / max(area[start:stop].sum(), 1e-9)
            self.labels.append((name, centre))
        self.turned = {i["name"]: i["turned"] for i in islands}
        self.mm_per_px = 1.0 / scale

    def image(self, rgb: np.ndarray, title: str, subtitle: str, stops, ticks, unit: str) -> Image.Image:
        pixels = np.full((self.height, self.width, 3), 255, np.uint8)
        pixels[self.covered] = rgb
        image = Image.fromarray(pixels)
        draw = ImageDraw.Draw(image)
        draw.text((self.MARGIN, 14), title, fill=(20, 20, 20), font=_font(24))
        draw.text((self.MARGIN, 44), subtitle, fill=(70, 70, 70), font=_font(15))
        for name, (x, y) in self.labels:
            draw.text((x, y), name, fill=(15, 15, 15), font=_font(15), anchor="mm", stroke_width=3, stroke_fill=(255, 255, 255))
        self._legend(draw, stops, ticks, unit)
        return image

    def _legend(self, draw, stops, ticks, unit):
        left, right = self.MARGIN, self.width - self.MARGIN
        top = self.height - self.LEGEND + 30
        lo, hi = stops[0][0], stops[-1][0]
        values = lo + (hi - lo) * np.arange(right - left) / (right - left - 1)
        bar = colormap(values, stops)
        for k, color in enumerate(bar):
            draw.line([(left + k, top), (left + k, top + 26)], fill=tuple(int(c) for c in color))
        draw.rectangle([left, top, right - 1, top + 26], outline=(90, 90, 90))
        for value, label in ticks:
            x = left + (value - lo) / (hi - lo) * (right - left - 1)
            draw.line([(x, top + 26), (x, top + 34)], fill=(40, 40, 40), width=2)
            draw.text((x, top + 38), label, fill=(30, 30, 30), font=_font(14), anchor="ma")
        draw.text((left, top - 22), unit, fill=(30, 30, 30), font=_font(14))


_FONTS: dict = {}


def _font(size: int):
    if size not in _FONTS:
        _FONTS[size] = ImageFont.load_default(size=size)
    return _FONTS[size]


def render_strain(canvas: Canvas, dominant: np.ndarray, path: Path, subtitle: str):
    rgb = colormap(dominant[canvas.pixel_tri], STRAIN_STOPS)
    ticks = [(-10, "-10 %"), (-3, "-3 %"), (0, "0 %"), (3, "3 %"), (6, "6 %"), (10, "10 %"), (15, "15 %+")]
    canvas.image(rgb, "Strain map (dominant principal strain vs. 2D pattern)", subtitle, STRAIN_STOPS, ticks,
                 "stretch (major principal, warm) / compression (minor principal, blue); colour per triangle").save(path, compress_level=3)


def render_clearance(canvas: Canvas, mesh: ObjMesh, distance: np.ndarray, path: Path, subtitle: str):
    tri_v = mesh.tri_v[canvas.tris][canvas.pixel_tri]
    w = canvas.bary[canvas.covered]
    d = w[:, 0] * distance[tri_v[:, 0]] + w[:, 1] * distance[tri_v[:, 1]] + (1 - w[:, 0] - w[:, 1]) * distance[tri_v[:, 2]]
    ticks = [(-10, "-10"), (-1, "-1"), (3, "3"), (10, "10"), (25, "25"), (50, "50"), (100, "100+ mm")]
    canvas.image(colormap(d, CLEARANCE_STOPS), "Clearance map (signed distance garment -> body)", subtitle, CLEARANCE_STOPS, ticks,
                 "negative = inside the body (penetration); interpolated per vertex").save(path, compress_level=3)


# ---------------------------------------------------------------- report

def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while chunk := stream.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def evaluate_gates(profile: dict, report: dict) -> list[dict]:
    strain = report["strain"]
    clearance = report.get("clearance", {})
    actual = {
        "max_p95_strain_pct": max(p["stretch_p95_pct"] for p in strain["patterns"].values()),
        "max_strain_pct": strain["global"]["stretch_max_pct"],
        "max_scale_deviation_pct": report["calibration"]["max_abs_deviation_pct"],
        "max_penetration_area_mm2": clearance.get("global", {}).get("penetration_area_mm2"),
        "max_penetration_vertices": clearance.get("global", {}).get("penetration_vertices"),
        "min_clearance_mm": clearance.get("global", {}).get("min_mm"),
    }
    gates = []
    for key, limit in profile.items():
        value = actual[key]
        passed = value >= limit if key.startswith("min_") else value <= limit
        gates.append({"gate": key, "meaning": GATES[key], "limit": limit, "value": value, "passed": bool(passed)})
    return gates


def analyse(args) -> dict:
    timings, clock = {}, time.perf_counter()

    def lap(name):
        nonlocal clock
        now = time.perf_counter()
        timings[name] = round(now - clock, 3)
        clock = now

    started = clock
    patterns = load_patterns(args.patterns)
    profile = load_profile(args.profile)
    if args.avatar is None and AVATAR_GATES & set(profile):
        raise InputError(f"profile gates {sorted(AVATAR_GATES & set(profile))} need --avatar")
    garment = read_obj(args.garment)
    lap("load_garment_s")
    calibration = calibrate(garment, patterns)
    analysis = {}
    for name, row in calibration["patterns"].items():
        tris = row["triangles"]
        rest = garment.uvs[garment.tri_vt[tris]] * row["scale_mm_per_uv"]
        lam1, lam2, rest_area, world_area, valid = principal_stretches(rest, garment.vertices[garment.tri_v[tris]])
        analysis[name] = {"triangles": tris[valid], "s1": 100 * (lam1[valid] - 1), "s2": 100 * (lam2[valid] - 1),
                          "rest_area": rest_area[valid], "world_area": world_area[valid], "degenerate": int((~valid).sum())}
    lap("strain_s")
    regions, surface, avatar_info = Regions(None, "no --avatar given"), None, None
    if args.avatar is not None:
        avatar = read_obj(args.avatar)
        base = avatar_measure.body_mesh(avatar)
        surface = BodySurface(base[0], base[1])
        lap("load_avatar_s")
        try:
            body = avatar_measure.load_body(avatar, base)
            measured = avatar_measure.measure_body(body)
            regions = Regions(measured["region_model"])
            avatar_info = {"body_group": body.group, "frame": body.frame, "region_bands": measured["region_bands"],
                           "height": measured["height"], "chest_girth": measured["chest_girth"],
                           "waist_girth": measured["waist_girth"], "hip_girth": measured["hip_girth"]}
        except (avatar_measure.MeasureError, ValueError, IndexError, FloatingPointError) as error:
            # Body regions are optional: any failure to measure the avatar leaves them unavailable instead of failing the map.
            regions = Regions(None, f"avatar measurement failed: {error}")
            avatar_info = {"body_group": base[2], "region_error": str(error)}
        lap("avatar_measure_s")
    hotspots, cluster_count = strain_hotspots(garment, analysis, args.hotspot_threshold, regions, args.hotspots)
    lap("strain_hotspots_s")
    clearance, distance = ({"available": False, "reason": "no --avatar given"}, None)
    if surface is not None:
        clearance, distance = clearance_report(garment, calibration, surface, regions, args.hotspots, args.tight_mm, args.loose_mm)
        lap("clearance_s")
    report = _report(args, garment, calibration, analysis, hotspots, cluster_count, clearance, avatar_info, regions)
    canvas = Canvas(garment, calibration)
    lap("rasterize_s")
    images = {"strain": str(Path(f"{args.out_prefix}-strain.png"))}
    Path(images["strain"]).parent.mkdir(parents=True, exist_ok=True)
    dominant = np.zeros(len(garment.tri_v))
    for row in analysis.values():
        # Show whichever principal strain has the larger magnitude, keeping its sign.
        dominant[row["triangles"]] = np.where(row["s1"] >= -row["s2"], row["s1"], row["s2"])
    g = report["strain"]["global"]
    render_strain(canvas, dominant[canvas.tris], Path(images["strain"]),
                  f"{Path(args.garment).name}  |  p50 {g['stretch_p50_pct']} %  p95 {g['stretch_p95_pct']} %  max {g['stretch_max_pct']} %  |  "
                  f"layout {canvas.mm_per_px:.2f} mm/px")
    lap("render_strain_s")
    if distance is not None:
        images["clearance"] = str(Path(f"{args.out_prefix}-clearance.png"))
        c = clearance["global"]
        render_clearance(canvas, garment, distance, Path(images["clearance"]),
                         f"{Path(args.garment).name} on {Path(args.avatar).name}  |  min {c['min_mm']} mm  p5 {c['p5_mm']} mm  "
                         f"p50 {c['p50_mm']} mm  |  penetration {c['penetration_area_mm2']} mm2")
        lap("render_clearance_s")
    report["images"] = images
    report["gates"] = evaluate_gates(profile, report)
    report["passed"] = all(g["passed"] for g in report["gates"])
    timings["total_s"] = round(time.perf_counter() - started, 3)
    report["timings"] = timings
    return report


def _report(args, garment, calibration, analysis, hotspots, cluster_count, clearance, avatar_info, regions) -> dict:
    rows = calibration["patterns"]
    pattern_groups = set(rows)
    face_counts = garment.group_face_counts()
    per_pattern = {}
    for name, a in analysis.items():
        per_pattern[name] = {**strain_stats(a["s1"], a["s2"], a["rest_area"], a["world_area"]), "triangles": int(len(a["s1"])),
                             "degenerate_rest_triangles": a["degenerate"]}
    every = {k: np.concatenate([a[k] for a in analysis.values()]) for k in ("s1", "s2", "rest_area", "world_area")}
    deviations = [abs(r["deviation_pct"]) for r in rows.values()]
    return {
        "schema_version": SCHEMA_VERSION, "tool": "fit-map-v1", "units": "mm",
        "inputs": {"garment": {"path": str(Path(args.garment).resolve()), "sha256": _sha256(args.garment),
                               "vertices": int(len(garment.vertices)), "triangles": int(len(garment.tri_v))},
                   "avatar": ({"path": str(Path(args.avatar).resolve()), "sha256": _sha256(args.avatar)} if args.avatar else None),
                   "patterns": {"path": str(Path(args.patterns).resolve()), "count": len(rows) + len(calibration["missing"])}},
        "groups": {"analysed_patterns": list(rows), "missing_patterns": calibration["missing"],
                   "ignored_groups": [{"name": n, "triangles": c} for n, c in face_counts.items() if n not in pattern_groups and c]},
        "calibration": {
            "method": "s_p = sqrt(MD pattern area / summed UV triangle area of the group); rest 2D = UV * s_p (mm)",
            "median_scale_mm_per_uv": _r(calibration["median_scale"], 4),
            "max_abs_deviation_pct": _r(max(deviations), 4), "flag_threshold_pct": SCALE_FLAG_PCT,
            "flagged_patterns": [n for n, r in rows.items() if r["flagged"]],
            "patterns": {n: {"index": r["index"], "scale_mm_per_uv": _r(r["scale_mm_per_uv"], 4), "uv_area": _r(r["uv_area"], 6),
                             "pattern_area_mm2": _r(r["pattern_area_mm2"]), "deviation_pct": _r(r["deviation_pct"], 4)} for n, r in rows.items()}},
        "strain": {
            "definition": "lambda1 >= lambda2 = singular values of the deformation gradient rest 2D -> draped 3D per triangle; "
                          "stretch = (lambda1 - 1) * 100, compression = (lambda2 - 1) * 100; statistics weighted by rest area",
            "global": {**strain_stats(every["s1"], every["s2"], every["rest_area"], every["world_area"]), "triangles": int(len(every["s1"]))},
            "patterns": per_pattern, "hotspot_threshold_pct": args.hotspot_threshold, "hotspot_clusters_total": cluster_count,
            "hotspots": hotspots},
        "clearance": clearance,
        "avatar": avatar_info,
        "body_regions": {"available": regions.model is not None, "reason": regions.reason},
        "limits": LIMITS,
    }


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise InputError(f"usage: {message}")


def main(argv=None) -> int:
    parser = _Parser(description=__doc__.splitlines()[0])
    parser.add_argument("--garment", type=Path, required=True, help="draped garment OBJ (mm, one group per pattern, UVs)")
    parser.add_argument("--avatar", type=Path, help="avatar OBJ in the same frame (enables clearance and body regions)")
    parser.add_argument("--patterns", type=Path, required=True, help="pattern list [{index,name,area_mm2}] or {'patterns': [...]}")
    parser.add_argument("--out-prefix", required=True, help="absolute path prefix for <prefix>-strain.png / -clearance.png")
    parser.add_argument("--profile", type=Path, help="optional JSON gate limits")
    parser.add_argument("--hotspot-threshold", type=float, default=6.0, help="stretch percent that starts a hotspot (default 6)")
    parser.add_argument("--hotspots", type=int, default=10, help="hotspots listed per kind (default 10)")
    parser.add_argument("--tight-mm", type=float, default=3.0, help="clearance below this is tight (default 3)")
    parser.add_argument("--loose-mm", type=float, default=50.0, help="clearance above this is loose (default 50)")
    try:
        args = parser.parse_args(argv)
        if not Path(args.out_prefix).is_absolute():
            raise InputError("--out-prefix must be an absolute path")
        if not all(map(math.isfinite, (args.hotspot_threshold, args.tight_mm, args.loose_mm))) or args.hotspots < 1:
            raise InputError("--hotspot-threshold/--tight-mm/--loose-mm must be finite and --hotspots >= 1")
        report = analyse(args)
        text = json.dumps(report, indent=2, allow_nan=False)
    except (InputError, ValueError, OSError, json.JSONDecodeError) as error:
        print(json.dumps({"schema_version": SCHEMA_VERSION, "tool": "fit-map-v1", "passed": False, "error": str(error)}, indent=2))
        return 2
    except Exception as error:  # noqa: BLE001 - the caller needs one JSON object with exit 2, never a bare traceback
        print(json.dumps({"schema_version": SCHEMA_VERSION, "tool": "fit-map-v1", "passed": False,
                          "error": "%s: %s" % (type(error).__name__, error)}, indent=2))
        return 2
    print(text)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
