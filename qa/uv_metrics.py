"""UV layout and tessellation metrics for game-asset review (pure Python, bounded).

Inputs come from qa/quality.py's OBJ parser: vertex positions, UV coordinates and faces as
(group, [(v, vt, vn), ...]). Polygons are fan-triangulated. Metrics:

- uv_overlap: UV-space rasterisation per integer UV tile (UDIM-aware); a pixel centre covered by
  two or more triangles is overlapping (folded or stacked UV islands).
- uv_flipped_faces: triangles whose UV winding disagrees with the majority winding of their
  UV island (mirrored UVs break normal maps).
- uv_islands / uv_utilization: islands = faces connected through shared UV indices;
  utilization = summed UV area per occupied tile.
- texel_density: sqrt(UV area / 3D area) per triangle (UV units per model unit); per group
  medians and the spread (max/min) between groups — consistent density across pieces is a
  studio requirement.
- sliver_triangles: minimum interior angle below 5 degrees in 3D, judged on cloth groups; trim
  meshes (MD library buttons, zipper parts, thread geometry) are counted separately (trim_*), since
  their fan-triangulated rigid geometry is replaced by game-ready trims, not re-tessellated.
"""
from __future__ import annotations

import math
from collections import defaultdict
from statistics import median

DEFAULT_RESOLUTION = 512
# Trim geometry MD exports with stacked, tiling UVs (one thread/teeth texture repeated per segment).
TRIM_GROUP_PREFIXES = ("Topstitch", "Button", "Buttonhole", "Zipper", "Trim")
SLIVER_DEG = 5.0
# Pixel sample points slightly off-centre (different x/y offsets) so a shared triangle edge never
# passes exactly through a sample and gets counted by both neighbours.
SAMPLE_X, SAMPLE_Y = 0.5 + 1.37e-5, 0.5 + 2.91e-5


def _tri_area3(a, b, c):
    ab = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
    ac = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
    cx = ab[1] * ac[2] - ab[2] * ac[1]
    cy = ab[2] * ac[0] - ab[0] * ac[2]
    cz = ab[0] * ac[1] - ab[1] * ac[0]
    return 0.5 * math.sqrt(cx * cx + cy * cy + cz * cz)


def _signed_area2(a, b, c):
    return 0.5 * ((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1]))


def _min_angle_deg(a, b, c):
    def angle(p, q, r):
        u = (q[0] - p[0], q[1] - p[1], q[2] - p[2])
        v = (r[0] - p[0], r[1] - p[1], r[2] - p[2])
        nu = math.sqrt(u[0] ** 2 + u[1] ** 2 + u[2] ** 2)
        nv = math.sqrt(v[0] ** 2 + v[1] ** 2 + v[2] ** 2)
        if nu == 0 or nv == 0:
            return 0.0
        cos = max(-1.0, min(1.0, (u[0] * v[0] + u[1] * v[1] + u[2] * v[2]) / (nu * nv)))
        return math.degrees(math.acos(cos))
    return min(angle(a, b, c), angle(b, c, a), angle(c, a, b))


def _islands(triangles, uv_count):
    parent = list(range(uv_count))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for tri in triangles:
        t = tri["uv"]
        for a, b in ((t[0], t[1]), (t[1], t[2])):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra
    return [find(tri["uv"][0]) for tri in triangles]


