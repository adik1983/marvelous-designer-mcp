"""Parametric pattern blocks (garments/blocks.py): geometry, sewing graph and recipe-step contracts.

Everything here is offline: plans are checked from their own MD outlines with independent code (the MD
line-length model of garments/geometry.py and the dispatcher's own pattern.create validators), not with
the block module's internal measures. The seam direction rule is first verified on the live-proven T-shirt
and jacket recipes, then required of every drafted seam.
"""
import copy
import importlib.util
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garments import blocks, blocks_schema  # noqa: E402
from garments.blocks_core import DraftError, MissingMeasurementsError, Edge, Piece  # noqa: E402
from garments.blocks_fv21 import FV21_ARRANGEMENT_NAMES  # noqa: E402
from garments.geometry import outline_lines, self_intersects, signed_area, spline_points  # noqa: E402

_spec = importlib.util.spec_from_file_location("md_dispatcher_blocks", ROOT / "bridge/dispatcher.py")
dispatcher = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dispatcher)

# Test bodies (mm). Women S/M/L approximate Aldrich's size table (Metric Pattern Cutting for Women's Wear,
# sizes 10/14/20: bust 84/92/106, waist 65/72/88, hip 90/98/112) with heights and lengths in EN 13402-3 /
# ISO 8559 proportions; the men's set approximates EN 13402-3 chest 100, height 178. Plausible test bodies,
# not anthropometric reference data.
WOMEN_S = dict(height=1640, neck_base_height=1395, shoulder_height=1345, chest_height=1195, waist_height=1025, hip_height=835,
               crotch_height=745, knee_height=455, chest_girth=840, waist_girth=650, hip_girth=900, neck_girth=350,
               upper_arm_girth=260, wrist_girth=150, thigh_girth=520, knee_girth=345, ankle_girth=215, shoulder_width=370,
               back_length=400, front_length=340, arm_length=580, inseam=745)
WOMEN_M = dict(height=1680, neck_base_height=1425, shoulder_height=1375, chest_height=1220, waist_height=1050, hip_height=855,
               crotch_height=765, knee_height=465, chest_girth=920, waist_girth=720, hip_girth=980, neck_girth=370,
               upper_arm_girth=290, wrist_girth=160, thigh_girth=570, knee_girth=370, ankle_girth=230, shoulder_width=390,
               back_length=410, front_length=350, arm_length=595, inseam=765)
WOMEN_L = dict(height=1700, neck_base_height=1440, shoulder_height=1390, chest_height=1225, waist_height=1055, hip_height=850,
               crotch_height=760, knee_height=465, chest_girth=1060, waist_girth=880, hip_girth=1120, neck_girth=400,
               upper_arm_girth=340, wrist_girth=175, thigh_girth=660, knee_girth=410, ankle_girth=250, shoulder_width=410,
               back_length=425, front_length=365, arm_length=605, inseam=760)
MEN_M = dict(height=1780, neck_base_height=1520, shoulder_height=1460, chest_height=1300, waist_height=1090, hip_height=905,
             crotch_height=830, knee_height=500, chest_girth=1000, waist_girth=860, hip_girth=1000, neck_girth=400,
             upper_arm_girth=320, wrist_girth=175, thigh_girth=580, knee_girth=390, ankle_girth=240, shoulder_width=455,
             back_length=450, front_length=400, arm_length=640, inseam=830)
WOMEN = {"women_s": WOMEN_S, "women_m": WOMEN_M, "women_l": WOMEN_L}
CASES = [(g, o) for g, o in (("tshirt", None), ("fitted_bodice", None), ("fitted_bodice", {"sleeves": True}),
                            ("fitted_bodice", {"sleeves": True, "bust_dart": False}), ("a_line_skirt", None),
                            ("pencil_skirt", None), ("trousers", None))]


def size_cases():
    for label, body in WOMEN.items():
        for garment, options in CASES:
            yield label, body, garment, options
    for garment in ("tshirt", "trousers"):
        yield "men_m", MEN_M, garment, None


# --- independent measures on the plan's MD outlines ---------------------------------------------------
def md_points(pattern):
    return [(p["x"], p["y"], p["kind"]) for p in pattern["outline"]]


