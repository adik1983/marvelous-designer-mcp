"""Render/animation extension (bridge/ext/render_anim.py): render.settings, render.image,
view.display, animation.timeline and wind.

The fakes model the documented CLO API contracts (option struct fields, return types) and, where the
reference is silent, the MD 2026.1.219 behaviour read from the binaries (marked "BIN" in the module
docstring of render_anim.py): ExportTurntableImages argument checks and file naming, the file-path
form of ExportStdViewImage, the stubbed custom-view renders, the 0..255 background scale and the
missing customViewList for an empty custom view list. They prove no Marvelous Designer host
behaviour, render output or codec availability.
"""
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
import zipfile

import test_detail_commands as detail

extended = detail.extended
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32
MOV = b"\x00\x00\x00\x14ftypqt  " + b"\x00" * 32
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32


def png(path, tag=b""):
    Path(path).write_bytes(extended.png_bytes(32, 16, tag))
    return str(path)


def options_class(fields):
    defaults = {"int": 0, "float": 0.0, "bool": False, "str": ""}

    class Options:
        def __init__(self):
            for name, kind in fields.items():
                setattr(self, name, defaults[kind])
    return Options


RENDER = {"m_RenderEngineType": "int", "m_bCPUSupporting": "bool", "m_bLowGPUPriority": "bool", "m_NoiseThreshold": "float",
          "m_MaxRenderTime": "int", "m_SeamPuckeringIntensity": "float", "m_LightQuality": "int", "m_MaterialQuality": "int",
          "m_bKnitWearFrustumCulling": "bool", "m_bKnitWearLOD": "bool", "m_ColorMappingType": "int", "m_BurnValue": "float",
          "m_bLinearWorkFlow": "bool", "m_ImageFilterSize": "float"}


