"""Block drafts: tshirt, fitted_bodice, a_line_skirt, pencil_skirt, trousers (pure geometry, mm, y up).

Methods are simplified flat-pattern blocks in the style of Aldrich (Metric Pattern Cutting for Women's
Wear / Menswear) and Armstrong (Patternmaking for Fashion Design): width = girth/4 + ease/4 per quarter,
waist suppression split between side seams and darts, set-in sleeve cap solved against the armhole.
Proportional constants that the sources give per size table are replaced by stated formulas; every
formula below is reported in the plan as an assumption when it produced a value.
"""
from __future__ import annotations

import math

from garments.blocks_core import (DraftError, Edge, Piece, line_length, lerp, mirror_x, solve_monotonic, width_at)

# Placement follows CLO's own block mapping (MD 2026 Preset/Modular/PatternerBlockArrangement.json):
# Body_Front/Back_Center_3 for bodies, Arm_Outside_2_L/R for sleeves, Leg_Skirt_Front/Back for skirts and
# trouser legs ("Pants/Basic" uses the skirt points; the _L/_R variants place separate leg pieces).
SLEEVE_POINTS = {"l": "Arm_Outside_2_L", "r": "Arm_Outside_2_R"}


class SeamSpec:
    def __init__(self, name, a, b, match, kind="seam", ease_pct=None):
        self.name, self.a, self.b, self.match, self.kind, self.ease_pct = name, a, b, dict(match), kind, ease_pct


class Draft:
    def __init__(self):
        self.pieces, self.seams, self.placement = [], [], {}
        self.targets = {}        # level -> {"measurement", "ease_mm", "target_mm"}: drafted girth must equal target
        self.minimums = {}       # level -> {"measurement", "min_ease_mm"}: drafted girth must reach measurement + ease
        self.resolved, self.derived, self.assumptions, self.extra = {}, {}, [], {}
        self.measurements = {}

    def darts_of(self, piece):
        for line in piece.line_names():
            if line.endswith("_leg_a"):
                dart_id = line[:-len("_leg_a")]
                self.dart(piece, dart_id, "%s-%s" % (piece.key.replace("_", "-"), dart_id.replace("_", "-")))

    def dart(self, piece, dart_id, name):
        """Dart legs dart_id_leg_a (outer point -> apex) and _leg_b (apex -> outer point) sewn together."""
        la, lb = dart_id + "_leg_a", dart_id + "_leg_b"
        sa, ea = piece.line_ends(la)
        sb, eb = piece.line_ends(lb)
        self.seams.append(SeamSpec(name, (piece.key, la), (piece.key, lb), {sa: eb, ea: sb}, kind="dart"))


# --- shared curve shapes ------------------------------------------------------------------------------
def neck_points(x_hps, y_hps, depth):
    """Neckline from HPS (x>0) through the centre line to HPS (x<0): two quarter ellipses, symmetric so the
    natural spline crosses the centre line horizontally (no CF/CB point)."""
    half = [(x_hps * math.cos(math.radians(a)), y_hps - depth * math.sin(math.radians(a))) for a in (30, 55, 75)]
    return half + [(0.0, y_hps - depth)] + mirror_x(reversed(half))


def armhole_points(under, tip, across_x):
    """Armhole from the underarm corner up to the shoulder tip (x>0 half): a quarter ellipse from the side
    seam to the across-front/back line at 45 % of the depth, then a near-vertical part to the tip."""
    (xu, yu), (xt, yt) = under, tip
    depth, a = yt - yu, xu - across_x
    ry = 0.45 * depth
    lower = [(xu + a * math.cos(math.radians(t)), yu + ry + ry * math.sin(math.radians(t))) for t in (250, 220)]
    return lower + [(across_x, yu + ry), (across_x + 0.4 * (xt - across_x), yu + ry + 0.55 * (depth - ry))]


# T-shirt cap of the live-proven recipes: (fraction of the half width from the underarm, fraction of the height).
CAP_SHAPE = ((0.15, 0.364), (0.40, 0.727), (0.70, 0.936))


def cap_halves(w, h, s):
    back = [(w - u * (w - s), v * h) for u, v in CAP_SHAPE]              # bicep_back (w, 0) -> top (s, h)
    front = [(-w + u * (w + s), v * h) for u, v in reversed(CAP_SHAPE)]  # top (s, h) -> bicep_front (-w, 0)
    return back, front


def cap_lengths(w, h, s):
    back, front = cap_halves(w, h, s)
    return line_length([(s, h), *front, (-w, 0.0)]), line_length([(w, 0.0), *back, (s, h)])


def _newton_cap(target_front, target_back, w, h, s, solve_width):
    """2D Newton on (h, s) at fixed half width w, or on (w, s) at fixed height h."""
    def lengths(a, shift):
        return cap_lengths(a, h, shift) if solve_width else cap_lengths(w, a, shift)
    a = w if solve_width else h
    for _ in range(60):
        f, b = lengths(a, s)
        rf, rb = f - target_front, b - target_back
        if abs(rf) < 1e-7 and abs(rb) < 1e-7:
            break
        eps = 1e-4
        fa, ba = lengths(a + eps, s)
        fs, bs = lengths(a, s + eps)
        j00, j01, j10, j11 = (fa - f) / eps, (fs - f) / eps, (ba - b) / eps, (bs - b) / eps
        det = j00 * j11 - j01 * j10
        if abs(det) < 1e-12:
            break
        a = max(a - (j11 * rf - j01 * rb) / det, 1.0)
        s -= (-j10 * rf + j00 * rb) / det
    w, h = (a, h) if solve_width else (w, a)
    f, b = cap_lengths(w, h, s)
    if abs(f - target_front) > 1e-3 or abs(b - target_back) > 1e-3 or not (25.0 <= h <= 1.5 * w) or abs(s) > 0.5 * w:
        raise DraftError("sleeve cap cannot match the armhole (half width %.1f mm, targets %.1f/%.1f mm, height %.1f mm, "
                         "shift %.1f mm); change sleeve_ease_mm, cap_ease_pct or armhole_drop_mm" % (w, target_front, target_back, h, s))
    return w, h, s


def solve_cap(w, target_front, target_back):
    """Cap height and top shift for a given bicep half width so both cap halves have their target lengths."""
    mean = (target_front + target_back) / 2
    h0 = math.sqrt(max((mean / 1.04) ** 2 - w * w, (0.4 * w) ** 2))
    return _newton_cap(target_front, target_back, w, h0, 0.5 * (target_front - target_back), False)[1:]


def solve_cap_width(h, target_front, target_back):
    """Bicep half width and top shift for a given cap height (both cap halves at their target lengths)."""
    mean = (target_front + target_back) / 2
    w0 = math.sqrt(max((mean / 1.04) ** 2 - h * h, (0.5 * h) ** 2))
    w, _, s = _newton_cap(target_front, target_back, w0, h, 0.5 * (target_front - target_back), True)
    return w, s