def _rasterize(triangles, uvs, resolution, budget):
    """Count pixel centres covered more than once, per UV tile. Returns (covered, overlapped, tiles, truncated)."""
    tiles = {}
    tests = 0
    for tri in triangles:
        a, b, c = (uvs[i] for i in tri["uv"])
        area = _signed_area2(a, b, c)
        if area == 0:
            continue
        tile = (math.floor(min(a[0], b[0], c[0])), math.floor(min(a[1], b[1], c[1])))
        grid = tiles.get(tile)
        if grid is None:
            grid = tiles[tile] = bytearray(resolution * resolution)
        ox, oy = tile
        xs = [(p[0] - ox) * resolution for p in (a, b, c)]
        ys = [(p[1] - oy) * resolution for p in (a, b, c)]
        x0, x1 = max(0, math.floor(min(xs))), min(resolution - 1, math.ceil(max(xs)))
        y0, y1 = max(0, math.floor(min(ys))), min(resolution - 1, math.ceil(max(ys)))
        (ax, bx, cx), (ay, by, cy) = xs, ys
        denom = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
        if denom == 0:
            continue
        for py in range(y0, y1 + 1):
            fy = py + SAMPLE_Y
            for px in range(x0, x1 + 1):
                fx = px + SAMPLE_X
                tests += 1
                w1 = ((by - cy) * (fx - cx) + (cx - bx) * (fy - cy)) / denom
                w2 = ((cy - ay) * (fx - cx) + (ax - cx) * (fy - cy)) / denom
                if w1 < 0 or w2 < 0 or w1 + w2 > 1:
                    continue
                cell = py * resolution + px
                if grid[cell] < 255:
                    grid[cell] += 1
        if tests > budget:
            return None
    covered = sum(sum(1 for value in grid if value) for grid in tiles.values())
    overlapped = sum(sum(1 for value in grid if value > 1) for grid in tiles.values())
    return covered, overlapped, sorted(tiles)


def _material_quality(triangles, uv2, vertices, resolution, raster_budget):
    island_of = _islands(triangles, len(uv2))
    winding = defaultdict(lambda: [0, 0])
    densities, by_group = [], defaultdict(list)
    zero_uv = 0
    tile_area = defaultdict(float)
    for tri, island in zip(triangles, island_of):
        a, b, c = (vertices[i] for i in tri["v"])
        ua, ub, uc = (uv2[i] for i in tri["uv"])
        area3 = _tri_area3(a, b, c)
        signed = _signed_area2(ua, ub, uc)
        tri["sign"] = 1 if signed > 0 else -1 if signed < 0 else 0
        winding[island][0 if signed > 0 else 1] += signed != 0
        tile_area[(math.floor(min(ua[0], ub[0], uc[0])), math.floor(min(ua[1], ub[1], uc[1])))] += abs(signed)
        if signed == 0:
            zero_uv += 1
        elif area3 > 1e-12:
            density = math.sqrt(abs(signed) / area3)
            densities.append(density)
            by_group[tri["group"]].append(density)
    flipped = 0
    for tri, island in zip(triangles, island_of):
        positive, negative = winding[island]
        flipped += tri["sign"] == (-1 if positive >= negative else 1)
    result = {"uv_triangles": len(triangles), "uv_islands": len(set(island_of)), "uv_flipped_faces": flipped,
              "uv_zero_area_triangles": zero_uv, "uv_tiles": sorted([list(tile) for tile in tile_area]),
              "uv_utilization_per_tile": {"%d,%d" % tile: round(area, 4) for tile, area in sorted(tile_area.items())}}
    if densities:
        global_median = median(densities)
        group_medians = {group or "(default)": median(values) for group, values in by_group.items() if values}
        values = list(group_medians.values())
        outliers = sum(1 for d in densities if d < 0.5 * global_median or d > 2 * global_median)
        result["texel_density"] = {"median": global_median, "faces_outside_0.5x_2x_of_median": outliers,
                                   "outlier_ratio": outliers / len(densities), "group_medians": group_medians,
                                   "group_spread_max_over_min": (max(values) / min(values)) if min(values) > 0 else None}
    raster = _rasterize(triangles, uv2, resolution, raster_budget)
    if raster is None:
        result["uv_overlap"] = {"available": False, "reason": "raster budget exceeded; lower uv_raster_resolution"}
    else:
        covered, overlapped, _ = raster
        result["uv_overlap"] = {"available": True, "resolution": resolution, "covered_pixels": covered,
                                "overlapping_pixels": overlapped, "overlap_ratio": (overlapped / covered) if covered else 0.0}
    return result


