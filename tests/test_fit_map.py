"""Offline fit map (qa/fit_map.py) and OBJ loader (qa/mesh_io.py) on synthetic meshes with known answers."""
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
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "qa"))
import fit_map  # noqa: E402
import mesh_io  # noqa: E402

SAMPLES = ROOT / "artifacts/fit-samples-1007"
# Pattern areas MD reported for the sample drape (fit.capture of 2026-10-07).
SAMPLE_PATTERNS = [
    ("Jacket_Front_L", 188132.25), ("Jacket_Front_R", 188131.78125), ("Jacket_Back", 361696.3125),
    ("Jacket_Sleeve_L", 154222.359375), ("Jacket_Sleeve_R", 154222.234375), ("Jacket_Collar", 18476.3984375),
    ("Jacket_Cuff_L", 14999.9951171875), ("Jacket_Cuff_R", 14999.9951171875), ("Jacket_Pocket_L", 23200.001953125),
    ("Jacket_Pocket_R", 23200.005859375),
]


def grid(width, height, step):
    """Vertices (x, y) of a regular grid and its triangles."""
    nx, ny = int(round(width / step)) + 1, int(round(height / step)) + 1
    xs, ys = np.meshgrid(np.linspace(0, width, nx), np.linspace(0, height, ny))
    points = np.column_stack([xs.ravel(), ys.ravel()])
    tris = []
    for j in range(ny - 1):
        for i in range(nx - 1):
            a, b, c, d = j * nx + i, j * nx + i + 1, (j + 1) * nx + i + 1, (j + 1) * nx + i
            tris += [(a, b, c), (a, c, d)]
    return points, np.array(tris)


def obj_text(pieces):
    """pieces: list of (group, vertices (N,3), uvs (N,2), tris (T,3)); one vt per v, faces v/vt."""
    lines, offset = [], 0
    for group, verts, uvs, tris in pieces:
        lines += [f"v {x:.6f} {y:.6f} {z:.6f}" for x, y, z in verts]
        lines += [f"vt {u:.9f} {v:.9f}" for u, v in uvs]
        lines.append(f"g {group}")
        lines += [f"f {a + 1 + offset}/{a + 1 + offset} {b + 1 + offset}/{b + 1 + offset} {c + 1 + offset}/{c + 1 + offset}" for a, b, c in tris]
        offset += len(verts)
    return "\n".join(lines) + "\n"


def sphere(radius, rings=48, segments=96):
    """Closed UV sphere centred at the origin with outward (counter-clockwise from outside) winding."""
    verts = [(0.0, radius, 0.0)]
    for i in range(1, rings):
        theta = math.pi * i / rings
        for j in range(segments):
            phi = 2 * math.pi * j / segments
            verts.append((radius * math.sin(theta) * math.cos(phi), radius * math.cos(theta), radius * math.sin(theta) * math.sin(phi)))
    verts.append((0.0, -radius, 0.0))
    tris = []
    ring = lambda i, j: 1 + (i - 1) * segments + j % segments  # noqa: E731
    for j in range(segments):
        tris.append((0, ring(1, j + 1), ring(1, j)))
        tris.append((len(verts) - 1, ring(rings - 1, j), ring(rings - 1, j + 1)))
    for i in range(1, rings - 1):
        for j in range(segments):
            tris += [(ring(i, j), ring(i, j + 1), ring(i + 1, j + 1)), (ring(i, j), ring(i + 1, j + 1), ring(i + 1, j))]
    verts, tris = np.array(verts), np.array(tris)
    a, b, c = (verts[tris[:, k]] for k in range(3))
    if (a * np.cross(b, c)).sum() < 0:
        tris = tris[:, ::-1]
    return verts, tris


