"""Tape-measure avatar measurements (qa/avatar_measure.py) on synthetic shapes with known answers."""
import contextlib
import io
import json
import math
from pathlib import Path
import sys
import tempfile
import time
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "qa"))
import avatar_measure as am  # noqa: E402
import mesh_io  # noqa: E402

SAMPLE = ROOT / "artifacts/fit-samples-1007/jacket-avatar.obj"


def prism(outline, y0, y1, rings=2):
    """Closed vertical prism over a 2D outline (x, z) that is star-shaped about its mean, `rings` levels."""
    outline = np.asarray(outline, float)
    n = len(outline)
    levels = np.linspace(y0, y1, rings)
    centre = outline.mean(axis=0)
    verts = np.vstack([np.column_stack([outline[:, 0], np.full(n, y), outline[:, 1]]) for y in levels]
                      + [[[centre[0], y0, centre[1]], [centre[0], y1, centre[1]]]])
    tris = []
    for r in range(rings - 1):
        for i in range(n):
            a, b = r * n + i, r * n + (i + 1) % n
            tris += [(a, b + n, b), (a, a + n, b + n)]
    bottom, top = rings * n, rings * n + 1
    for i in range(n):
        tris += [(bottom, i, (i + 1) % n), (top, (rings - 1) * n + (i + 1) % n, (rings - 1) * n + i)]
    return verts, np.array(tris)


def ellipse(a, b, n, cx=0.0, cz=0.0):
    t = 2 * np.pi * np.arange(n) / n
    return np.column_stack([cx + a * np.cos(t), cz + b * np.sin(t)])


def merge(*parts):
    verts, tris, offset = [], [], 0
    for v, t in parts:
        verts.append(v)
        tris.append(t + offset)
        offset += len(v)
    return np.concatenate(verts), np.concatenate(tris)


def body(verts, tris):
    return am.Body(verts, tris, np.eye(3), "body", {"up": "+y", "front": "+z", "anatomical_left": "+x"})


def obj_text(groups):
    lines, offset = [], 0
    for name, verts, tris in groups:
        lines += [f"v {x:.6f} {y:.6f} {z:.6f}" for x, y, z in verts]
        lines.append(f"g {name}")
        lines += [f"f {a + 1 + offset} {b + 1 + offset} {c + 1 + offset}" for a, b, c in tris]
        offset += len(verts)
    return "\n".join(lines) + "\n"


class GirthTests(unittest.TestCase):
    def test_elliptic_cylinder_girth_matches_ramanujan(self):
        a, b = 160.0, 110.0
        v, t = prism(ellipse(a, b, 512), 0, 1000, rings=5)
        loops = body(v, t).horizontal(437.0)
        self.assertEqual(len(loops), 1)
        h = ((a - b) / (a + b)) ** 2
        exact = math.pi * (a + b) * (1 + 3 * h / (10 + math.sqrt(4 - 3 * h)))
        self.assertLess(abs(loops[0].girth / exact - 1), 0.005)
        self.assertLess(abs(loops[0].girth / exact - 1), 1e-4)

    def test_tape_bridges_concave_waist_of_a_peanut_section(self):
        r, d = 60.0, 45.0
        angles = np.linspace(-np.pi, np.pi, 2048, endpoint=False)
        # Union outline of two circles centred at x = +-d (concave pinch at x = 0); its hull is a stadium.
        arcs = [np.column_stack([c + r * np.cos(angles), r * np.sin(angles)]) for c in (d, -d)]
        outline = np.concatenate([arc[np.hypot(arc[:, 0] + c, arc[:, 1]) >= r] for arc, c in zip(arcs, (d, -d))])
        outline = outline[np.argsort(np.arctan2(outline[:, 1], outline[:, 0]))]
        v, t = prism(outline, 0, 500)
        loop, = body(v, t).horizontal(250.0)
        self.assertAlmostEqual(loop.girth, 2 * math.pi * r + 4 * d, delta=0.002 * (2 * math.pi * r + 4 * d))
        self.assertGreater(am.perimeter(loop.plane[np.argsort(np.arctan2(loop.plane[:, 1], loop.plane[:, 0]))]), loop.girth)

    def test_perpendicular_section_of_tilted_cylinder(self):
        v, t = prism(ellipse(40.0, 40.0, 256), -300, 300, rings=7)
        angle = math.radians(40)
        rotation = np.array([[math.cos(angle), -math.sin(angle), 0], [math.sin(angle), math.cos(angle), 0], [0, 0, 1]])
        tilted = v @ rotation.T
        axis = rotation @ np.array([0.0, 1.0, 0.0])
        loops = body(tilted, t).section(axis * 100.0, axis)
        self.assertEqual(len(loops), 1)
        self.assertAlmostEqual(loops[0].girth, 2 * math.pi * 40.0, delta=0.01)


class LandmarkTests(unittest.TestCase):
    def pants(self):
        legs = [prism(ellipse(70.0, 60.0, 128, cx=sign * 90.0), 0, 800, rings=17) for sign in (1, -1)]
        torso = prism(ellipse(180.0, 120.0, 256), 800, 1500, rings=15)
        return body(*merge(*legs, torso))

    def test_crotch_is_where_two_leg_loops_merge(self):
        m = am._Measurer(self.pants())
        self.assertTrue(m.legs())
        self.assertAlmostEqual(m.crotch_y, 800.0, delta=0.05)
        self.assertTrue(m.torso())

    def test_missing_arms_are_reported_not_invented(self):
        with self.assertRaisesRegex(am.MeasureError, "armpits"):
            am.measure_body(self.pants())

    def test_knee_point_and_first_turn_helpers(self):
        y = np.arange(0.0, 101.0)
        w = np.where(y < 60, 100 - y * 0.2, 88 - (y - 60) * 2.0)   # slope change at y = 60
        k, dist = am._corner(w, y, 0, 100, outward=True)
        self.assertEqual(y[k], 60)
        self.assertGreater(dist, 5)
        profile = np.array([30, 25, 21, 20, 22, 26, 30, 33, 34, 33, 31, 30, 31, 33, 36])
        ankle = am._first_turn(profile, 1, True, 0.10, 5)
        calf = am._first_turn(profile, ankle + 1, False, 0.03, 5)
        knee = am._first_turn(profile, calf + 1, True, 0.03, 5)
        self.assertEqual((ankle, calf, knee), (3, 8, 11))