def md_lines(pattern):
    """MD's line model (corner to corner, natural cubic splines) from geometry.py, keyed by plan line name."""
    lines = outline_lines(md_points(pattern))
    return {pattern["lines"][i]["name"]: line for i, line in enumerate(lines)}


def dense_polygon(pattern, samples=64):
    poly = []
    for line in outline_lines(md_points(pattern)):
        pts = spline_points(line["points"], samples) if line["curved"] else line["points"]
        poly.extend(pts[:-1])
    return poly


def horizontal_width(poly, y):
    xs = sorted(p[0] + (y - p[1]) * (q[0] - p[0]) / (q[1] - p[1])
                for p, q in zip(poly, poly[1:] + poly[:1]) if (p[1] > y) != (q[1] > y))
    assert len(xs) % 2 == 0
    return sum(xs[i + 1] - xs[i] for i in range(0, len(xs), 2))


def arc_width(poly, center, radius):
    """Arc of the circle inside a cone piece: one interval around straight down, its ends found by bisection
    with a point-in-polygon test (independent of the module's segment intersection)."""
    def inside(angle):
        pt = (center[0] + radius * math.cos(angle), center[1] + radius * math.sin(angle))
        hit = False
        for p, q in zip(poly, poly[1:] + poly[:1]):
            if (p[1] > pt[1]) != (q[1] > pt[1]) and pt[0] < (q[0] - p[0]) * (pt[1] - p[1]) / (q[1] - p[1]) + p[0]:
                hit = not hit
        return hit

    def boundary(inner, outer):
        for _ in range(60):
            mid = (inner + outer) / 2
            inner, outer = (mid, outer) if inside(mid) else (inner, mid)
        return (inner + outer) / 2
    down = -math.pi / 2
    assert inside(down) and not inside(0.0) and not inside(-math.pi)
    return radius * (boundary(down, 0.0) - boundary(down, -math.pi))


def plan_girth(plan, level):
    total = 0.0
    for pattern in plan["patterns"]:
        spec = pattern["girth_levels"].get(level)
        if not spec:
            continue
        if spec["kind"] == "edges":
            lines = md_lines(pattern)
            total += sum(lines[name]["length"] for name in spec["lines"])
        elif spec["kind"] == "horizontal":
            total += horizontal_width(dense_polygon(pattern), spec["y"])
        else:
            total += arc_width(dense_polygon(pattern, 16), spec["center"], spec["radius"])
    return total


def expected_girths(garment, body):
    """measurement + default ease, written out per garment (independent of the plan's own targets)."""
    C, W, H = body["chest_girth"], body["waist_girth"], body["hip_girth"]
    if garment == "tshirt":
        return {"chest": C + 100, "hip": max(C + 100, H + 60)}
    if garment == "fitted_bodice":
        return {"chest": C + 80, "waist": W + 40}
    if garment == "pencil_skirt":
        return {"waist": W + 10, "hip": H + 40}
    if garment == "a_line_skirt":
        return {"waist": W + 10}
    if garment == "trousers":
        return {"waist": W + 20, "hip": H + 60, "knee_l": body["knee_girth"] + 100, "knee_r": body["knee_girth"] + 100}
    raise KeyError(garment)


class BlockPlanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plans = {(label, garment, json.dumps(options)): blocks.draft(garment, body, options)
                     for label, body, garment, options in size_cases()}

    def each(self):
        for (label, garment, options), plan in self.plans.items():
            yield "%s/%s/%s" % (label, garment, options), garment, WOMEN.get(label, MEN_M), plan

    def test_every_size_set_drafts_and_passes_its_own_checks(self):
        self.assertEqual(len(self.plans), 3 * len(CASES) + 2)
        for name, _, _, plan in self.each():
            with self.subTest(name):
                failing = [k for k, v in plan["checks"].items() if isinstance(v, dict) and v["status"] == "fail"]
                self.assertTrue(plan["checks"]["passed"], failing)

    def test_girths_from_outlines_equal_measurement_plus_ease(self):
        for name, garment, body, plan in self.each():
            for level, target in expected_girths(garment, body).items():
                with self.subTest(name, level=level):
                    self.assertAlmostEqual(plan_girth(plan, level), target, delta=1.0)
            if garment == "a_line_skirt":
                with self.subTest(name, level="hip"):
                    hip = plan_girth(plan, "hip")
                    self.assertGreaterEqual(hip, body["hip_girth"] + 50 - 1.0)
                    self.assertAlmostEqual(hip, body["hip_girth"] + plan["options"]["effective_hip_ease_mm"], delta=1.0)
            if garment == "trousers":
                for side in ("l", "r"):
                    with self.subTest(name, level="thigh_" + side):
                        self.assertGreaterEqual(plan_girth(plan, "thigh_" + side), body["thigh_girth"] + 40 - 1.0)

    def test_outlines_are_closed_valid_and_counter_clockwise(self):
        for name, _, _, plan in self.each():
            for pattern in plan["patterns"]:
                with self.subTest(name, pattern=pattern["name"]):
                    outline = pattern["outline"]
                    self.assertEqual(outline[0]["kind"], "corner")
                    self.assertNotEqual((outline[0]["x"], outline[0]["y"]), (outline[-1]["x"], outline[-1]["y"]))
                    # The dispatcher's own pattern.create validation (raises BridgeError on an invalid polygon).
                    dispatcher.Dispatcher.polygon(outline)
                    self.assertEqual(dispatcher.outline_problems([(p["x"], p["y"]) for p in outline]), [])
                    self.assertFalse(self_intersects(md_points(pattern)))
                    self.assertGreater(signed_area(md_points(pattern)), 0)

    def test_line_indices_follow_the_dispatcher_line_model(self):
        for name, _, _, plan in self.each():
            for pattern in plan["patterns"]:
                with self.subTest(name, pattern=pattern["name"]):
                    points = [(p["x"], p["y"]) for p in pattern["outline"]]
                    native = dispatcher.Dispatcher.outline_lines(points, [p["kind"] for p in pattern["outline"]])
                    corners = [i for i, p in enumerate(pattern["outline"]) if p["kind"] == "corner"]
                    self.assertEqual(len(native), len(corners))
                    self.assertEqual(len(pattern["lines"]), len(corners))
                    for line, ref in zip(pattern["lines"], native):
                        self.assertEqual(points[ref["start_point"]], points[corners[line["index"]]])
                        length = md_lines(pattern)[line["name"]]["length"]
                        self.assertAlmostEqual(length, line["length_mm"], delta=0.002)
                        # pattern.create's native readback bound for curved lines (dispatcher)
                        if ref["curved"]:
                            self.assertTrue(ref["chord_mm"] * (1 - 1e-4) - 0.1 <= length <= ref["chord_mm"] * 1.6, line["name"])

    def test_seam_references_lengths_and_steps_agree(self):
        for name, _, _, plan in self.each():
            patterns = plan["patterns"]
            used = set()
            sew_steps = [s["args"] for s in plan["steps"] if s["kind"] == "sewing.create"]
            self.assertEqual(len(sew_steps), len(plan["seams"]))
            for seam, args in zip(plan["seams"], sew_steps):
                with self.subTest(name, seam=seam["name"]):
                    a, b = patterns[seam["a"]["pattern_order"]], patterns[seam["b"]["pattern_order"]]
                    self.assertLess(seam["a"]["line"], len(a["lines"]))
                    self.assertLess(seam["b"]["line"], len(b["lines"]))
                    self.assertEqual(a["lines"][seam["a"]["line"]]["name"], seam["a"]["line_name"])
                    self.assertEqual(b["lines"][seam["b"]["line"]]["name"], seam["b"]["line_name"])
                    for key in ((seam["a"]["pattern_order"], seam["a"]["line"]), (seam["b"]["pattern_order"], seam["b"]["line"])):
                        self.assertNotIn(key, used, "a line is sewn twice")
                        used.add(key)
                    la = md_lines(a)[seam["a"]["line_name"]]["length"]
                    lb = md_lines(b)[seam["b"]["line_name"]]["length"]
                    expected = la * (1 + (seam["intended_ease_pct"] or 0) / 100)
                    self.assertAlmostEqual(lb, expected, delta=0.5)
                    self.assertEqual(args, {"pattern_a": a["index"], "line_a": seam["a"]["line"], "pattern_b": b["index"],
                                            "line_b": seam["b"]["line"], "direction_a": seam["direction_a"], "direction_b": seam["direction_b"]})

    def test_side_inseam_outseam_and_dart_pairs(self):
        for name, garment, _, plan in self.each():
            kinds = {s["name"]: s for s in plan["seams"]}
            with self.subTest(name):
                if garment == "trousers":
                    self.assertTrue({"inseam-l", "inseam-r", "outseam-l", "outseam-r", "centre-front", "centre-back"} <= set(kinds))
                if garment in ("pencil_skirt", "fitted_bodice") or (garment == "trousers" and plan["options"]["front_dart_mm"]):
                    self.assertTrue(any(s["kind"] == "dart" for s in plan["seams"]))
                for seam in plan["seams"]:
                    if seam["kind"] == "dart":
                        self.assertEqual(seam["a"]["pattern_order"], seam["b"]["pattern_order"])
                        self.assertAlmostEqual(seam["length_a_mm"], seam["length_b_mm"], delta=0.01)
                    elif seam["intended_ease_pct"] is None:
                        self.assertAlmostEqual(seam["length_a_mm"], seam["length_b_mm"], delta=0.01)

    def test_sleeve_cap_ease_from_outlines(self):
        sleeved = [(n, p) for n, g, _, p in self.each() if any("Sleeve" in pt["name"] for pt in p["patterns"])]
        self.assertEqual(len(sleeved), 3 * 3 + 1)
        for name, plan in sleeved:
            configured = plan["options"]["cap_ease_pct"]
            for side in ("l", "r"):
                with self.subTest(name, side=side):
                    seams = {s["name"]: s for s in plan["seams"]}
                    arm = cap = 0.0
                    for part in ("front", "back"):
                        seam = seams["armhole-%s-%s" % (part, side)]
                        body = md_lines(plan["patterns"][seam["a"]["pattern_order"]])[seam["a"]["line_name"]]["length"]
                        sleeve = md_lines(plan["patterns"][seam["b"]["pattern_order"]])[seam["b"]["line_name"]]["length"]
                        self.assertAlmostEqual(100 * (sleeve / body - 1), configured, delta=0.05)
                        arm, cap = arm + body, cap + sleeve
                    self.assertTrue(-0.01 <= 100 * (cap / arm - 1) <= 8.01)

    def test_cap_ease_option_range(self):
        for ease in (0, 4, 8):
            plan = blocks.draft("tshirt", WOMEN_M, {"cap_ease_pct": ease})
            self.assertTrue(plan["checks"]["passed"])
            self.assertAlmostEqual(plan["checks"]["sleeve_cap_ease"]["sleeves"]["l"]["total_ease_pct"], ease, delta=0.01)
        with self.assertRaises(DraftError):
            blocks.draft("tshirt", WOMEN_M, {"cap_ease_pct": 9})

    def test_directions_follow_the_orientation_rule(self):
        for name, _, _, plan in self.each():
            for seam in plan["seams"]:
                with self.subTest(name, seam=seam["name"]):
                    oa = signed_area(md_points(plan["patterns"][seam["a"]["pattern_order"]])) > 0
                    ob = signed_area(md_points(plan["patterns"][seam["b"]["pattern_order"]])) > 0
                    self.assertEqual((seam["direction_a"], seam["direction_b"]), (True, oa != ob))

    def test_steps_validate_against_the_command_catalog(self):
        catalog = blocks_schema.load_catalog()
        for name, _, _, plan in self.each():
            with self.subTest(name):
                self.assertEqual(blocks_schema.validate_steps(plan["steps"], catalog), [])
                kinds = [s["kind"] for s in plan["steps"]]
                n = len(plan["patterns"])
                self.assertEqual(kinds[:3], ["document.open", "avatar.import", "arrangement.list"])
                self.assertEqual(kinds[3:3 + n], ["pattern.create"] * n)
                self.assertEqual(kinds[3 + n:3 + 2 * n], ["arrangement.set"] * n)
                self.assertEqual(kinds[-1], "simulation.run")
                self.assertLess(max(i for i, k in enumerate(kinds) if k == "sewing.create"), kinds.index("fabric.add"))

    def test_determinism(self):
        for garment, options in CASES:
            first = blocks.draft(garment, WOMEN_M, options)
            shuffled = dict(reversed(list(WOMEN_M.items())))
            self.assertEqual(json.dumps(first), json.dumps(blocks.draft(garment, shuffled, copy.deepcopy(options))))