def uv_quality(vertices, uvs, faces, resolution=DEFAULT_RESOLUTION, raster_budget=12_000_000, trim_prefixes=TRIM_GROUP_PREFIXES):
    """faces: iterable of (group, material, corners) with corners (v, vt, vn).

    UV overlap, mirroring, utilisation and texel density are evaluated per material (texture set):
    pieces sharing a material share a texture, so their UVs must not overlap and their densities
    should match; different materials (e.g. tiling topstitch thread) are independent."""
    by_material = defaultdict(list)
    sliver = zero3d = trim_sliver = trim_total = 0
    for group, material, corners in faces:
        if any(corner[1] is None for corner in corners):
            continue
        trim = (group or "").startswith(tuple(trim_prefixes))
        for i in range(1, len(corners) - 1):
            picked = (corners[0], corners[i], corners[i + 1])
            tri = {"group": group, "v": [c[0] for c in picked], "uv": [c[1] for c in picked]}
            a, b, c = (vertices[j] for j in tri["v"])
            trim_total += trim
            if _tri_area3(a, b, c) <= 1e-12:
                zero3d += 1
            elif _min_angle_deg(a, b, c) < SLIVER_DEG:
                if trim:
                    trim_sliver += 1
                else:
                    sliver += 1
            by_material[material or "(none)"].append(tri)
    if not by_material:
        return {"available": False, "reason": "no faces with UV references"}
    uv2 = [(uv[0], uv[1] if len(uv) > 1 else 0.0) for uv in uvs]
    materials = {}
    for name, tris in sorted(by_material.items()):
        quality = _material_quality(tris, uv2, vertices, resolution, raster_budget)
        groups = sorted({tri["group"] or "(default)" for tri in tris})
        quality["groups"] = groups[:50]
        # Stacked tiling UVs are intended for trim geometry; their overlap is reported, not judged.
        quality["stacked_trim_material"] = all(group.startswith(tuple(trim_prefixes)) for group in groups)
        materials[name] = quality
    total = sum(m["uv_triangles"] for m in materials.values())
    overlaps = [m["uv_overlap"]["overlap_ratio"] for m in materials.values()
                if m["uv_overlap"].get("available") and not m["stacked_trim_material"]]
    spreads = [m["texel_density"]["group_spread_max_over_min"] for m in materials.values()
               if m.get("texel_density", {}).get("group_spread_max_over_min") is not None]
    return {
        "available": True, "scope": "per material (texture set); worst case summarised",
        "uv_triangles": total, "sliver_triangles": sliver, "sliver_ratio": sliver / (total - trim_total) if total > trim_total else 0.0,
        "sliver_scope": "cloth groups (trim groups counted in trim_sliver_*)", "trim_triangles": trim_total,
        "trim_sliver_triangles": trim_sliver, "trim_sliver_ratio": trim_sliver / trim_total if trim_total else 0.0,
        "sliver_threshold_deg": SLIVER_DEG, "zero_area_3d_triangles": zero3d,
        "uv_flipped_faces": sum(m["uv_flipped_faces"] for m in materials.values()),
        "max_uv_overlap_ratio": max(overlaps) if overlaps else None,
        "overlap_unmeasured_materials": sorted(n for n, m in materials.items() if not m["uv_overlap"].get("available") and not m["stacked_trim_material"]),
        "stacked_trim_materials": sorted(n for n, m in materials.items() if m["stacked_trim_material"]),
        "max_texel_density_group_spread": max(spreads) if spreads else None,
        "max_texel_density_outlier_ratio": max((m["texel_density"]["outlier_ratio"] for m in materials.values() if "texel_density" in m), default=None),
        "min_best_tile_utilization": min((max(m["uv_utilization_per_tile"].values()) for m in materials.values() if not m["stacked_trim_material"]), default=None),
        "materials": materials,
    }