class FrameTests(unittest.TestCase):
    def test_eyes_define_front_and_anatomical_left(self):
        column = prism(ellipse(100.0, 100.0, 96), 0, 1700, rings=171)
        eye = lambda x: (np.array([[x, 1650, -96], [x + 6, 1650, -96], [x, 1656, -96], [x, 1650, -102]], float),  # noqa: E731
                         np.array([[0, 1, 2], [0, 3, 1], [0, 2, 3], [1, 3, 2]]))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.obj"
            path.write_text(obj_text([("body", *column), ("eye_L", *eye(-35.0)), ("eye_R", *eye(29.0))]))
            mesh = mesh_io.read_obj(path)
        b = am.load_body(mesh)
        self.assertEqual((b.frame["front"], b.frame["anatomical_left"]), ("-z", "-x"))
        self.assertNotIn("feet_check", b.frame)
        canonical = b.to_canonical(np.array([[-35.0, 1650.0, -96.0]]))[0]
        self.assertGreater(canonical[2], 0)     # eyes are in front
        self.assertGreater(canonical[0], 0)     # eye_L sits on the anatomical left
        np.testing.assert_allclose(b.to_world(canonical), [-35.0, 1650.0, -96.0])


class RegionTests(unittest.TestCase):
    MODEL = {
        "rotation": np.eye(3).tolist(), "centre_x": 0.0, "crotch_y": 800.0,
        "bands": {"head": [1500, 1700], "neck": [1450, 1500], "shoulder": [1300, 1450], "chest": [1150, 1300],
                  "waist": [1000, 1150], "hip": [800, 1000], "thigh": [450, 800], "knee": [400, 450],
                  "lower_leg": [80, 400], "foot": [0, 80]},
        "torso": [[800, 0, 0, 130], [1500, 0, 0, 130]],
        "arms": {side: {"origin": [sign * 180, 1420, 0], "direction": [sign * 0.6, -0.8, 0], "t_elbow": 260, "t_wrist": 520,
                        "t_tip": 700, "radius": [[0, 40], [700, 25]]} for side, sign in (("left", 1), ("right", -1))},
    }

    def test_points_get_body_regions(self):
        arm = lambda sign, t: [sign * (180 + 0.6 * t), 1420 - 0.8 * t, 0]  # noqa: E731
        points = np.array([[0, 1200, 120], [150, 1250, 0], arm(1, 100), arm(1, 400), arm(1, 650), arm(-1, 100),
                           [-90, 600, 0], [90, 50, 0], [0, 1600, 0], [0, 1475, 20]], float)
        expected = ["chest", "chest", "upper_arm_left", "forearm_left", "hand_left", "upper_arm_right",
                    "thigh_right", "foot_left", "head", "neck"]
        self.assertEqual(am.classify_points(points, self.MODEL), expected)
        self.assertEqual(am.facing(np.array([[0, 1200, 120], [0, 1200, -120]], float), self.MODEL), ["front", "back"])


def run_cli(argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = am.main([str(a) for a in argv])
    return code, json.loads(out.getvalue())


class CliTests(unittest.TestCase):
    def test_errors_exit_2_with_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            sphere_like = prism(ellipse(100.0, 100.0, 64), 0, 200, rings=3)
            path = Path(tmp) / "blob.obj"
            path.write_text(obj_text([("body", *sphere_like)]))
            for argv in ([], ["--avatar", Path(tmp) / "missing.obj"], ["--avatar", path]):
                code, report = run_cli(argv)
                self.assertEqual(code, 2, argv)
                self.assertIn("error", report)


@unittest.skipUnless(SAMPLE.is_file(), "real FV2.1 avatar sample not present")
class RealAvatarSmokeTest(unittest.TestCase):
    def test_fv21_mannequin_is_plausible_adult_female(self):
        started = time.perf_counter()
        code, r = run_cli(["--avatar", SAMPLE])
        elapsed = time.perf_counter() - started
        self.assertEqual(code, 0, r.get("missing_required"))
        self.assertEqual((r["frame"]["front"], r["frame"]["anatomical_left"], r["frame"]["feet_check"]), ("+z", "+x", "agrees"))
        ranges = {"height": (1600, 1850), "chest_girth": (760, 960), "waist_girth": (560, 760), "hip_girth": (860, 1060),
                  "neck_girth": (300, 420), "shoulder_width": (330, 420), "inseam": (720, 900), "arm_length": (480, 640),
                  "wrist_girth": (130, 175), "upper_arm_girth": (210, 320), "thigh_girth": (480, 640), "ankle_girth": (180, 250)}
        for key, (low, high) in ranges.items():
            self.assertTrue(low <= r[key] <= high, (key, r[key]))
        self.assertLess(r["waist_girth"], r["chest_girth"])
        self.assertLess(r["chest_girth"], r["hip_girth"])
        order = ("knee_height", "crotch_height", "hip_height", "waist_height", "chest_height", "shoulder_height", "neck_base_height", "height")
        heights = [r[k] for k in order]
        self.assertEqual(heights, sorted(heights))
        self.assertLess(elapsed, 3.0)


if __name__ == "__main__":
    unittest.main()