class RenderNative(detail.DetailNative):
    def __init__(self):
        super().__init__()
        t, u, e = self.modules["ApiTypes"], self.modules["utility_api"], self.modules["export_api"]
        import importlib.util
        spec = importlib.util.spec_from_file_location("render_ext_tables", Path(__file__).resolve().parents[1] / "bridge/ext/render_anim.py")
        module = importlib.util.module_from_spec(spec)
        module.core = SimpleNamespace(**{k: v for k, v in vars(detail.bridge).items() if not k.startswith("__")})
        spec.loader.exec_module(module)
        self.image_fields = module.IMAGE_VIDEO_FIELDS
        t.RenderPropertyOptions = options_class(RENDER)
        t.RenderImageVideoOptions = options_class(self.image_fields)
        t.VideoExportOption = options_class({"width": "int", "height": "int", "fps": "int", "startFrame": "int", "endFrame": "int"})
        t.WindControllerOptions = options_class({"bWindActive": "bool", "windType": "int", "strength": "float", "decay": "float", "frequency": "float",
                                                 "turbulence": "float", "x": "float", "y": "float", "z": "float", "rotationX": "float",
                                                 "rotationY": "float", "rotationZ": "float"})
        self.render = {name: (False if kind == "bool" else 1) for name, kind in RENDER.items()}
        self.image_video = {name: ("" if kind == "str" else False if kind == "bool" else 0) for name, kind in self.image_fields.items()}
        self.hide_image_field, self.ignore_render, self.schematic = None, False, False
        self.custom_view_list = [{"cameraMatrix": [1.0] * 12, "fov": 40.0, "name": "Front"}]
        self.quality, self.garment_style, self.viewpoint = False, 1, 0
        self.wind = {"active": False, "position": [0.0, 0.0, 0.0], "rotation": [0.0, 0.0, 0.0]}
        self.controllers = [t.WindControllerOptions()]
        self.video_bytes = MP4
        # Render settings (documented contract: string of property values). Getter keys deliberately differ in
        # prefix style from the option fields.
        u.GetRenderingProperties = lambda: json.dumps({"RenderProperty": {name[2:]: value for name, value in self.render.items()}})
        u.SetRenderingProperties = self.set_render
        u.GetRenderImageVideoProperties = lambda: json.dumps({k: v for k, v in self.image_video.items() if k != self.hide_image_field})
        u.SetRenderImageVideoProperties = lambda options: self.image_video.update({k: getattr(options, k) for k in self.image_fields})
        u.GetSchematicRender = lambda: self.schematic
        u.SetSchematicRender = lambda value: setattr(self, "schematic", value)
        for name in ("SetSchematicClothRenderType", "SetSchematicClothColor", "SetSchematicBrightness", "SetSchematicSilhouetteLineWidth",
                     "SetSchematicSeamLineWidth", "SetSchematicInternalLineWidth", "SetSchematicTopstitchLineScalePercent", "SetShowSchematicSilhouetteLine",
                     "SetShowSchematicSeamLine", "SetShowSchematicInternalLine", "SetShowSchematicTopstitchLine", "SetGarmentDisplayProperties",
                     "SetEnvironmentDisplayProperties", "SetShowHideColorOptions", "SetTrimDisplaySettings", "SetFormat3DBackground",
                     "SetCropBackground", "SetZoomView", "LoadCustomViewIn3DWindow", "SetAnimationRecording", "CopyFromFirstClothCache"):
            setattr(u, name, lambda *args, name=name: self.calls.append((name,) + args))
        # Exports
        e.ExportStdViewImage = self.std_view
        # BIN: both custom-view render overloads and the zcmr render return "" without rendering on MD 2026.1.219.
        e.ExportRenderingImageForCustomView = lambda path, view, cw: self.calls.append(("custom_render", path, view, cw)) or ""
        e.ExportRenderingImageForZcmrFile = lambda zcmr, out, cw: self.calls.append(("zcmr_render", zcmr, out, cw)) or ""
        e.ExportTurntableImages = self.turntable
        e.ExportTurntableVideo = lambda path: self.calls.append(("turntable_video", path)) or (Path(path).write_bytes(MP4), path)[1]
        e.ExportCustomViewSnapshot = self.custom_view_snapshot
        e.ExportZCMR = lambda folder: self.calls.append(("export_zcmr", folder)) or [self.zcmr(Path(folder) / ("view%d.zcmr" % k)) for k in range(len(self.custom_view_list))]
        e.GenerateZcmrFrom3DWindow = self.generate_zcmr
        e.ExportAnimationVideo = lambda path, options: self.calls.append(("video", vars(options).copy())) or (Path(path).write_bytes(self.video_bytes), path)[1]
        # BIN: an empty custom view list leaves "customViewList" out (dumped as null).
        u.GetCustomViewInformation = lambda: json.dumps({"customViewList": self.custom_view_list}) if self.custom_view_list else "null"
        # View
        u.GetQualityRenderStatus = lambda: self.quality
        u.SetQualityRender = lambda value: setattr(self, "quality", value)
        u.Get3DGarmentRenderingStyle = lambda: self.garment_style
        u.Set3DGarmentRenderingStyle = lambda value: setattr(self, "garment_style", value if 0 <= value <= 6 else 1)
        u.GetViewPoint = lambda: self.viewpoint
        u.SetViewPoint = lambda value: setattr(self, "viewpoint", value)
        # Animation
        u.SetStartAnimationFrame = lambda value: self.calls.append(("start", value)) or self.frames.__setitem__("start", value)
        u.SetEndAnimationFrame = lambda value: self.calls.append(("end", value)) or self.frames.__setitem__("end", value)
        u.SetCurrentAnimationFrame = lambda value: self.frames.__setitem__("current", value)
        u.MoveAnimationFrame = lambda value: self.frames.__setitem__("current", value)
        u.GetAnimationLayerFrameRange = lambda layer: (0.0, 30.0) if layer == 0 else (-3.4e38, -3.4e38)
        # Wind
        u.GetWindActive = lambda: self.wind["active"]
        u.SetWindActive = lambda value: self.wind.__setitem__("active", value)
        u.GetWindPosition = lambda: list(self.wind["position"])
        u.SetWindPosition = lambda x, y, z: self.wind.__setitem__("position", [x, y, z])
        u.GetWindRotation = lambda: list(self.wind["rotation"])
        u.SetWindRotation = lambda x, y, z: self.wind.__setitem__("rotation", [x, y, z])
        u.GetWindControllerSettings = self.get_controller
        u.SetWindControllerSettings = self.set_controller

    def set_render(self, options):
        self.calls.append(("set_render", {k: getattr(options, k) for k in RENDER}))
        if not self.ignore_render:
            self.render = {k: getattr(options, k) for k in RENDER}

    def std_view(self, view, target, colorway, width, height, frame_all):
        # BIN: a file path with an extension is required; the image is written exactly there; JSON is returned.
        self.calls.append(("std_view", view, target, colorway, width, height, frame_all))
        path = Path(target)
        if not path.suffix:
            return "Please provide filepath with extension"
        png(path, b"std")
        folder = str(path.parent) + "/"
        return json.dumps({"imageExtension": path.suffix[1:], "images": [{"colorwayFolderPath": folder, "colorwayName": "Default Colorway",
                                                                          "imagePath": str(path)}],
                           "includeAllColorways": "false", "selectedColorwayName": "Default Colorway", "snapshotFolderPath": folder})

    def turntable(self, path, count, width, height, start):
        # BIN (CLOFileIOImpl::ExportTurntableImages): every int >= 1, else [] without writing; image 0 at `path`,
        # then <stem>_<i><ext> for i = start..count-1.
        self.calls.append(("turntable", path, count, width, height, start))
        if min(count, width, height, start) < 1:
            return []
        base = Path(path)
        written = [png(base, b"t0")]
        written += [png(base.with_name("%s_%d%s" % (base.stem, i, base.suffix)), b"t%d" % i) for i in range(start, count)]
        return written

    def custom_view_snapshot(self, folder, width, height, prefix):
        self.calls.append(("custom_view_snapshot", folder, width, height, prefix))
        return [png(Path(folder) / ("%s%d.png" % (prefix, k)), b"cv%d" % k) for k in range(len(self.custom_view_list))]

    @staticmethod
    def zcmr(path):
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("camera.json", "{}")
        return str(path)

    def generate_zcmr(self, path, add):
        # BIN: add=True appends a custom view named after the file stem, then writes the camera file.
        self.calls.append(("generate_zcmr", path, add))
        if add:
            self.custom_view_list.append({"cameraMatrix": [0.0] * 12, "fov": 30.0, "name": Path(path).stem})
        self.zcmr(path)
        return [path]

    def get_controller(self, index):
        source = self.controllers[index] if index < len(self.controllers) else self.modules["ApiTypes"].WindControllerOptions()
        copy = self.modules["ApiTypes"].WindControllerOptions()
        copy.__dict__.update(vars(source))
        return copy

    def set_controller(self, index, options):
        if index >= len(self.controllers):
            return False
        self.controllers[index] = options
        return True