def sleeve_piece(key, name, w, h, s, hem_half, underarm_len):
    """Set-in sleeve for the wearer's left arm seen from outside: front cap half at x < s (as in the live
    T-shirt recipe, where Sleeve_L line 3 = x < top joins the front armhole). The right sleeve is its mirror."""
    back, front = cap_halves(w, h, s)
    y_hem = -underarm_len
    return Piece(key, name, [
        Edge("hem", "hem_front", (-hem_half, y_hem)),
        Edge("underarm_back", "hem_back", (hem_half, y_hem)),
        Edge("cap_back", "bicep_back", (w, 0.0), back),
        Edge("cap_front", "cap_top", (s, h), front),
        Edge("underarm_front", "bicep_front", (-w, 0.0)),
    ], dims={"bicep_width_mm": 2 * w, "cap_height_mm": h, "cap_top_shift_mm": s, "hem_width_mm": 2 * hem_half,
             "underarm_seam_drop_mm": underarm_len})


def waist_edges(prefix, start_name, p, q, darts):
    """Edges along the straight segment p -> q with V darts pointing to the left of travel, i.e. into a
    counter-clockwise piece. darts: (dart_id, centre distance from p, intake, depth). Dart legs are
    symmetric about the dart axis (perpendicular to p -> q), hence equal. Returns edges from p up to q."""
    length = math.dist(p, q)
    d = ((q[0] - p[0]) / length, (q[1] - p[1]) / length)
    n = (-d[1], d[0])

    def at(t, depth=0.0):
        return (p[0] + d[0] * t + n[0] * depth, p[1] + d[1] * t + n[1] * depth)

    if not darts:
        return [Edge(prefix, start_name, p)]
    edges, name, xy, last = [], start_name, p, 0.0
    for k, (dart_id, centre, intake, depth) in enumerate(sorted(darts, key=lambda dart: dart[1])):
        a, b = centre - intake / 2, centre + intake / 2
        if a < last + 10 or b > length - 10:
            raise DraftError("dart %s (intake %.1f mm) does not fit on its %.1f mm seam line" % (dart_id, intake, length))
        edges += [Edge("%s_%d" % (prefix, k + 1), name, xy), Edge(dart_id + "_leg_a", dart_id + "_a", at(a)),
                  Edge(dart_id + "_leg_b", dart_id + "_apex", at(centre, depth))]
        name, xy, last = dart_id + "_b", at(b), b
    edges.append(Edge("%s_%d" % (prefix, len(darts) + 1), name, xy))
    return edges


def edge_lines(piece, prefix):
    return [n for n in piece.line_names() if n == prefix or (n.startswith(prefix + "_") and n[len(prefix) + 1:].isdigit())]


MIN_DART_ANGLE_DEG = 6.0      # apex angle; MD's meshing (and the dispatcher) refuse spikes below 5 degrees
MIN_DART_DEPTH_MM = 25.0


def fit_dart(intake, depth):
    """Depth of a dart with this intake, shortened so the apex keeps MIN_DART_ANGLE_DEG (pattern makers
    shorten small darts the same way); None when the dart would be too small to sew."""
    depth = min(depth, intake / (2 * math.tan(math.radians(MIN_DART_ANGLE_DEG / 2))))
    return depth if depth >= MIN_DART_DEPTH_MM else None


def split_darts(dart_id, total, max_intake, positions, depths):
    """total intake for one half piece split into ceil(total / max_intake) darts (<= len(positions));
    [] when the darts would be too small to sew (the caller moves the intake into the side seams)."""
    count = min(len(positions), max(1, math.ceil(total / max_intake - 1e-9)))
    darts = [("%s%d" % (dart_id, k + 1) if count > 1 else dart_id, positions[count - 1][k], total / count, fit_dart(total / count, depths[k]))
             for k in range(count)]
    return darts if all(dart[3] is not None for dart in darts) else []


# --- torso (tshirt, fitted_bodice) ----------------------------------------------------------------------
def torso_piece(key, name, pos, neg, bottom, bottom_y, bottom_x, under, tip, hps, neck_depth, across_x,
                darts=(), split=None, bust=None, levels=None, dims=None):
    """Front or back body piece, full width, centre line at x = 0, drawn from its outside.
    pos/neg: wearer side ('l'/'r') of the x>0/x<0 half (front: x>0 = left, back: x>0 = right).
    split: point on the side seam where a front bust dart sits (back only, collinear corner).
    bust: (lower, apex, upper) points of a side bust dart on the x>0 half (front only)."""
    (xs, yu), (xt, yt), (xh, yh) = under, tip, hps
    arm = armhole_points(under, tip, across_x)
    edges = waist_edges(bottom, "%s_%s" % (bottom, neg), (-bottom_x, bottom_y), (bottom_x, bottom_y),
                        [(dart_id, bottom_x + sign * cx, intake, depth) for dart_id, sign, cx, intake, depth in darts])
    first_side = "%s_%s" % (bottom, pos)
    if bust:
        lower, apex, upper = bust
        edges += [Edge("side_%s_lower" % pos, first_side, (bottom_x, bottom_y)),
                  Edge("bust_%s_leg_a" % pos, "bust_%s_lower" % pos, lower), Edge("bust_%s_leg_b" % pos, "bust_%s_apex" % pos, apex),
                  Edge("side_%s_upper" % pos, "bust_%s_upper" % pos, upper)]
    elif split:
        edges += [Edge("side_%s_lower" % pos, first_side, (bottom_x, bottom_y)), Edge("side_%s_upper" % pos, "split_%s" % pos, split)]
    else:
        edges.append(Edge("side_%s" % pos, first_side, (bottom_x, bottom_y)))
    edges += [Edge("armhole_%s" % pos, "underarm_%s" % pos, under, arm), Edge("shoulder_%s" % pos, "tip_%s" % pos, tip),
              Edge("neck", "hps_%s" % pos, hps, neck_points(xh, yh, neck_depth)), Edge("shoulder_%s" % neg, "hps_%s" % neg, (-xh, yh)),
              Edge("armhole_%s" % neg, "tip_%s" % neg, (-xt, yt), mirror_x(reversed(arm)))]
    if bust:
        lower, apex, upper = bust
        edges += [Edge("side_%s_upper" % neg, "underarm_%s" % neg, (-xs, yu)), Edge("bust_%s_leg_a" % neg, "bust_%s_upper" % neg, (-upper[0], upper[1])),
                  Edge("bust_%s_leg_b" % neg, "bust_%s_apex" % neg, (-apex[0], apex[1])), Edge("side_%s_lower" % neg, "bust_%s_lower" % neg, (-lower[0], lower[1]))]
    elif split:
        edges += [Edge("side_%s_upper" % neg, "underarm_%s" % neg, (-xs, yu)), Edge("side_%s_lower" % neg, "split_%s" % neg, (-split[0], split[1]))]
    else:
        edges.append(Edge("side_%s" % neg, "underarm_%s" % neg, (-xs, yu)))
    return Piece(key, name, edges, levels, dims)


