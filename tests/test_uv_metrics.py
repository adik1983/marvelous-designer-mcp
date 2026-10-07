"""UV layout metrics (qa/uv_metrics.py) on synthetic OBJ files with known answers."""
import json
from pathlib import Path
import tempfile
import unittest

import importlib.util

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("quality_for_uv_tests", ROOT / "qa/quality.py")
quality = importlib.util.module_from_spec(spec)
spec.loader.exec_module(quality)


def quad(group, material, x0, uv0, scale_uv=0.4, flip=False, mtl=True):
    """One 100x100 quad (two triangles) at x0 with UVs at uv0 (u, v) of size scale_uv."""
    return {"group": group, "material": material, "x0": x0, "uv0": uv0, "s": scale_uv, "flip": flip}


def write_obj(path, quads):
    lines, v, vt = [], 0, 0
    for q in quads:
        lines.append(f"g {q['group']}")
        lines.append(f"usemtl {q['material']}")
        x0, (u0, w0), s = q["x0"], q["uv0"], q["s"]
        for dx, dy in ((0, 0), (100, 0), (100, 100), (0, 100)):
            lines.append(f"v {x0 + dx} {dy} 0")
        corners = ((0, 0), (s, 0), (s, s), (0, s))
        if q["flip"]:
            corners = ((s, 0), (0, 0), (0, s), (s, s))
        for du, dv in corners:
            lines.append(f"vt {u0 + du} {w0 + dv}")
        lines.append(f"f {v+1}/{vt+1} {v+2}/{vt+2} {v+3}/{vt+3}")
        lines.append(f"f {v+1}/{vt+1} {v+3}/{vt+3} {v+4}/{vt+4}")
        v += 4
        vt += 4
    path.write_text("\n".join(lines) + "\n")


class UvMetricTests(unittest.TestCase):
    def check(self, quads, profile=None):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "garment.obj"
            write_obj(path, quads)
            return quality.validate_artifact(path, profile or {})

    def test_clean_layout_passes_aaa_preset(self):
        report = self.check([quad("Front", "Cloth", 0, (0.05, 0.05)), quad("Back", "Cloth", 200, (0.5, 0.5))],
                            {"preset": "aaa_game_asset", "min_uv_utilization": 0.2})
        layout = report["metrics"]["uv_layout"]
        self.assertTrue(report["passed"], report["errors"])
        self.assertEqual(layout["max_uv_overlap_ratio"], 0.0)
        self.assertEqual(layout["uv_flipped_faces"], 0)
        self.assertAlmostEqual(layout["max_texel_density_group_spread"], 1.0)
        self.assertEqual(layout["materials"]["Cloth"]["uv_islands"], 2)

    def test_overlap_within_one_material_fails(self):
        report = self.check([quad("Front", "Cloth", 0, (0.1, 0.1)), quad("Back", "Cloth", 200, (0.2, 0.2))], {"preset": "aaa_game_asset"})
        self.assertGreater(report["metrics"]["uv_layout"]["max_uv_overlap_ratio"], 0.3)
        self.assertTrue(any("max_uv_overlap_ratio" in e for e in report["errors"]))

    def test_overlap_across_materials_is_independent(self):
        report = self.check([quad("Front", "ClothA", 0, (0.1, 0.1)), quad("Back", "ClothB", 200, (0.1, 0.1))], {"max_uv_overlap_ratio": 0.001})
        self.assertEqual(report["metrics"]["uv_layout"]["max_uv_overlap_ratio"], 0.0)
        self.assertTrue(report["passed"], report["errors"])

    def test_stacked_trim_uvs_are_reported_not_judged(self):
        report = self.check([quad("Front", "Cloth", 0, (0.0, 0.0)), quad("Topstitch_1", "Thread", 200, (0.1, 0.1)),
                             quad("Topstitch_2", "Thread", 400, (0.1, 0.1))], {"preset": "aaa_game_asset", "min_uv_utilization": 0.1})
        layout = report["metrics"]["uv_layout"]
        self.assertEqual(layout["stacked_trim_materials"], ["Thread"])
        self.assertEqual(layout["materials"]["Thread"]["uv_overlap"]["overlap_ratio"], 1.0)
        self.assertTrue(report["passed"], report["errors"])

    def test_mirrored_island_and_density_spread_are_flagged(self):
        report = self.check([quad("Front", "Cloth", 0, (0.05, 0.05)), quad("Back", "Cloth", 200, (0.6, 0.6), scale_uv=0.2, flip=True)],
                            {"preset": "aaa_game_asset"})
        layout = report["metrics"]["uv_layout"]
        # The flipped quad is its own island, so mirroring shows as density spread, not per-island winding.
        self.assertAlmostEqual(layout["max_texel_density_group_spread"], 2.0, places=6)
        self.assertTrue(any("max_texel_density_group_spread" in e for e in report["errors"]))

    def test_mixed_winding_inside_one_island_counts_flipped_faces(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fold.obj"
            path.write_text("g Front\nusemtl Cloth\nv 0 0 0\nv 100 0 0\nv 100 100 0\nv 0 100 0\n"
                            "vt 0.1 0.1\nvt 0.5 0.1\nvt 0.5 0.5\nvt 0.1 0.5\n"
                            "f 1/1 2/2 3/3\nf 1/1 4/4 3/3\n")
            report = quality.validate_artifact(path, {"max_uv_flipped_faces": 0})
        self.assertEqual(report["metrics"]["uv_layout"]["uv_flipped_faces"], 1)
        self.assertFalse(report["passed"])

    def test_slivers_fail_on_cloth_and_warn_on_trims(self):
        sliver = ("v 0 0 0\nv 100 0 0\nv 50 1 0\nv 0 10 0\nv 100 10 0\nv 100 110 0\n"
                  "vt 0.1 0.1\nvt 0.5 0.1\nvt 0.3 0.12\nvt 0.6 0.6\nvt 0.9 0.6\nvt 0.9 0.9\n")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sliver.obj"
            for group, failing in (("Button_1", False), ("Front", True)):
                path.write_text(sliver + f"g {group}\nusemtl M1\nf 1/1 2/2 3/3\ng Back\nusemtl Cloth\nf 4/4 5/5 6/6\n")
                report = quality.validate_artifact(path, {"max_sliver_triangles": 0.001})
                layout = report["metrics"]["uv_layout"]
                self.assertEqual(report["passed"], not failing, report["errors"])
                self.assertEqual(layout["trim_sliver_triangles"], 0 if failing else 1)
                self.assertEqual(any("trim meshes" in w for w in report["warnings"]), not failing)

    def test_unknown_preset_is_rejected(self):
        report = self.check([quad("Front", "Cloth", 0, (0.0, 0.0))], {"preset": "nope"})
        self.assertFalse(report["passed"])


if __name__ == "__main__":
    unittest.main()
