"""Materials extension (bridge/ext/materials.py): fabric.manage, fabric.maps, fabric.aop and
material.properties.

The fakes model only the documented CLO API call/readback contracts named in each test; they prove
no Marvelous Designer host behaviour.
"""
import copy
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
import zipfile

import test_construction_commands as construction

extended = construction.extended
bridge = construction.bridge


class BrowserContext:
    """ObjectBrowserContextOptions with every documented field (set_option refuses missing fields)."""
    def __init__(self):
        self.type, self.targetPrint, self.styleChipIndex, self.subItemIndex, self.folderName = 0, False, -1, -1, ""
        self.bIncludeUnusedObjects, self.bShowAllColorways, self.showAllColorways, self.colorwayIndex, self.bIncludePrints = False, False, 0, -1, False


def transform():
    return SimpleNamespace(angle=0.0, width_mm=100.0, width_percent=100.0, height_mm=100.0, height_percent=100.0, aspect_ratio_on=True,
                           position_x_mm=0.0, position_y_mm=0.0)


def face():
    return SimpleNamespace(
        texture_mapping="repeat", type="fabric",
        base_color=SimpleNamespace(color_hex_or_name="#FFFFFF", map=SimpleNamespace(has_map=False, image_path="", recolor_enabled=False,
                                   desaturate_enabled=False, switch_enabled=False, shadow_intensity=0, shadow_brightness=0, transformation=transform())),
        normal_map=SimpleNamespace(has_normal_map=False, image_path="", intensity=30, transformation=transform()),
        displacement_map=SimpleNamespace(has_displacement_map=False, image_path="", amount_mm=0.0, shift_mm=0.0, clipping_mm=0.0,
                                         particle_distance_mm=0.0, keep_continuity=False),
        opacity=SimpleNamespace(opacity_value=100, map=SimpleNamespace(has_map=False, image_path="", mode="alpha", transformation=transform())),
        reflection=SimpleNamespace(roughness=SimpleNamespace(type="intensity", has_map=False, image_path="", map_intensity=50, invert=False),
                                   reflection_intensity=10, metalness=0, metalness_map=SimpleNamespace(has_map=False, image_path="", transformation=transform())))


IDENTITY = {"angle": 0.0, "widthMm": 100.0, "widthPercent": 100.0, "heightMm": 100.0, "heightPercent": 100.0, "aspectRatioFixed": True,
            "posX": 0.0, "posY": 0.0}


def material_options():
    return SimpleNamespace(material_type="fabric", physical_type="woven", physical_preset="", physical_thickness_mm=0.5,
                           contextOptions=SimpleNamespace(targetComponent=0, textureMappingType=0, printType=0, materialType=""),
                           front=face(), back=face(), side=face())