class RenderCase(detail.DetailCase):
    def setUp(self):
        super().setUp()
        self.fake = RenderNative()

    def failed(self, command, code=None, status="failed"):
        response = self.dispatch(command)
        self.assertEqual(response["status"], status, response.get("result"))
        if code:
            self.assertEqual(response["error"]["code"], code, response["error"])
        return response


class RenderSettingsTests(RenderCase):
    def test_get_maps_prefixed_getter_keys(self):
        result = self.ok({"kind": "render.settings", "action": "get"})["result"]
        self.assertEqual(result["rendering"]["fields"]["m_bCPUSupporting"], False)
        self.assertEqual(result["rendering"]["unmatched_fields"], [])
        self.assertEqual(result["image_video"]["unmatched_fields"], [])
        self.assertNotIn("host_note", result)

    def test_set_render_round_trips_whole_object(self):
        response = self.ok({"kind": "render.settings", "action": "set_render", "values": {"m_MaxRenderTime": 120, "m_bLinearWorkFlow": True}})
        self.assertEqual(response["verification"]["level"], "verified")
        sent = self.calls("set_render")[0][1]
        self.assertEqual((sent["m_MaxRenderTime"], sent["m_LightQuality"]), (120, 1))
        self.failed({"kind": "render.settings", "action": "set_render", "values": {"m_Unknown": 1}}, "invalid_arguments")
        self.failed({"kind": "render.settings", "action": "set_render", "values": {"m_MaxRenderTime": 1.5}}, "invalid_arguments")
        self.fake.ignore_render = True
        self.failed({"kind": "render.settings", "action": "set_render", "values": {"m_MaxRenderTime": 60}}, status="partial")

    def test_md_stub_getters_returning_empty_object_refuse_the_setters(self):
        # BIN MD 2026.1.219: Get*Properties serialise an empty map, Set*Properties ignore the struct.
        u = self.fake.modules["utility_api"]
        u.GetRenderingProperties = lambda: "{}"
        u.GetRenderImageVideoProperties = lambda: "{}"
        got = self.ok({"kind": "render.settings", "action": "get"})["result"]
        self.assertIn("host_note", got)
        refused = self.failed({"kind": "render.settings", "action": "set_render", "values": {"m_MaxRenderTime": 60}}, "unsupported_host_option")
        self.assertEqual(refused["error"]["details"]["getter"], "GetRenderingProperties")
        self.failed({"kind": "render.settings", "action": "set_image_video", "values": {"m_Width": 1920}}, "unsupported_host_option")
        self.assertEqual(self.calls("set_render"), [])

    def test_image_video_refuses_unreadable_fields_and_unsafe_paths(self):
        self.fake.hide_image_field = "m_Texture"
        refused = self.failed({"kind": "render.settings", "action": "set_image_video", "values": {"m_Width": 1920}}, "precondition_failed")
        self.assertEqual(refused["error"]["details"]["unreadable_fields"], ["m_Texture"])
        ok = self.ok({"kind": "render.settings", "action": "set_image_video", "values": {"m_Width": 1920, "m_Texture": "", "m_FilePath": "artifacts/renders"}})
        self.assertEqual(ok["result"]["checks"]["m_Width"]["status"], "matched")
        self.assertEqual(ok["result"]["checks"]["m_Texture"]["status"], "readback_unavailable")
        self.assertTrue((self.root / "artifacts/renders").is_dir())
        self.failed({"kind": "render.settings", "action": "set_image_video", "values": {"m_FilePath": "/tmp"}}, "unsafe_path")
        self.failed({"kind": "render.settings", "action": "set_image_video", "values": {"m_FileName": "../x"}}, "invalid_arguments")

    def test_schematic_enabled_verified_others_write_only(self):
        verified = self.ok({"kind": "render.settings", "action": "set_schematic", "enabled": True})
        self.assertEqual(verified["verification"]["level"], "verified")
        mixed = self.ok({"kind": "render.settings", "action": "set_schematic", "cloth_render_type": "color", "cloth_color": {"r": 1, "g": 2, "b": 3},
                         "show_topstitch_line": False, "topstitch_line_scale_pct": 150})
        self.assertEqual(mixed["verification"]["level"], "observed")
        self.assertIn(("SetSchematicClothRenderType", False), self.fake.calls)
        self.assertIn(("SetSchematicClothColor", 1, 2, 3), self.fake.calls)
        self.failed({"kind": "render.settings", "action": "set_schematic"}, "invalid_arguments")


