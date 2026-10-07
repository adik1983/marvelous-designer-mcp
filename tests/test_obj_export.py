"""Isolated OBJ adapter integration: native options, resource repair and publication.

The fake emits the absolute, unquoted MTL texture paths observed in MD exports.
No Marvelous Designer modules, UI or production runtime are invoked.
"""
import hashlib
import importlib.util
from pathlib import Path
import shutil
import tempfile
import time
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("obj_export_contract_fakes", ROOT / "tests/test_dispatcher.py")
contracts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(contracts)
bridge = contracts.bridge


class HostExportOptions(SimpleNamespace):
    def __init__(self):
        super().__init__(bClothUnifiedUVCoordinates=False, bCreateUnifiedTexture=False,
                         bUnifiedDiffuseMap=False, bUnifiedNormalMap=False,
                         bUnifiedMetalnessMap=True, bUnifiedRoughnessMap=True,
                         bUnifiedOpacityMap=True, bUnifiedDisplacementMap=True,
                         unifiedTextureSize=2048.0)


class ResourceNative(contracts.FakeNative):
    def __init__(self):
        super().__init__()
        self.resource_mode = "normal"
        self.external = None
        self.emitted = {}
        self.modules["ApiTypes"].ImportExportOption = HostExportOptions
        self.create([(0., 0., 0.), (100., 0., 0.), (100., 200., 0.), (0., 200., 0.)])
        self.calls.clear()

    def obj(self, path, options):
        self.calls.append(("obj", path, vars(options).copy()))
        obj = Path(path)
        mtl = obj.with_suffix(".mtl")
        texture = obj.parent / "Woven Poplin Color.png"
        normal = obj.parent / "Woven Poplin Normal.png"
        texture.write_bytes(b"fake-native-color-bytes")
        normal.write_bytes(b"fake-native-normal-bytes")
        if self.resource_mode == "symlink":
            texture.unlink()
            texture.symlink_to(normal)
        map_path = self.external if self.resource_mode == "escaped_map" else texture
        # Outside 0..1 deliberately: setting the native option cannot establish
        # an exported UV-range or atlas postcondition by itself.
        obj.write_text(f"mtllib {mtl}\nv 0 0 0\nv 1 0 0\nv 0 1 0\nvt 2 3\nvt 4 5\nvt 6 7\nf 1/1 2/2 3/3\n")
        mtl.write_text(f"newmtl Woven Poplin\nmap_Ka {map_path}\nmap_Kd {map_path}\nmap_bump {normal}\n")
        if self.resource_mode == "no_maps":
            mtl.write_text("newmtl Woven Poplin\nKd 1 1 1\n")
        self.emitted = {file.name: file.read_bytes() for file in (obj, mtl)}
        return [str(obj), str(mtl)] + ([str(self.external)] if self.resource_mode == "escaped_return" else [])


class ObjExportIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="OBJ export contract ")
        self.root = Path(self.temp.name).resolve()
        self.fake = ResourceNative()
        self.counter = 0

    def tearDown(self):
        self.temp.cleanup()

    def request(self, **options):
        self.counter += 1
        command = {"kind": "export.obj", "path": "artifacts/unique export/panel.obj", **options}
        state = bridge.Dispatcher(self.root, self.fake.modules).state()
        return {"schema_version": "1", "operation_id": f"obj-contract-{self.counter}",
                "arguments_hash": bridge.canonical_hash(command), "expires_at": time.time() + 120,
                "command": command, "expected_host": bridge.HOST, "allowed_roots": [str(self.root)],
                "document_id": state["document_id"], "expected_observation": state["observation_id"]}

    def dispatch(self, request):
        return bridge.Dispatcher(self.root, self.fake.modules).dispatch(request)

    def assert_portable_bundle(self, request, response, unified, bake=False, size=1024):
        self.assertEqual(response["status"], "succeeded", response)
        options = next(call[2] for call in self.fake.calls if call[0] == "obj")
        self.assertIs(options["bUnifiedUVCoordinates"], unified)
        self.assertIs(options["bClothUnifiedUVCoordinates"], unified)
        self.assertIs(options["bCreateUnifiedTexture"], bake)
        self.assertEqual(response["result"]["requested_uv_mode"], "experimental_garment_layout" if unified else "native")
        expected_options = {"bUnifiedUVCoordinates": unified, "bClothUnifiedUVCoordinates": unified, "bCreateUnifiedTexture": bake}
        if bake:
            expected_options.update(bUnifiedDiffuseMap=True, bUnifiedNormalMap=True, bUnifiedMetalnessMap=False,
                                    bUnifiedRoughnessMap=False, bUnifiedOpacityMap=False,
                                    bUnifiedDisplacementMap=False, unifiedTextureSize=float(size))
            self.assertEqual(options["unifiedTextureSize"], float(size))
            for name, value in expected_options.items():
                self.assertEqual(options[name], value)
        self.assertEqual(response["result"]["source_options"], expected_options)
        self.assertIs(response["result"]["texture_bake_requested"], bake)
        self.assertEqual(response["result"]["texture_size_requested"], size if bake else None)
        self.assertIs(response["result"]["texture_bake_image_resolution_verified"], False)
        if bake:
            self.assertEqual(response["result"]["texture_bake_output_maps_observed"], ["map_bump", "map_kd"])
            self.assertEqual(response["result"]["texture_bake_margin_policy"],
                             "native_constructor_defaults; API margin and seam-fill units not verified")
        self.assertEqual(response["result"]["uv_option_profile"],
                         {"host": "MD " + bridge.host_label(bridge.HOST), "experimental": True, "garment_flag_available": True})
        self.assertIs(response["result"]["uv_range_verified"], False)
        self.assertIn("not verified", response["result"]["uv_option_evidence"])
        result = response["result"]
        audit = result["resource_normalization"]
        self.assertEqual(audit["rewrite_count"], 4)
        self.assertEqual(audit["references_checked"], 4)
        self.assertEqual(audit["resource_count"], 4)
        self.assertEqual(len(result["artifacts"]), 4)
        target = self.root / request["command"]["path"]
        self.assertEqual(target.read_text().splitlines()[0], "mtllib panel.mtl")
        self.assertEqual(target.with_suffix(".mtl").read_text().splitlines()[1:],
                         ["map_Ka Woven Poplin Color.png", "map_Kd Woven Poplin Color.png", "map_bump Woven Poplin Normal.png"])
        for file in audit["files"]:
            promoted = target.parent / file["source_relative"]
            self.assertEqual(file["before_sha256"], hashlib.sha256(self.fake.emitted[file["source_relative"]]).hexdigest())
            self.assertEqual(file["after_sha256"], hashlib.sha256(promoted.read_bytes()).hexdigest())
            self.assertNotEqual(file["before_sha256"], file["after_sha256"])
        for artifact in result["artifacts"]:
            content = Path(artifact["path"]).read_bytes()
            self.assertEqual(artifact["bytes"], len(content))
            self.assertEqual(artifact["sha256"], hashlib.sha256(content).hexdigest())
        shutil.rmtree(self.root / "runtime/staging" / request["operation_id"])
        self.assertTrue((target.parent / target.read_text().splitlines()[0][7:]).is_file())
        for line in target.with_suffix(".mtl").read_text().splitlines()[1:]:
            self.assertTrue((target.parent / line.split(" ", 1)[1]).is_file())
        self.assertIn("vt 2 3", target.read_text())

    def test_default_native_uv_repairs_absolute_mtl_and_obj_before_promotion(self):
        request = self.request()
        response = self.dispatch(request)
        self.assert_portable_bundle(request, response, False)
        # The source journal replays without another native export, even when
        # the ephemeral staging directory has been deleted.
        self.assertEqual(self.dispatch(request), response)
        self.assertEqual(len([call for call in self.fake.calls if call[0] == "obj"]), 1)

    def test_unified_uv_true_propagates_without_uv_range_or_atlas_claim(self):
        request = self.request(unified_uv=True)
        self.assert_portable_bundle(request, self.dispatch(request), True)

    def test_bake_default_and_each_bounded_size_propagate_fixed_map_options(self):
        for size in (None, 512, 1024, 2048, 4096):
            with self.subTest(size=size):
                self.fake.calls.clear()
                fields = {"texture_size": size} if size is not None else {}
                request = self.request(unified_uv=True, texture_bake=True,
                                       path=f"artifacts/bake-{size}/panel.obj", **fields)
                response = self.dispatch(request)
                self.assert_portable_bundle(request, response, True, True, size or 1024)
                native = next(call[2] for call in self.fake.calls if call[0] == "obj")
                self.assertNotIn("unifiedTextureBakeMargin", native)
                self.assertNotIn("unifiedTextureFillSeamSize", native)

    def test_invalid_bake_combinations_and_sizes_fail_before_native_export(self):
        # 1024 is the advertised schema default that MCP clients echo; real other sizes still conflict.
        cases = [dict(texture_bake=True), dict(texture_bake=True, unified_uv=False),
                 dict(texture_size=2048), dict(texture_bake=False, texture_size=512)]
        cases += [dict(unified_uv=True, texture_bake=value) for value in ("true", 1, None)]
        cases += [dict(unified_uv=True, texture_bake=True, texture_size=value)
                  for value in (1000, 8192, "1024", True, None)]
        for fields in cases:
            with self.subTest(fields=fields):
                response = self.dispatch(self.request(**fields))
                self.assertEqual(response["status"], "failed")
                self.assertEqual(response["error"]["code"], "invalid_arguments")
        self.assertFalse(any(call[0] == "obj" for call in self.fake.calls))

    def test_echoed_default_texture_size_without_bake_is_accepted(self):
        request = self.request(texture_size=1024, path="artifacts/echo-default/panel.obj")
        response = self.dispatch(request)
        self.assertEqual(response["status"], "succeeded", response.get("error"))
        native = next(call[2] for call in self.fake.calls if call[0] == "obj")
        self.assertFalse(native["bCreateUnifiedTexture"])

    def test_missing_or_wrong_bake_map_option_fails_before_native_export(self):
        for field in ("bUnifiedDiffuseMap", "bUnifiedNormalMap", "unifiedTextureSize"):
            with self.subTest(field=field):
                def missing():
                    options = HostExportOptions()
                    delattr(options, field)
                    return options
                self.fake.modules["ApiTypes"].ImportExportOption = missing
                response = self.dispatch(self.request(unified_uv=True, texture_bake=True))
                self.assertEqual(response["status"], "failed")
                self.assertEqual(response["error"]["code"], "unsupported_host_option")
        for field, value in (("bUnifiedNormalMap", 1), ("unifiedTextureSize", True)):
            with self.subTest(field=field, value=value):
                def wrong():
                    options = HostExportOptions()
                    setattr(options, field, value)
                    return options
                self.fake.modules["ApiTypes"].ImportExportOption = wrong
                response = self.dispatch(self.request(unified_uv=True, texture_bake=True))
                self.assertEqual(response["status"], "failed")
                self.assertEqual(response["error"]["code"], "unsupported_host_option")
        self.assertFalse(any(call[0] == "obj" for call in self.fake.calls))

    def test_bake_without_emitted_texture_references_is_partial_and_not_promoted(self):
        self.fake.resource_mode = "no_maps"
        response = self.dispatch(self.request(unified_uv=True, texture_bake=True))
        self.assertEqual(response["status"], "partial")
        self.assertEqual(response["error"]["code"], "verification_failed")
        self.assertFalse(any((self.root / "artifacts/unique export").iterdir()))

    def test_nonretaining_bake_map_or_size_fails_before_native_export(self):
        class IgnoredNormalMap(HostExportOptions):
            @property
            def bUnifiedNormalMap(self):
                return False
            @bUnifiedNormalMap.setter
            def bUnifiedNormalMap(self, value):
                pass
        class IgnoredTextureSize(HostExportOptions):
            @property
            def unifiedTextureSize(self):
                return 2048.0
            @unifiedTextureSize.setter
            def unifiedTextureSize(self, value):
                pass
        for factory in (IgnoredNormalMap, IgnoredTextureSize):
            with self.subTest(factory=factory.__name__):
                self.fake.modules["ApiTypes"].ImportExportOption = factory
                response = self.dispatch(self.request(unified_uv=True, texture_bake=True, texture_size=1024))
                self.assertEqual(response["status"], "failed")
                self.assertEqual(response["error"]["code"], "verification_failed")
        self.assertFalse(any(call[0] == "obj" for call in self.fake.calls))

    def test_unified_uv_is_strict_boolean_before_any_native_export(self):
        for value in ("true", "false", 1, 0, None, []):
            with self.subTest(value=value):
                response = self.dispatch(self.request(unified_uv=value))
                self.assertEqual(response["status"], "failed")
                self.assertEqual(response["error"]["code"], "invalid_arguments")
        self.assertFalse(any(call[0] == "obj" for call in self.fake.calls))

    def test_missing_garment_flag_rejects_unified_before_native_export(self):
        self.fake.modules["ApiTypes"].ImportExportOption = SimpleNamespace
        response = self.dispatch(self.request(unified_uv=True))
        self.assertEqual(response["status"], "failed")
        self.assertEqual(response["error"]["code"], "unsupported_host_option")
        self.assertFalse(any(call[0] == "obj" for call in self.fake.calls))

    def test_missing_garment_flag_keeps_default_native_export_available(self):
        self.fake.modules["ApiTypes"].ImportExportOption = SimpleNamespace
        response = self.dispatch(self.request())
        self.assertEqual(response["status"], "succeeded")
        self.assertEqual(response["result"]["source_options"],
                         {"bUnifiedUVCoordinates": False, "bCreateUnifiedTexture": False})
        self.assertIs(response["result"]["uv_option_profile"]["garment_flag_available"], False)
        options = next(call[2] for call in self.fake.calls if call[0] == "obj")
        self.assertNotIn("bClothUnifiedUVCoordinates", options)

    def test_unexpected_garment_flag_type_rejects_before_native_export(self):
        for value in (0, "false", None):
            with self.subTest(value=value):
                self.fake.modules["ApiTypes"].ImportExportOption = lambda: SimpleNamespace(bClothUnifiedUVCoordinates=value)
                response = self.dispatch(self.request(unified_uv=True))
                self.assertEqual(response["status"], "failed")
                self.assertEqual(response["error"]["code"], "unsupported_host_option")
        self.assertFalse(any(call[0] == "obj" for call in self.fake.calls))

    def test_nonretaining_garment_flag_rejects_before_native_export(self):
        class IgnoredGarmentFlag(SimpleNamespace):
            @property
            def bClothUnifiedUVCoordinates(self):
                return False
            @bClothUnifiedUVCoordinates.setter
            def bClothUnifiedUVCoordinates(self, value):
                pass
        self.fake.modules["ApiTypes"].ImportExportOption = IgnoredGarmentFlag
        response = self.dispatch(self.request(unified_uv=True))
        self.assertEqual(response["status"], "failed")
        self.assertEqual(response["error"]["code"], "verification_failed")
        self.assertFalse(any(call[0] == "obj" for call in self.fake.calls))

    # The native export call returned and nothing was published: the progress is exactly known (partial, the
    # writer stays free), and a replay of the same request returns the recorded outcome instead of exporting again.
    def test_symlink_resource_is_partial_after_export_and_never_promoted(self):
        self.fake.resource_mode = "symlink"
        request = self.request()
        response = self.dispatch(request)
        self.assertEqual(response["status"], "partial")
        self.assertEqual(response["error"]["code"], "export_resources_invalid")
        self.assertFalse(any((self.root / "artifacts/unique export").iterdir()))
        self.assertEqual(self.dispatch(request), response)
        self.assertEqual(len([call for call in self.fake.calls if call[0] == "obj"]), 1)

    def test_escaped_mtl_reference_is_partial_and_preserves_external_file(self):
        self.fake.resource_mode = "escaped_map"
        self.fake.external = self.root / "keep-original.png"
        self.fake.external.write_bytes(b"outside staging; keep original")
        response = self.dispatch(self.request(unified_uv=True))
        self.assertEqual(response["status"], "partial")
        self.assertEqual(response["error"]["code"], "export_resources_invalid")
        self.assertEqual(self.fake.external.read_bytes(), b"outside staging; keep original")
        self.assertFalse(any((self.root / "artifacts/unique export").iterdir()))

    def test_native_return_escaping_staging_is_partial_verification_failure(self):
        self.fake.resource_mode = "escaped_return"
        self.fake.external = self.root / "keep-original.png"
        self.fake.external.write_bytes(b"outside staging; keep original")
        response = self.dispatch(self.request())
        self.assertEqual(response["status"], "partial")
        self.assertEqual(response["error"]["code"], "verification_failed")
        self.assertFalse(any((self.root / "artifacts/unique export").iterdir()))

    def test_destination_escape_is_failed_before_native_export(self):
        with tempfile.TemporaryDirectory(prefix="outside OBJ contract ") as outside:
            (self.root / "escape").symlink_to(Path(outside).resolve(), target_is_directory=True)
            response = self.dispatch(self.request(path="escape/panel.obj"))
            self.assertEqual(response["status"], "failed")
            self.assertEqual(response["error"]["code"], "unsafe_path")
            self.assertEqual(list(Path(outside).iterdir()), [])
        self.assertFalse(any(call[0] == "obj" for call in self.fake.calls))


if __name__ == "__main__":
    unittest.main()