class MaterialsNative(construction.ConstructionNative):
    def __init__(self, workdir):
        super().__init__()
        self.workdir = Path(workdir)
        self.workdir.mkdir(parents=True, exist_ok=True)
        t, f, u = self.modules["ApiTypes"], self.modules["fabric_api"], self.modules["utility_api"]
        t.ObjectBrowserContextOptions = BrowserContext
        t.OB_TYPE_AVATAR = 11
        t.COMPONENT_BUTTON, t.COMPONENT_THREAD, t.COMPONENT_NONE = 3, 4, -1
        t.TransformOptions = lambda: SimpleNamespace(angle=0.0, widthMm=0.0, widthPercent=0.0, heightMm=0.0, heightPercent=0.0,
                                                     aspectRatioFixed=False, posX=0.0, posY=0.0)
        self.current, self.info, self.item_no, self.store, self.context = 0, {}, {}, {}, BrowserContext()
        self.delete_returns, self.material_set_status, self.current_colorway = None, "success", 0
        # CLO docs: GetMaterialTextureTransformations colorway 0..n-1, -1 = current colorway.
        u.GetMaterialTextureTransformations = lambda colorway, i, browser, context: SimpleNamespace(**self.transforms.get(
            (i, context.mapType, self.current_colorway if colorway == -1 else colorway), IDENTITY))
        f.GetCurrentFabricIndex = lambda: self.current
        f.SetCurrentFabricIndex = lambda i: self.calls.append(("set_current", i)) or (setattr(self, "current", i) or True)
        f.GetPrimaryFabric = lambda: 0
        f.GetFabricIndex = lambda name: self.fabrics.index(name) if name in self.fabrics else -1
        f.GetFabricInformation = lambda i: dict(self.info.get(i, {"Classification": "Woven"}))
        f.SetFabricInformation = lambda i, data: self.info.__setitem__(i, {**self.info.get(i, {"Classification": "Woven"}), **data})
        f.GetFabricItemNo = lambda i: self.item_no.get(i, "")
        f.SetFabricItemNo = lambda i, value: self.item_no.__setitem__(i, value) or True
        f.GetFabricLength = lambda i: 1234.5
        f.GetFirstFabricTextureName = lambda: "denim"
        f.DeleteFabric = self.delete_fabric
        f.ReplaceFabric = lambda i, path: self.calls.append(("replace", i, path)) or (self.fabrics.__setitem__(i, Path(path).stem) or True)
        f.ExportZFab = lambda path, i: self.write_zip(path, {"fabric": self.fabrics[i]})
        f.ExportFabric = lambda path, i: (Path(path).write_text(json.dumps({"fabric": self.fabrics[i]})), path)[1]
        f.CreateZfabFromTextures = lambda path, *maps: self.calls.append(("create_zfab", path, maps)) or bool(self.write_zip(path, {"maps": maps}))
        f.CombineZfab = lambda path, base, target: self.calls.append(("combine", path, base, target)) or (self.write_zip(path, {}) and None)
        for name in ("normal", "displacement", "opacity", "roughness"):
            generate, delete = "AutoGenerateFabric%sMap" % name.title(), "DeleteFabric%sMap" % name.title()
            setattr(f, generate, lambda i, cw, name=name: self.generate_map(i, name))
            setattr(f, delete, lambda i, cw, name=name: self.texture_paths.__setitem__((i, name), ""))
        f.SetCustomImage = lambda i, path: self.calls.append(("custom_image", i, path))
        f.SetPBRMaterialDisplacementMap = lambda i, path: self.texture_paths.__setitem__((i, "displacement"), path) or True
        f.SetMaterialType = lambda i, side, value: self.mat(i, side).__setitem__("mtype", value)
        f.SetUseSameColorAsFront = lambda i, side, value: self.mat(i, side).__setitem__("same_color", value)
        f.SetUseSameMaterialAsFront = lambda i, side, value: self.mat(i, side).__setitem__("same_material", value)
        f.ImportSubstanceFile = lambda i, path: self.substance(i, path)
        f.ImportSubstanceFileAsFaceType = lambda i, path, face_name: self.calls.append(("substance_face", face_name)) or self.substance(i, path)
        f.SetSubstancePreset = lambda i, side, value: self.calls.append(("substance_preset", i, side, value))
        f.SetSubstanceResolution = lambda i, side, value: self.calls.append(("substance_resolution", i, side, value))
        f.AddTextureToPatterns = self.add_texture
        f.TransformAOPOnFabric = self.transform_aop
        u.SetBaseTextureMapImageDesaturation = lambda i, cw, value: self.material_store(0, i).front.base_color.map.__setattr__("desaturate_enabled", value)
        u.GetMaterialProperties = lambda cw, index, browser, props: copy.deepcopy(self.material_store(browser.type, index))
        u.SetMaterialProperties = self.set_material
        u.GetMaterialPropertiesAsJson = self.material_status
        u.GetObjectBrowserContext = lambda: copy.deepcopy(self.context)
        u.SetObjectBrowserContext = lambda options: setattr(self, "context", copy.deepcopy(options))

    @staticmethod
    def write_zip(path, payload):
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("fabric.json", json.dumps(payload))
        return path

    def png_file(self, name):
        path = self.workdir / name
        path.write_bytes(extended.png_bytes(8, 8, name.encode()))
        return str(path)

    def delete_fabric(self, i):
        self.calls.append(("delete_fabric", i))
        if self.delete_returns is not None:
            return self.delete_returns
        self.fabrics.pop(i)
        for pattern in self.patterns:
            if pattern["fabric"] == i:
                pattern["fabric"] = 0
            elif pattern["fabric"] > i:
                pattern["fabric"] -= 1
        return True

    def generate_map(self, i, name):
        self.calls.append(("generate", i, name))
        if self.texture_paths.get((i, "base_color")):
            self.texture_paths[(i, name)] = self.png_file("generated-%d-%s.png" % (i, name))

    def substance(self, i, path):
        self.calls.append(("substance", i, path))
        self.texture_paths[(i, "base_color")] = self.png_file("substance-%d.png" % i)
        return True

    def add_texture(self, path, colorway, fabric, chip, mode, side):
        self.calls.append(("aop_add", path, colorway, fabric, chip, mode, side))
        if mode == 1:
            self.texture_paths[(fabric, "base_color")] = path
        return json.dumps({"status": "done", "description": "applied"})

    def transform_aop(self, mode, colorway, fabric, chip, options, side):
        self.calls.append(("aop_transform", mode, colorway, fabric, chip, vars(options).copy(), side))
        if mode == 1:
            self.transforms[(fabric, 0, self.current_colorway if colorway == -1 else colorway)] = vars(options).copy()
        return json.dumps({"status": "success", "description": "transformed"})

    def material_store(self, ob_type, index):
        return self.store.setdefault((ob_type, index), material_options())

    def material_status(self, colorway, index, browser, props):
        # 11 = OB_TYPE_AVATAR: not listed by GetObjectBrowserItems, but the material code resolves avatars (binary branch).
        names = {0: list(self.fabrics) if getattr(browser, "bIncludeUnusedObjects", False) else self.used_fabrics(), 2: ["Snap"],
                 11: ["FemaleTemplate"]}.get(browser.type, [])
        if not 0 <= index < len(names):
            return json.dumps({"status": "error", "message": "No object at index %d" % index})
        return json.dumps({"status": "success", "properties": {"name": names[index]}})

    def set_material(self, colorway, index, browser, context, values):
        self.calls.append(("set_material", browser.type, index))
        if self.material_set_status == "success":
            self.store[(browser.type, index)] = copy.deepcopy(values)
        return json.dumps({"status": self.material_set_status, "message": "fake"})

    def browser_items(self, options):
        if OB_INDEX.get(options.type) == "OB_TYPE_TRIM":
            return json.dumps({"ObjectType": "OB_TYPE_TRIM", "ObjectNameList": ["Snap"]})
        if options.type not in OB_INDEX:  # CLO docs: unsupported types (avatar) yield an empty list
            return json.dumps({"ObjectType": "", "ObjectNameList": []})
        return super().browser_items(options)