class RenderImageTests(RenderCase):
    def test_std_view_passes_a_file_path_and_reads_the_json_return(self):
        response = self.ok({"kind": "render.image", "action": "std_view", "path": "artifacts/r/front.png", "view_index": 2, "width": 256, "height": 256})
        self.assertEqual(response["verification"]["level"], "verified")
        result = response["result"]
        self.assertEqual(result["images"][0]["width"], 32)
        call = self.calls("std_view")[0]
        self.assertEqual((call[1], call[3], call[4], call[5], call[6]), (2, 0, 256, 256, False))
        self.assertTrue(call[2].endswith("/front.png"), call)
        self.assertEqual((result["view"], result["colorway_name"]), ("front", "Default Colorway"))
        self.assertEqual(result["native_image_path"], call[2])
        framed = self.ok({"kind": "render.image", "action": "std_view", "path": "artifacts/r/back.png", "view_index": 8, "std_view_flag": True})
        self.assertEqual(self.calls("std_view")[1][6], True)
        self.assertEqual(framed["result"]["native_args"]["frame_all_objects"], True)
        self.failed({"kind": "render.image", "action": "std_view", "path": "artifacts/r/front.png", "view_index": 2}, "file_exists")
        self.failed({"kind": "render.image", "action": "std_view", "path": "r/front.png", "view_index": 2}, "unsafe_path")

    def test_std_view_rejects_unmapped_views_and_the_old_folder_target(self):
        self.failed({"kind": "render.image", "action": "std_view", "path": "artifacts/r/x.png", "view_index": 7})
        self.failed({"kind": "render.image", "action": "std_view", "path": "artifacts/r/x.png", "view_index": 2, "native_target": "folder"})
        self.assertEqual(self.calls("std_view"), [])

    def test_custom_view_render_stub_is_reported_as_host_limitation(self):
        response = self.failed({"kind": "render.image", "action": "custom_view_render", "path": "artifacts/r/cv.png", "custom_view_index": 0},
                               "unsupported_host_option")
        self.assertEqual(response["error"]["details"]["native_return"], "")
        self.assertEqual(self.calls("custom_render")[0][2:], (0, 0))
        self.failed({"kind": "render.image", "action": "custom_view_render", "path": "artifacts/r/cv2.png", "custom_view_index": 4}, "object_not_found")
        self.failed({"kind": "render.image", "action": "custom_view_render", "path": "artifacts/r/cv2.png", "custom_view_name": "Nope"}, "object_not_found")
        self.failed({"kind": "render.image", "action": "custom_view_render", "path": "artifacts/r/cv2.png"}, "invalid_arguments")
        zcmr = self.root / "artifacts/cam/look.zcmr"
        zcmr.parent.mkdir(parents=True)
        self.fake.zcmr(zcmr)
        self.failed({"kind": "render.image", "action": "zcmr_render", "zcmr_path": "artifacts/cam/look.zcmr", "path": "artifacts/cam/look.png"},
                    "unsupported_host_option")
        self.assertEqual(len(self.calls("zcmr_render")), 1)

    def test_custom_view_render_on_a_host_that_renders_adjusts_suffix(self):
        self.fake.modules["export_api"].ExportRenderingImageForCustomView = lambda path, view, cw: (Path(path).write_bytes(JPEG), path)[1]
        response = self.ok({"kind": "render.image", "action": "custom_view_render", "path": "artifacts/r/cv.png", "custom_view_name": "Front"})
        self.assertTrue(response["result"]["artifact"]["path"].endswith("cv.jpg"))
        self.assertTrue(response["result"]["target_suffix_adjusted"])
        self.fake.modules["export_api"].ExportRenderingImageForCustomView = lambda path, view, cw: "Render failed"
        self.failed({"kind": "render.image", "action": "custom_view_render", "path": "artifacts/r/cv3.png", "custom_view_name": "Front"}, "verification_failed")

    def test_turntable_images_start_at_one_and_follow_native_naming(self):
        response = self.ok({"kind": "render.image", "action": "turntable_images", "folder": "artifacts/tt", "count": 4, "width": 64, "height": 64})
        self.assertEqual(self.calls("turntable")[0][2:], (4, 64, 64, 1))
        self.assertTrue(self.calls("turntable")[0][1].endswith("/turntable.png"))
        result = response["result"]
        self.assertEqual(response["verification"]["level"], "verified")
        names = sorted(Path(item["path"]).name for item in result["artifacts"])
        self.assertEqual(names, ["turntable.png", "turntable_1.png", "turntable_2.png", "turntable_3.png"])
        angles = {Path(item["path"]).name: item["turntable_angle_deg"] for item in result["images"]}
        self.assertEqual(angles, {"turntable.png": 0.0, "turntable_1.png": 90.0, "turntable_2.png": 180.0, "turntable_3.png": 270.0})
        self.assertTrue((self.root / "artifacts/tt/turntable_3.png").is_file())

    def test_turntable_empty_native_list_reports_arguments(self):
        # The pre-fix call passed _startIndex=0 (the documented default); MD returns [] and writes nothing.
        self.fake.modules["export_api"].ExportTurntableImages = lambda *args: self.fake.calls.append(("turntable",) + args) or []
        response = self.failed({"kind": "render.image", "action": "turntable_images", "folder": "artifacts/tt", "count": 4, "width": 512, "height": 512},
                               "verification_failed")
        details = response["error"]["details"]
        self.assertEqual(details["native_return"], [])
        self.assertEqual({k: v for k, v in details["native_args"].items() if k != "_filePath"},
                         {"_numberOfImages": 4, "_width": 512, "_height": 512, "_startIndex": 1})
        self.assertIn("empty list", response["error"]["message"])
        self.failed({"kind": "render.image", "action": "turntable_images", "folder": "artifacts/tt", "count": 4, "start_index": 0})
        self.failed({"kind": "render.image", "action": "turntable_images", "folder": "artifacts/tt", "count": 4, "start_index": 4}, "invalid_arguments")
        self.fake.modules["export_api"].ExportTurntableImages = lambda *args: ["nullptr / plugin error"]
        self.failed({"kind": "render.image", "action": "turntable_images", "folder": "artifacts/tt2", "count": 2}, "unsupported_host_option")

    def test_turntable_returned_path_not_written_fails(self):
        def partial(path, count, width, height, start):
            base = Path(path)
            png(base)
            return [str(base)] + [str(base.with_name("turntable_%d.png" % i)) for i in range(start, count)]
        self.fake.modules["export_api"].ExportTurntableImages = partial
        response = self.failed({"kind": "render.image", "action": "turntable_images", "folder": "artifacts/tt", "count": 3}, "verification_failed")
        self.assertEqual(len(response["error"]["details"]["missing"]), 2)

    def test_folder_exports_pass_a_trailing_separator(self):
        snaps = self.ok({"kind": "render.image", "action": "custom_view_snapshot", "folder": "artifacts/cv", "width": 64, "height": 64, "prefix": "look"})
        self.assertTrue(Path(snaps["result"]["artifacts"][0]["path"]).name.startswith("look"))
        self.assertTrue(self.calls("custom_view_snapshot")[0][1].endswith("/"))
        zcmr = self.ok({"kind": "render.image", "action": "zcmr_export", "folder": "artifacts/zc"})
        self.assertEqual(zcmr["verification"]["level"], "verified")
        self.assertTrue(self.calls("export_zcmr")[0][1].endswith("/"))
        self.fake.custom_view_list = []
        self.failed({"kind": "render.image", "action": "custom_view_snapshot", "folder": "artifacts/cv2", "width": 64, "height": 64}, "precondition_failed")
        self.failed({"kind": "render.image", "action": "zcmr_export", "folder": "artifacts/zc2"}, "precondition_failed")

    def test_zcmr_from_view_counts_from_an_empty_list(self):
        # BIN: GetCustomViewInformation omits customViewList for an empty list; that is a count of 0, not "unreadable".
        self.fake.custom_view_list = []
        added = self.ok({"kind": "render.image", "action": "zcmr_from_view", "path": "artifacts/cam/look.zcmr", "add_to_list": True})
        result = added["result"]
        self.assertEqual((result["custom_view_count_before"], result["custom_view_count_after"], added["verification"]["level"]), (0, 1, "verified"))
        self.assertEqual(result["checks"]["custom_view_count"]["status"], "matched")
        self.assertEqual(result["added_custom_view_name"], "look")
        self.assertTrue(zipfile.is_zipfile(self.root / "artifacts/cam/look.zcmr"))
        self.assertIn("/runtime/staging/", self.calls("generate_zcmr")[0][1])
        plain = self.ok({"kind": "render.image", "action": "zcmr_from_view", "path": "artifacts/cam/plain.zcmr"})
        self.assertEqual((plain["verification"]["level"], plain["result"]["custom_view_count_after"]), ("verified", 1))

    def test_zcmr_from_view_unreadable_before_count_is_observed_not_mismatch(self):
        u = self.fake.modules["utility_api"]
        original = u.GetCustomViewInformation
        state = {"first": True}

        def flaky():
            if state.pop("first", False):
                raise RuntimeError("not ready")
            return original()
        u.GetCustomViewInformation = flaky
        response = self.ok({"kind": "render.image", "action": "zcmr_from_view", "path": "artifacts/cam/look.zcmr", "add_to_list": True})
        self.assertEqual(response["verification"]["level"], "observed")
        check = response["result"]["checks"]["custom_view_count"]
        self.assertEqual((check["status"], check["actual"]), ("readback_unavailable", 2))
        self.fake.modules["export_api"].GenerateZcmrFrom3DWindow = lambda path, add: self.fake.calls.append(("generate_zcmr", path, add)) or [path]
        self.failed({"kind": "render.image", "action": "zcmr_from_view", "path": "artifacts/cam/none.zcmr"}, "verification_failed")

    def test_turntable_video_is_refused_without_calling_md(self):
        response = self.failed({"kind": "render.image", "action": "turntable_video", "path": "artifacts/cam/spin.mp4"}, "unsupported_host_option")
        self.assertFalse(response["error"]["details"]["native_called"])
        self.assertEqual(self.calls("turntable_video"), [])