def run(argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = fit_map.main([str(a) for a in argv])
    return code, json.loads(out.getvalue())


class MeshIoTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def obj(self, text):
        path = self.root / "m.obj"
        path.write_text(text)
        return mesh_io.read_obj(path)

    def test_groups_quads_negative_indices_and_uvs(self):
        mesh = self.obj("v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\ng A\nf 1/1 2/2 3/3 4/4\ng B\nf -4/-4 -2/-2 -1/-1\n")
        self.assertEqual(mesh.group_names, ["A", "B"])
        self.assertEqual(mesh.tri_v.tolist(), [[0, 1, 2], [0, 2, 3], [0, 2, 3]])
        self.assertEqual(mesh.tri_group.tolist(), [0, 0, 1])
        self.assertEqual(mesh.tri_vt.tolist(), mesh.tri_v.tolist())

    def test_vertex_normal_only_faces_and_default_group(self):
        mesh = self.obj("v 0 0 0\nv 1 0 0\nv 0 1 0\nvn 0 0 1\nf 1//1 2//1 3//1\n")
        self.assertIsNone(mesh.tri_vt)
        self.assertEqual(mesh.group_names, ["(default)"])

    def test_malformed_records_are_errors(self):
        for text in ("v 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", "v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 4\n",
                     "v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2\n", "v 0 0 x\nv 1 0 0\nv 0 1 0\nf 1 2 3\n",
                     "v 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nf 1/1 2 3\n", "v 0 0 0\nv nan 0 0\nv 0 1 0\nf 1 2 3\n"):
            with self.assertRaises(ValueError, msg=text):
                self.obj(text)

    def test_connected_labels(self):
        labels = mesh_io.connected_labels(np.array([[0, 1], [1, 2], [4, 3], [6, 5], [5, 4]]), 8)
        self.assertEqual(labels.tolist(), [0, 0, 0, 3, 3, 3, 3, 7])


class StrainTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def write(self, pieces, patterns):
        (self.root / "garment.obj").write_text(obj_text(pieces))
        (self.root / "patterns.json").write_text(json.dumps({"patterns": patterns}))
        return ["--garment", self.root / "garment.obj", "--patterns", self.root / "patterns.json", "--out-prefix", self.root / "out" / "fit"]

    def test_uniform_stretch_gives_exact_principal_stretches(self):
        rest = np.array([[0.0, 0.0], [10.0, 0.0], [0.0, 10.0]])[None]
        world = np.array([[0.0, 0.0, 0.0], [11.0, 0.0, 0.0], [0.0, 0.0, 10.0]])[None]
        lam1, lam2, rest_area, world_area, valid = fit_map.principal_stretches(rest, world)
        self.assertAlmostEqual(lam1[0], 1.10, places=12)
        self.assertAlmostEqual(lam2[0], 1.00, places=12)
        self.assertAlmostEqual(rest_area[0], 50.0)
        self.assertAlmostEqual(world_area[0], 55.0)

    def test_pieces_are_drawn_upright_whatever_the_packed_uv_rotation(self):
        # Two vertical 100 x 200 mm panels (height = world y); B's UV island is packed upside down and turned 90 degrees.
        points, tris = grid(100, 200, 10)
        world = np.column_stack([points[:, 0], points[:, 1], np.zeros(len(points))])
        uv_a = points / 1000
        uv_b = np.column_stack([points[:, 1], 100 - points[:, 0]]) / 1000 + [0.3, 0]
        argv = self.write([("A", world, uv_a, tris), ("B", world + [300, 0, 0], uv_b, tris)],
                          [{"name": "A", "area_mm2": 20000}, {"name": "B", "area_mm2": 20000}])
        mesh = mesh_io.read_obj(argv[1])
        calibration = fit_map.calibrate(mesh, fit_map.load_patterns(argv[3]))
        for island in fit_map.upright_islands(mesh, calibration, ["A", "B"]):
            self.assertTrue(island["turned"])
            np.testing.assert_allclose(island["size"], [100, 200], atol=1e-6)
            tri = calibration["patterns"][island["name"]]["triangles"]
            height = mesh.vertices[mesh.tri_v[tri]][..., 1].reshape(-1)
            image_y = island["points"][..., 1].reshape(-1)
            # The highest point of the draped piece is drawn at the top of the image (smallest y).
            self.assertAlmostEqual(float(image_y[np.argmax(height)]), 0.0, places=6)
            self.assertAlmostEqual(float(image_y[np.argmin(height)]), 200.0, places=6)
        code, report = run(argv)
        self.assertEqual(code, 0)
        with Image.open(report["images"]["strain"]) as image:
            self.assertEqual(image.width, 1600)

    def test_long_narrow_piece_keeps_the_image_bounded(self):
        points, tris = grid(40, 1500, 10)
        world = np.column_stack([points[:, 0], points[:, 1], np.zeros(len(points))])
        argv = self.write([("Strap", world, points / 1000, tris)], [{"name": "Strap", "area_mm2": 60000}])
        code, report = run(argv)
        self.assertEqual(code, 0, report)
        with Image.open(report["images"]["strain"]) as image:
            self.assertLessEqual(image.height, fit_map.MAX_IMAGE_HEIGHT)

    def test_hotspot_on_triangles_draped_to_zero_area_has_a_finite_centroid(self):
        # Review finding: the centroid divided by the draped area, NaN for a collapsed cluster, and json.dumps refused NaN.
        points, tris = grid(100, 100, 10)
        world = np.column_stack([points[:, 0] * 1.2, np.zeros(len(points)), np.zeros(len(points))])  # stretched and flattened to a line
        argv = self.write([("Panel", world, points / 1000, tris)], [{"name": "Panel", "area_mm2": 10000}])
        code, report = run(argv)
        self.assertIn(code, (0, 1), report)
        self.assertTrue(all(math.isfinite(v) for h in report["strain"]["hotspots"] for v in h["centroid"]))

    def test_rotated_translated_mirrored_layout_recovers_scale_and_zero_strain(self):
        points, tris = grid(200, 100, 10)
        scale, angle = 1234.5, math.radians(33)
        rotation = np.array([[math.cos(angle), -math.sin(angle)], [math.sin(angle), math.cos(angle)]])
        uv_a = points @ rotation.T / scale + [0.4, 0.2]
        uv_b = points * [-1, 1] / scale + [0.9, 0.6]  # mirrored island
        # Draped copies: flat pieces rigidly placed in 3D (no deformation).
        world_a = np.column_stack([points[:, 0], np.full(len(points), 1000.0), points[:, 1]])
        world_b = np.column_stack([np.full(len(points), 50.0), points[:, 1] + 800, points[:, 0]])
        argv = self.write([("A", world_a, uv_a, tris), ("B", world_b, uv_b, tris)],
                          [{"index": 0, "name": "A", "area_mm2": 20000.0}, {"index": 1, "name": "B", "area_mm2": 20000.0}])
        code, report = run(argv)
        self.assertEqual(code, 0, report)
        for name in ("A", "B"):
            self.assertAlmostEqual(report["calibration"]["patterns"][name]["scale_mm_per_uv"], scale, places=2)
            self.assertLess(abs(report["strain"]["patterns"][name]["stretch_max_pct"]), 1e-3)
            self.assertLess(abs(report["strain"]["patterns"][name]["compression_p5_pct"]), 1e-3)
        self.assertEqual(report["calibration"]["flagged_patterns"], [])
        self.assertEqual(report["clearance"], {"available": False, "reason": "no --avatar given"})

    def test_half_stretched_piece_hotspot_area_and_gates(self):
        points, tris = grid(200, 100, 10)
        x = np.where(points[:, 0] > 100, 100 + (points[:, 0] - 100) * 1.1, points[:, 0])
        world = np.column_stack([x, points[:, 1], np.zeros(len(points))])
        trim = np.array([[0, 0, 0], [5, 0, 0], [0, 5, 0]], float)
        pieces = [("Panel", world, points / 1000.0, tris), ("Button_1", trim, np.zeros((3, 2)), np.array([[0, 1, 2]]))]
        argv = self.write(pieces, [{"index": 0, "name": "Panel", "area_mm2": 20000.0}])
        (self.root / "gates.json").write_text(json.dumps({"max_p95_strain_pct": 6, "max_strain_pct": 12}))
        code, report = run(argv + ["--profile", self.root / "gates.json"])
        self.assertEqual(code, 1)
        stats = report["strain"]["patterns"]["Panel"]
        self.assertAlmostEqual(stats["stretch_p95_pct"], 10.0, places=6)
        self.assertAlmostEqual(stats["stretch_p50_pct"], 0.0, places=6)
        self.assertAlmostEqual(stats["area_fraction_stretch_above_6pct"], 0.5, places=6)
        self.assertAlmostEqual(stats["area_change_pct"], 5.0, places=3)
        hotspot, = report["strain"]["hotspots"]
        self.assertEqual((hotspot["pattern"], hotspot["triangles"]), ("Panel", 200))
        self.assertAlmostEqual(hotspot["area_mm2"], 10000.0, places=3)
        self.assertIsNone(hotspot["region"])
        self.assertEqual(report["groups"]["ignored_groups"], [{"name": "Button_1", "triangles": 1}])
        gates = {g["gate"]: g["passed"] for g in report["gates"]}
        self.assertEqual(gates, {"max_p95_strain_pct": False, "max_strain_pct": True})
        with Image.open(report["images"]["strain"]) as image:
            self.assertEqual(image.width, 1600)

    def test_scale_outlier_is_flagged(self):
        points, tris = grid(100, 100, 10)
        world = np.column_stack([points, np.zeros(len(points))])
        pieces = [(name, world + [i * 300, 0, 0], points / 1000 + [i * 0.2, 0], tris) for i, name in enumerate("ABC")]
        argv = self.write(pieces, [{"name": "A", "area_mm2": 10000}, {"name": "B", "area_mm2": 10000}, {"name": "C", "area_mm2": 11000}])
        code, report = run(argv)
        self.assertEqual(code, 0)
        self.assertEqual(report["calibration"]["flagged_patterns"], ["C"])
        self.assertAlmostEqual(report["calibration"]["patterns"]["C"]["deviation_pct"], 100 * (math.sqrt(1.1) - 1), places=3)


class ClearanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.verts, cls.tris = sphere(100.0)
        cls.surface = fit_map.BodySurface(cls.verts, cls.tris)

    def test_signed_distance_matches_sphere_offsets(self):
        rng = np.random.default_rng(7)
        directions = rng.normal(size=(400, 3))
        directions /= np.linalg.norm(directions, axis=1)[:, None]
        offsets = rng.choice([-20.0, -5.0, -1.5, 0.5, 2.0, 10.0, 60.0, 400.0], size=400)
        points = directions * (100.0 + offsets)[:, None]
        distance = self.surface.signed_distance(points)
        # Inscribed polygonal sphere: deviation from the true sphere stays below the chord sagitta.
        np.testing.assert_allclose(distance, offsets, atol=0.25)

    def test_nearest_vertex_grid_is_exact(self):
        rng = np.random.default_rng(3)
        points = rng.uniform(-400, 400, size=(300, 3))
        index = fit_map.nearest_vertices(points, self.verts, 4.0)
        brute = np.linalg.norm(points[:, None] - self.verts[None], axis=2).argmin(axis=1)
        np.testing.assert_allclose(np.linalg.norm(points - self.verts[index], axis=1),
                                   np.linalg.norm(points - self.verts[brute], axis=1))

    def test_cli_penetration_report_and_gates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "avatar.obj").write_text("".join(f"v {x} {y} {z}\n" for x, y, z in self.verts) +
                                             "g body\n" + "".join(f"f {a + 1} {b + 1} {c + 1}\n" for a, b, c in self.tris))
            points, tris = grid(60, 60, 5)
            plane = np.column_stack([np.full(len(points), 98.0), points[:, 0] - 30, points[:, 1] - 30])
            (root / "garment.obj").write_text(obj_text([("Patch", plane, points / 1000.0, tris)]))
            (root / "patterns.json").write_text(json.dumps([{"index": 0, "name": "Patch", "area_mm2": 3600.0}]))
            (root / "gates.json").write_text(json.dumps({"max_penetration_vertices": 0, "min_clearance_mm": -5}))
            argv = ["--garment", root / "garment.obj", "--avatar", root / "avatar.obj", "--patterns", root / "patterns.json",
                    "--out-prefix", root / "fit", "--profile", root / "gates.json"]
            code, report = run(argv)
            self.assertEqual(code, 1, report.get("error"))
            stats = report["clearance"]["patterns"]["Patch"]
            expected = np.sqrt(98.0 ** 2 + (points[:, 0] - 30) ** 2 + (points[:, 1] - 30) ** 2) - 100.0
            self.assertAlmostEqual(stats["min_mm"], expected.min(), delta=0.25)
            self.assertEqual(stats["penetration_vertices"], int((expected < -1).sum()))
            self.assertEqual(stats["vertices"], len(points))
            self.assertEqual({g["gate"]: g["passed"] for g in report["gates"]}, {"max_penetration_vertices": False, "min_clearance_mm": True})
            kinds = [h["kind"] for h in report["clearance"]["hotspots"]]
            self.assertEqual(kinds, ["penetration", "tight"])
            self.assertFalse(report["body_regions"]["available"])
            self.assertIn("avatar measurement failed", report["body_regions"]["reason"])
            with Image.open(report["images"]["clearance"]) as image:
                self.assertEqual(image.width, 1600)