class DirectionRuleOnLiveRecipesTests(unittest.TestCase):
    """The live-proven T-shirt (tshirt-219b) and jacket (jacket-v3k) recipes fix the semantics: direction
    false reverses a line and sewing.create joins the traversal starts. Under that reading every seam
    joins geometrically corresponding corners; under the opposite reading none does."""

    def recipe(self, name):
        steps = json.loads((ROOT / "acceptance" / name).read_text())
        outlines = [[(p["x"], p["y"], p["kind"]) for p in s["args"]["outline"]] for s in steps if s["tool"] == "md_pattern_create"]
        names = [s["args"]["name"] for s in steps if s["tool"] == "md_pattern_create"]
        seams = [s["args"] for s in steps if s["tool"] == "md_sewing_create"]
        return outlines, names, seams

    @staticmethod
    def ends(outline, line, forward):
        pts = outline_lines(outline)[line]["points"]
        return (pts[0], pts[-1]) if forward else (pts[-1], pts[0])

    def corresponding(self, names, outlines, seam, flip=False):
        """Do the joined ends correspond? Body-body: same height; body-sleeve: the body's upper end meets the
        cap top; sleeve-cuff: same x; collar: the neckline's shoulder end meets an inner collar corner."""
        a, b = seam["pattern_a"], seam["pattern_b"]
        sa = self.ends(outlines[a], seam["line_a"], seam["direction_a"])
        sb = self.ends(outlines[b], seam["line_b"], seam["direction_b"] != flip)
        kind = lambda n: next(k for k in ("Collar", "Cuff", "Sleeve", "Front", "Back") if k in n)  # noqa: E731
        ka, kb = kind(names[a]), kind(names[b])
        if {ka, kb} <= {"Front", "Back"} or ka == kb:
            return all(abs(p[1] - q[1]) < 1e-6 for p, q in zip(sa, sb))
        if kb == "Sleeve":
            upper = max(range(2), key=lambda i: sa[i][1])
            top = max((p for p in outlines[b] if p[2] == "corner"), key=lambda p: p[1])
            return sb[upper] == (top[0], top[1])
        if kb == "Cuff":
            return all(abs(p[0] - q[0]) < 1e-6 for p, q in zip(sa, sb))
        if kb == "Collar":
            # The stand collar is the neckline unrolled from the left CF to the right CF, face up like the
            # bodies: joined ends keep their left-to-right order.
            return (sa[0][0] < sa[1][0]) == (sb[0][0] < sb[1][0])
        raise AssertionError((names[a], names[b]))

    def test_recipes_satisfy_rule_and_corner_correspondence(self):
        for recipe, count in (("tshirt-recipe.json", 10), ("jacket-recipe.json", 17)):
            outlines, names, seams = self.recipe(recipe)
            self.assertEqual(len(seams), count)
            for seam in seams:
                with self.subTest(recipe, seam=seam):
                    oa, ob = signed_area(outlines[seam["pattern_a"]]) > 0, signed_area(outlines[seam["pattern_b"]]) > 0
                    self.assertEqual((seam["direction_a"], seam["direction_b"]), (True, oa != ob))
                    self.assertTrue(self.corresponding(names, outlines, seam))
                    self.assertFalse(self.corresponding(names, outlines, seam, flip=True))

    def test_tshirt_plan_reproduces_the_live_sewing_graph(self):
        _, _, live = self.recipe("tshirt-recipe.json")
        plan = blocks.draft("tshirt", WOMEN_M)

        def normal(args):
            a, b = (args["pattern_a"], args["line_a"]), (args["pattern_b"], args["line_b"])
            return (min(a, b), max(a, b), args["direction_a"], args["direction_b"])
        drafted = [s["args"] for s in plan["steps"] if s["kind"] == "sewing.create"]
        self.assertEqual(sorted(map(normal, drafted)), sorted(map(normal, live)))
        self.assertEqual([p["name"] for p in plan["patterns"]], ["TShirt_Front", "TShirt_Back", "TShirt_Sleeve_L", "TShirt_Sleeve_R"])