def torso_side_seams(draft, front, back, bottom, split):
    for side in ("l", "r"):
        if not split:
            draft.seams.append(SeamSpec("side-" + side, (front.key, "side_" + side), (back.key, "side_" + side),
                                        {bottom + "_" + side: bottom + "_" + side, "underarm_" + side: "underarm_" + side}))
            continue
        bust = "bust_%s_lower" % side in [e.start for e in front.edges]
        lower_f = "bust_%s_lower" % side if bust else "split_%s" % side
        upper_f = "bust_%s_upper" % side if bust else "split_%s" % side
        draft.seams.append(SeamSpec("side-%s-lower" % side, (front.key, "side_%s_lower" % side), (back.key, "side_%s_lower" % side),
                                    {bottom + "_" + side: bottom + "_" + side, lower_f: "split_" + side}))
        draft.seams.append(SeamSpec("side-%s-upper" % side, (front.key, "side_%s_upper" % side), (back.key, "side_%s_upper" % side),
                                    {upper_f: "split_" + side, "underarm_" + side: "underarm_" + side}))


def torso_shoulders(draft, front, back):
    for side in ("l", "r"):
        draft.seams.append(SeamSpec("shoulder-" + side, (front.key, "shoulder_" + side), (back.key, "shoulder_" + side),
                                    {"tip_" + side: "tip_" + side, "hps_" + side: "hps_" + side}))


MIN_CAP_RATIO = 0.35          # auto sleeve ease: cap height at least 35 % of the mean armhole depth
MIN_AUTO_SLEEVE_EASE_MM = 30.0


def add_sleeves(draft, m, o, front, back, prefix, sleeve_length, shoulder_ext, assumptions, auto_ease):
    """sleeve_length: shoulder point to hem, or a function of the solved cap height for the default.
    sleeve_ease_mm None = auto_ease, reduced when the cap would get flatter than MIN_CAP_RATIO of the armhole
    depth (an arm large for its armhole); an explicit sleeve_ease_mm is used as given."""
    cap_ease = o["cap_ease_pct"] / 100.0
    af, ab = front.line_length("armhole_l"), back.line_length("armhole_l")
    tf, tb = af * (1 + cap_ease), ab * (1 + cap_ease)
    depth = sum(p.corner("tip_l")[1] - p.corner("underarm_l")[1] for p in (front, back)) / 2
    ease = o["sleeve_ease_mm"] if o["sleeve_ease_mm"] is not None else auto_ease
    w = (m["upper_arm_girth"] + ease) / 2
    try:
        h, s = solve_cap(w, tf, tb)
    except DraftError:
        if o["sleeve_ease_mm"] is not None:
            raise
        h = 0.0
    if o["sleeve_ease_mm"] is None and h < MIN_CAP_RATIO * depth:
        h = MIN_CAP_RATIO * depth
        w, s = solve_cap_width(h, tf, tb)
        ease = 2 * w - m["upper_arm_girth"]
        if ease < MIN_AUTO_SLEEVE_EASE_MM:
            raise DraftError("upper_arm_girth %.0f mm is too large for the %.0f mm armhole (sleeve ease would be %.1f mm); "
                             "increase armhole_drop_mm" % (m["upper_arm_girth"], af + ab, ease))
        assumptions.append("sleeve ease reduced from %.0f to %.1f mm so the cap keeps %d %% of the armhole depth" % (auto_ease, ease, round(100 * MIN_CAP_RATIO)))
    bicep = 2 * w
    if callable(sleeve_length):
        sleeve_length = sleeve_length(h)
    along = sleeve_length - shoulder_ext                 # cap top -> hem along the sleeve centre
    underarm = along - h
    if underarm < 30:
        raise DraftError("sleeve_length_mm %.0f leaves %.1f mm below the %.1f mm cap (minimum 30)" % (sleeve_length, underarm, h))
    # Arm girth at the hem: linear between the bicep line (cap height below the shoulder) and the wrist.
    t = min(1.0, max(0.0, (sleeve_length - h) / max(m["arm_length"] - h, 1.0)))
    arm_at_hem = m["upper_arm_girth"] + (m["wrist_girth"] - m["upper_arm_girth"]) * t
    hem = min(bicep, arm_at_hem + o["sleeve_hem_ease_mm"])
    assumptions.append("sleeve hem girth = arm girth interpolated linearly from upper_arm_girth at the bicep line to "
                       "wrist_girth at arm_length (%.1f mm) + sleeve_hem_ease_mm, capped at the bicep width" % arm_at_hem)
    left = sleeve_piece("sleeve_l", prefix + "_Sleeve_L", w, h, s, hem / 2, underarm)
    right = left.mirrored("sleeve_r", prefix + "_Sleeve_R", first_line="hem")
    draft.pieces += [left, right]
    draft.placement.update({"sleeve_l": SLEEVE_POINTS["l"], "sleeve_r": SLEEVE_POINTS["r"]})
    for side, sleeve in (("l", left), ("r", right)):
        draft.seams.append(SeamSpec("armhole-front-" + side, (front.key, "armhole_" + side), (sleeve.key, "cap_front"),
                                    {"underarm_" + side: "bicep_front", "tip_" + side: "cap_top"}, ease_pct=o["cap_ease_pct"]))
        draft.seams.append(SeamSpec("armhole-back-" + side, (back.key, "armhole_" + side), (sleeve.key, "cap_back"),
                                    {"tip_" + side: "cap_top", "underarm_" + side: "bicep_back"}, ease_pct=o["cap_ease_pct"]))
        draft.seams.append(SeamSpec("underarm-" + side, (sleeve.key, "underarm_back"), (sleeve.key, "underarm_front"),
                                    {"hem_back": "hem_front", "bicep_back": "bicep_front"}))
    draft.extra["sleeve_cap"] = {"configured_ease_pct": o["cap_ease_pct"], "armhole_front_mm": af, "armhole_back_mm": ab,
                                 "cap_height_mm": h, "cap_top_shift_mm": s, "bicep_width_mm": bicep, "hem_width_mm": hem}
    draft.resolved.update({"sleeve_length_mm": sleeve_length, "sleeve_ease_mm": ease, "cap_height_mm": round(h, 2), "bicep_width_mm": bicep,
                           "sleeve_hem_width_mm": round(hem, 2)})


def _torso_frame(m, o, scye_extra, neck_width_default, neck_depth_default):
    x_hps = (o["neck_width_mm"] if o["neck_width_mm"] is not None else neck_width_default) / 2
    front_neck = o["neck_depth_mm"] if o["neck_depth_mm"] is not None else neck_depth_default
    y_hps = o["back_neck_depth_mm"]                     # nape (CB neck) at y = 0
    x_tip = m["shoulder_width"] / 2 + o["shoulder_extension_mm"]
    if x_tip < x_hps + 50:
        raise DraftError("shoulder_width %.0f mm leaves a shoulder shorter than 50 mm beside a %.0f mm neck width" % (m["shoulder_width"], 2 * x_hps))
    y_tip = y_hps - (x_tip - x_hps) * math.tan(math.radians(o["shoulder_slope_deg"]))
    scye = m["chest_girth"] / 8 + 100 + scye_extra
    if y_tip - (-scye) < 100:
        raise DraftError("armhole depth below 100 mm (scye depth %.0f mm)" % scye)
    return {"x_hps": x_hps, "y_hps": y_hps, "front_neck": front_neck, "tip": (x_tip, y_tip), "y_u": -scye, "scye": scye}


