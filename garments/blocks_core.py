"""Piece model, measures and validity checks shared by the parametric pattern blocks (garments/blocks.py).

A piece is a cyclic list of named edges. Edge k starts at a named corner, runs through optional spline
points and ends at the start corner of edge k+1. That is MD's own line model (a sewable line runs from
corner k to corner k+1 and absorbs the spline points), so the native line index of a named line is its
position in the edge list and survives mirroring and re-ordering.

Frame: millimetres, MD's 2D pattern frame with y up (live-verified on the four-gore skirt and T-shirt
recipes: necklines and waists at large y, hems at small y). Every drafted piece is counter-clockwise in
that frame, i.e. drawn as seen from its outside (face) side, like the live T-shirt and jacket pieces.
"""
from __future__ import annotations

import math

from garments.geometry import CORNER, SPLINE, line_length, spline_points

COORD_LIMIT = 10000.0          # pattern.create schema bound for x and y
MAX_OUTLINE_POINTS = 256       # pattern.create schema bound
MIN_CORNER_ANGLE_DEG = 5.0     # dispatcher OUTLINE_MIN_ANGLE_DEG: sharper corners risk MD's blocking meshing dialog
SAMPLES_CHECK = 16             # spline samples per point interval for self-intersection / angle checks
SAMPLES_MEASURE = 64           # for areas and girths (64 reproduces MD's native areas within 0.011 %)


class DraftError(ValueError):
    """Measurements or options that cannot produce a valid block; the message says why."""


class MissingMeasurementsError(DraftError):
    def __init__(self, garment, missing):
        self.garment, self.missing = garment, list(missing)
        super().__init__("%s needs measurements that are missing or null: %s" % (garment, ", ".join(self.missing)))


class Edge:
    __slots__ = ("name", "start", "xy", "via")

    def __init__(self, name, start, xy, via=()):
        self.name, self.start = name, start
        self.xy = (float(xy[0]), float(xy[1]))
        self.via = [(float(x), float(y)) for x, y in via]


def _map_level(level, fx, fy):
    kind = level["kind"]
    if kind == "horizontal":
        return {"kind": kind, "y": fy(level["y"])}
    if kind == "arc":
        return {"kind": kind, "center": [fx(level["center"][0]), fy(level["center"][1])], "radius": level["radius"]}
    return dict(level)