OB_INDEX = {i: name for i, name in enumerate(construction.OB_TYPES)}


class MaterialsCase(construction.ConstructionCase):
    def setUp(self):
        super().setUp()
        self.fake = MaterialsNative(self.root / "native-out")

    def failed(self, command, code=None):
        response = self.dispatch(command)
        self.assertEqual(response["status"], "failed", response.get("result"))
        if code:
            self.assertEqual(response["error"]["code"], code, response["error"])
        return response

    def textured(self, index=0):
        self.fake.texture_paths[(index, "base_color")] = self.fake.png_file("base-%d.png" % index)


class FabricManageTests(MaterialsCase):
    def test_get_overview_and_details(self):
        self.ok(self.polygon())
        response = self.ok({"kind": "fabric.manage", "action": "get", "fabric_index": 0})
        result = response["result"]
        self.assertEqual(result["names"], ["Default"])
        self.assertEqual(result["fabric"]["used_by_patterns"], [0])
        self.assertEqual(result["fabric"]["information"], {"Classification": "Woven"})
        self.assertEqual(result["first_texture_name"], "denim")
        found = self.ok({"kind": "fabric.manage", "action": "find", "name": "Default"})
        self.assertEqual((found["result"]["fabric_index"], found["verification"]["level"]), (0, "verified"))
        self.assertFalse(self.ok({"kind": "fabric.manage", "action": "find", "name": "Nope"})["result"]["found"])

    def test_delete_refuses_used_fabric_and_verifies_name_list(self):
        self.ok(self.polygon())
        self.fake.fabrics.append("Silk")
        self.fake.patterns[0]["fabric"] = 1
        self.failed({"kind": "fabric.manage", "action": "delete", "fabric_index": 1}, "precondition_failed")
        self.failed({"kind": "fabric.manage", "action": "delete", "fabric_index": 1, "force": True}, "invalid_arguments")
        self.assertEqual(self.calls("delete_fabric"), [])
        response = self.ok({"kind": "fabric.manage", "action": "delete", "fabric_index": 1, "force": True, "recovery_path": "artifacts/r.zprj",
                            "expected_name": "Silk"})
        self.assertEqual(response["verification"]["level"], "verified")
        self.assertIn("fabric_name_list_without_entry", response["verification"]["checks"])
        self.assertEqual(response["result"]["reassigned_patterns"], {"0": 0})
        self.assertTrue((self.root / "artifacts/r.zprj").is_file())
        self.failed({"kind": "fabric.manage", "action": "delete", "fabric_index": 0}, "precondition_failed")  # only fabric

    def test_delete_native_false_is_partial_and_foreign_properties_rejected(self):
        self.fake.fabrics.append("Silk")
        self.fake.delete_returns = False
        self.assertEqual(self.dispatch({"kind": "fabric.manage", "action": "delete", "fabric_index": 1})["status"], "partial")
        self.failed({"kind": "fabric.manage", "action": "set_current", "fabric_index": 0, "name": "x"}, "invalid_arguments")
        self.failed({"kind": "fabric.manage", "action": "set_item_no"}, "invalid_arguments")

    def test_setters_verified_by_readback_and_mismatch_is_partial(self):
        self.fake.fabrics.append("Silk")
        self.assertEqual(self.ok({"kind": "fabric.manage", "action": "set_current", "fabric_index": 1})["verification"]["level"], "verified")
        info = self.ok({"kind": "fabric.manage", "action": "set_info", "fabric_index": 1, "information": {"Content": "100% silk"}})
        self.assertEqual(info["result"]["other_keys_preserved"], {"Classification": True})
        self.assertEqual(info["verification"]["level"], "verified")
        self.assertEqual(self.ok({"kind": "fabric.manage", "action": "set_item_no", "fabric_index": 1, "item_no": "S-1"})["verification"]["level"], "verified")
        self.fake.modules["fabric_api"].SetFabricItemNo = lambda i, value: True
        self.assertEqual(self.dispatch({"kind": "fabric.manage", "action": "set_item_no", "fabric_index": 1, "item_no": "S-2"})["status"], "partial")
        self.failed({"kind": "fabric.manage", "action": "set_info", "fabric_index": 1, "information": {"bad/key": "x"}}, "invalid_arguments")

    def test_replace_export_create_and_combine(self):
        (self.root / "in.zfab").write_bytes(b"zfab")
        replaced = self.ok({"kind": "fabric.manage", "action": "replace", "fabric_index": 0, "path": "in.zfab"})
        self.assertEqual(replaced["result"]["name_after"], "in")
        self.assertEqual(replaced["verification"]["level"], "observed")
        exported = self.ok({"kind": "fabric.manage", "action": "export", "fabric_index": 0, "path": "artifacts/f/out.zfab"})
        self.assertEqual(exported["verification"]["level"], "verified")
        self.assertTrue(zipfile.is_zipfile(self.root / "artifacts/f/out.zfab"))
        self.assertIn("json_parse", self.ok({"kind": "fabric.manage", "action": "export", "fabric_index": 0, "path": "artifacts/f/out.jfab"})["verification"]["checks"])
        self.failed({"kind": "fabric.manage", "action": "export", "fabric_index": 0, "path": "outside.zfab"}, "unsafe_path")
        self.png("base.png")
        created = self.ok({"kind": "fabric.manage", "action": "create_from_textures", "path": "artifacts/f/new.zfab", "textures": {"base_color": "base.png"}})
        self.assertEqual(self.calls("create_zfab")[0][2][1:], ("", "", "", "", ""))
        self.assertTrue(created["result"]["zip_container_valid"])
        combined = self.ok({"kind": "fabric.manage", "action": "combine", "path": "artifacts/f/mix.zfab", "physical_zfab": "in.zfab", "image_zfab": "artifacts/f/new.zfab"})
        self.assertEqual(combined["verification"]["level"], "verified")
        self.assertEqual(self.dispatch({"kind": "fabric.manage", "action": "combine", "path": "artifacts/f/mix.zfab", "physical_zfab": "in.zfab",
                                        "image_zfab": "artifacts/f/new.zfab"})["error"]["code"], "file_exists")