def draft_tshirt(m, o):
    d = Draft()
    C, H = m["chest_girth"], m["hip_girth"]
    B = C + o["body_ease_mm"]
    fr = _torso_frame(m, o, o["armhole_drop_mm"], 2 * (m["neck_girth"] / 5 + 8), m["neck_girth"] / 5 + 18)
    d.assumptions += ["scye (armhole) depth from the nape = chest_girth/8 + 100 mm + armhole_drop_mm (Aldrich size-table fit: 210 mm at 880 mm chest)",
                      "neck width default 2*(neck_girth/5 + 8 mm), front neck depth default neck_girth/5 + 18 mm (block neck widened/lowered for a crew neck)"]
    hip_depth = m["waist_height"] - m["hip_height"]
    if o["length_mm"] is not None and o["below_waist_mm"] is not None:
        raise DraftError("give length_mm or below_waist_mm, not both")
    below = o["below_waist_mm"] if o["below_waist_mm"] is not None else hip_depth + 30
    length = o["length_mm"] if o["length_mm"] is not None else m["back_length"] + below
    y_u, y_w = fr["y_u"], -m["back_length"]
    y_hip, y_hem = y_w - hip_depth, -length
    if y_hem > y_u - 100:
        raise DraftError("length_mm %.0f ends less than 100 mm below the armhole" % length)
    x_side = B / 4
    hem_x, hip_girth = x_side, None
    if y_hem < y_hip:
        hip_girth = max(B, H + o["hip_ease_mm"])
        hem_x = x_side + (hip_girth / 4 - x_side) * (y_u - y_hem) / (y_u - y_hip)
    tip = fr["tip"]
    pieces = []
    for key, name, pos, neg, depth, across in (("front", "TShirt_Front", "l", "r", fr["front_neck"], tip[0] - o["front_armhole_scoop_mm"]),
                                                ("back", "TShirt_Back", "r", "l", fr["y_hps"], tip[0])):
        levels = {"chest": {"kind": "horizontal", "y": y_u}}
        if hip_girth is not None:
            levels["hip"] = {"kind": "horizontal", "y": y_hip}
        if y_hem < y_w:
            levels["waist"] = {"kind": "horizontal", "y": y_w}
        pieces.append(torso_piece(key, name, pos, neg, "hem", y_hem, hem_x, (x_side, y_u), tip, (fr["x_hps"], fr["y_hps"]), depth, across,
                                  levels=levels, dims={"chest_width_mm": 2 * x_side, "hem_width_mm": 2 * hem_x, "length_nape_to_hem_mm": length,
                                                       "armhole_depth_mm": tip[1] - y_u}))
    front, back = pieces
    d.pieces += [front, back]
    d.placement.update({"front": "Body_Front_Center_3", "back": "Body_Back_Center_3"})
    torso_shoulders(d, front, back)
    torso_side_seams(d, front, back, "hem", split=False)
    sleeve_length = o["sleeve_length_mm"]
    if sleeve_length is None:
        sleeve_length = lambda cap: max(round(0.35 * m["arm_length"]), round(cap + o["shoulder_extension_mm"] + 80))  # noqa: E731
        d.assumptions.append("short sleeve default: 0.35 * arm_length from the shoulder point, at least an 80 mm underarm seam")
    add_sleeves(d, m, o, front, back, "TShirt", sleeve_length, o["shoulder_extension_mm"], d.assumptions, auto_ease=100.0)
    d.targets["chest"] = {"measurement": "chest_girth", "ease_mm": o["body_ease_mm"], "target_mm": B}
    if hip_girth is not None:
        d.targets["hip"] = {"measurement": "hip_girth", "ease_mm": hip_girth - H, "target_mm": hip_girth}
        d.assumptions.append("straight side seam from the underarm; it flares only when hip_girth + hip_ease_mm exceeds the chest width")
    d.resolved.update({"length_mm": length, "below_waist_mm": length - m["back_length"], "neck_width_mm": 2 * fr["x_hps"],
                       "neck_depth_mm": fr["front_neck"], "scye_depth_mm": fr["scye"], "hip_girth_target_mm": hip_girth})
    return d


