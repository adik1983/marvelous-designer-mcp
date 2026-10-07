import hashlib
import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("export_resource_contract", ROOT / "bridge/export_resources.py")
resources = importlib.util.module_from_spec(spec)
spec.loader.exec_module(resources)


class ExportResourceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="md-export-resources-")
        self.root = Path(self.temp.name).resolve()
        self.stage = self.root / "Native staging with spaces"
        self.stage.mkdir()
        self.obj = self.stage / "garment.obj"
        self.mtl = self.stage / "garment.mtl"
        self.destination = self.root / "Unique artifact folder" / "garment.obj"
        self.texture = self.stage / "Texture name with spaces.png"
        self.texture.write_bytes(b"fixture image bytes")
        self.obj.write_text("mtllib garment.mtl\nv 0 0 0\n", encoding="utf-8")
        self.mtl.write_text("newmtl Fabric\nmap_Kd Texture name with spaces.png\n", encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def test_host_working_folder_textures_are_adopted_and_others_still_refused(self):
        host = self.root / "CLO Virtual Fashion" / "Marvelous Designer Personal" / "4242" / "2095"
        host.mkdir(parents=True)
        recoloured = host / "Buttonhole_Eyelet_Square_R48_G54_B24.png"
        recoloured.write_bytes(b"recoloured by MD")
        outside = self.root / "elsewhere.png"
        outside.write_bytes(b"not MD's working folder")
        self.mtl.write_text("newmtl Fabric\nmap_Kd Texture name with spaces.png\nnewmtl Hole\nmap_Kd %s\n" % recoloured, encoding="utf-8")
        adopted = resources.adopt_host_resources(self.obj, self.root / "CLO Virtual Fashion")
        self.assertEqual([item["copied_as"] for item in adopted], [recoloured.name])
        self.assertEqual((self.stage / recoloured.name).read_bytes(), b"recoloured by MD")
        self.assertEqual(recoloured.read_bytes(), b"recoloured by MD")  # the host file is only read
        self.assertIn("map_Kd " + recoloured.name + "\n", self.mtl.read_text(encoding="utf-8"))
        self.assertEqual(self.rewrite()["references_checked"], 3)
        self.mtl.write_text("newmtl Other\nmap_Kd %s\n" % outside, encoding="utf-8")
        self.assertEqual(resources.adopt_host_resources(self.obj, self.root / "CLO Virtual Fashion"), [])
        with self.assertRaises(resources.ExportResourceError):
            self.rewrite()

    def rewrite(self):
        return resources.rewrite_export_resources(self.obj, self.destination)

    def test_native_absolute_map_paths_with_spaces_become_relative_and_hash_bound(self):
        self.mtl.write_text("newmtl Fabric\n" + "".join(f"{key} {self.texture}\n" for key in ("map_Ka", "map_Kd", "map_bump")))
        original = self.mtl.read_bytes()
        result = self.rewrite()
        self.assertEqual(result["rewrite_count"], 3)
        self.assertEqual(result["references_checked"], 4)
        self.assertEqual(self.mtl.read_text(), "newmtl Fabric\n" + "".join(f"{key} Texture name with spaces.png\n" for key in ("map_Ka", "map_Kd", "map_bump")))
        record = next(x for x in result["files"] if x["source_relative"] == "garment.mtl")
        self.assertEqual(record["before_sha256"], hashlib.sha256(original).hexdigest())
        self.assertEqual(record["after_sha256"], hashlib.sha256(self.mtl.read_bytes()).hexdigest())
        self.assertFalse(self.destination.parent.exists())

    def test_already_portable_lines_remain_byte_identical_and_rewrite_is_idempotent(self):
        self.mtl.write_bytes(b"# keep this\r\nnewmtl Fabric\r\n  map_Kd\tTexture name with spaces.png  \r\n")
        before = self.mtl.read_bytes(), self.obj.read_bytes()
        self.assertEqual(self.rewrite()["rewrite_count"], 0)
        self.assertEqual(self.rewrite()["rewrite_count"], 0)
        self.assertEqual(before, (self.mtl.read_bytes(), self.obj.read_bytes()))

    def test_obj_absolute_mtllib_is_normalized(self):
        self.obj.write_text(f"mtllib {self.mtl}\nv 0 0 0\n")
        self.assertEqual(self.rewrite()["rewrite_count"], 1)
        self.assertTrue(self.obj.read_text().startswith("mtllib garment.mtl\n"))

    def test_nested_resources_and_quoted_full_path_are_supported(self):
        nested = self.stage / "Textures" / "Ünicode cloth.png"
        nested.parent.mkdir()
        nested.write_bytes(b"image")
        self.mtl.write_text(f'map_Kd "{nested}"\n', encoding="utf-8")
        self.rewrite()
        self.assertEqual(self.mtl.read_text(), 'map_Kd "Textures/Ünicode cloth.png"\n')

    def test_ambiguous_options_fail_before_any_other_file_changes(self):
        self.obj.write_text(f"mtllib {self.mtl}\n")
        self.mtl.write_text("map_Kd -s 1 1 1 Texture name with spaces.png\n")
        originals = self.obj.read_bytes(), self.mtl.read_bytes()
        with self.assertRaises(resources.ExportResourceError):
            self.rewrite()
        self.assertEqual(originals, (self.obj.read_bytes(), self.mtl.read_bytes()))

    def test_unknown_texture_and_multiple_libraries_fail_closed(self):
        for obj, mtl in [("mtllib garment.mtl\n", "map_Kd missing.png\n"), ("mtllib garment.mtl other.mtl\n", "newmtl Fabric\n")]:
            with self.subTest(obj=obj, mtl=mtl):
                self.obj.write_text(obj)
                self.mtl.write_text(mtl)
                with self.assertRaises(resources.ExportResourceError):
                    self.rewrite()

    def test_empty_resource_directives_fail_closed(self):
        for directive in ("map_Kd\n", "map_Kd \n"):
            self.mtl.write_text(directive)
            with self.assertRaises(resources.ExportResourceError):
                self.rewrite()
        self.mtl.write_text("newmtl Fabric\n")
        self.obj.write_text("mtllib\n")
        with self.assertRaises(resources.ExportResourceError):
            self.rewrite()

    def test_absolute_escape_and_parent_traversal_fail_closed(self):
        outside = self.root / "outside.png"
        outside.write_bytes(b"outside")
        for reference in (str(outside), "../outside.png", "Textures/../Texture name with spaces.png"):
            with self.subTest(reference=reference):
                self.mtl.write_text("map_Kd " + reference + "\n")
                with self.assertRaises(resources.ExportResourceError):
                    self.rewrite()

    def test_symlink_resources_and_destination_ancestors_fail_closed(self):
        self.texture.unlink()
        outside = self.root / "outside.png"
        outside.write_bytes(b"outside")
        self.texture.symlink_to(outside)
        with self.assertRaises(resources.ExportResourceError):
            self.rewrite()
        self.texture.unlink()
        self.texture.write_bytes(b"image")
        real_destination = self.root / "outside directory"
        real_destination.mkdir()
        self.destination.parent.symlink_to(real_destination, target_is_directory=True)
        with self.assertRaises(resources.ExportResourceError):
            self.rewrite()

    def test_existing_destination_fixture_is_never_modified(self):
        self.destination.parent.mkdir()
        destination_mtl = self.destination.parent / "garment.mtl"
        destination_mtl.write_bytes(b"preserve old broken evidence")
        self.mtl.write_text(f"map_Kd {self.texture}\n")
        self.rewrite()
        self.assertEqual(destination_mtl.read_bytes(), b"preserve old broken evidence")

    def test_promoted_bundle_can_resolve_its_references_without_staging(self):
        import shutil
        self.mtl.write_text(f"map_Kd {self.texture}\n")
        self.rewrite()
        shutil.copytree(self.stage, self.destination.parent)
        shutil.rmtree(self.stage)
        library = self.destination.read_text().splitlines()[0].split(" ", 1)[1]
        promoted_mtl = self.destination.parent / library
        texture = promoted_mtl.read_text().splitlines()[0].split(" ", 1)[1]
        self.assertEqual((promoted_mtl.parent / texture).read_bytes(), b"fixture image bytes")


if __name__ == "__main__":
    unittest.main()