class CliErrorTests(unittest.TestCase):
    def test_input_errors_exit_2_with_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            points, tris = grid(20, 20, 10)
            (root / "g.obj").write_text(obj_text([("A", np.column_stack([points, np.zeros(len(points))]), points / 1000, tris)]))
            (root / "p.json").write_text(json.dumps([{"name": "A", "area_mm2": 400}]))
            (root / "bad.json").write_text(json.dumps({"max_wobble": 1}))
            (root / "pen.json").write_text(json.dumps({"min_clearance_mm": 0}))
            base = ["--garment", root / "g.obj", "--patterns", root / "p.json", "--out-prefix", root / "o"]
            cases = [["--patterns", root / "p.json", "--out-prefix", root / "o"],                        # missing --garment
                     ["--garment", root / "missing.obj", "--patterns", root / "p.json", "--out-prefix", root / "o"],
                     base + ["--profile", root / "bad.json"], base + ["--profile", root / "pen.json"],
                     ["--garment", root / "g.obj", "--patterns", root / "p.json", "--out-prefix", "relative/prefix"]]
            for argv in cases:
                code, report = run(argv)
                self.assertEqual(code, 2, argv)
                self.assertFalse(report["passed"])
                self.assertIn("error", report)
            (root / "p.json").write_text(json.dumps([{"name": "Other", "area_mm2": 400}]))
            code, report = run(base)
            self.assertEqual(code, 2)
            self.assertIn("no pattern name matches", report["error"])