def draft_fitted_bodice(m, o):
    d = Draft()
    C, W = m["chest_girth"], m["waist_girth"]
    B, Wf = C + o["bust_ease_mm"], W + o["waist_ease_mm"]
    S = (B - Wf) / 2                                    # waist suppression of one half body
    if S < 0:
        raise DraftError("waist_girth + waist_ease_mm exceeds chest_girth + bust_ease_mm: no waist suppression for a fitted bodice")
    fr = _torso_frame(m, o, o["armhole_drop_mm"], 2 * (m["neck_girth"] / 5 - 2), m["neck_girth"] / 5 + 8)
    d.assumptions += ["scye (armhole) depth from the nape = chest_girth/8 + 100 mm + armhole_drop_mm",
                      "block neck (Aldrich): half width neck_girth/5 - 2 mm, front depth neck_girth/5 + 8 mm, back depth back_neck_depth_mm",
                      "waist suppression of a half body: side seam %d %% (half front, half back), front dart %d %%, back dart %d %%"
                      % (round(100 * o["side_suppression"]), round(100 * o["front_dart_share"]), round(100 * (1 - o["side_suppression"] - o["front_dart_share"])))]
    tip, y_u, y_w = fr["tip"], fr["y_u"], -m["back_length"]
    x_side = B / 4
    side_s = S * o["side_suppression"] / 2
    front_dart, back_dart = S * o["front_dart_share"], S * (1 - o["side_suppression"] - o["front_dart_share"])
    if back_dart < 0:
        raise DraftError("side_suppression + front_dart_share must not exceed 1")
    if m.get("across_back") is not None:
        x_acb = m["across_back"] / 2
    else:
        x_acb = tip[0] - 10
        d.derived["across_back"] = 2 * x_acb
        d.assumptions.append("across_back not measured: half across back = shoulder tip - 10 mm")
    if not fr["x_hps"] < x_acb <= tip[0] + 15 or x_acb >= x_side:
        raise DraftError("across_back %.0f mm does not fit between the neck, shoulder tip and side seam" % (2 * x_acb))
    if m.get("bust_point_distance") is not None:
        bpd = m["bust_point_distance"]
    else:
        bpd = 0.2 * C
        d.derived["bust_point_distance"] = bpd
        d.assumptions.append("bust_point_distance not measured: 0.2 * chest_girth")
    x_bp = bpd / 2
    under_b = (x_side, y_u)
    intake = 0.0
    if o["bust_dart"]:
        intake = o["bust_dart_intake_mm"] if o["bust_dart_intake_mm"] is not None else min(50.0, max(20.0, 0.035 * C))
        d.assumptions.append("side bust dart: intake %.1f mm %s; the front side seam is the back side seam with the dart "
                             "opening inserted, so the front underarm sits higher by the intake (simplified slash-and-spread)"
                             % (intake, "(option)" if o["bust_dart_intake_mm"] is not None else "= clamp(0.035 * chest_girth, 20, 50)"))

    def frame(side_s):
        waist_b = (x_side - side_s, y_w)
        split = lerp(under_b, waist_b, o["bust_dart_position_mm"] / math.dist(under_b, waist_b))
        y_bp = split[1] + intake / 2                     # bust point level in the front frame
        return x_side - side_s, split, y_bp, y_bp - o["front_dart_apex_offset_mm"] - y_w

    back_nominal = o["back_dart_length_ratio"] * (y_u - y_w)
    x_ws, split, y_bp, front_nominal = frame(side_s)
    # Darts too small to sew move into the side seams (equally front and back, so the side seams stay identical).
    moved = sum(dart for dart, depth in ((front_dart, front_nominal), (back_dart, back_nominal)) if fit_dart(dart, depth) is None)
    if moved:
        front_dart = front_dart if fit_dart(front_dart, front_nominal) is not None else 0.0
        back_dart = back_dart if fit_dart(back_dart, back_nominal) is not None else 0.0
        side_s += moved / 2
        x_ws, split, y_bp, front_nominal = frame(side_s)
    front_depth, back_depth = (fit_dart(front_dart, front_nominal) if front_dart else 0.0), (fit_dart(back_dart, back_nominal) if back_dart else 0.0)
    if front_depth is None or back_depth is None:
        raise DraftError("a waist dart became too small to sew after moving the other into the side seams; change the suppression shares")
    bust = None
    if o["bust_dart"]:
        apex = (x_bp + o["bust_dart_apex_offset_mm"], y_bp)
        bust = (split, apex, (split[0], split[1] + intake))
        if apex[0] >= split[0] - 40:
            raise DraftError("bust dart shorter than 40 mm: bust point too close to the side seam")
    x_bd = 0.5 * x_ws
    for label, x_c, intake_d in (("front", x_bp, front_dart), ("back", x_bd, back_dart)):
        if intake_d and (x_c - intake_d / 2 < 10 or x_c + intake_d / 2 > x_ws - 10):
            raise DraftError("%s waist dart (intake %.1f mm at %.1f mm from the centre line) does not fit in the %.1f mm half waist" % (label, intake_d, x_c, x_ws))
    front = torso_piece("front", "Bodice_Front", "l", "r", "waist", y_w, x_ws, (x_side, y_u + intake), tip, (fr["x_hps"], fr["y_hps"]),
                        fr["front_neck"], x_acb - o["front_armhole_scoop_mm"],
                        darts=[("dart_r", -1, x_bp, front_dart, front_depth), ("dart_l", 1, x_bp, front_dart, front_depth)] if front_dart else [], bust=bust,
                        levels={"chest": {"kind": "horizontal", "y": y_u + intake}},
                        dims={"chest_width_mm": 2 * x_side, "bust_point_x_mm": x_bp, "front_dart_intake_mm": front_dart,
                              "bust_dart_intake_mm": intake, "underarm_raise_mm": intake})
    back = torso_piece("back", "Bodice_Back", "r", "l", "waist", y_w, x_ws, under_b, tip, (fr["x_hps"], fr["y_hps"]), fr["y_hps"], x_acb,
                       darts=[("dart_l", -1, x_bd, back_dart, back_depth), ("dart_r", 1, x_bd, back_dart, back_depth)] if back_dart else [],
                       split=split if o["bust_dart"] else None, levels={"chest": {"kind": "horizontal", "y": y_u}},
                       dims={"chest_width_mm": 2 * x_side, "back_dart_intake_mm": back_dart})
    for piece in (front, back):
        piece.levels["waist"] = {"kind": "edges", "lines": edge_lines(piece, "waist")}
    d.pieces += [front, back]
    d.placement.update({"front": "Body_Front_Center_3", "back": "Body_Back_Center_3"})
    torso_shoulders(d, front, back)
    torso_side_seams(d, front, back, "waist", split=o["bust_dart"])
    for piece in (front, back):
        d.darts_of(piece)
    if o["sleeves"]:
        sleeve_length = o["sleeve_length_mm"] if o["sleeve_length_mm"] is not None else m["arm_length"]
        add_sleeves(d, m, o, front, back, "Bodice", sleeve_length, o["shoulder_extension_mm"], d.assumptions, auto_ease=50.0)
    d.targets["chest"] = {"measurement": "chest_girth", "ease_mm": o["bust_ease_mm"], "target_mm": B}
    d.targets["waist"] = {"measurement": "waist_girth", "ease_mm": o["waist_ease_mm"], "target_mm": Wf}
    d.resolved.update({"neck_width_mm": 2 * fr["x_hps"], "neck_depth_mm": fr["front_neck"], "scye_depth_mm": fr["scye"],
                       "side_suppression_per_seam_mm": side_s, "darts_moved_to_side_mm": moved, "front_dart_intake_mm": front_dart,
                       "back_dart_intake_mm": back_dart, "bust_dart_intake_mm": intake})
    return d


# --- skirts -------------------------------------------------------------------------------------------
def _skirt_common(m, o):
    hd = o["hip_depth_mm"] if o["hip_depth_mm"] is not None else m["waist_height"] - m["hip_height"]
    length = o["length_mm"] if o["length_mm"] is not None else m["waist_height"] - m["knee_height"] + o["below_knee_mm"]
    if length < hd + 50:
        raise DraftError("skirt length %.0f mm must reach at least 50 mm below the hip line (%.0f mm)" % (length, hd))
    return hd, length