class ViewDisplayTests(RenderCase):
    def test_toggles_and_readbacks_need_no_guards(self):
        toggled = self.dispatch({"kind": "view.display", "action": "toggle", "trim_option": "puckering", "show": False}, guard=False)
        self.assertEqual(toggled["status"], "succeeded")
        self.assertIn(("SetTrimDisplaySettings", 3, False), self.fake.calls)
        self.assertEqual(toggled["verification"]["level"], "observed")
        self.assertEqual(self.ok({"kind": "view.display", "action": "quality_render", "enabled": True})["verification"]["level"], "verified")
        self.assertEqual(self.ok({"kind": "view.display", "action": "garment_style", "style": "mesh"})["result"]["checks"]["garment_style_index"]["actual"], 4)
        got = self.ok({"kind": "view.display", "action": "get"})["result"]
        self.assertEqual((got["quality_render"], got["garment_style"], len(got["custom_views"])), (True, "mesh", 1))

    def test_background_channels_are_0_to_255(self):
        # BIN: SetFormat3DBackground divides each channel by 255.
        self.ok({"kind": "view.display", "action": "background", "color": {"r": 255, "g": 128, "b": 0}})
        self.assertIn(("SetFormat3DBackground", 255.0, 128.0, 0.0), self.fake.calls)
        self.failed({"kind": "view.display", "action": "background", "color": {"r": 256, "g": 0, "b": 0}})

    def test_empty_custom_view_list_reads_as_zero(self):
        self.fake.custom_view_list = []
        got = self.ok({"kind": "view.display", "action": "get"})["result"]
        self.assertEqual(got["custom_views"], [])
        self.assertNotIn("custom_views", got["unavailable"])

    def test_render_viewpoint_stub_is_reported(self):
        # BIN MD 2026.1.219: SetViewPoint only logs, GetViewPoint returns -1.
        u = self.fake.modules["utility_api"]
        u.SetViewPoint = lambda value: self.fake.calls.append(("SetViewPoint", value))
        u.GetViewPoint = lambda: -1
        response = self.failed({"kind": "view.display", "action": "render_viewpoint", "viewpoint": "custom"}, "unsupported_host_option")
        self.assertEqual(response["error"]["details"]["actual"], -1)
        got = self.ok({"kind": "view.display", "action": "get"})["result"]
        self.assertIsNone(got["render_viewpoint"])
        self.assertIn("render_viewpoint_note", got)

    def test_rejections_and_mismatch(self):
        self.failed({"kind": "view.display", "action": "toggle", "show": True}, "invalid_arguments")
        self.failed({"kind": "view.display", "action": "toggle", "show": True, "garment_option": "pins", "trim_option": "all"}, "invalid_arguments")
        self.failed({"kind": "view.display", "action": "load_custom_view", "custom_view_index": 3}, "object_not_found")
        self.fake.modules["utility_api"].SetViewPoint = lambda value: None
        response = self.failed({"kind": "view.display", "action": "render_viewpoint", "viewpoint": "custom"}, "verification_failed")
        self.assertTrue(response["error"]["document_unchanged"])


