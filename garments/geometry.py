"""Pattern geometry helpers matching Marvelous Designer's own measurements.

MD measures a curved pattern line (corner -> spline points -> corner) like a natural cubic spline
through all its points with chord-length parameterisation; on live MD 2026.1.219 curves this model
reproduced native lengths within 0.003 %.
"""
from __future__ import annotations

import math

CORNER, SPLINE = "corner", "spline"


def _natural_second_derivatives(t, values):
    n = len(t)
    if n < 3:
        return [0.0] * n
    a, b, c, d = [0.0] * n, [1.0] * n, [0.0] * n, [0.0] * n
    for i in range(1, n - 1):
        h0, h1 = t[i] - t[i - 1], t[i + 1] - t[i]
        a[i], b[i], c[i] = h0, 2 * (h0 + h1), h1
        d[i] = 6 * ((values[i + 1] - values[i]) / h1 - (values[i] - values[i - 1]) / h0)
    # Thomas algorithm with natural ends (second derivative 0).
    for i in range(1, n):
        m = a[i] / b[i - 1]
        b[i] -= m * c[i - 1]
        d[i] -= m * d[i - 1]
    out = [0.0] * n
    out[-1] = d[-1] / b[-1]
    for i in range(n - 2, -1, -1):
        out[i] = (d[i] - c[i] * out[i + 1]) / b[i]
    out[0] = out[-1] = 0.0
    return out


def spline_points(points, samples_per_segment=64):
    """Sample the natural cubic spline through points (chord-length parameterisation)."""
    if len(points) < 3:
        return list(points)
    t = [0.0]
    for p, q in zip(points, points[1:]):
        t.append(t[-1] + max(math.dist(p, q), 1e-9))
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    mx, my = _natural_second_derivatives(t, xs), _natural_second_derivatives(t, ys)
    out = []
    for i in range(len(points) - 1):
        h = t[i + 1] - t[i]
        for k in range(samples_per_segment + (1 if i == len(points) - 2 else 0)):
            s = h * k / samples_per_segment
            a, b = (h - s) / h, s / h
            def value(v, m):
                return a * v[i] + b * v[i + 1] + ((a ** 3 - a) * m[i] + (b ** 3 - b) * m[i + 1]) * h * h / 6
            out.append((value(xs, mx), value(ys, my)))
    return out


def polyline_length(points):
    return sum(math.dist(p, q) for p, q in zip(points, points[1:]))


def line_length(points):
    """Length of one MD pattern line given its points (first/last corners, inner points splines)."""
    return polyline_length(points) if len(points) == 2 else polyline_length(spline_points(points))


def outline_lines(outline):
    """Split an outline [(x, y, kind)] into MD lines: corner to corner, closing back to the start."""
    corners = [i for i, p in enumerate(outline) if p[2] == CORNER]
    if not corners or corners[0] != 0:
        raise ValueError("the first outline point must be a corner")
    lines = []
    for n, start in enumerate(corners):
        end = corners[(n + 1) % len(corners)]
        idx = list(range(start, end + 1)) if end > start else list(range(start, len(outline))) + [0]
        pts = [(outline[i][0], outline[i][1]) for i in idx]
        lines.append({"index": n, "start": start, "end": end % len(outline), "points": pts, "length": line_length(pts),
                      "curved": len(pts) > 2})
    return lines


def signed_area(outline):
    pts = [(p[0], p[1]) for p in outline]
    return sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1] for i in range(len(pts))) / 2


def _segments_cross(p1, p2, p3, p4):
    def orient(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    d1, d2, d3, d4 = orient(p3, p4, p1), orient(p3, p4, p2), orient(p1, p2, p3), orient(p1, p2, p4)
    return d1 * d2 < 0 and d3 * d4 < 0


def self_intersects(outline, samples=16):
    """True when the sampled outline (curves included) crosses itself."""
    poly = []
    for line in outline_lines(outline):
        pts = spline_points(line["points"], samples) if line["curved"] else line["points"]
        poly.extend(pts[:-1])
    n = len(poly)
    for i in range(n):
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            if _segments_cross(poly[i], poly[(i + 1) % n], poly[j], poly[(j + 1) % n]):
                return True
    return False


def to_md_outline(outline, dx=0.0, dy=0.0):
    return [{"x": round(x + dx, 3), "y": round(y + dy, 3), "kind": kind} for x, y, kind in outline]