def draft_pencil_skirt(m, o):
    d = Draft()
    Wf, Hf = m["waist_girth"] + o["waist_ease_mm"], m["hip_girth"] + o["hip_ease_mm"]
    hd, length = _skirt_common(m, o)
    S = (Hf - Wf) / 2
    if S < 0:
        raise DraftError("waist_girth + waist_ease_mm exceeds hip_girth + hip_ease_mm: a pencil skirt needs hip shaping")
    side_s = S * o["side_suppression"] / 2
    front_total, back_total = S * o["front_dart_share"], S * (1 - o["side_suppression"] - o["front_dart_share"])
    if back_total < 0:
        raise DraftError("side_suppression + front_dart_share must not exceed 1")
    x_hip, x_hem = Hf / 4, Hf / 4 - o["hem_taper_mm"]
    layout = (("front", "Pencil_Front", "l", "r", front_total, ((0.45,), (0.33, 0.62)), tuple(min(dep, hd - 30) for dep in (90.0, 80.0))),
              ("back", "Pencil_Back", "r", "l", back_total, ((0.5,), (0.35, 0.65)), tuple(min(dep, hd - 30) for dep in (140.0, 125.0))))
    # Darts too small to sew move into the side seams, equally front and back (keeps the side seams identical).
    dropped = sum(total for _, _, _, _, total, _, depths in layout if not split_darts("dart", total, o["max_dart_intake_mm"], [(0.0,), (0.0, 0.0)], depths))
    side_s += dropped / 2
    x_ws = x_hip - side_s
    d.assumptions += ["straight skirt block (Aldrich): hip line at hip_depth below the waist, quarter widths hip/4, "
                      "waist suppression of a half body: side seam %d %%, front darts %d %%, back darts %d %%; a half piece gets "
                      "ceil(intake / %.0f mm) darts" % (round(100 * o["side_suppression"]), round(100 * o["front_dart_share"]),
                                                        round(100 * (1 - o["side_suppression"] - o["front_dart_share"])), o["max_dart_intake_mm"]),
                      "hip curve of the side seam: parabola from the waist corner to a vertical tangent at the hip line"]
    curve = [(x_hip - (x_hip - x_ws) * t * t, -hd + hd * t) for t in (0.25, 0.5, 0.75)]
    pieces = []
    for key, name, pos, neg, total, positions, depths in layout:
        half = split_darts("dart", total, o["max_dart_intake_mm"], [tuple(f * x_ws for f in fs) for fs in positions], depths)
        darts = [("%s_%s" % (dart_id, pos), x_ws - xc, w, dep) for dart_id, xc, w, dep in half] + \
                [("%s_%s" % (dart_id, neg), x_ws + xc, w, dep) for dart_id, xc, w, dep in half]
        edges = [Edge("hem", "hem_" + neg, (-x_hem, -length)), Edge("side_%s_lower" % pos, "hem_" + pos, (x_hem, -length)),
                 Edge("side_%s_upper" % pos, "hip_" + pos, (x_hip, -hd), curve)]
        edges += waist_edges("waist", "waist_" + pos, (x_ws, 0.0), (-x_ws, 0.0), darts)
        edges += [Edge("side_%s_upper" % neg, "waist_" + neg, (-x_ws, 0.0), mirror_x(reversed(curve))),
                  Edge("side_%s_lower" % neg, "hip_" + neg, (-x_hip, -hd))]
        piece = Piece(key, name, edges, {"hip": {"kind": "horizontal", "y": -hd}},
                      {"hip_width_mm": 2 * x_hip, "hem_width_mm": 2 * x_hem, "length_mm": length,
                       "darts_per_half": len(half), "dart_intake_each_mm": half[0][2] if half else 0.0})
        piece.levels["waist"] = {"kind": "edges", "lines": edge_lines(piece, "waist")}
        pieces.append(piece)
    front, back = pieces
    d.pieces += pieces
    d.placement.update({"front": "Leg_Skirt_Front", "back": "Leg_Skirt_Back"})
    for side in ("l", "r"):
        for part, ends in (("lower", ("hem_", "hip_")), ("upper", ("hip_", "waist_"))):
            d.seams.append(SeamSpec("side-%s-%s" % (side, part), (front.key, "side_%s_%s" % (side, part)), (back.key, "side_%s_%s" % (side, part)),
                                    {ends[0] + side: ends[0] + side, ends[1] + side: ends[1] + side}))
    for piece in pieces:
        d.darts_of(piece)
    d.targets["waist"] = {"measurement": "waist_girth", "ease_mm": o["waist_ease_mm"], "target_mm": Wf}
    d.targets["hip"] = {"measurement": "hip_girth", "ease_mm": o["hip_ease_mm"], "target_mm": Hf}
    d.resolved.update({"length_mm": length, "hip_depth_mm": hd, "side_suppression_per_seam_mm": side_s, "darts_moved_to_side_mm": dropped,
                       "front_dart_total_per_half_mm": front_total, "back_dart_total_per_half_mm": back_total})
    return d


def draft_a_line_skirt(m, o):
    """Dartless A-line as a cone (annular sector) per piece: closing the waist darts of a straight skirt
    block turns the waist into an arc and opens flare at the hem; drafted directly here so the waist arc
    measures waist/2 and the arc at hip depth measures at least hip/2."""
    d = Draft()
    Wf, Hmin = m["waist_girth"] + o["waist_ease_mm"], m["hip_girth"] + o["hip_ease_mm"]
    hd, length = _skirt_common(m, o)
    theta = max((Hmin - Wf) / (2 * hd), 0.0) + o["flare_mm"] / (2 * length)
    if theta < 0.02:
        raise DraftError("waist and hip need no shaping and flare_mm is 0: use a straight skirt")
    if theta > math.pi:
        raise DraftError("flare exceeds a full circle (sector angle %.1f deg per piece)" % math.degrees(theta))

    def build(radius):
        def arc(r, count):
            return [(r * math.sin(a), radius - r * math.cos(a)) for a in (theta / 2 * (1 - 2 * k / (count + 1)) for k in range(1, count + 1))]
        hem_r, waist = radius + length, arc(radius, 9)                 # waist points from x>0 to x<0
        return hem_r, waist, [(-x, y) for x, y in arc(hem_r, 11)]       # hem points from x<0 to x>0

    def waist_len(radius):
        _, waist, _ = build(radius)
        corners = ((radius * math.sin(theta / 2), radius - radius * math.cos(theta / 2)))
        return line_length([corners, *waist, (-corners[0], corners[1])])

    # The waist is a spline through arc points; solve the radius so MD's spline length is exactly waist/2.
    radius = solve_monotonic(waist_len, 0.5 * Wf / (2 * theta), 2.0 * Wf / (2 * theta), Wf / 2)
    hem_radius, waist, hem = build(radius)
    sx, cy = math.sin(theta / 2), math.cos(theta / 2)
    hip_girth = 2 * (radius + hd) * theta
    pieces = []
    for key, name, pos, neg in (("front", "ALine_Front", "l", "r"), ("back", "ALine_Back", "r", "l")):
        pieces.append(Piece(key, name, [
            Edge("hem", "hem_" + neg, (-hem_radius * sx, radius - hem_radius * cy), hem),
            Edge("side_" + pos, "hem_" + pos, (hem_radius * sx, radius - hem_radius * cy)),
            Edge("waist", "waist_" + pos, (radius * sx, radius - radius * cy), waist),
            Edge("side_" + neg, "waist_" + neg, (-radius * sx, radius - radius * cy)),
        ], {"waist": {"kind": "edges", "lines": ["waist"]}, "hip": {"kind": "arc", "center": [0.0, radius], "radius": radius + hd}},
            {"sector_angle_deg": math.degrees(theta), "waist_radius_mm": radius, "hem_arc_mm": hem_radius * theta, "length_mm": length}))
    front, back = pieces
    d.pieces += pieces
    d.placement.update({"front": "Leg_Skirt_Front", "back": "Leg_Skirt_Back"})
    for side in ("l", "r"):
        d.seams.append(SeamSpec("side-" + side, (front.key, "side_" + side), (back.key, "side_" + side),
                                {"hem_" + side: "hem_" + side, "waist_" + side: "waist_" + side}))
    d.targets["waist"] = {"measurement": "waist_girth", "ease_mm": o["waist_ease_mm"], "target_mm": Wf}
    d.targets["hip"] = {"measurement": "hip_girth", "ease_mm": hip_girth - m["hip_girth"], "target_mm": hip_girth}
    d.minimums["hip_min"] = {"level": "hip", "measurement": "hip_girth", "min_ease_mm": o["hip_ease_mm"]}
    d.assumptions += ["A-line = cone: girth grows linearly from waist to hip; a body whose high hip is fuller than that line "
                      "gets less than hip_ease_mm there (check the live fit)",
                      "flare_mm adds hem circumference beyond the hip-fitted cone (sector angle +flare/(2*length))"]
    d.resolved.update({"length_mm": length, "hip_depth_mm": hd, "sector_angle_deg": math.degrees(theta), "waist_radius_mm": radius,
                       "hem_girth_mm": 2 * hem_radius * theta, "effective_hip_ease_mm": hip_girth - m["hip_girth"]})
    return d


