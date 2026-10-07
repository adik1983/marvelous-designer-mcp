"""bridge/ext/avatar_tools.py: avatar inspection, avatar management/measure attachments, grading.

The fakes model the CLO API reference contracts (argument order, index kinds, documented return
values incl. failure returns) and the research inferences named in the extension
(research/md-2026.1.219-new-api.md); they prove no MD host behaviour. The grading fake starts like
live MD Personal 2026.1.219 (no grading rule table: AddGradingSizeGroup returns -1).
"""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

import test_construction_commands as construction
import test_extended_commands as extended

bridge = extended.bridge
ROOT = Path(__file__).resolve().parents[1]


def fragment_catalog():
    """Catalog merged from bridge/ext/*.commands.json (bridge/commands.json lags until scripts/build_manifest.py runs)."""
    spec = importlib.util.spec_from_file_location("build_manifest_for_avatar_tests", ROOT / "scripts/build_manifest.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return {command["kind"]: command for command in module.build(ROOT)["commands"]}


def measurement(name, value):
    return SimpleNamespace(measurementName=name, measurementType=1, value=value, unit="mm", basicLength=value, surfaceLength=value * 1.01)


class AvatarNative(construction.ConstructionNative):
    def __init__(self):
        super().__init__()
        p, u, i, e = (self.modules[name] for name in ("pattern_api", "utility_api", "import_api", "export_api"))
        self.avatar_rows = [{"name": "FV2.1", "visible": True, "properties": {}}, {"name": "Box", "visible": True, "properties": {}}]
        self.measures = {0: [measurement("Waist", 700.0), measurement("Height", 1700.0)], 1: []}
        self.textures, self.opacity, self.stiffness, self.subdivision, self.attached, self.ignore = {}, [], {}, {}, {}, set()
        self.texture_reads = []
        self.graphics = [{"name": "Logo", "color": [255, 255, 255, 255], "locked": False, "placements": {}}]
        # Grading: None = no grading rule table (live MD Personal 2026.1.219); else groups of sizes.
        self.grading = None
        self.current_size = 0
        self.offsets, self.paired = {}, {}
        self.pose_return = None
        # Documented: 0 male, 1 female, -1 unknown.
        e.GetAvatarGenderList = lambda: [[1, 0][i % 2] for i in range(len(self.avatar_rows))]
        e.ExportAVT = lambda path: Path(path).write_bytes(b"AVT\x00data") and path
        e.ExportPose = lambda path: self.pose_return if self.pose_return is not None else (Path(path).write_bytes(b"POSE") and path)
        u.GetAvatarTexureMap = self.get_texture_map
        u.SetAvatarTexureMap = self.set_texture_map
        u.SetAvatarMeshTexture = self.set_mesh_texture
        u.GetAvatarOpacityMaps = self.opacity_maps_crash
        u.SetAvatarOpacityMap = lambda path: self.opacity.append(path)
        u.SetAvatarOpacityMapByIndex = lambda path, mat_shape: self.calls.append(("opacity_index", path, mat_shape)) or self.opacity.append(path)
        u.SetAvatarActivation = lambda name, active: self.calls.append(("activation", name, active)) or True
        u.DeleteAvatar = self.delete_avatars
        u.SetAvatarSmooth = self.set_smooth
        # Live MD 2026.1.219: the getter read 1 while DivideMesh was off.
        u.GetAvatarSubdivisionLevel = lambda index: 1 if "smooth" in self.ignore else self.subdivision.get(index, 1)
        u.GetAvatarSoftBodyStiffness = lambda index: self.stiffness.get(index, 0.0)
        u.SetAvatarSoftBodyStiffness = self.set_soft_body_stiffness
        u.SetAvatarProperties = self.set_applied_avatar_properties
        u.GetAvatarMeasurements = lambda index: list(self.measures.get(index, []))
        i.ImportMeasurement = lambda csv: self.calls.append(("measurement", csv)) or self.measures[0].__setitem__(0, measurement("Waist", 720.0)) or True
        i.ImportSMP = lambda path: self.calls.append(("smp", path)) or True
        i.ImportAvatarMeasurement = self.import_avatar_measurement
        p.AttachPatternToAvatarMeasure = self.attach
        p.SetPatternEdgeToAvatarMeasure = self.set_edge
        p.GetPatternEdgeToAvatarMeasureAttachment = lambda pattern, name: json.dumps(
            {"is_attached": (pattern, name) in self.attached, "line_index": self.attached.get((pattern, name), -1)})
        p.GetAllPatternToAvatarMeasures = lambda: [(self.patterns[pt]["name"], name) for pt, name in self.attached]
        p.GetPatternsAttachedToAvatarMeasures = self.attached_by_measure
        p.GetPatternToAvatarMeasureByAvatar = lambda index: [(self.patterns[pt]["name"], name) for pt, name in self.attached] if index == 0 else []
        p.GetPatternToAvatarMeasureByMeasures = lambda names: [(self.patterns[pt]["name"], name) for pt, name in self.attached if name in names]
        p.GetPatternToAvatarMeasureByPatterns = lambda names: [(self.patterns[pt]["name"], name) for pt, name in self.attached if self.patterns[pt]["name"] in names]
        p.GetPatternOutlinePoints = lambda index: [list(self.patterns[index]["points"][n][:2]) for n in self.corners(index)] if 0 <= index < len(self.patterns) else []
        p.AddGradingSizeGroup = self.add_size_group
        p.AddGradingSize = self.add_size
        p.GetGradingSizeQuantityMix = lambda group: dict(self.group(group)["mix"]) if self.group(group) else {}
        p.GetGradingSizeTotalQuantity = lambda group: sum(self.group(group)["mix"].values()) if self.group(group) else 0
        p.SetGradingSizeQuantityMix = self.set_mix
        p.ImportGradeRuleToSizeGroup = self.import_rule
        p.SetGradingPairedAvatar = self.pair_avatar
        p.SetGradingPairedAvatarFromFile = self.pair_avatar_file
        p.SetGradingPairedAvatarSizing = self.pair_sizing
        p.GetPatternPointGradingPositionOffsets = lambda pattern, point: self.get_rows(("point", pattern, point), point < len(p.GetPatternOutlinePoints(pattern)))
        p.SetPatternPointsGradingPositionOffsets = self.set_point_rows
        for label in ("Button", "ButtonHole"):
            setattr(p, "Get" + label + "GradingPositionOffsets", lambda index, label=label: self.get_rows((label, index), index == 0))
            setattr(p, "Set" + label + "GradingPositionOffsets", lambda index, rows, label=label: self.set_rows((label, index), rows, index == 0, (0.0, 0.0)))
        for name, neutral in (("PositionOffsets", (0.0, 0.0)), ("ScaleRatios", (1.0, 1.0))):
            # Documented: empty until the grading is initialized by the setter.
            setattr(p, "GetGraphicGrading" + name, lambda graphic, pattern, name=name: list(self.offsets.get((name, graphic, pattern), [])) if self.grading else [])
            setattr(p, "SetGraphicGrading" + name, lambda graphic, pattern, rows, name=name, neutral=neutral: self.set_rows((name, graphic, pattern), rows, True, neutral))

    # Avatar fakes ------------------------------------------------------
    # MD 2026.1.219 binary analysis: SetAvatarProperties applies only these keys (SoftBodySimulation is
    # ignored); SetAvatarSoftBodyStiffness is the soft body switch and is ignored while Divide Mesh is on;
    # SetAvatarSmooth is ignored while soft body is on, and level 0 turns Divide Mesh off.
    APPLIED_AVATAR_PROPERTIES = ("SkinOffsetMM", "StaticFriction", "KineticFriction")

    def set_applied_avatar_properties(self, index, values):
        self.calls.append(("avatar_properties", index, dict(values)))
        self.avatar_rows[index]["properties"].update({key: value for key, value in values.items() if key in self.APPLIED_AVATAR_PROPERTIES})

    def set_soft_body_stiffness(self, index, value):
        self.calls.append(("stiffness", index, value))
        properties = self.avatar_rows[index]["properties"]
        if "stiffness" in self.ignore or properties.get("DivideMesh", "0") != "0":
            return None
        properties["SoftBodySimulation"] = "1" if value else "0"
        if value:
            self.stiffness[index] = value

    def set_smooth(self, index, level):
        self.calls.append(("smooth", index, level))
        properties = self.avatar_rows[index]["properties"]
        if "divide" in self.ignore or (level and properties.get("SoftBodySimulation", "0") == "1"):
            return None
        properties["DivideMesh"] = "1" if level else "0"
        if level:
            self.subdivision[index] = level

    def opacity_maps_crash(self):
        raise AssertionError("GetAvatarOpacityMaps must never be called (crashes MD 2026.1.219)")

    def get_texture_map(self, texture_type):
        assert 0 <= texture_type <= 5, texture_type
        self.texture_reads.append(texture_type)
        return list(self.textures.get(texture_type, []))

    def set_texture_map(self, path, texture_type):
        assert isinstance(path, str) and 0 <= texture_type <= 5
        if "texture" not in self.ignore:
            self.textures[texture_type] = [path]

    def set_mesh_texture(self, shape_name, mat_mesh_index, path):
        self.calls.append(("mesh_texture", shape_name, mat_mesh_index, path))
        if shape_name not in [row["name"] for row in self.avatar_rows] or not 0 <= mat_mesh_index <= 3 or not Path(path).is_file():
            return False
        base = self.textures.setdefault(0, ["NONE"] * 4)
        base[mat_mesh_index] = path
        return True

    def import_avatar_measurement(self, csv_path, avt_path, options):
        self.calls.append(("avatar_measurement", csv_path, avt_path, vars(options).copy()))
        return csv_path.endswith(".csv") and avt_path.endswith(".avt")

    def delete_avatars(self, indices):
        self.calls.append(("delete_avatars", list(indices)))
        self.avatar_rows = [row for i, row in enumerate(self.avatar_rows) if i not in indices]
        return True

    def attach(self, pattern, line, name):
        self.calls.append(("attach", pattern, line, name))
        self.attached[(pattern, name)] = line
        return json.dumps({"status": "success", "patternIndex": pattern, "lineIndex": line, "avatarMeasureName": name})

    def attached_by_measure(self):
        grouped = {}
        for pattern, name in self.attached:
            grouped.setdefault(name, []).append(self.patterns[pattern]["name"])
        return [{"avatarMeasureName": name, "patternNames": ",".join(names)} for name, names in grouped.items()]

    def set_edge(self, pattern, line, name, attach):
        self.calls.append(("set_edge", pattern, line, name, attach))
        if attach:
            self.attached[(pattern, name)] = line
        elif "detach" not in self.ignore:
            self.attached.pop((pattern, name), None)
        return True

    # Grading fakes (documented contracts) ------------------------------
    def enable_grading(self, sizes=("S", "M", "L")):
        self.grading = [{"sizes": list(sizes), "mix": {size: 10 for size in sizes}}]
        self.current_size = 1

    def group(self, index):
        return self.grading[index] if self.grading and 0 <= index < len(self.grading) else None

    def size_count(self):
        return len(self.grading[0]["sizes"]) if self.grading else 0

    def add_size_group(self, assign_to_all_patterns):
        self.calls.append(("add_size_group", assign_to_all_patterns))
        if self.grading is None:
            return -1  # documented failure; live MD Personal 2026.1.219
        self.grading.append({"sizes": ["Base"], "mix": {"Base": 0}})
        return len(self.grading) - 1

    def add_size(self, group, name):
        target = self.group(group)
        if target is None or not name or name in target["sizes"]:
            return False
        target["sizes"].append(name)
        target["mix"][name] = 0
        return True

    def set_mix(self, group, mix):
        target = self.group(group)
        if target is None:
            return False
        if "mix" not in self.ignore:
            target["mix"].update(mix)
        return True

    def import_rule(self, group, path):
        self.calls.append(("grade_rule", group, path))
        return self.group(group) is not None and Path(path).is_file() and path.endswith(".rul")

    def get_rows(self, key, found):
        if not self.grading or not found:
            return []
        return [list(row) for row in self.offsets.get(key, [[0.0, 0.0]] * self.size_count())]

    def set_rows(self, key, rows, found, neutral):
        if not self.grading or not found or len(rows) != self.size_count():
            return False
        if "offsets" not in self.ignore:
            stored = [list(row) for row in rows]
            stored[self.current_size] = list(neutral)  # documented: the current size is the ignored reference
            self.offsets[key] = stored
        return True

    def set_point_rows(self, pattern, points, rows):
        outline = self.modules["pattern_api"].GetPatternOutlinePoints(pattern)
        if not self.grading or not outline or any(not 0 <= point < len(outline) for point in points) or len(rows) != self.size_count():
            return False
        return all([self.set_rows(("point", pattern, point), rows, True, (0.0, 0.0)) for point in points])

    def pair_avatar(self, size, name):
        if not self.grading or not 0 <= size < self.size_count() or name not in [row["name"] for row in self.avatar_rows]:
            return False
        self.paired[size] = name
        return True

    def pair_avatar_file(self, size, path):
        if "load_then_fail" in self.ignore:
            self.avatar_rows = self.avatar_rows + [{"name": Path(path).stem, "visible": True, "properties": {}}]
            return False
        if not self.grading or not 0 <= size < self.size_count() or not Path(path).is_file():
            return False
        self.avatar_rows = self.avatar_rows + [{"name": Path(path).stem, "visible": True, "properties": {}}]
        self.paired[size] = Path(path).stem
        return True

    def pair_sizing(self, size, avs_path):
        self.calls.append(("pair_sizing", size, avs_path))
        return bool(self.grading) and 0 <= size < self.size_count() and size in self.paired and avs_path.endswith(".avs") and Path(avs_path).is_file()


class AvatarCase(construction.ConstructionCase):
    def setUp(self):
        super().setUp()
        self.fake = AvatarNative()

    def fails(self, command, code=None, status="failed"):
        response = self.dispatch(command)
        self.assertEqual(response["status"], status, response.get("error"))
        if code:
            self.assertEqual(response["error"]["code"], code, response["error"])
        return response

    def refused(self, command, refusal_code):
        """A documented native failure return after the call ran: verification_failed (partial, writer
        not blocked) with the specific cause in details.refusal_code."""
        response = self.fails(command, "verification_failed", "partial")
        self.assertEqual(response["error"]["details"]["refusal_code"], refusal_code, response["error"])
        return response


class AvatarInspectTests(AvatarCase):
    def test_avatars_genders_and_texture_types(self):
        avatars = self.ok({"kind": "avatar.inspect", "action": "avatars"})["result"]
        self.assertEqual([row["gender"] for row in avatars["avatars"]], ["female", "male"])
        self.assertEqual(avatars["gender_list"], [1, 0])
        # GetAvatarTexureMap takes a texture type, not an avatar index: one base color read only.
        self.assertEqual(self.fake.texture_reads, [0])
        self.assertEqual(list(avatars["texture_maps"]), ["base_color"])
        self.assertIn("never called", avatars["opacity_maps"]["unavailable"])
        self.fake.texture_reads.clear()
        normal = self.ok({"kind": "avatar.inspect", "action": "avatars", "texture_types": ["normal", "displacement"]})["result"]
        self.assertEqual((self.fake.texture_reads, list(normal["texture_maps"])), ([2, 5], ["normal", "displacement"]))
        self.fake.avatar_rows = []
        self.fake.texture_reads.clear()
        self.assertEqual(self.ok({"kind": "avatar.inspect", "action": "avatars"})["result"]["texture_maps"], {})
        self.assertEqual(self.fake.texture_reads, [])

    def test_measurements_links_grading(self):
        rows = self.ok({"kind": "avatar.inspect", "action": "measurements", "avatar_index": 0})["result"]["measurements"]
        self.assertEqual(rows[0]["measurementName"], "Waist")
        self.ok(self.polygon("Band"))
        self.fake.attached[(0, "Waist")] = 2
        links = self.ok({"kind": "avatar.inspect", "action": "measure_links", "avatar_index": 0, "measure_names": ["Waist"], "pattern_index": 0, "measure_name": "Waist"})["result"]
        self.assertEqual(links["all_pairs"], [["Band", "Waist"]])
        self.assertEqual(links["attached_by_measure"], [{"avatarMeasureName": "Waist", "patternNames": "Band"}])
        self.assertEqual(links["edge_attachment"], {"is_attached": True, "line_index": 2})
        # No grading rule table (live MD Personal): the size group reads empty with the host note; the offset
        # reader is a constant no-op stub in MD 2026.1.219, so it is reported unavailable, not as an empty list.
        empty = self.ok({"kind": "avatar.inspect", "action": "grading", "size_group_index": 0, "point_index": 1, "pattern_index": 0})["result"]
        self.assertEqual(empty["size_group"]["quantity_mix"], {})
        self.assertEqual(empty["pattern_point_offsets"], {"unavailable": "host_api_stub: GetPatternPointGradingPositionOffsets is a no-op in this MD build"})
        self.assertIn("MD Personal 2026.1.219", empty["size_group"]["note"])
        self.fake.enable_grading()
        with extended.base.host_stubs():  # a host whose grading readers work
            grading = self.ok({"kind": "avatar.inspect", "action": "grading", "size_group_index": 0, "button_index": 0, "point_index": 1, "pattern_index": 0})["result"]
        self.assertTrue(grading["size_group"]["total_matches_mix_sum"])
        self.assertEqual(grading["pattern_point_offsets"], [[0.0, 0.0]] * 3)

    def test_rejections(self):
        for command, code in (({"kind": "avatar.inspect", "action": "measurements", "avatar_index": 5}, "object_not_found"),
                              ({"kind": "avatar.inspect", "action": "measure_links", "pattern_index": 0}, "invalid_arguments"),
                              ({"kind": "avatar.inspect", "action": "grading"}, "invalid_arguments"),
                              ({"kind": "avatar.inspect", "action": "grading", "point_index": 0}, "invalid_arguments"),
                              ({"kind": "avatar.inspect", "action": "avatars", "avatar_index": 0}, "invalid_arguments"),
                              ({"kind": "avatar.inspect", "action": "avatars", "texture_types": ["opacity"]}, "invalid_arguments"),
                              ({"kind": "avatar.inspect", "action": "measurements", "avatar_index": 0, "texture_types": ["normal"]}, "invalid_arguments")):
            self.fails(command, code)


class AvatarManageTests(AvatarCase):
    def test_delete_guarded_by_names_and_verified(self):
        self.fails({"kind": "avatar.manage", "action": "delete", "indices": [1], "expected_names": ["FV2.1"], "recovery_path": "artifacts/r-a0.zprj"}, "precondition_failed")
        self.assertFalse((self.root / "artifacts/r-a0.zprj").exists())
        response = self.ok({"kind": "avatar.manage", "action": "delete", "indices": [1], "expected_names": ["Box"], "recovery_path": "artifacts/r-a1.zprj"})
        self.assertEqual((response["result"]["names_after"], response["verification"]["level"]), (["FV2.1"], "verified"))
        self.fake.modules["utility_api"].DeleteAvatar = lambda indices: True
        self.fails({"kind": "avatar.manage", "action": "delete", "indices": [0], "expected_names": ["FV2.1"], "recovery_path": "artifacts/r-a2.zprj"}, "verification_failed", "partial")

    def test_activation_and_exports(self):
        self.assertEqual(self.ok({"kind": "avatar.manage", "action": "activation", "avatar_name": "Box", "active": False})["verification"]["level"], "observed")
        self.fails({"kind": "avatar.manage", "action": "activation", "avatar_name": "Nobody", "active": True}, "object_not_found")
        avt = self.ok({"kind": "avatar.manage", "action": "export_avt", "path": "artifacts/avatars/fv.avt"})
        self.assertTrue((self.root / "artifacts/avatars/fv.avt").is_file())
        self.assertEqual(avt["result"]["magic_hex"][:6], "415654")
        self.ok({"kind": "avatar.manage", "action": "export_pose", "path": "artifacts/avatars/fv.pos"})
        self.fails({"kind": "avatar.manage", "action": "export_pose", "path": "artifacts/avatars/fv.pos"}, "file_exists")
        # Documented error return: an empty string.
        self.fake.pose_return = ""
        self.fails({"kind": "avatar.manage", "action": "export_pose", "path": "artifacts/avatars/fv2.pos"}, "verification_failed", "partial")
        self.fake.avatar_rows = []
        self.fails({"kind": "avatar.manage", "action": "export_avt", "path": "artifacts/none.avt"}, "precondition_failed")

    def test_smooth_documented_range_and_readback(self):
        smooth = self.ok({"kind": "avatar.manage", "action": "smooth", "avatar_index": 0, "level": 3})
        self.assertEqual((smooth["verification"]["level"], smooth["result"]["subdivision_level_after"]), ("verified", 3))
        self.assertEqual(self.calls("smooth")[-1], ("smooth", 0, 3))
        for level in (0, 4):
            self.fails({"kind": "avatar.manage", "action": "smooth", "avatar_index": 0, "level": level}, "invalid_arguments")
        self.fake.ignore.add("smooth")
        self.fails({"kind": "avatar.manage", "action": "smooth", "avatar_index": 1, "level": 2}, "verification_failed", "partial")

    def test_soft_body_stiffness_documented_range(self):
        stiff = self.ok({"kind": "avatar.manage", "action": "soft_body_stiffness", "avatar_index": 1, "stiffness": 7500})
        self.assertEqual((stiff["verification"]["level"], stiff["result"]["soft_body_after"]), ("verified", True))
        self.assertEqual(self.fake.avatar_rows[1]["properties"]["SoftBodySimulation"], "1")
        # The stiffness setter is the switch: SetAvatarProperties (which ignores SoftBodySimulation) is not used.
        self.assertEqual((self.calls("avatar_properties"), self.calls("stiffness")), ([], [("stiffness", 1, 7500.0)]))
        off = self.ok({"kind": "avatar.manage", "action": "soft_body_stiffness", "avatar_index": 1, "stiffness": 0})["result"]
        self.assertFalse(off["soft_body_after"])
        self.assertEqual(off["stiffness_after"], 7500)  # MD keeps the last value while soft body is off
        # Documented range 5000..10000 (0 disables): the former 0..100 values are refused before the native call.
        self.fails({"kind": "avatar.manage", "action": "soft_body_stiffness", "avatar_index": 1, "stiffness": 4.5}, "invalid_arguments")
        self.fails({"kind": "avatar.manage", "action": "soft_body_stiffness", "avatar_index": 1, "stiffness": 10001}, "invalid_arguments")
        self.fake.ignore.add("stiffness")
        self.fails({"kind": "avatar.manage", "action": "soft_body_stiffness", "avatar_index": 1, "stiffness": 9000}, "verification_failed", "partial")

    def dispatch_fragments(self, command):
        dispatcher = bridge.Dispatcher(self.root, self.fake.modules)
        dispatcher.catalog = fragment_catalog()
        return dispatcher.dispatch(self.request(command))

    def test_soft_body_refused_while_divide_mesh_is_on_unless_switched_off_first(self):
        self.ok({"kind": "avatar.manage", "action": "smooth", "avatar_index": 0, "level": 2})  # Divide Mesh on
        enable = {"kind": "avatar.manage", "action": "soft_body_stiffness", "avatar_index": 0, "stiffness": 8000}
        refused = self.fails(enable, "precondition_failed")
        self.assertIn("disable_divide_mesh", refused["error"]["message"])
        self.assertEqual((self.calls("stiffness"), self.calls("smooth")), ([], [("smooth", 0, 2)]))  # nothing native ran
        response = self.dispatch_fragments({**enable, "disable_divide_mesh": True})
        self.assertEqual(response["status"], "succeeded", response.get("error"))
        result = response["result"]
        self.assertEqual((result["divide_mesh_before"], result["divide_mesh_disabled"], result["divide_mesh_after_disable"]), (True, True, False))
        self.assertEqual((result["soft_body_after"], result["stiffness_after"], response["verification"]["level"]), (True, 8000.0, "verified"))
        order = [call for call in self.fake.calls if call[0] in ("smooth", "stiffness")]
        self.assertEqual(order[-2:], [("smooth", 0, 0), ("stiffness", 0, 8000.0)])

    def test_divide_mesh_that_stays_on_leaves_soft_body_untouched(self):
        self.ok({"kind": "avatar.manage", "action": "smooth", "avatar_index": 1, "level": 2})
        self.fake.ignore.add("divide")
        response = self.dispatch_fragments({"kind": "avatar.manage", "action": "soft_body_stiffness", "avatar_index": 1, "stiffness": 8000,
                                            "disable_divide_mesh": True})
        self.assertEqual((response["status"], response["error"]["code"]), ("partial", "verification_failed"))
        self.assertEqual(self.calls("stiffness"), [])
        self.assertEqual(self.fake.avatar_rows[1]["properties"].get("SoftBodySimulation", "0"), "0")

    def test_disable_divide_mesh_is_not_needed_to_switch_soft_body_off(self):
        self.ok({"kind": "avatar.manage", "action": "smooth", "avatar_index": 1, "level": 1})
        off = self.dispatch_fragments({"kind": "avatar.manage", "action": "soft_body_stiffness", "avatar_index": 1, "stiffness": 0})
        self.assertEqual(off["status"], "succeeded", off.get("error"))
        self.assertFalse(off["result"]["soft_body_after"])
        self.assertFalse(off["result"]["divide_mesh_disabled"])

    def test_smooth_refused_while_soft_body_is_on(self):
        self.ok({"kind": "avatar.manage", "action": "soft_body_stiffness", "avatar_index": 1, "stiffness": 7500})
        refused = self.fails({"kind": "avatar.manage", "action": "smooth", "avatar_index": 1, "level": 2}, "precondition_failed")
        self.assertIn("soft body", refused["error"]["message"])
        self.assertEqual(self.calls("smooth"), [])
        self.ok({"kind": "avatar.manage", "action": "soft_body_stiffness", "avatar_index": 1, "stiffness": 0})
        self.assertEqual(self.ok({"kind": "avatar.manage", "action": "smooth", "avatar_index": 1, "level": 2})["result"]["divide_mesh_after"], True)

    def test_textures_use_documented_arguments(self):
        (self.root / "skin.png").write_bytes(extended.png_bytes(8, 8))
        normal = self.ok({"kind": "avatar.manage", "action": "texture_map", "texture_type": "normal", "path": "skin.png"})
        self.assertEqual((normal["verification"]["level"], normal["result"]["native_texture_type"]), ("verified", 2))
        self.assertEqual(Path(self.fake.textures[2][0]).name, "skin.png")
        mesh = self.ok({"kind": "avatar.manage", "action": "mesh_texture", "shape_name": "FV2.1", "body_part": "body", "path": "skin.png"})
        call = self.calls("mesh_texture")[0]
        self.assertEqual((call[1], call[2], Path(call[3]).name), ("FV2.1", 1, "skin.png"))
        self.assertEqual(mesh["verification"]["level"], "verified")
        self.fails({"kind": "avatar.manage", "action": "mesh_texture", "shape_name": "Ghost", "body_part": "leg", "path": "skin.png"}, "verification_failed", "partial")
        self.ok({"kind": "avatar.manage", "action": "opacity_map", "path": "skin.png", "body_part": "arm"})
        self.assertEqual(self.calls("opacity_index")[0][2], 2)
        self.ok({"kind": "avatar.manage", "action": "opacity_map", "path": "skin.png"})
        again = self.ok({"kind": "avatar.manage", "action": "texture_map", "texture_type": "normal", "path": "skin.png"})
        self.assertTrue(again["result"]["source_bytes_assigned_before"])
        self.fake.ignore.add("texture")
        (self.root / "skin2.png").write_bytes(extended.png_bytes(16, 8))
        self.fails({"kind": "avatar.manage", "action": "texture_map", "texture_type": "base_color", "path": "skin2.png"}, "verification_failed", "partial")
        for command in ({"kind": "avatar.manage", "action": "mesh_texture", "shape_name": "../x", "body_part": "face", "path": "skin.png"},
                        {"kind": "avatar.manage", "action": "texture_map", "avatar_index": 0, "path": "skin.png"},
                        {"kind": "avatar.manage", "action": "opacity_map", "path": "skin.png", "avatar_index": 1}):
            self.fails(command, "invalid_arguments")

    def test_measurement_imports_and_attachments(self):
        (self.root / "sizes.csv").write_text("name,value\nWaist,720\n")
        imported = self.ok({"kind": "avatar.manage", "action": "import_measurement", "path": "sizes.csv", "recovery_path": "artifacts/r-m.zprj"})
        self.assertTrue(imported["result"]["measurements_changed"])
        (self.root / "sizes.xml").write_text("<m/>")
        self.fails({"kind": "avatar.manage", "action": "import_measurement", "path": "sizes.xml", "recovery_path": "artifacts/r-x.zprj"}, "invalid_path")
        (self.root / "fit.smp").write_bytes(b"smp")
        self.ok({"kind": "avatar.manage", "action": "import_smp", "path": "fit.smp", "recovery_path": "artifacts/r-s.zprj"})
        (self.root / "base.avt").write_bytes(b"avt")
        self.ok({"kind": "avatar.manage", "action": "import_avatar_measurement", "avatar_path": "base.avt", "path": "sizes.csv", "recovery_path": "artifacts/r-am.zprj"})
        call = self.calls("avatar_measurement")[0]
        self.assertEqual((Path(call[1]).name, Path(call[2]).name, call[3]["bAutoTranslate"]), ("sizes.csv", "base.avt", False))
        self.fails({"kind": "avatar.manage", "action": "import_smp", "path": "fit.smp"}, "invalid_arguments")
        self.ok(self.polygon("Band"))
        attached = self.ok({"kind": "avatar.manage", "action": "attach_measure", "pattern_index": 0, "line_index": 2, "measure_name": "Waist"})
        self.assertEqual(attached["verification"]["level"], "verified")
        detached = self.ok({"kind": "avatar.manage", "action": "edge_measure", "pattern_index": 0, "line_index": 2, "measure_name": "Waist", "attach": False})
        self.assertEqual(detached["result"]["checks"]["is_attached"]["actual"], False)
        self.fake.ignore.add("detach")
        self.ok({"kind": "avatar.manage", "action": "edge_measure", "pattern_index": 0, "line_index": 2, "measure_name": "Waist", "attach": True})
        self.fails({"kind": "avatar.manage", "action": "edge_measure", "pattern_index": 0, "line_index": 2, "measure_name": "Waist", "attach": False}, "verification_failed", "partial")
        self.fails({"kind": "avatar.manage", "action": "attach_measure", "pattern_index": 0, "line_index": 2, "measure_name": "Neck"}, "object_not_found")
        self.fails({"kind": "avatar.manage", "action": "attach_measure", "pattern_index": 0, "line_index": 9, "measure_name": "Waist"}, "object_not_found")


class GradingTests(AvatarCase):
    """Grading contracts on a host whose grading bindings exist. MD 2026.1.219 stubs them all
    (config/host.json stubbed_api); that refusal is covered in tests/test_host_stubs.py."""
    def setUp(self):
        super().setUp()
        self.enterContext(extended.base.host_stubs())

    def test_host_without_grading_fails_specifically(self):
        """A host without a grading table: AddGradingSizeGroup(False) -> invalid index, AddGradingSize -> False
        (the reading of live MD Personal 2026.1.219 before the binary analysis showed constant stubs)."""
        group = self.refused({"kind": "grading", "action": "add_size_group"}, "unsupported_host_feature")
        details = group["error"]["details"]
        self.assertEqual((details["native_returned"], details["scene_observation_unchanged"]), (-1, True))
        self.assertIn("MD Personal 2026.1.219", group["error"]["message"])
        self.assertEqual(self.calls("add_size_group"), [("add_size_group", False)])
        size = self.refused({"kind": "grading", "action": "add_size", "size_group_index": 0, "size_name": "M"}, "precondition_failed")
        self.assertEqual(size["error"]["details"]["native_returned"], False)
        self.assertIn("no grading size groups", size["error"]["message"])
        # The point getter reads no rows: refused before any native write.
        self.ok(self.polygon())
        self.fails({"kind": "grading", "action": "set_point_offsets", "pattern_index": 0, "point_indices": [1], "rows": [[0, 0]]}, "precondition_failed")
        self.assertNotIn(("point", 0, 1), self.fake.offsets)
        paired = self.refused({"kind": "grading", "action": "paired_avatar", "size_index": 0, "avatar_name": "FV2.1"}, "precondition_failed")
        self.assertIn("no scene avatar matches", paired["error"]["message"])

    def test_size_groups_sizes_and_mix(self):
        self.fake.enable_grading()
        group = self.ok({"kind": "grading", "action": "add_size_group", "assign_to_all_patterns": True})
        self.assertEqual((group["result"]["size_group_index"], group["result"]["quantity_mix"]), (1, {"Base": 0}))
        self.assertEqual(self.calls("add_size_group"), [("add_size_group", True)])
        self.fails({"kind": "grading", "action": "add_size_group", "flag": True}, "invalid_arguments")
        size = self.ok({"kind": "grading", "action": "add_size", "size_group_index": 1, "size_name": "L"})
        self.assertEqual(size["verification"]["level"], "verified")
        mix = self.ok({"kind": "grading", "action": "set_quantity_mix", "size_group_index": 1, "quantities": {"L": 5}})
        self.assertEqual((mix["verification"]["level"], mix["result"]["total_quantity"]), ("verified", 5))
        self.fails({"kind": "grading", "action": "add_size", "size_group_index": 1, "size_name": "L"}, "precondition_failed")
        invalid = self.refused({"kind": "grading", "action": "set_quantity_mix", "size_group_index": 7, "quantities": {"L": 5}}, "precondition_failed")
        self.assertIn("group index is invalid", invalid["error"]["message"])
        # The Python schema validator does not check additionalProperties values; the handler does.
        self.fails({"kind": "grading", "action": "set_quantity_mix", "size_group_index": 1, "quantities": {"L": -1}}, "invalid_arguments")
        self.fake.ignore.add("mix")
        self.fails({"kind": "grading", "action": "set_quantity_mix", "size_group_index": 0, "quantities": {"S": 99}}, "verification_failed", "partial")
        (self.root / "rules.rul").write_text("rule")
        self.ok({"kind": "grading", "action": "import_grade_rule", "size_group_index": 0, "path": "rules.rul"})
        (self.root / "rules.csv").write_text("rule")
        self.fails({"kind": "grading", "action": "import_grade_rule", "size_group_index": 0, "path": "rules.csv"}, "invalid_path")
        self.refused({"kind": "grading", "action": "import_grade_rule", "size_group_index": 5, "path": "rules.rul"}, "precondition_failed")

    def test_offsets_follow_documented_size_rows(self):
        self.fake.enable_grading()
        self.ok(self.polygon())
        rows = [[1, 2], [0, 0], [3, 4]]
        button = self.ok({"kind": "grading", "action": "set_button_offsets", "button_index": 0, "rows": rows})
        self.assertEqual(button["verification"]["level"], "verified")
        # The current size is the reference row: a non-zero entry there reads back [0, 0] and still matches.
        points = self.ok({"kind": "grading", "action": "set_point_offsets", "pattern_index": 0, "point_indices": [1, 2], "rows": [[5, 0], [9, 9], [-5, 0]]})
        self.assertEqual(points["verification"]["level"], "verified")
        self.assertEqual((points["result"]["offsets_after"]["1"], points["result"]["checks"]["2"]["reference_size_row"]), ([[5.0, 0.0], [0.0, 0.0], [-5.0, 0.0]], 1))
        self.fails({"kind": "grading", "action": "set_point_offsets", "pattern_index": 0, "point_indices": [1], "rows": [[5, 0]]}, "invalid_arguments")
        self.fails({"kind": "grading", "action": "set_point_offsets", "pattern_index": 0, "point_indices": [7], "rows": rows}, "object_not_found")
        scale = self.ok({"kind": "grading", "action": "set_graphic_scale", "graphic_index": 0, "pattern_index": 0, "rows": [[0.9, 0.9], [1, 1], [1.1, 1.1]]})
        self.assertEqual(scale["verification"]["level"], "verified")
        self.ok({"kind": "grading", "action": "set_graphic_offsets", "graphic_index": 0, "pattern_index": 0, "rows": [[0, -4], [0, 0], [0, 4]]})
        self.fails({"kind": "grading", "action": "set_graphic_scale", "graphic_index": 0, "pattern_index": 0, "rows": [[0, 1], [1, 1], [1, 1]]}, "invalid_arguments")
        self.fails({"kind": "grading", "action": "set_graphic_offsets", "graphic_index": 4, "pattern_index": 0, "rows": rows}, "object_not_found")
        self.fails({"kind": "grading", "action": "set_buttonhole_offsets", "buttonhole_index": 0, "rows": [[1, 2]]}, "invalid_arguments")
        missing = self.refused({"kind": "grading", "action": "set_buttonhole_offsets", "buttonhole_index": 3, "rows": rows}, "precondition_failed")
        self.assertEqual(missing["error"]["details"]["native_function"], "pattern_api.SetButtonHoleGradingPositionOffsets")
        self.fake.ignore.add("offsets")
        self.fails({"kind": "grading", "action": "set_buttonhole_offsets", "buttonhole_index": 0, "rows": rows}, "verification_failed", "partial")

    def test_paired_avatars(self):
        self.fake.enable_grading()
        self.ok({"kind": "grading", "action": "paired_avatar", "size_index": 1, "avatar_name": "FV2.1"})
        self.fails({"kind": "grading", "action": "paired_avatar", "size_index": 1, "avatar_name": "Ghost"}, "object_not_found")
        (self.root / "large.avt").write_bytes(b"avt")
        loaded = self.ok({"kind": "grading", "action": "paired_avatar_file", "size_index": 2, "path": "large.avt"})
        self.assertIn("avatar_loaded_additively", loaded["verification"]["checks"])
        self.assertEqual(loaded["result"]["avatars_after"], ["FV2.1", "Box", "large"])
        (self.root / "large.avs").write_bytes(b"avs")
        sized = self.ok({"kind": "grading", "action": "paired_avatar_sizing", "size_index": 2, "path": "large.avs"})
        self.assertEqual(Path(sized["result"]["argument"]).name, "large.avs")
        self.refused({"kind": "grading", "action": "paired_avatar_sizing", "size_index": 0, "path": "large.avs"}, "precondition_failed")
        self.fails({"kind": "grading", "action": "paired_avatar_sizing", "size_index": 2, "sizing": "EU Women"}, "invalid_arguments")
        self.fails({"kind": "grading", "action": "paired_avatar_sizing", "size_index": 2, "path": "/etc/passwd.avs"}, "unsafe_path")
        self.fails({"kind": "grading", "action": "paired_avatar", "size_index": 1, "avatar_name": "FV2.1", "rows": [[1, 1]]}, "invalid_arguments")
        # A refusal after a visible scene change stays partial (known progress), never a clean failure.
        self.fake.ignore.add("load_then_fail")
        partial = self.fails({"kind": "grading", "action": "paired_avatar_file", "size_index": 2, "path": "large.avt"}, "verification_failed", "partial")
        self.assertEqual((partial["error"]["details"]["refusal_code"], partial["error"]["details"]["scene_observation_unchanged"]), ("precondition_failed", False))


if __name__ == "__main__":
    unittest.main()