class MeasurementAndOptionTests(unittest.TestCase):
    def test_missing_and_null_measurements_are_listed(self):
        body = dict(WOMEN_M, neck_girth=None)
        del body["chest_girth"]
        with self.assertRaises(MissingMeasurementsError) as caught:
            blocks.draft("tshirt", body)
        self.assertEqual(caught.exception.missing, ["chest_girth", "neck_girth"])
        self.assertIn("chest_girth, neck_girth", str(caught.exception))
        with self.assertRaises(MissingMeasurementsError) as caught:
            blocks.draft("trousers", {"waist_girth": 700})
        self.assertIn("inseam", caught.exception.missing)

    def test_required_keys_depend_on_options(self):
        body = {k: v for k, v in WOMEN_M.items() if k not in ("knee_height", "arm_length", "upper_arm_girth", "wrist_girth")}
        self.assertTrue(blocks.draft("pencil_skirt", body, {"length_mm": 600})["checks"]["passed"])
        self.assertTrue(blocks.draft("fitted_bodice", body)["checks"]["passed"])
        with self.assertRaises(MissingMeasurementsError):
            blocks.draft("fitted_bodice", body, {"sleeves": True})

    def test_invalid_values_and_unknown_options_are_refused(self):
        with self.assertRaises(DraftError):
            blocks.draft("tshirt", dict(WOMEN_M, chest_girth=-5))
        with self.assertRaises(DraftError):
            blocks.draft("tshirt", dict(WOMEN_M, chest_girth=True))
        with self.assertRaises(DraftError):
            blocks.draft("tshirt", WOMEN_M, {"body_eas_mm": 80})
        with self.assertRaises(DraftError):
            blocks.draft("tshirt", WOMEN_M, {"base_index": 2})            # scene_setup needs an empty scene
        with self.assertRaises(DraftError):
            blocks.draft("skirt", WOMEN_M)
        self.assertEqual(blocks.draft("tshirt", dict(WOMEN_M, chest=900))["measurements_unrecognized"], ["chest"])

    def test_optional_measurements_are_used_or_reported_as_derived(self):
        plan = blocks.draft("fitted_bodice", WOMEN_M)
        self.assertEqual(set(plan["measurements_derived"]), {"across_back", "bust_point_distance"})
        plan = blocks.draft("fitted_bodice", dict(WOMEN_M, across_back=350, bust_point_distance=190))
        self.assertEqual(plan["measurements_derived"], {})
        self.assertEqual(plan["measurements_used"]["bust_point_distance"], 190.0)
        self.assertTrue(plan["checks"]["passed"])

    def test_options_change_the_draft(self):
        base = blocks.draft("tshirt", WOMEN_M)
        long = blocks.draft("tshirt", WOMEN_M, {"length_mm": 700, "sleeve_length_mm": 560, "body_ease_mm": 160})
        self.assertAlmostEqual(plan_girth(long, "chest"), WOMEN_M["chest_girth"] + 160, delta=1.0)
        self.assertGreater(long["patterns"][0]["dimensions"]["height_mm"], base["patterns"][0]["dimensions"]["height_mm"])
        self.assertGreater(long["patterns"][2]["dimensions"]["height_mm"], base["patterns"][2]["dimensions"]["height_mm"])
        flared = blocks.draft("a_line_skirt", WOMEN_M, {"flare_mm": 600})
        self.assertGreater(flared["options"]["hem_girth_mm"], blocks.draft("a_line_skirt", WOMEN_M)["options"]["hem_girth_mm"] + 400)
        wide = blocks.draft("trousers", WOMEN_M, {"hem_width_mm": 560})
        hem = sum(md_lines(p)["hem"]["length"] for p in wide["patterns"][:3:2])
        self.assertAlmostEqual(hem, 560, delta=1.0)
        cropped = blocks.draft("trousers", WOMEN_M, {"length_mm": 800})
        self.assertAlmostEqual(cropped["options"]["length_mm"], 800, delta=0.01)
        self.assertTrue(all(p["checks"]["passed"] for p in (long, flared, wide, cropped)))

    def test_base_index_and_optional_steps(self):
        plan = blocks.draft("pencil_skirt", WOMEN_M, {"scene_setup": False, "base_index": 3, "fabric": False, "simulate": False,
                                                      "particle_distance_mm": None})
        kinds = {s["kind"] for s in plan["steps"]}
        self.assertEqual(kinds, {"pattern.create", "arrangement.set", "sewing.create"})
        self.assertEqual([p["index"] for p in plan["patterns"]], [3, 4])
        self.assertEqual({s["args"]["pattern_a"] for s in plan["steps"] if s["kind"] == "sewing.create"}, {3, 4})
        self.assertEqual(blocks_schema.validate_steps(plan["steps"]), [])

    def test_auto_adjustments_are_reported(self):
        tight = dict(WOMEN_M, upper_arm_girth=380)                   # bicep + 100 mm exceeds the armhole
        plan = blocks.draft("tshirt", tight)
        self.assertLess(plan["options"]["sleeve_ease_mm"], 100)
        self.assertTrue(any("sleeve ease reduced" in a for a in plan["assumptions"]))
        with self.assertRaises(DraftError):                          # explicit ease is used as given
            blocks.draft("tshirt", tight, {"sleeve_ease_mm": 100})
        plan = blocks.draft("trousers", dict(WOMEN_M, thigh_girth=650))
        self.assertTrue(plan["checks"]["passed"])
        self.assertTrue(any("forks widened" in a for a in plan["assumptions"]))