class Piece:
    """One pattern piece: ordered named edges plus girth levels and drafting dimensions (piece frame)."""

    def __init__(self, key, name, edges, levels=None, dims=None):
        self.key, self.name, self.edges = key, name, list(edges)
        self.levels = dict(levels or {})
        self.dims = dict(dims or {})
        lines = [e.name for e in self.edges]
        corners = [e.start for e in self.edges]
        if len(set(lines)) != len(lines) or len(set(corners)) != len(corners):
            raise DraftError("%s: line and corner names must be unique" % name)
        self._index = {n: i for i, n in enumerate(lines)}

    # --- topology ---------------------------------------------------------------------------
    @property
    def outline(self):
        out = []
        for e in self.edges:
            out.append((e.xy[0], e.xy[1], CORNER))
            out.extend((x, y, SPLINE) for x, y in e.via)
        return out

    def line_names(self):
        return [e.name for e in self.edges]

    def line_index(self, name):
        if name not in self._index:
            raise DraftError("%s has no line %r" % (self.name, name))
        return self._index[name]

    def _edge_pair(self, name):
        i = self.line_index(name)
        return self.edges[i], self.edges[(i + 1) % len(self.edges)]

    def line_points(self, name):
        e, nxt = self._edge_pair(name)
        return [e.xy, *e.via, nxt.xy]

    def line_ends(self, name):
        e, nxt = self._edge_pair(name)
        return e.start, nxt.start

    def line_length(self, name):
        return line_length(self.line_points(name))

    def corner(self, name):
        for e in self.edges:
            if e.start == name:
                return e.xy
        raise DraftError("%s has no corner %r" % (self.name, name))

    # --- transforms (all keep the piece counter-clockwise) ------------------------------------
    def rotated(self, first_line):
        i = self.line_index(first_line)
        return Piece(self.key, self.name, self.edges[i:] + self.edges[:i], self.levels, self.dims)

    def mirrored(self, key, name, axis_x=0.0, first_line=None):
        """Mirror across x = axis_x and reverse the point order, so the copy stays counter-clockwise."""
        def m(p):
            return (2 * axis_x - p[0], p[1])
        n = len(self.edges)
        edges = []
        for k in reversed(range(n)):
            e, nxt = self.edges[k], self.edges[(k + 1) % n]
            edges.append(Edge(e.name, nxt.start, m(nxt.xy), [m(p) for p in reversed(e.via)]))
        levels = {k: _map_level(v, lambda x: 2 * axis_x - x, lambda y: y) for k, v in self.levels.items()}
        piece = Piece(key, name, edges, levels, self.dims)
        return piece.rotated(first_line or self.edges[0].name)

    def translated(self, dx, dy):
        edges = [Edge(e.name, e.start, (e.xy[0] + dx, e.xy[1] + dy), [(x + dx, y + dy) for x, y in e.via]) for e in self.edges]
        levels = {k: _map_level(v, lambda x: x + dx, lambda y: y + dy) for k, v in self.levels.items()}
        return Piece(self.key, self.name, edges, levels, self.dims)

    def rounded(self, digits=3):
        """Coordinates exactly as sent to MD; every check runs on this geometry."""
        def r(p):
            return (round(p[0], digits) + 0.0, round(p[1], digits) + 0.0)
        edges = [Edge(e.name, e.start, r(e.xy), [r(p) for p in e.via]) for e in self.edges]
        return Piece(self.key, self.name, edges, self.levels, self.dims)

    # --- geometry ------------------------------------------------------------------------------
    def sampled(self, samples=SAMPLES_MEASURE):
        """Closed polygon along MD's curves (natural cubic splines per line); corners kept exactly."""
        poly, corner_at = [], []
        for e in self.edges:
            pts = self.line_points(e.name)
            corner_at.append(len(poly))
            dense = spline_points(pts, samples) if len(pts) > 2 else pts
            poly.extend(dense[:-1])
        return poly, corner_at

    def area(self):
        return abs(signed_area(self.sampled()[0]))

    def bbox(self):
        poly = self.sampled(SAMPLES_CHECK)[0]
        xs, ys = [p[0] for p in poly], [p[1] for p in poly]
        return min(xs), min(ys), max(xs), max(ys)

    def girth(self, level_name):
        level = self.levels[level_name]
        if level["kind"] == "edges":
            return sum(self.line_length(n) for n in level["lines"])
        poly = self.sampled()[0]
        if level["kind"] == "horizontal":
            return width_at(poly, level["y"])
        return arc_inside(poly, level["center"], level["radius"])


def signed_area(poly):
    n = len(poly)
    return sum(poly[i][0] * poly[(i + 1) % n][1] - poly[(i + 1) % n][0] * poly[i][1] for i in range(n)) / 2


def width_at(poly, y):
    """Total length of the horizontal line y inside the polygon (half-open crossing rule)."""
    xs = []
    n = len(poly)
    for i in range(n):
        (x0, y0), (x1, y1) = poly[i], poly[(i + 1) % n]
        if (y0 > y) != (y1 > y):
            xs.append(x0 + (y - y0) * (x1 - x0) / (y1 - y0))
    xs.sort()
    if len(xs) % 2:
        raise DraftError("horizontal measure at y=%.3f crosses the outline an odd number of times" % y)
    return sum(xs[i + 1] - xs[i] for i in range(0, len(xs), 2))


def point_in_polygon(p, poly):
    inside = False
    n = len(poly)
    for i in range(n):
        a, b = poly[i], poly[(i + 1) % n]
        if (a[1] > p[1]) != (b[1] > p[1]) and p[0] < (b[0] - a[0]) * (p[1] - a[1]) / (b[1] - a[1]) + a[0]:
            inside = not inside
    return inside