# --- trousers -----------------------------------------------------------------------------------------
def _crotch_points(ext, y_h, y_c, ellipse_ratio, waist_in, waist_rise):
    """Centre seam from the waist (excluded) down to the crotch point (excluded): straight to the hip line,
    then a quarter ellipse ending horizontally at the fork (Aldrich-style crotch curve)."""
    b = min(ellipse_ratio * ext, (y_h - y_c) - 20)
    y_s = y_c + b
    pts = [(waist_in / 2, (waist_rise + y_h) / 2), (0.0, y_h)]
    if y_h - y_s > 15:
        pts.append((0.0, y_s))
    pts += [(-ext + ext * math.cos(math.radians(a)), y_s + b * math.sin(math.radians(a))) for a in (-20, -45, -70)]
    return pts


def _trouser_leg(key, name, hip_w, ext, ellipse_ratio, waist_in, waist_rise, side_s, y_h, y_c, y_k, y_hem,
                 dx_k, dx_hem, knee_w, hem_w, darts, levels):
    """Canonical leg half: centre seam towards x<0, side seam at x = hip_w; equals the wearer's left front
    seen from the front and the wearer's right back seen from the back (the other two are mirrors)."""
    waist_side = (hip_w - side_s, 0.0)
    knee_out, hem_out = (hip_w + dx_k, y_k), (hip_w + dx_hem, y_hem)
    knee_in, hem_in = (knee_out[0] - knee_w, y_k), (hem_out[0] - hem_w, y_hem)
    # Natural splines overshoot where a curve meets a straight run, so the lower leg gets extra points on the
    # knee-hem line and the hip-to-knee outseam is a Hermite blend: vertical at the hip line (widest point),
    # entering the knee with the slope of the straight lower leg.
    side_curve = [(hip_w - side_s * t * t, y_h - y_h * t) for t in (0.25, 0.5, 0.75)]
    slope = (hem_out[0] - knee_out[0]) * (y_k - y_h) / (y_hem - y_k)       # dx/du at the knee, u = 0 hip .. 1 knee

    def thigh(u):
        return (hip_w + dx_k * (3 * u * u - 2 * u ** 3) + slope * (u ** 3 - u * u), y_h + (y_k - y_h) * u)
    out_lower = [lerp(hem_out, knee_out, t) for t in (1 / 3, 2 / 3)]
    in_lower = [lerp(knee_in, hem_in, t) for t in (1 / 3, 2 / 3)]
    crotch_point = (-ext, y_c)
    run = (knee_in[0] - crotch_point[0], knee_in[1] - crotch_point[1])
    k = 8.0 / math.hypot(*run)                          # inside-leg hollow above the knee, 8 mm (Aldrich ~0.5-1 cm)
    mid_in = (crotch_point[0] + run[0] / 2 - run[1] * k, crotch_point[1] + run[1] / 2 + run[0] * k)
    edges = [Edge("hem", "hem_in", hem_in),
             Edge("outseam", "hem_out", hem_out, [*out_lower, knee_out, thigh(2 / 3), thigh(1 / 3), (hip_w, y_h), *side_curve])]
    edges += waist_edges("waist", "waist_side", waist_side, (waist_in, waist_rise), darts)
    edges += [Edge("crotch", "waist_centre", (waist_in, waist_rise), _crotch_points(ext, y_h, y_c, ellipse_ratio, waist_in, waist_rise)),
              Edge("inseam", "crotch_point", crotch_point, [mid_in, knee_in, *in_lower])]
    return Piece(key, name, edges, levels)


