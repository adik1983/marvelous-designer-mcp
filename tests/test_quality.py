import importlib.util
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


quality = load("quality", ROOT / "qa/quality.py")
registry_builder = load("registry_builder", ROOT / "scripts/generate_registry.py")
catalog_query = load("catalog_query", ROOT / "capabilities/query.py")


class QualityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def obj(self, text, profile=None):
        path = self.root / "asset.obj"
        path.write_text(text, encoding="utf-8")
        return quality.validate_artifact(path, profile)

    def test_negative_indices_uvs_bounds_and_hash(self):
        report = self.obj("v 0 0 0\nv 2 0 0\nv 0 3 0\nvt 0 0\nvt 1 0\nvt 0 1\nf -3/-3 -2/-2 -1/-1\n", {
            "require_uvs": True, "require_triangles": True,
            "expected_bounds": {"min": [0, 0, 0], "max": [2, 3, 0]},
        })
        self.assertTrue(report["passed"], report)
        self.assertEqual(report["metrics"]["boundary_edges"], 3)
        self.assertEqual(report["metrics"]["connected_components"], 1)
        self.assertEqual(len(report["artifact"]["sha256"]), 64)
        self.assertFalse(any(report["claims"].values()))

    def test_relative_indices_use_counts_at_face_line(self):
        report = self.obj("v 0 0 0\nv 1 0 0\nv 0 1 0\nf -3 -2 -1\nv 8 8 8\n")
        self.assertTrue(report["passed"], report)
        self.assertEqual(report["metrics"]["unreferenced_vertices"], 1)

    def test_homogeneous_and_rgba_vertex_extensions(self):
        report = self.obj("v 0 0 0 2\nv 2 0 0 2\nv 0 2 0 2\nf 1 2 3\n")
        self.assertTrue(report["passed"], report)
        self.assertEqual(report["metrics"]["bounds"]["max"], [1, 1, 0])
        report = self.obj("v 0 0 0 0 1 0 1\nv 1 0 0 0 1 0 1\nv 0 1 0 0 1 0 1\nf 1 2 3\n")
        self.assertTrue(report["passed"], report)
        self.assertEqual(report["metrics"]["bounds"]["max"], [1, 1, 0])

    def test_nonfinite_and_invalid_indices_are_errors(self):
        for text in (
            "v nan 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n",
            "v 0 0 0\nv 1 0 0\nv 0 1 0\nf 0 2 3\n",
            "v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 4\n",
            "v 0 0 0\nv 1 0 0\nv 0 1 0\nf -4 -2 -1\n",
            "v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1/1 2/1 3/1\n",
        ):
            with self.subTest(text=text):
                report = self.obj(text)
                self.assertFalse(report["passed"])
                self.assertTrue(report["errors"])

    def test_degenerate_and_repeated_vertices_fail(self):
        report = self.obj("v 0 0 0\nv 1 0 0\nv 2 0 0\nf 1 2 3\n")
        self.assertFalse(report["passed"])
        self.assertEqual(report["metrics"]["degenerate_fan_triangles"], 1)
        report = self.obj("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 1\n")
        self.assertFalse(report["passed"])

    def test_ngon_counts_do_not_claim_target_triangulation(self):
        report = self.obj("v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nf 1 2 3 4\n")
        self.assertTrue(report["passed"])
        self.assertEqual(report["metrics"]["fan_triangles"], 2)
        self.assertTrue(any("target triangulation" in s for s in report["warnings"]))

    def test_profile_budget_and_uv_requirements_apply(self):
        report = self.obj("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", {
            "max_triangles": 0, "require_uvs": True,
        })
        self.assertFalse(report["passed"])
        self.assertEqual(len(report["errors"]), 2)

    def test_invalid_profiles_do_not_disable_checks(self):
        for profile in (["oops"], {"max_triangles": -1}, {"max_triangles": True},
                        {"require_uvs": "yes"}, {"require_uv": True},
                        {"expected_bounds": {"min": [0], "max": [1]}}):
            with self.subTest(profile=profile):
                report = self.obj("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", profile)
                self.assertFalse(report["passed"])
                self.assertTrue(report["errors"])

    def test_unit_square_uv_profile_is_a_hard_gate_with_fixed_tolerance(self):
        text = "v 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvt 1.78 0\nvt 0 0.6\nf 1/1 2/2 3/3\n"
        self.assertTrue(self.obj(text)["passed"])
        report = self.obj(text, {"require_uv_unit_square": True})
        self.assertFalse(report["passed"])
        self.assertEqual(report["metrics"]["uv_coordinates_outside_unit_square_tolerance"], 1)
        self.assertTrue(self.obj(text.replace("1.78", "1.0000005"), {"require_uv_unit_square": True})["passed"])
        self.assertFalse(self.obj(text.replace("1.78", "1.000002"), {"require_uv_unit_square": True})["passed"])

    def test_unit_square_profile_requires_complete_uv_references(self):
        for uv_and_face in ("f 1 2 3\n", "vt 0 0\nf 1/1 2/1 3\n"):
            self.assertFalse(self.obj("v 0 0 0\nv 1 0 0\nv 0 1 0\n" + uv_and_face,
                                      {"require_uv_unit_square": True})["passed"])

    def test_base_color_map_gate_cannot_pass_untextured_materials(self):
        text = "mtllib cloth.mtl\nv 0 0 0\nv 1 0 0\nv 0 1 0\nusemtl cloth\nf 1 2 3\n"
        (self.root / "cloth.mtl").write_text("newmtl cloth\nKd 1 1 1\n")
        self.assertTrue(self.obj(text, {"require_material_resources": True})["passed"])
        self.assertFalse(self.obj(text, {"require_base_color_map": True})["passed"])
        (self.root / "checker.png").write_bytes(b"local-resource-fixture")
        (self.root / "cloth.mtl").write_text("newmtl cloth\nmap_Kd checker.png\n")
        report = self.obj(text, {"require_base_color_map": True})
        self.assertTrue(report["passed"], report)
        self.assertTrue(report["metrics"]["material_resource_checks"]["all_used_materials_have_local_base_color_map"])
        (self.root / "cloth.mtl").write_text("newmtl cloth\nmap_Kd missing.png\n")
        self.assertFalse(self.obj(text, {"require_base_color_map": True})["passed"])

    def test_base_color_map_gate_checks_each_used_material(self):
        (self.root / "checker.png").write_bytes(b"local-resource-fixture")
        (self.root / "cloth.mtl").write_text("newmtl textured\nmap_Kd checker.png\nnewmtl plain\nKd 1 1 1\n")
        text = "mtllib cloth.mtl\nv 0 0 0\nv 1 0 0\nv 0 1 0\nusemtl textured\nf 1 2 3\nusemtl plain\nf 1 3 2\n"
        report = self.obj(text, {"require_base_color_map": True})
        self.assertFalse(report["passed"])
        self.assertEqual(report["metrics"]["material_resource_checks"]["missing_base_color_map_materials"], ["plain"])
        self.assertFalse(self.obj("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", {"require_base_color_map": True})["passed"])

    def test_new_quality_requirements_are_strict_booleans(self):
        for key in ("require_uv_unit_square", "require_base_color_map"):
            for value in ("true", 1, None):
                self.assertFalse(self.obj("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", {key: value})["passed"])

    def test_connected_components_and_nonmanifold_profile(self):
        report = self.obj("v 0 0 0\nv 1 0 0\nv 0 1 0\nv 0 -1 0\nv 0 0 1\nf 1 2 3\nf 2 1 4\nf 1 2 5\n", {
            "max_nonmanifold_edges": 0,
        })
        self.assertFalse(report["passed"])
        self.assertEqual(report["metrics"]["nonmanifold_edges"], 1)

    def test_local_mtl_names_parameters_and_hash_are_checked(self):
        (self.root / "cloth.mtl").write_text("newmtl cloth\nKd 1 1 1\nNs 20\nd 1\n")
        text = "mtllib cloth.mtl\nv 0 0 0\nv 1 0 0\nv 0 1 0\nusemtl cloth\nf 1 2 3\n"
        report = self.obj(text, {"require_material_resources": True})
        self.assertTrue(report["passed"], report)
        self.assertTrue(report["metrics"]["material_resource_checks"]["used_materials_resolved"])
        self.assertEqual(len(report["metrics"]["material_resource_checks"]["libraries"][0]["sha256"]), 64)
        (self.root / "cloth.mtl").write_text("newmtl wrong\nKd nan 1 1\n")
        self.assertFalse(self.obj(text, {"require_material_resources": True})["passed"])

    def test_names_and_references_keep_spaces_and_apostrophes(self):
        # Regression: shlex split "mtllib my cloth.mtl" into two missing libraries.
        (self.root / "base map.png").write_bytes(b"local-resource-fixture")
        (self.root / "my cloth.mtl").write_text("newmtl Men's Cotton\nKd 1 1 1  # white\nmap_Kd base map.png\n")
        report = self.obj("mtllib my cloth.mtl\nv 0 0 0\nv 1 0 0\nv 0 1 0\nusemtl Men's Cotton\nf 1 2 3\n",
                          {"require_material_resources": True, "require_base_color_map": True})
        self.assertTrue(report["passed"], report)
        library = report["metrics"]["material_resource_checks"]["libraries"][0]
        self.assertEqual((library["reference"], library["defined_materials"]), ("my cloth.mtl", ["Men's Cotton"]))
        self.assertEqual(library["texture_maps"][0]["status"], "file_exists")
        self.assertEqual(report["metrics"]["materials"], ["Men's Cotton"])

    def test_apostrophe_in_mtl_no_longer_aborts_the_report(self):
        # Regression: shlex raised "No closing quotation" and the whole report failed.
        (self.root / "cloth.mtl").write_text("newmtl Men's\nKd 1 1 1\n")
        report = self.obj("mtllib cloth.mtl\nv 0 0 0\nv 1 0 0\nv 0 1 0\nusemtl Men's\nf 1 2 3\n", {"require_material_resources": True})
        self.assertTrue(report["passed"], report)
        self.assertNotIn("No closing quotation", json.dumps(report))

    def test_several_libraries_quotes_and_inline_comments_still_parse(self):
        (self.root / "a.mtl").write_text("newmtl first\nKd 1 1 1\n")
        (self.root / "b.mtl").write_text('# library b\nnewmtl second # comment\nmap_Kd "tex map.png"\n')
        (self.root / "tex map.png").write_bytes(b"local-resource-fixture")
        report = self.obj("mtllib a.mtl b.mtl\nv 0 0 0\nv 1 0 0\nv 0 1 0\nusemtl first\nf 1 2 3\nusemtl second # comment\nf 1 3 2\n",
                          {"require_material_resources": True})
        self.assertTrue(report["passed"], report)
        self.assertEqual([item["reference"] for item in report["metrics"]["material_resource_checks"]["libraries"]], ["a.mtl", "b.mtl"])
        self.assertEqual(report["metrics"]["materials"], ["first", "second"])
        self.assertTrue(self.obj("mtllib a.mtl\nv 0 0 0\nv 1 0 0\nv 0 1 0\nusemtl first\nf 1 2 3\n",
                                 {"require_material_resources": True})["passed"])

    def test_material_resources_cannot_follow_paths_outside_artifact_folder(self):
        report = self.obj("mtllib ../external.mtl\nv 0 0 0\nv 1 0 0\nv 0 1 0\nusemtl cloth\nf 1 2 3\n", {"require_material_resources": True})
        self.assertFalse(report["passed"])
        self.assertTrue(any("outside artifact folder" in error for error in report["errors"]))

    def test_zprj_reads_crc_and_does_not_claim_native_reopen(self):
        path = self.root / "test.zprj"
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("Project.xml", "<Project>fixture</Project>")
        report = quality.validate_artifact(path)
        self.assertTrue(report["passed"], report)
        self.assertTrue(report["metrics"]["crc_checked"])
        self.assertFalse(report["claims"]["native_reopen"])

    def test_zprj_traversal_and_budget_fail_without_extraction(self):
        path = self.root / "bad.zprj"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("../escape", "bad")
        self.assertFalse(quality.validate_artifact(path)["passed"])
        self.assertFalse((self.root.parent / "escape").exists())
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("project", "123456")
        self.assertFalse(quality.validate_artifact(path, {"max_uncompressed_bytes": 5})["passed"])

    def test_zprj_empty_and_plain_text_fail(self):
        path = self.root / "bad.zprj"
        path.write_text("not a project")
        self.assertFalse(quality.validate_artifact(path)["passed"])
        with zipfile.ZipFile(path, "w"):
            pass
        self.assertFalse(quality.validate_artifact(path)["passed"])

    def test_zprj_corrupt_payload_fails_crc(self):
        path = self.root / "corrupt.zprj"
        payload = b"UNIQUE_FIXTURE_PAYLOAD"
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as archive:
            archive.writestr("project.xml", payload)
        data = bytearray(path.read_bytes())
        start = data.index(payload)
        data[start] ^= 1
        path.write_bytes(data)
        report = quality.validate_artifact(path)
        self.assertFalse(report["passed"])
        self.assertTrue(any("CRC" in error for error in report["errors"]))