class FabricMapsTests(MaterialsCase):
    def test_generate_requires_base_color_and_reads_back(self):
        self.failed({"kind": "fabric.maps", "action": "generate", "fabric_index": 0, "map": "normal"}, "precondition_failed")
        self.textured()
        response = self.ok({"kind": "fabric.maps", "action": "generate", "fabric_index": 0, "map": "normal"})
        self.assertEqual(response["verification"]["level"], "verified")
        self.assertTrue(response["result"]["map_after"]["assigned"])
        deleted = self.ok({"kind": "fabric.maps", "action": "delete", "fabric_index": 0, "map": "normal"})
        self.assertFalse(deleted["result"]["map_after"]["assigned"])
        self.fake.modules["fabric_api"].AutoGenerateFabricRoughnessMap = lambda i, cw: None
        self.assertEqual(self.dispatch({"kind": "fabric.maps", "action": "generate", "fabric_index": 0, "map": "roughness"})["status"], "partial")

    def test_material_type_same_as_front_and_displacement(self):
        self.assertEqual(self.ok({"kind": "fabric.maps", "action": "material_type", "fabric_index": 0, "material_type": 3})["verification"]["level"], "verified")
        same = self.ok({"kind": "fabric.maps", "action": "same_as_front", "fabric_index": 0, "face": "back", "same_color": False, "same_material": False})
        self.assertEqual(set(same["result"]["checks"]), {"same_color", "same_material"})
        self.failed({"kind": "fabric.maps", "action": "same_as_front", "fabric_index": 0, "face": "front", "same_color": True}, "invalid_arguments")
        self.png("disp.png")
        disp = self.ok({"kind": "fabric.maps", "action": "displacement_map", "fabric_index": 0, "path": "disp.png"})
        self.assertEqual(disp["result"]["checks"]["displacement_map_sha256"]["status"], "matched")
        self.failed({"kind": "fabric.maps", "action": "material_type", "fabric_index": 0, "material_type": 3, "face": "side"}, "invalid_arguments")

    def test_desaturate_reads_back_through_material_properties(self):
        self.ok(self.polygon())
        self.failed({"kind": "fabric.maps", "action": "desaturate", "fabric_index": 0, "enabled": True}, "precondition_failed")
        self.textured()
        response = self.ok({"kind": "fabric.maps", "action": "desaturate", "fabric_index": 0, "enabled": True})
        self.assertEqual(response["verification"]["level"], "verified")
        self.assertTrue(response["result"]["readback"]["value"])

    def test_substance_import_preset_and_get(self):
        (self.root / "leather.sbsar").write_bytes(b"sbsar")
        imported = self.ok({"kind": "fabric.maps", "action": "substance_import", "fabric_index": 0, "path": "leather.sbsar"})
        self.assertEqual((imported["result"]["maps_changed"], imported["verification"]["level"]), (["base_color"], "verified"))
        face = self.ok({"kind": "fabric.maps", "action": "substance_import", "fabric_index": 0, "path": "leather.sbsar", "face": "back"})
        self.assertEqual(self.calls("substance_face")[0][1], "Back")
        self.assertEqual(face["verification"]["level"], "observed")
        preset = self.ok({"kind": "fabric.maps", "action": "substance_preset", "fabric_index": 0, "face": "front", "preset_index": 2})
        self.assertEqual(preset["verification"]["level"], "observed")
        self.assertEqual(self.calls("substance_preset")[0][1:], (0, 0, 2))
        got = self.ok({"kind": "fabric.maps", "action": "get", "fabric_index": 0})
        self.assertTrue(got["result"]["maps"]["base_color"]["assigned"])
        self.failed({"kind": "fabric.maps", "action": "substance_import", "fabric_index": 0, "path": "leather.png"}, "invalid_path")

    def test_same_color_is_implied_by_the_material_link(self):
        # Live MD 2026.1.219: with same_material on the colour flag reads false whatever is sent; same_color alone works.
        f, order = self.fake.modules["fabric_api"], []

        def set_material(i, side, value):
            order.append("material")
            self.fake.mat(i, side)["same_material"] = value
            if value:
                self.fake.mat(i, side)["same_color"] = False
        f.SetUseSameMaterialAsFront = set_material
        f.SetUseSameColorAsFront = lambda i, side, value: order.append("color") or self.fake.mat(i, side).__setitem__("same_color", value)
        f.GetUseSameColorAsFront = lambda i, side: False if self.fake.mat(i, side)["same_material"] else self.fake.mat(i, side)["same_color"]
        response = self.ok({"kind": "fabric.maps", "action": "same_as_front", "fabric_index": 0, "face": "back", "same_color": True, "same_material": True})
        self.assertEqual(order, ["material"])
        self.assertEqual(response["verification"]["level"], "verified")
        self.assertIn("implied", response["result"]["same_color"])
        colour = self.ok({"kind": "fabric.maps", "action": "same_as_front", "fabric_index": 0, "face": "back", "same_color": True, "same_material": False})
        self.assertEqual(colour["result"]["native_order"], ["SetUseSameMaterialAsFront", "SetUseSameColorAsFront"])
        self.assertEqual(colour["verification"]["level"], "verified")

    def test_same_color_tied_to_material_link_is_reported(self):
        f = self.fake.modules["fabric_api"]
        f.GetUseSameColorAsFront = lambda i, side: False if self.fake.mat(i, side)["same_material"] else self.fake.mat(i, side)["same_color"]
        response = self.dispatch({"kind": "fabric.maps", "action": "same_as_front", "fabric_index": 0, "face": "side", "same_color": True})
        self.assertEqual(response["status"], "partial")
        self.assertIn("material link", response["error"]["message"])
        self.assertTrue(response["result"]["same_material_after"])

    def test_displacement_images_skip_the_8bit_library_gate(self):
        # CLO docs: IsReadableImageFormat = displayable as a Library Windows thumbnail (<= 8 bit per channel).
        self.fake.modules["utility_api"].IsReadableImageFormat = lambda path: "16" not in Path(path).name
        self.png("disp16.png")
        self.png("base16.png")
        self.png("base.png")
        self.ok({"kind": "fabric.maps", "action": "displacement_map", "fabric_index": 0, "path": "disp16.png"})
        self.ok({"kind": "fabric.manage", "action": "create_from_textures", "path": "artifacts/f/d.zfab", "textures": {"base_color": "base.png", "displacement": "disp16.png"}})
        self.failed({"kind": "fabric.manage", "action": "create_from_textures", "path": "artifacts/f/e.zfab", "textures": {"base_color": "base16.png"}}, "invalid_arguments")
        self.failed({"kind": "fabric.aop", "action": "add_texture", "fabric_index": 0, "path": "base16.png"}, "invalid_arguments")