class ArrangementTests(unittest.TestCase):
    def test_fv21_table_matches_the_live_arrangement_list(self):
        reply = json.loads((ROOT / "evidence/live/tshirt-219b-02-arrangements.json").read_text())
        live = [a["native"]["ArrangementName"] for a in reply["results"][0]["result"]["arrangements"]]
        self.assertEqual(list(FV21_ARRANGEMENT_NAMES), live)
        self.assertEqual(blocks.normalize_arrangement(reply), {n: i for i, n in enumerate(live)})

    def test_points_resolve_by_name_and_missing_names_fail(self):
        plan = blocks.draft("tshirt", WOMEN_M)
        self.assertEqual([(a["point_name"], a["arrangement_index"]) for a in plan["arrangement"]],
                         [("Body_Front_Center_3", 61), ("Body_Back_Center_3", 44), ("Arm_Outside_2_L", 20), ("Arm_Outside_2_R", 21)])
        custom = [{"index": i + 5, "name": n} for i, n in enumerate(FV21_ARRANGEMENT_NAMES)]
        shifted = blocks.draft("tshirt", WOMEN_M, arrangement_points=custom)
        self.assertEqual(shifted["arrangement"][0]["arrangement_index"], 66)
        with self.assertRaises(DraftError) as caught:
            blocks.draft("trousers", WOMEN_M, arrangement_points={"Leg_Skirt_Front_L": 1})
        self.assertIn("Leg_Skirt_Back_R", str(caught.exception))
        moved = blocks.draft("pencil_skirt", WOMEN_M, {"arrangement_overrides": {"front": "Body_Front_Waist"}})
        self.assertEqual(moved["arrangement"][0]["arrangement_index"], 62)
        with self.assertRaises(DraftError):
            blocks.draft("pencil_skirt", WOMEN_M, {"arrangement_overrides": {"sleeve": "Body_Front_Waist"}})