class RegistryTests(unittest.TestCase):
    def test_execution_evidence_is_hash_bound_and_preserves_observation_level(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "capabilities").mkdir()
            evidence = root / "job.json"
            job = {"status": "succeeded", "command_kinds": ["simulation.step"],
                   "results": [{"status": "succeeded", "verification": {"level": "observed"}}]}
            evidence.write_text(json.dumps(job))
            record = {"command_kind": "simulation.step", "step_index": 0, "evidence_file": "job.json",
                      "evidence_sha256": hashlib.sha256(evidence.read_bytes()).hexdigest(),
                      "native_verification_level": "observed", "scope": "Native returned for one concrete step; convergence unverified"}
            manifest = root / "capabilities/execution-evidence.json"
            manifest.write_text(json.dumps({"schema_version": "1", "records": [record]}))
            self.assertEqual(len(registry_builder.checked_execution_evidence(root)), 1)
            evidence.write_text(json.dumps({**job, "status": "failed"}))
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                registry_builder.checked_execution_evidence(root)

    def test_source_denominators_are_preserved_without_live_claims(self):
        register = registry_builder.build_registry()
        summary = register["summary"]
        # MD 2026.1.219 runtime snapshot (2026.1.149: 656 symbols, 65 classes, 549 members).
        self.assertEqual(summary["runtime_api_symbols"], 680)
        self.assertEqual(summary["type_classes"], 69)
        self.assertEqual(summary["public_type_members"], 580)
        self.assertEqual(summary["manual_sources"], 587)
        self.assertEqual(summary["supplemental_sources"], 140)
        self.assertEqual(summary["end_to_end_verified_symbols_in_registry"], 0)
        self.assertFalse(summary["full_autonomous_coverage"])
        self.assertTrue(all(not entry["end_to_end_verified"] for entry in register["api_symbols"]))

    def test_paginated_query_retains_source_group_and_open_entries(self):
        register = registry_builder.build_registry()
        result = catalog_query.query(register, group="api_symbols", limit=2)
        self.assertEqual(result["total"], 680)
        self.assertEqual(len(result["items"]), 2)
        self.assertEqual(result["next_offset"], 2)
        self.assertEqual(result["items"][0]["inventory_group"], "api_symbols")
        result = catalog_query.query(register, "Sewing", group="api_symbols")
        self.assertGreater(result["total"], 0)
        with self.assertRaises(ValueError):
            catalog_query.query(register, limit=201)


if __name__ == "__main__":
    unittest.main()