class FabricAopTests(MaterialsCase):
    def test_add_texture_base_color_verified_and_print_observed(self):
        self.ok(self.polygon())
        self.png("print.png")
        base = self.ok({"kind": "fabric.aop", "action": "add_texture", "fabric_index": 0, "path": "print.png", "mode": "base_color_map"})
        self.assertEqual(base["verification"]["level"], "verified")
        self.assertEqual(self.calls("aop_add")[0][2:], (-1, 0, -1, 1, 0))
        printed = self.ok({"kind": "fabric.aop", "action": "add_texture", "fabric_index": 0, "path": "print.png"})
        self.assertEqual(printed["verification"]["level"], "observed")
        self.fake.modules["fabric_api"].AddTextureToPatterns = lambda *args: json.dumps({"status": "error", "description": "bad chip"})
        self.assertEqual(self.dispatch({"kind": "fabric.aop", "action": "add_texture", "fabric_index": 0, "path": "print.png"})["status"], "partial")

    def test_transform_fills_current_for_base_color_and_requires_complete_print(self):
        self.ok(self.polygon())
        response = self.ok({"kind": "fabric.aop", "action": "transform", "fabric_index": 0, "mode": "base_color_map", "transform": {"angle_deg": 45}})
        sent = self.calls("aop_transform")[0][5]
        self.assertEqual((sent["angle"], sent["widthMm"]), (45.0, 100.0))
        self.assertEqual(response["verification"]["level"], "verified")
        self.failed({"kind": "fabric.aop", "action": "transform", "fabric_index": 0, "transform": {"angle_deg": 10}}, "invalid_arguments")
        full = {"angle_deg": 10, "width_pct": 50, "height_pct": 50, "pos_x_mm": 0, "pos_y_mm": 0}
        self.assertEqual(self.ok({"kind": "fabric.aop", "action": "transform", "fabric_index": 0, "transform": full})["verification"]["level"], "observed")
        self.failed({"kind": "fabric.aop", "action": "transform", "fabric_index": 0, "transform": {**full, "width_mm": 5}}, "invalid_arguments")
        self.failed({"kind": "fabric.aop", "action": "transform", "fabric_index": 0, "mode": "base_color_map", "style_chip_index": 1,
                     "transform": {"angle_deg": 5}}, "invalid_arguments")

    def test_add_texture_accepts_style_chip_in_base_color_mode(self):
        # CLO docs: AddTextureToPatterns takes _styleChipIndex in both modes (only TransformAOPOnFabric limits it to Print).
        self.ok(self.polygon())
        self.png("print.png")
        response = self.ok({"kind": "fabric.aop", "action": "add_texture", "fabric_index": 0, "path": "print.png", "mode": "base_color_map", "style_chip_index": 1})
        self.assertEqual(self.calls("aop_add")[0][2:], (-1, 0, 1, 1, 0))
        self.assertEqual(response["verification"]["level"], "observed")

    def test_transform_reads_current_and_after_in_the_target_colorway(self):
        # CLO docs: TransformAOPOnFabric colorway 0..n-1; GetMaterialTextureTransformations reads that colorway (-1 = current).
        self.ok(self.polygon())
        self.fake.transforms[(0, 0, 1)] = dict(IDENTITY, widthMm=250.0)
        response = self.ok({"kind": "fabric.aop", "action": "transform", "fabric_index": 0, "mode": "base_color_map", "colorway_index": 1,
                            "transform": {"angle_deg": 30}})
        sent = self.calls("aop_transform")[0]
        self.assertEqual((sent[2], sent[5]["widthMm"], sent[5]["angle"]), (1, 250.0, 30.0))
        self.assertEqual(response["verification"]["level"], "verified")
        self.assertEqual(response["result"]["readback_colorway_index"], 1)
        self.assertNotIn((0, 0, 0), self.fake.transforms)