def draft_trousers(m, o):
    d = Draft()
    Wf, Hf = m["waist_girth"] + o["waist_ease_mm"], m["hip_girth"] + o["hip_ease_mm"]
    hd = m["waist_height"] - m["hip_height"]
    rise = m["waist_height"] - m["crotch_height"] + o["crotch_ease_mm"]
    inside_leg = (o["length_mm"] - rise) if o["length_mm"] is not None else m["inseam"] - o["hem_clearance_mm"]
    if inside_leg < 100 or rise <= hd + 20:
        raise DraftError("trouser rise %.0f mm / inside leg %.0f mm are not drawable (rise must exceed hip depth + 20 mm)" % (rise, inside_leg))
    y_h, y_c, y_hem = -hd, -rise, -(rise + inside_leg)
    y_k = -(m["waist_height"] - m["knee_height"])
    if not y_hem + 50 < y_k < y_c - 50:
        raise DraftError("knee line (%.0f mm below the waist) must lie between crotch line and hem" % -y_k)
    Fh, Bh = Hf / 4 - o["front_back_offset_mm"], Hf / 4 + o["front_back_offset_mm"]
    K = m["knee_girth"] + o["knee_ease_mm"]
    hem_girth = o["hem_width_mm"] if o["hem_width_mm"] is not None else K - 20
    if hem_girth < m["ankle_girth"] + 60:
        raise DraftError("hem_width_mm %.0f is less than ankle_girth + 60 mm: the foot does not pass" % hem_girth)
    kf, kb = K / 2 - o["front_back_offset_mm"], K / 2 + o["front_back_offset_mm"]
    hf, hb = hem_girth / 2 - o["front_back_offset_mm"], hem_girth / 2 + o["front_back_offset_mm"]
    S = (Hf - Wf) / 2                                    # suppression per leg (half body)
    if S < 0:
        raise DraftError("waist_girth + waist_ease_mm exceeds hip_girth + hip_ease_mm")
    cf_in, cb_in = min(10.0, 0.07 * S), min(30.0, 0.2 * S)
    rise_b = o["back_waist_rise_mm"]

    def waist_lengths(side_s):
        front = (Fh - side_s) - cf_in
        back = math.dist((Bh - side_s, 0.0), (cb_in, rise_b))
        return front + back

    side_s = o["side_suppression"] * S
    darts_total = waist_lengths(side_s) - Wf / 2
    front_dart, back_dart = darts_total * o["front_dart_share"], darts_total * (1 - o["front_dart_share"])
    front_depth, back_depth = fit_dart(front_dart, min(90.0, hd - 40)), fit_dart(back_dart, min(120.0, hd - 20))
    if darts_total < o["min_dart_intake_mm"] * 2 or front_depth is None or back_depth is None:
        # Darts too small to sew: the side seams take the whole suppression (same amount front and back).
        side_s = solve_monotonic(lambda s: -waist_lengths(s), -0.5 * S, Fh * 0.5, -Wf / 2)
        darts_total = front_dart = back_dart = 0.0
    front_waist_len, back_waist_len = (Fh - side_s) - cf_in, math.dist((Bh - side_s, 0.0), (cb_in, rise_b))
    auto_forks = o["front_fork_ratio"] is None and o["back_fork_ratio"] is None
    ratio_f = o["front_fork_ratio"] if o["front_fork_ratio"] is not None else 1 / 16
    ratio_b = o["back_fork_ratio"] if o["back_fork_ratio"] is not None else 1 / 8
    y_thigh = y_c - o["thigh_level_below_crotch_mm"]

    def legs(scale):
        """Canonical front and back for fork widths scaled by `scale`; the back crotch point is lowered until
        both inseams have the same length."""
        ext_f, ext_b = Hf * ratio_f * scale, Hf * ratio_b * scale
        # Knee and hem are centred on the crease lines (middle of each half at the crotch line); the side
        # seam offsets of front and back are averaged so both outseams are the same curve (equal lengths).
        crease_f, crease_b = (Fh - ext_f) / 2, (Bh - ext_b) / 2
        dx_k = ((crease_f + kf / 2 - Fh) + (crease_b + kb / 2 - Bh)) / 2
        dx_hem = ((crease_f + hf / 2 - Fh) + (crease_b + hb / 2 - Bh)) / 2
        f_darts = [("dart", (Fh - side_s) - crease_f, front_dart, front_depth)] if front_dart > 0 else []
        b_darts = [("dart", back_waist_len / 2, back_dart, back_depth)] if back_dart > 0 else []
        for label, darts, length in (("front", f_darts, front_waist_len), ("back", b_darts, back_waist_len)):
            if darts and not (darts[0][1] - darts[0][2] / 2 > 15 and darts[0][1] + darts[0][2] / 2 < length - 15):
                raise DraftError("%s trouser dart (%.1f mm) does not fit the %.1f mm waist" % (label, darts[0][2], length))
        front = _trouser_leg("front", "front", Fh, ext_f, 1.0, cf_in, 0.0, side_s, y_h, y_c, y_k, y_hem, dx_k, dx_hem, kf, hf, f_darts, None)

        def back(drop):
            return _trouser_leg("back", "back", Bh, ext_b, 0.8, cb_in, rise_b, side_s, y_h, y_c - drop, y_k, y_hem, dx_k, dx_hem, kb, hb, b_darts, None)
        drop = solve_monotonic(lambda dr: -back(dr).line_length("inseam"), -40.0, 80.0, -front.line_length("inseam"))
        back_piece = back(drop)
        # Inseams are matched from the crotch points down, so the back's thigh line sits `drop` lower.
        thigh = width_at(front.sampled()[0], y_thigh) + width_at(back_piece.sampled()[0], y_thigh - drop)
        return {"front": front, "back": back_piece, "drop": drop, "thigh": thigh, "ext_f": ext_f, "ext_b": ext_b, "scale": scale}

    built = legs(1.0)
    need = m["thigh_girth"] + o["min_thigh_ease_mm"]
    if auto_forks and built["thigh"] < need:
        # Smallest fork scale (<= 1.5) that reaches the thigh girth: first bracket in 0.05 steps, then bisect.
        lower = 1.0
        for upper in (1.0 + 0.05 * k for k in range(1, 11)):
            if legs(upper)["thigh"] >= need:
                built = legs(solve_monotonic(lambda k: legs(k)["thigh"], lower, upper, need, iterations=30))
                break
            lower = upper
        else:
            raise DraftError("thigh_girth %.0f mm + min_thigh_ease_mm does not fit even with 1.5x wider forks" % m["thigh_girth"])
        d.assumptions.append("forks widened %.3fx so the thigh keeps min_thigh_ease_mm" % built["scale"])
    ext_f, ext_b, drop = built["ext_f"], built["ext_b"], built["drop"]
    d.assumptions += ["trouser block (Aldrich-style): front hip = hip/4 - %.0f mm, back hip = hip/4 + %.0f mm, forks %.1f / %.1f mm "
                      "(default hip/16 and hip/8), crotch line at body rise + crotch_ease_mm, knee/hem centred on the crease lines"
                      % (o["front_back_offset_mm"], o["front_back_offset_mm"], ext_f, ext_b),
                      "waist suppression per leg: CF %.1f mm, CB %.1f mm (seat angle), side %.1f mm front and back, darts %.1f mm (front %d %%)"
                      % (cf_in, cb_in, side_s, darts_total, round(100 * o["front_dart_share"])),
                      "back crotch point lowered until the back inseam equals the front inseam (Aldrich lowers it by ~10 mm)",
                      "inseam measurement = crotch to floor; hem sits hem_clearance_mm above the floor"]
    pieces = {}
    for leg, side in (("front", "l"), ("back", "r")):
        canonical = built[leg]
        mirror = canonical.mirrored(leg, leg, first_line="hem")
        for piece, s in ((canonical, side), (mirror, "r" if side == "l" else "l")):
            name = "Trousers_%s_%s" % (leg.capitalize(), s.upper())
            levels = {"waist": {"kind": "edges", "lines": edge_lines(piece, "waist")}, "hip": {"kind": "horizontal", "y": y_h},
                      "knee_" + s: {"kind": "horizontal", "y": y_k},
                      "thigh_" + s: {"kind": "horizontal", "y": y_thigh - (drop if leg == "back" else 0.0)}}
            pieces[(leg, s)] = Piece("%s_%s" % (leg, s), name, piece.edges, levels,
                                     {"hip_width_mm": Fh if leg == "front" else Bh, "fork_mm": ext_f if leg == "front" else ext_b,
                                      "rise_mm": rise + (drop if leg == "back" else 0.0), "inside_leg_mm": inside_leg,
                                      "dart_intake_mm": front_dart if leg == "front" else back_dart})
    order = [("front", "l"), ("front", "r"), ("back", "l"), ("back", "r")]
    d.pieces += [pieces[k] for k in order]
    d.placement.update({"front_l": "Leg_Skirt_Front_L", "front_r": "Leg_Skirt_Front_R", "back_l": "Leg_Skirt_Back_L", "back_r": "Leg_Skirt_Back_R"})
    fl, fr_, bl, br = (pieces[k] for k in order)
    d.seams.append(SeamSpec("centre-front", (fl.key, "crotch"), (fr_.key, "crotch"), {"waist_centre": "waist_centre", "crotch_point": "crotch_point"}))
    d.seams.append(SeamSpec("centre-back", (bl.key, "crotch"), (br.key, "crotch"), {"waist_centre": "waist_centre", "crotch_point": "crotch_point"}))
    for s, f, b in (("l", fl, bl), ("r", fr_, br)):
        d.seams.append(SeamSpec("outseam-" + s, (f.key, "outseam"), (b.key, "outseam"), {"hem_out": "hem_out", "waist_side": "waist_side"}))
        d.seams.append(SeamSpec("inseam-" + s, (f.key, "inseam"), (b.key, "inseam"), {"crotch_point": "crotch_point", "hem_in": "hem_in"}))
    for piece in (fl, fr_, bl, br):
        d.darts_of(piece)
    d.targets["waist"] = {"measurement": "waist_girth", "ease_mm": o["waist_ease_mm"], "target_mm": Wf}
    d.targets["hip"] = {"measurement": "hip_girth", "ease_mm": o["hip_ease_mm"], "target_mm": Hf}
    for s in ("l", "r"):
        d.targets["knee_" + s] = {"measurement": "knee_girth", "ease_mm": o["knee_ease_mm"], "target_mm": K}
        d.minimums["thigh_" + s] = {"level": "thigh_" + s, "measurement": "thigh_girth", "min_ease_mm": o["min_thigh_ease_mm"]}
    d.resolved.update({"rise_mm": rise, "inside_leg_mm": inside_leg, "length_mm": rise + inside_leg, "hem_width_mm": hem_girth,
                       "knee_width_mm": K, "back_crotch_drop_mm": drop, "side_suppression_mm": side_s, "front_dart_mm": front_dart,
                       "back_dart_mm": back_dart, "centre_front_take_in_mm": cf_in, "centre_back_take_in_mm": cb_in,
                       "front_fork_mm": ext_f, "back_fork_mm": ext_b})
    return d