@unittest.skipUnless((SAMPLES / "jacket-garment.obj").is_file() and (SAMPLES / "jacket-avatar.obj").is_file(),
                     "real MD jacket sample not present")
class RealSampleSmokeTest(unittest.TestCase):
    def test_jacket_sample_calibration_and_runtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            patterns = Path(tmp) / "patterns.json"
            patterns.write_text(json.dumps([{"index": i, "name": n, "area_mm2": a} for i, (n, a) in enumerate(SAMPLE_PATTERNS)]))
            started = time.perf_counter()
            code, report = run(["--garment", SAMPLES / "jacket-garment.obj", "--avatar", SAMPLES / "jacket-avatar.obj",
                                "--patterns", patterns, "--out-prefix", Path(tmp) / "jacket"])
            elapsed = time.perf_counter() - started
        self.assertEqual(code, 0, report.get("error"))
        self.assertEqual(len(report["groups"]["analysed_patterns"]), 10)
        self.assertLess(report["calibration"]["max_abs_deviation_pct"], 2.0)
        self.assertTrue(all(g["name"].startswith(("Button_", "Topstitch_")) for g in report["groups"]["ignored_groups"]))
        self.assertTrue(report["body_regions"]["available"])
        self.assertLess(elapsed, 6.0)


if __name__ == "__main__":
    unittest.main()