class MaterialPropertiesTests(MaterialsCase):
    def test_get_and_set_with_readback(self):
        self.ok(self.polygon())
        got = self.ok({"kind": "material.properties", "action": "get", "object_type": "fabric", "object_index": 0, "expected_name": "Default"})
        self.assertEqual(got["result"]["face"]["normal_map"]["intensity"], 30)
        self.png("normal.png")
        response = self.ok({"kind": "material.properties", "action": "set", "object_type": "fabric", "object_index": 0, "component": "back",
                            "values": {"normal_map.intensity": 80, "base_color.color_hex_or_name": "#FF0000", "normal_map.image_path": "normal.png",
                                       "physical_thickness_mm": 0.8}})
        self.assertEqual(response["verification"]["level"], "verified")
        self.assertEqual(self.fake.store[(0, 0)].back.normal_map.intensity, 80)
        self.assertEqual(self.fake.store[(0, 0)].front.normal_map.intensity, 30)
        self.assertEqual(response["result"]["checks"]["back.normal_map.image_path"]["status"], "matched")

    def test_rejections_and_native_error(self):
        self.ok(self.polygon())
        for command in ({"kind": "material.properties", "action": "set", "object_type": "fabric", "object_index": 0, "values": {"normal_map.has_normal_map": True}},
                        {"kind": "material.properties", "action": "set", "object_type": "fabric", "object_index": 0, "values": {"normal_map.intensity": 1.5}},
                        {"kind": "material.properties", "action": "get", "object_type": "fabric", "object_index": 0, "component": "thread"},
                        {"kind": "material.properties", "action": "get", "object_type": "pom", "object_index": 0},
                        {"kind": "material.properties", "action": "get", "object_type": "fabric", "object_index": 0, "show_all_colorways": True}):
            self.failed(command, "invalid_arguments")
        self.failed({"kind": "material.properties", "action": "get", "object_type": "fabric", "object_index": 5}, "object_not_found")
        self.fake.material_set_status = "error"
        self.assertEqual(self.dispatch({"kind": "material.properties", "action": "set", "object_type": "fabric", "object_index": 0,
                                        "values": {"normal_map.intensity": 70}})["status"], "partial")

    def test_single_faced_type_uses_front_stack_and_mismatch_is_partial(self):
        response = self.ok({"kind": "material.properties", "action": "set", "object_type": "trim", "object_index": 0, "sub_item_index": 1,
                            "values": {"reflection.metalness": 40}})
        self.assertEqual(response["result"]["face_stack"], "front")
        self.assertEqual(self.fake.store[(2, 0)].front.reflection.metalness, 40)
        self.fake.modules["utility_api"].SetMaterialProperties = lambda *args: json.dumps({"status": "success"})
        self.assertEqual(self.dispatch({"kind": "material.properties", "action": "set", "object_type": "trim", "object_index": 0,
                                        "values": {"reflection.metalness": 90}})["status"], "partial")

    def test_browser_context_round_trip(self):
        response = self.ok({"kind": "material.properties", "action": "browser_context", "object_type": "graphic", "include_unused": True, "folder_name": "Prints"})
        self.assertEqual(response["verification"]["level"], "verified")
        self.assertEqual((self.fake.context.type, self.fake.context.folderName), (1, "Prints"))

    def test_avatar_is_not_listed_by_object_browser_items(self):
        # CLO docs: GetObjectBrowserItems yields an empty list for avatar; the index is checked by GetMaterialPropertiesAsJson.
        got = self.ok({"kind": "material.properties", "action": "get", "object_type": "avatar", "object_index": 0, "sub_item_index": 0})
        self.assertIsNone(got["result"]["object_name"])
        self.assertIn("avatar is not in the documented GetMaterialProperties type list", got["verification"]["unverified"])
        self.failed({"kind": "material.properties", "action": "get", "object_type": "avatar", "object_index": 3}, "object_not_found")

    def test_set_requires_confirmed_context_and_sub_item_types(self):
        self.ok(self.polygon())
        self.fake.modules["utility_api"].GetMaterialPropertiesAsJson = lambda *args: (_ for _ in ()).throw(RuntimeError("unavailable"))
        self.assertEqual(self.ok({"kind": "material.properties", "action": "get", "object_type": "fabric", "object_index": 0})["verification"]["level"], "observed")
        self.failed({"kind": "material.properties", "action": "set", "object_type": "fabric", "object_index": 0, "values": {"normal_map.intensity": 70}},
                    "precondition_failed")
        self.assertEqual(self.calls("set_material"), [])
        for object_type in ("fabric", "graphic"):
            self.failed({"kind": "material.properties", "action": "get", "object_type": object_type, "object_index": 0, "sub_item_index": 0}, "invalid_arguments")

    def test_set_displacement_image_without_8bit_gate(self):
        self.ok(self.polygon())
        self.fake.modules["utility_api"].IsReadableImageFormat = lambda path: "16" not in Path(path).name
        self.png("h16.png")
        response = self.ok({"kind": "material.properties", "action": "set", "object_type": "fabric", "object_index": 0,
                            "values": {"displacement_map.image_path": "h16.png"}})
        self.assertEqual(response["result"]["checks"]["front.displacement_map.image_path"]["status"], "matched")
        self.failed({"kind": "material.properties", "action": "set", "object_type": "fabric", "object_index": 0,
                     "values": {"normal_map.image_path": "h16.png"}}, "invalid_arguments")


if __name__ == "__main__":
    unittest.main()