class GeometryModelTests(unittest.TestCase):
    def test_area_matches_native_md_on_the_jacket(self):
        # Native GetPatternPieceArea readback, MD 2026.1.219 jacket fit sample (2026-10-07).
        native = {"Jacket_Front_L": 188132.25, "Jacket_Back": 361696.3125, "Jacket_Sleeve_L": 154222.359375, "Jacket_Collar": 18476.3984375}
        steps = json.loads((ROOT / "acceptance/jacket-recipe.json").read_text())
        for step in steps:
            if step["tool"] != "md_pattern_create" or step["args"]["name"] not in native:
                continue
            outline = step["args"]["outline"]
            corners = [i for i, p in enumerate(outline) if p["kind"] == "corner"]
            edges = []
            for k, start in enumerate(corners):
                end = corners[(k + 1) % len(corners)] if k + 1 < len(corners) else len(outline)
                edges.append(Edge("l%d" % k, "c%d" % k, (outline[start]["x"], outline[start]["y"]),
                                  [(p["x"], p["y"]) for p in outline[start + 1:end]]))
            area = Piece("p", step["args"]["name"], edges).area()
            self.assertAlmostEqual(area / native[step["args"]["name"]], 1.0, delta=2e-4, msg=step["args"]["name"])

    def test_mirrored_pieces_keep_names_lengths_and_orientation(self):
        plan = blocks.draft("trousers", WOMEN_M)
        fl, fr = plan["patterns"][0], plan["patterns"][1]
        self.assertEqual(sorted(l["name"] for l in fl["lines"]), sorted(l["name"] for l in fr["lines"]))
        for line in fl["lines"]:
            twin = next(l for l in fr["lines"] if l["name"] == line["name"])
            self.assertAlmostEqual(line["length_mm"], twin["length_mm"], delta=0.002)
        self.assertEqual(fl["lines"][0]["name"], "hem")
        self.assertEqual(fr["lines"][0]["name"], "hem")