def arc_inside(poly, center, radius):
    """Length of the circle (center, radius) inside the polygon: used for cone-shaped (flared) pieces."""
    cx, cy = center
    angles = []
    n = len(poly)
    for i in range(n):
        (px, py), (qx, qy) = poly[i], poly[(i + 1) % n]
        dx, dy, fx, fy = qx - px, qy - py, px - cx, py - cy
        a, b, c = dx * dx + dy * dy, 2 * (dx * fx + dy * fy), fx * fx + fy * fy - radius * radius
        disc = b * b - 4 * a * c
        if a == 0 or disc < 0:
            continue
        root = math.sqrt(disc)
        for t in ((-b - root) / (2 * a), (-b + root) / (2 * a)):
            if 0 <= t < 1:
                angles.append(math.atan2(fy + t * dy, fx + t * dx) % (2 * math.pi))
    if not angles:
        return 0.0
    angles.sort()
    total = 0.0
    for i, a0 in enumerate(angles):
        a1 = angles[(i + 1) % len(angles)] + (2 * math.pi if i == len(angles) - 1 else 0.0)
        mid = (a0 + a1) / 2
        if a1 > a0 and point_in_polygon((cx + radius * math.cos(mid), cy + radius * math.sin(mid)), poly):
            total += radius * (a1 - a0)
    return total