class AnimationTests(RenderCase):
    def test_set_frames_order_and_readback(self):
        response = self.ok({"kind": "animation.timeline", "action": "set_frames", "start_frame": 40, "end_frame": 90})
        self.assertEqual(response["result"]["order"], ["end_frame", "start_frame"])
        self.assertEqual(response["verification"]["level"], "verified")
        self.failed({"kind": "animation.timeline", "action": "set_frames", "start_frame": 95}, "invalid_arguments")
        moved = self.ok({"kind": "animation.timeline", "action": "move_to_frame", "frame": 50})
        self.assertEqual(moved["result"]["frames_after"]["current_frame"], 50.0)
        self.fake.modules["utility_api"].SetEndAnimationFrame = lambda value: None
        self.failed({"kind": "animation.timeline", "action": "set_frames", "end_frame": 120}, status="partial")

    def test_get_layer_range_record_and_video(self):
        got = self.ok({"kind": "animation.timeline", "action": "get", "layer_index": 1})["result"]
        self.assertIsNone(got["layer_frame_range"])
        self.ok(self.polygon())
        self.assertEqual(self.ok({"kind": "animation.timeline", "action": "copy_first_cache"})["verification"]["level"], "observed")
        video = self.ok({"kind": "animation.timeline", "action": "export_video", "path": "artifacts/anim/walk.mp4", "fps": 24})
        self.assertEqual(self.calls("video")[0][1], {"width": 1280, "height": 720, "fps": 24, "startFrame": 0, "endFrame": 30})
        self.assertEqual(video["result"]["format"], "mp4")
        self.failed({"kind": "animation.timeline", "action": "export_video", "path": "artifacts/anim/w2.mp4", "start_frame": 30, "end_frame": 10}, "invalid_arguments")
        self.failed({"kind": "animation.timeline", "action": "recording", "enabled": True, "frame": 3}, "invalid_arguments")

    def test_quicktime_stream_is_published_as_mov_and_empty_return_explained(self):
        # BIN: ExportAnimationVideoSilent encodes "video.mov" and copies it to the requested path.
        self.fake.video_bytes = MOV
        video = self.ok({"kind": "animation.timeline", "action": "export_video", "path": "artifacts/anim/walk.mp4"})
        self.assertEqual((video["result"]["format"], video["result"]["target_suffix_adjusted"]), ("mov", True))
        self.assertTrue(video["result"]["artifact"]["path"].endswith("walk.mov"))
        self.fake.modules["export_api"].ExportAnimationVideo = lambda path, options: ""
        response = self.failed({"kind": "animation.timeline", "action": "export_video", "path": "artifacts/anim/none.mov"}, "verification_failed")
        self.assertIn("hint", response["error"]["details"])
        self.assertEqual(response["error"]["details"]["native_args"]["_options"]["fps"], 30)


class WindTests(RenderCase):
    def test_set_and_readback(self):
        response = self.ok({"kind": "wind", "action": "set", "active": True, "position": {"x": 0, "y": 1500, "z": -800}, "rotation": {"x": 0, "y": 90, "z": 0},
                            "controller": {"strength": 12.5, "turbulence": 3, "wind_type": 1}})
        self.assertEqual(response["verification"]["level"], "verified")
        self.assertEqual(self.fake.controllers[0].strength, 12.5)
        got = self.ok({"kind": "wind", "action": "get"})["result"]
        self.assertEqual((got["active"], got["controller"]["wind_type"]), (True, 1))

    def test_rejections_and_invalid_controller(self):
        self.failed({"kind": "wind", "action": "set"}, "invalid_arguments")
        self.failed({"kind": "wind", "action": "set", "active": True, "controller_index": 2}, "invalid_arguments")
        self.failed({"kind": "wind", "action": "set", "controller_index": 3, "controller": {"strength": 1}}, status="partial")
        self.fake.modules["utility_api"].SetWindPosition = lambda x, y, z: None
        self.failed({"kind": "wind", "action": "set", "position": {"x": 1, "y": 2, "z": 3}}, status="partial")


if __name__ == "__main__":
    unittest.main()