class SchemaValidatorTests(unittest.TestCase):
    def setUp(self):
        self.plan = blocks.draft("pencil_skirt", WOMEN_M)

    def broken(self, mutate):
        steps = copy.deepcopy(self.plan["steps"])
        mutate(steps)
        return blocks_schema.validate_steps(steps)

    def test_validator_catches_contract_violations(self):
        def find(steps, kind):
            return next(s for s in steps if s["kind"] == kind)
        self.assertTrue(self.broken(lambda s: find(s, "sewing.create")["args"].update(line_a=-1)))
        self.assertTrue(self.broken(lambda s: find(s, "sewing.create")["args"].update(direction_a=1)))
        self.assertTrue(self.broken(lambda s: find(s, "sewing.create")["args"].pop("pattern_b")))
        self.assertTrue(self.broken(lambda s: find(s, "pattern.create")["args"].update(colour="red")))
        self.assertTrue(self.broken(lambda s: find(s, "pattern.create")["args"]["outline"][0].update(kind="bezier")))
        self.assertTrue(self.broken(lambda s: find(s, "pattern.create")["args"].update(outline=[{"x": 0, "y": 0}] * 2)))
        self.assertTrue(self.broken(lambda s: find(s, "arrangement.set")["args"].update(shape_style="Round")))
        self.assertTrue(self.broken(lambda s: find(s, "simulation.run")["args"].update(total_steps=6000)))
        self.assertTrue(self.broken(lambda s: find(s, "fabric.assign")["args"].update(fabric_index="${STEP:nope.index}")))
        self.assertTrue(self.broken(lambda s: s[4].update(id=s[3]["id"])))
        self.assertTrue(self.broken(lambda s: s[3].update(kind="pattern.make")))
        self.assertEqual(self.broken(lambda s: find(s, "simulation.run")["args"].update(timeout_ms=60000)), [])
        with self.assertRaises(ValueError):
            blocks_schema.validate({"type": "string", "pattern": "^a"}, "a")


class CliTests(unittest.TestCase):
    def test_cli_prints_plan_steps_and_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            body, opts = Path(tmp, "m.json"), Path(tmp, "o.json")
            body.write_text(json.dumps(WOMEN_M))
            opts.write_text(json.dumps({"simulate": False}))
            run = subprocess.run([sys.executable, "-m", "garments.blocks", "--garment", "a_line_skirt", "--measurements", str(body),
                                  "--options", str(opts)], cwd=ROOT, capture_output=True, text=True, timeout=120)
            self.assertEqual(run.returncode, 0, run.stderr)
            plan = json.loads(run.stdout)
            self.assertEqual(plan["garment"], "a_line_skirt")
            self.assertNotIn("simulation.run", [s["kind"] for s in plan["steps"]])
            run = subprocess.run([sys.executable, "-m", "garments.blocks", "--garment", "trousers", "--measurements", str(body),
                                  "--steps-only"], cwd=ROOT, capture_output=True, text=True, timeout=120)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(json.loads(run.stdout)[3]["kind"], "pattern.create")
            body.write_text(json.dumps({"waist_girth": 700}))
            run = subprocess.run([sys.executable, "-m", "garments.blocks", "--garment", "pencil_skirt", "--measurements", str(body)],
                                 cwd=ROOT, capture_output=True, text=True, timeout=120)
            self.assertEqual(run.returncode, 1)
            self.assertEqual(json.loads(run.stderr)["missing"], ["hip_girth", "waist_height", "hip_height", "knee_height"])


if __name__ == "__main__":
    unittest.main()