def _orient(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _touch(a, b, c, d):
    """Segments ab and cd cross or touch (the dispatcher's pattern.create rule)."""
    v = (_orient(a, b, c), _orient(a, b, d), _orient(c, d, a), _orient(c, d, b))
    if v[0] * v[1] < 0 and v[2] * v[3] < 0:
        return True
    for value, p, u, w in ((v[0], c, a, b), (v[1], d, a, b), (v[2], a, c, d), (v[3], b, c, d)):
        if abs(value) < 1e-8 and min(u[0], w[0]) <= p[0] <= max(u[0], w[0]) and min(u[1], w[1]) <= p[1] <= max(u[1], w[1]):
            return True
    return False


def polygon_crossings(poly, limit=5):
    """Index pairs of non-adjacent touching segments; x-sorted sweep keeps dense curves fast."""
    n = len(poly)
    segs = sorted(range(n), key=lambda i: min(poly[i][0], poly[(i + 1) % n][0]))
    found = []
    for k, i in enumerate(segs):
        a, b = poly[i], poly[(i + 1) % n]
        hi = max(a[0], b[0])
        for j in segs[k + 1:]:
            c, d = poly[j], poly[(j + 1) % n]
            if min(c[0], d[0]) > hi:
                break
            if abs(i - j) == 1 or abs(i - j) == n - 1:
                continue
            if max(min(a[1], b[1]), min(c[1], d[1])) <= min(max(a[1], b[1]), max(c[1], d[1])) and _touch(a, b, c, d):
                found.append((min(i, j), max(i, j)))
                if len(found) >= limit:
                    return found
    return found


def corner_angle(prev, point, nxt):
    a = (prev[0] - point[0], prev[1] - point[1])
    b = (nxt[0] - point[0], nxt[1] - point[1])
    la, lb = math.hypot(*a), math.hypot(*b)
    if la == 0 or lb == 0:
        return 0.0
    return math.degrees(math.acos(max(-1.0, min(1.0, (a[0] * b[0] + a[1] * b[1]) / (la * lb)))))


def outline_report(piece):
    """Validity of one piece as pattern.create receives it (control polygon) and as MD draws it (splines)."""
    outline = piece.outline
    pts = [(x, y) for x, y, _ in outline]
    n = len(pts)
    problems = []
    if not 3 <= n <= MAX_OUTLINE_POINTS:
        problems.append("outline has %d points (allowed 3..%d)" % (n, MAX_OUTLINE_POINTS))
    if outline[0][2] != CORNER:
        problems.append("the first point must be a corner")
    if any(abs(c) > COORD_LIMIT for p in pts for c in p):
        problems.append("a coordinate exceeds +-%d mm" % COORD_LIMIT)
    if len(set(pts)) != n:
        problems.append("outline points must be distinct (no repeated closing point)")
    if abs(signed_area(pts)) < 1:
        problems.append("degenerate outline area")
    for i in range(n):
        a, b, c = pts[i], pts[(i + 1) % n], pts[(i + 2) % n]
        if math.dist(a, b) < 0.1:
            problems.append("edge %d is shorter than 0.1 mm" % i)
        if abs(_orient(a, b, c)) < 1e-8 and (b[0] - a[0]) * (c[0] - b[0]) + (b[1] - a[1]) * (c[1] - b[1]) < 0:
            problems.append("edges %d and %d fold back" % (i, (i + 1) % n))
    control = polygon_crossings(pts)
    if control:
        problems.append("control polygon crosses or touches itself at edges %s" % control)
    poly, corner_at = piece.sampled(SAMPLES_CHECK)
    curves = polygon_crossings(poly)
    if curves:
        problems.append("spline outline crosses or touches itself (sample segments %s)" % curves)
    angles = [corner_angle(poly[i - 1], poly[i], poly[(i + 1) % len(poly)]) for i in corner_at]
    min_angle = min(angles)
    if min_angle < MIN_CORNER_ANGLE_DEG:
        problems.append("corner %s is a %.2f degree spike (minimum %.1f)" % (piece.edges[angles.index(min_angle)].start, min_angle, MIN_CORNER_ANGLE_DEG))
    area = signed_area(poly)
    if area <= 0:
        problems.append("outline is not counter-clockwise (drafted pieces are drawn from their face side)")
    return {"status": "pass" if not problems else "fail", "points": n, "lines": len(piece.edges),
            "orientation": "ccw" if area > 0 else "cw", "min_corner_angle_deg": round(min_angle, 2), "problems": problems}


# --- seam directions -------------------------------------------------------------------------------
DIRECTION_RULE = ("AddSeamlinePairGroup joins the traversal start of line A to the traversal start of line B; "
                  "direction false traverses a line from its end corner to its start corner. Two pieces with the "
                  "same orientation (both counter-clockwise, i.e. both drawn from their face side) sewn edge to edge "
                  "run along the shared seam in opposite directions, like neighbouring faces of a consistently "
                  "oriented surface, so exactly one line is reversed: (true, false). Pieces of opposite orientation "
                  "(a mirrored copy that kept its point order) need (true, true). Darts and self seams follow the "
                  "same rule with A = B.")


def rule_directions(orientation_a, orientation_b):
    """Directions the orientation rule predicts (direction_a fixed to true)."""
    return True, orientation_a != orientation_b


def matched_directions(piece_a, line_a, piece_b, line_b, match):
    """Directions from the declared corner correspondence (which corner of A meets which corner of B)."""
    sa, ea = piece_a.line_ends(line_a)
    sb, eb = piece_b.line_ends(line_b)
    if match.get(sa) == sb and match.get(ea) == eb:
        return True, True
    if match.get(sa) == eb and match.get(ea) == sb:
        return True, False
    raise DraftError("seam %s.%s / %s.%s: corner correspondence %s does not join the line ends (%s-%s / %s-%s)"
                     % (piece_a.name, line_a, piece_b.name, line_b, match, sa, ea, sb, eb))


# --- small vector helpers used by the drafts --------------------------------------------------------
def lerp(p, q, t):
    return (p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t)


def mirror_x(points):
    return [(-x, y) for x, y in points]


def solve_monotonic(f, lo, hi, target, iterations=80):
    """Bisection for f(x) = target on [lo, hi] with f monotonic; raises when the target is not bracketed."""
    flo, fhi = f(lo) - target, f(hi) - target
    if flo * fhi > 0:
        raise DraftError("no solution in [%.3f, %.3f] (values %.3f .. %.3f, target %.3f)" % (lo, hi, flo + target, fhi + target, target))
    for _ in range(iterations):
        mid = (lo + hi) / 2
        fm = f(mid) - target
        if fm == 0:
            return mid
        if (fm < 0) == (flo < 0):
            lo, flo = mid, fm
        else:
            hi = mid
    return (lo + hi) / 2
