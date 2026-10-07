"""Extended P0 command contracts (simulation, physics, exports, UV, capture, material).

The fakes model only the documented call/readback contracts; they never prove
Marvelous Designer host semantics, units or garment quality.
"""
import hashlib
import json
import math
from pathlib import Path
import struct
import time
from types import SimpleNamespace
import unittest
import zlib

import test_dispatcher as base
import test_native_extensions as extension

bridge = base.bridge


class HostExportOptions(SimpleNamespace):
    """Every ImportExportOption field the MD 2026.1.149 runtime exposes."""
    def __init__(self):
        fields = {name: False for name in (
            "bExportGarment", "bExportAvatar", "bSingleObject", "bThin", "bUnifiedUVCoordinates", "bCreateUnifiedTexture",
            "bUseInifinteSeams", "unifiedTextureBakeRelateive", "bUnifiedDiffuseMap", "bUnifiedNormalMap", "bUnifiedMetalnessMap",
            "bUnifiedRoughnessMap", "bUnifiedOpacityMap", "bUnifiedDisplacementMap", "bIncludeHiddenObject", "bIncludeInnerShape",
            "bInvertX", "bInvertY", "bInvertZ", "bSaveColorWays", "bSaveInZip", "bDiffuseColorCombined", "bExcludeAmbient", "bOpacityMap",
            "bMetaData", "bSizeAndPoseFromAvatar", "bEmbedded", "bExportLight", "bExportFabric", "bSaveColorWaysSingleFile",
            "bIncludeAvatarShape", "bAutoTranslate", "bCreateCamera", "bCreateAvatarJointAnimation", "bCreateAvatarCacheAnimation",
            "bCreateAvatarBlendShapeAnimation", "bCreateClothCacheAnimation", "bMoveGarment", "bAddArrangementPoints",
            "bAutoCreateFittingSuit", "bAdd", "bTrace2DPatternsUVMap", "bCreateMetallicRoughnessMap", "bClothUnifiedUVCoordinates",
            "bAvatarUnifiedUVCoordinates")}
        fields.update(weldType=0, unifiedTextureSize=2048.0, unifiedTextureFillSeamSize=2, unifiedTextureBakeMargin=4.0, scale=1.0,
                      axisX=0, axisY=1, axisZ=2, fbxSdkVersion=0, ImportObjectType=0, translationValueX=0.0, translationValueY=0.0,
                      translationValueZ=0.0, m_AuthenticationKeyForAPI="")
        super().__init__(**fields)


class HostUSDOptions(SimpleNamespace):
    def __init__(self):
        super().__init__(m_upAxis=1, m_metersPerUnit=0.01, m_bAssignAvatar=False, m_avatarPrimPath="", m_bAssignGarment=False,
                         m_garmentPrimPath="", m_bAssignSceneNProp=False, m_sceneNPropPrimPath="", m_bExportSimulationData=False,
                         m_bExportStrandData=False)


def fbx_property_array(code, typecode, values, compress=False):
    raw = struct.pack("<" + typecode * len(values), *values)
    data = zlib.compress(raw) if compress else raw
    return code + struct.pack("<III", len(values), 1 if compress else 0, len(data)) + data


def fbx_string(value):
    data = value.encode()
    return b"S" + struct.pack("<I", len(data)) + data


def fbx_node(start, name, props=(), children=()):
    header = 13 + len(name)
    plen = sum(len(p) for p in props)
    position = start + header + plen
    body = b""
    for child in children:
        encoded = child(position)
        body += encoded
        position += len(encoded)
    if children:
        body += b"\0" * 13
        position += 13
    return struct.pack("<III", position, len(props), plen) + bytes([len(name)]) + name.encode() + b"".join(props) + body


def binary_fbx(vertices, indices, unit=1.0):
    nodes = [
        lambda s: fbx_node(s, "GlobalSettings", children=[lambda s2: fbx_node(s2, "Properties70", children=[
            lambda s3: fbx_node(s3, "P", [fbx_string("UnitScaleFactor"), fbx_string("double"), fbx_string("Number"), fbx_string(""), b"D" + struct.pack("<d", unit)])])]),
        lambda s: fbx_node(s, "Objects", children=[lambda s2: fbx_node(s2, "Geometry", [b"L" + struct.pack("<q", 1), fbx_string("Geometry::Panel"), fbx_string("Mesh")], [
            lambda s3: fbx_node(s3, "Vertices", [fbx_property_array(b"d", "d", vertices, compress=True)]),
            lambda s3: fbx_node(s3, "PolygonVertexIndex", [fbx_property_array(b"i", "i", indices)])])]),
    ]
    data = b"Kaydara FBX Binary  \x00\x1a\x00" + struct.pack("<I", 7400)
    for build in nodes:
        data += build(len(data))
    return data + b"\0" * 13 + b"footer"


def png_bytes(width, height, payload=b""):
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    chunk = struct.pack(">I", 13) + b"IHDR" + ihdr + struct.pack(">I", zlib.crc32(b"IHDR" + ihdr))
    return b"\x89PNG\r\n\x1a\n" + chunk + payload


class FullNative(extension.ExtendedNative):
    """Adds the extended-command native surface on top of the existing fakes."""

    def __init__(self):
        super().__init__()
        self.quality = (0, 0)
        self.ignore_quality = False
        self.sim_settings = {}
        self.decay = False
        self.physics = {}
        self.clamp_layer = None
        self.bulk_distance_calls = []
        self.uv = {}
        self.uv_packing_return = True
        self.views = []
        self.thumbnail_mode = "png"
        self.material = {}
        self.displacement = {}
        self.mapping = {}
        self.transforms = {}
        self.export_mode = "binary"
        self.usd_text = None
        self.ignore_material = False
        self.on_simulate = None
        types = self.modules["ApiTypes"]
        types.ImportExportOption = HostExportOptions
        types.ExportUSDOption = HostUSDOptions
        types.DEFAULT_WELDED, types.SELECTED_WELDED = 1, 3
        for name in ("ObjectBrowserContextOptions", "PropertyEditorContextOptions", "TransformOptions", "MaterialPropertyOptions", "MaterialContextOptions"):
            setattr(types, name, SimpleNamespace)
        types.OB_TYPE_FABRIC = 0
        for i, name in enumerate(("TEXTURE_MAP_BASE_COLOR", "TEXTURE_MAP_NORMAL", "TEXTURE_MAP_OPACITY", "TEXTURE_MAP_ROUGHNESS", "TEXTURE_MAP_METALNESS", "TEXTURE_MAP_DISPLACEMENT")):
            setattr(types, name, i)
        types.COMPONENT_FRONT, types.COMPONENT_BACK, types.COMPONENT_SIDE = 0, 1, 2
        u, p, f, e = self.modules["utility_api"], self.modules["pattern_api"], self.modules["fabric_api"], self.modules["export_api"]
        u.Simulate = self.simulate_steps
        u.GetSimulationQuality = lambda: self.quality
        u.SetSimulationQuality = self.set_quality
        for _, setter, _ in bridge.SIM_SETTINGS:
            setattr(u, setter, lambda value, name=setter: self.sim_settings.__setitem__(name, value))
        u.GetClothPositions = self.cloth_positions
        getters = {"GetPatternLayer": "layer", "GetAddlThicknessCollisionValue": "thickness", "IsPatternPieceSolidify": "solidify",
                   "GetPatternPieceSolidifyStrengthen": "solidify_strengthen", "GetPatternPieceGrainDirection": "grain",
                   "GetPatternArchiveState": "archived", "GetBackUVExpansion": "back", "GetSideUVExpansion": "side"}
        for name, key in getters.items():
            setattr(p, name, lambda i, key=key: self.phys(i)[key])
        setters = {"SetPatternLayer": "layer", "SetAddlThicknessCollision": "thickness", "SetPatternPieceSolidify": "solidify",
                   "SetPatternPieceSolidifyStrengthen": "solidify_strengthen", "SetPatternPieceGrainDirection": "grain",
                   "SetPatternStrengthen": "strengthen", "SetPatternFreeze": "freeze", "SetPatternHide3D": "hide", "SetPatternLock": "lock",
                   "SetBackUVExpansion": "back", "SetSideUVExpansion": "side", "SetWidthShrinkagePercentage": "shrink_w",
                   "SetHeightShrinkagePercentage": "shrink_h", "SetMeshType": "mesh"}
        for name, key in setters.items():
            setattr(p, name, lambda i, value, key=key, name=name: self.set_phys(i, key, value, name))
        p.GetShrinkagePercentage = lambda i: {"ShrinkagePercentageWidth": str(self.phys(i)["shrink_w"]), "ShrinkagePercentageHeight": str(self.phys(i)["shrink_h"])}
        p.GetMeshCountByType = lambda i: {"MeshType": self.phys(i)["mesh"], "FaceCount": "120", "VertexCount": "70"}
        p.SetParticleDistanceOfPatterns = self.bulk_distance
        p.GetPatternUVSpace = lambda i: json.dumps({"status": "success", "patternIndex": i, "uvSpace": "0_0",
                                                    "tile": {"x": self.uv.get(i, (0, 0))[0], "y": self.uv.get(i, (0, 0))[1]},
                                                    "bbox": {"x": 0.1, "y": 0.1, "width": 0.3, "height": 0.2}})
        p.FitPatternUVToUDIM = self.fit_udim
        p.MovePatternsToUVSpace = self.move_uv
        u.UVPacking = self.uv_packing
        u.ResetUVTo2DArrangement = lambda: self.calls.append(("uv_reset",))
        u.SetCamViewPoint = lambda view: self.views.append(view)
        u.Refresh3DWindow = lambda: self.calls.append(("refresh",))
        u.GetViewPoint = lambda: -1
        e.ExportThumbnail3D = self.thumbnail
        e.ExportSnapshot3D = lambda path: [[self.thumbnail(path)]]
        e.ExportFBX = self.export_fbx
        e.ExportAlembic = self.export_alembic
        e.ExportUSD = self.export_usd
        f.GetFabricStyleNameList = lambda: list(self.fabrics)
        for getter, key in (("GetFabricPBRMaterialBaseColor", "color"), ("GetNormalMapIntensity", "normal"), ("GetRoughnessType", "rtype"),
                            ("GetRoughnessValueIntensity", "rint"), ("GetRoughnessValueMapIntensity", "rmap"), ("IsRoughnessValueMapInvert", "rinv"),
                            ("GetMetalness", "metal"), ("GetReflectionIntensity", "refl"), ("GetReflectionRoughness", "reflr"),
                            ("GetOpacityIntensity", "opacity"), ("GetMaterialType", "mtype"), ("GetUseSameColorAsFront", "same_color"),
                            ("GetUseSameMaterialAsFront", "same_material")):
            setattr(f, getter, lambda i, face, key=key: self.mat(i, face)[key])
        for setter, key in (("SetNormalMapIntensity", "normal"), ("SetRoughnessType", "rtype"), ("SetRoughnessValueIntensity", "rint"),
                            ("SetRoughnessValueMapIntensity", "rmap"), ("SetRoughnessValueMapInvert", "rinv"), ("SetMetalness", "metal"),
                            ("SetReflectionIntensity", "refl"), ("SetReflectionRoughness", "reflr"), ("SetOpacityIntensity", "opacity")):
            setattr(f, setter, lambda i, face, value, key=key, setter=setter: self.set_mat(i, face, key, value, setter))
        f.SetFabricPBRMaterialBaseColor = self.set_color
        f.GetPBRMaterialDisplacementMapValue = lambda i: self.displacement.get(i, (0.0, 0.0, 0.0, 0.0, False))
        f.SetPBRMaterialDisplacementMapValue = self.set_displacement
        f.GetFabricTextureMappingType = lambda i: self.mapping.get(i, 0)
        f.SetTextureMapping = lambda i, value: self.mapping.__setitem__(i, value)
        u.GetMaterialTextureTransformations = lambda colorway, i, browser, context: SimpleNamespace(**self.transforms.get((i, context.mapType), {
            "angle": 0.0, "widthMm": 100.0, "widthPercent": 100.0, "heightMm": 100.0, "heightPercent": 100.0, "aspectRatioFixed": True, "posX": 0.0, "posY": 0.0}))
        u.SetMaterialTextureTransformations = self.set_transform
        u.GetMaterialPropertiesAsJson = lambda colorway, i, browser, props: json.dumps({"status": "success", "properties": {"fabric": i, "component": props.contextOptions.targetComponent}})

    # Simulation -------------------------------------------------------
    def simulate_steps(self, steps):
        self.calls.append(("simulate", steps))
        self.sim_steps += steps
        if self.on_simulate:
            self.on_simulate()
        return True

    def offset(self):
        return 100.0 * math.exp(-self.sim_steps / 150.0) if self.decay else 0.0

    def cloth_positions(self, values):
        if self.populate_cloth:
            values.extend(v - self.offset() if i % 3 == 1 else v for i, v in enumerate(self.cloth))

    def obj(self, path, options):
        self.calls.append(("obj", path, vars(options).copy()))
        drop = self.offset()
        Path(path).write_text("v 0 %f 0\nv 1 %f 0\nv 0 %f 1\nf 1 2 3\n" % (-drop, -drop, 1 - drop))
        return [path]

    def set_quality(self, quality, mode):
        self.calls.append(("quality", quality, mode))
        if not self.ignore_quality:
            self.quality = (quality, mode)

    # Pattern physics --------------------------------------------------
    def phys(self, i):
        if i >= len(self.patterns):
            raise IndexError("pattern")
        return self.physics.setdefault(i, {"layer": 0, "thickness": 0.0, "solidify": False, "solidify_strengthen": bridge.SOLIDIFY_UNSET_SENTINEL,
                                           "grain": 0.0, "archived": False, "back": False, "side": False, "shrink_w": 100.0,
                                           "shrink_h": 100.0, "mesh": "Triangle"})

    def set_phys(self, i, key, value, name):
        self.calls.append(("physics", name, i, value))
        if key == "layer" and self.clamp_layer is not None:
            value = min(value, self.clamp_layer)
        self.phys(i)[key] = value

    def bulk_distance(self, value):
        self.bulk_distance_calls.append(value)
        for pattern in self.patterns:
            pattern["pd"] = value

    # UV ---------------------------------------------------------------
    def fit_udim(self, i, udim, fill):
        self.calls.append(("udim", i, udim, fill))
        self.uv[i] = ((udim - 1001) % 10, (udim - 1001) // 10)
        return True

    def move_uv(self, indices, x, y, ox, oy, rotation, scale, padding):
        self.calls.append(("move_uv", list(indices), x, y, ox, oy, rotation, scale, padding))
        for i in indices:
            self.uv[i] = (x, y)
        return json.dumps({"status": "success", "results": [{"patternIndex": i, "ok": True} for i in indices]})

    def uv_packing(self, all_patterns, fix, advanced, padding, fidelity, rotations):
        self.calls.append(("uv_pack", all_patterns, fix, advanced, padding, fidelity, list(rotations)))
        return self.uv_packing_return

    # Capture ----------------------------------------------------------
    def thumbnail(self, path):
        self.calls.append(("thumbnail", path))
        if self.thumbnail_mode == "none":
            return ""
        view = self.views[-1] if self.views else -1
        Path(path).write_bytes(png_bytes(640, 480, b"view-%d" % view) if self.thumbnail_mode == "png" else b"JPEGDATA")
        return path

    # Exports ----------------------------------------------------------
    def export_fbx(self, path, options):
        self.calls.append(("fbx", path, vars(options).copy()))
        if self.export_mode == "binary":
            Path(path).write_bytes(binary_fbx([0.0, 0.0, 0.0, 100.0, 0.0, 0.0, 0.0, 200.0, 0.0], [0, 1, -3], unit=getattr(self, "fbx_unit", 1.0)))
        elif self.export_mode == "ascii":
            Path(path).write_text("; FBX 7.4.0 project file\nFBXHeaderExtension:  {\n}\n")
        else:
            Path(path).write_bytes(b"garbage")
        texture = Path(path).with_name("panel_diffuse.png")
        texture.write_bytes(png_bytes(4, 4))
        return [path, str(texture)]

    def export_alembic(self, path, options):
        self.calls.append(("abc", path, vars(options).copy()))
        Path(path).write_bytes(b"Ogawa\xff\x00\x01" + b"\0" * 64)
        return [path]

    def export_usd(self, path, options, usd):
        self.calls.append(("usd", path, vars(options).copy(), vars(usd).copy()))
        if path.endswith(".usdc") or path.endswith(".usd"):
            Path(path).write_bytes(b"PXR-USDC" + b"\0" * 64)
        else:
            text = self.usd_text or '#usda 1.0\n(\n    metersPerUnit = %s\n    upAxis = "Y"\n)\n' % repr(usd.m_metersPerUnit)
            Path(path).write_text(text)
        return [path]

    # Material ---------------------------------------------------------
    def mat(self, i, face):
        if i >= len(self.fabrics):
            raise IndexError("fabric")
        return self.material.setdefault((i, face), {"color": (1.0, 1.0, 1.0, 1.0), "normal": 30.0, "rtype": 0, "rint": 50, "rmap": 100,
                                                    "rinv": False, "metal": 0.0, "refl": 10.0, "reflr": 40.0, "opacity": 100.0, "mtype": 0,
                                                    "same_color": True, "same_material": True})

    def set_mat(self, i, face, key, value, setter):
        self.calls.append(("material", setter, i, face, value))
        if face != 0:
            raise RuntimeError("fake: only face 0 writes are modelled")
        if not self.ignore_material:
            self.mat(i, face)[key] = value

    def set_color(self, i, face, r, g, b, a):
        self.calls.append(("material", "SetFabricPBRMaterialBaseColor", i, face, (r, g, b, a)))
        if face != 0:
            raise RuntimeError("fake crash: side write")
        self.mat(i, face)["color"] = (round(r * 255) / 255, round(g * 255) / 255, round(b * 255) / 255, round(a * 255) / 255)
        return True

    def set_displacement(self, i, amount, shift, clipping, distance, keep):
        self.calls.append(("displacement", i, amount, shift, clipping, distance, keep))
        self.displacement[i] = (amount, shift, clipping, distance, keep)
        return True

    def set_transform(self, colorway, i, browser, context, transform):
        self.calls.append(("transform", i, context.mapType, vars(transform).copy()))
        self.transforms[(i, context.mapType)] = vars(transform).copy()


class ExtendedCase(unittest.TestCase):
    request = base.DispatcherContractTests.request
    polygon = staticmethod(base.DispatcherContractTests.polygon)
    tearDown = base.DispatcherContractTests.tearDown

    def setUp(self):
        base.DispatcherContractTests.setUp(self)
        self.fake = FullNative()

    def dispatch(self, command, **extra):
        return bridge.Dispatcher(self.root, self.fake.modules).dispatch(self.request(command, **extra))

    def ok(self, command, **extra):
        response = self.dispatch(command, **extra)
        self.assertEqual(response["status"], "succeeded", response.get("error"))
        return response

    def two_patterns(self):
        self.ok(self.polygon("A"))
        self.ok(self.polygon("B", 300))

    def calls(self, name):
        return [call for call in self.fake.calls if call[0] == name]


class SimulationRunTests(ExtendedCase):
    def test_fixed_steps_in_calibrated_chunks_without_probe(self):
        self.ok(self.polygon())
        result = self.ok({"kind": "simulation.run", "total_steps": 250, "chunk_steps": 100})
        self.assertEqual([c[1] for c in self.calls("simulate")], [10, 100, 100, 40])
        self.assertEqual(result["result"]["steps_completed"], 250)
        self.assertEqual(result["result"]["stop_reason"], "completed")
        self.assertFalse(result["result"]["convergence_observable"])
        self.assertIsNone(result["result"]["converged"])
        self.assertEqual(result["verification"]["level"], "observed")
        self.assertEqual(result["verification"]["basis"], "native_return_only")

    def test_converges_with_cloth_positions_probe(self):
        self.ok(self.polygon())
        self.fake.decay = True
        result = self.ok({"kind": "simulation.run", "total_steps": 5000, "chunk_steps": 100, "settle_threshold_mm": 0.5})["result"]
        self.assertTrue(result["converged"])
        self.assertEqual(result["stop_reason"], "converged")
        self.assertEqual(result["convergence_probe_used"], "cloth_positions")
        self.assertLess(result["steps_completed"], 5000)
        self.assertGreater(result["steps_completed"], 600)
        displacements = [c["max_displacement_mm"] for c in result["chunks"][1:]]
        self.assertTrue(all(a >= b for a, b in zip(displacements, displacements[1:])))
        self.assertLess(result["last_max_displacement_mm"], 0.5)

    def test_auto_probe_falls_back_to_staged_obj_export(self):
        self.ok(self.polygon())
        self.fake.decay = True
        self.fake.populate_cloth = False
        response = self.ok({"kind": "simulation.run", "total_steps": 3000, "chunk_steps": 200, "settle_threshold_mm": 1.0})
        result = response["result"]
        self.assertEqual(result["convergence_probe_used"], "obj_export")
        self.assertIn("cloth_positions", result["probe_unavailable_reasons"])
        self.assertTrue(result["converged"])
        probe = self.calls("obj")[0][2]
        self.assertTrue(probe["bExportGarment"])
        self.assertFalse(probe["bExportAvatar"])
        self.assertEqual(probe["weldType"], 0)
        probe_dir = self.root / "runtime/staging" / (response["operation_id"] + "-probe")
        self.assertEqual(list(probe_dir.iterdir()), [])
        self.assertIn("OBJ probe unit scale equals millimetres", response["verification"]["unverified"])

    def test_deadline_after_calibration_returns_partial_with_exact_steps(self):
        self.ok(self.polygon())
        dispatcher = bridge.Dispatcher(self.root, self.fake.modules)
        self.fake.on_simulate = lambda: setattr(dispatcher, "expiry", time.time() + 0.1)
        response = dispatcher.dispatch(self.request({"kind": "simulation.run", "total_steps": 500}))
        self.assertEqual(response["status"], "partial")
        self.assertEqual(response["error"]["code"], "incomplete")
        self.assertEqual(response["result"]["steps_completed"], 10)
        self.assertEqual(response["result"]["stop_reason"], "deadline")
        self.assertEqual(self.fake.sim_steps, 10)

    def test_cancel_request_stops_at_the_next_chunk_with_exact_progress(self):
        self.ok(self.polygon())
        request = self.request({"kind": "simulation.run", "total_steps": 500, "chunk_steps": 100})
        cancel = self.root / "runtime/cancel" / (request["operation_id"] + ".json")

        def on_simulate():
            if self.fake.sim_steps == 110:  # calibration chunk + first full chunk
                cancel.parent.mkdir(parents=True, exist_ok=True)
                cancel.write_text("{}")
        self.fake.on_simulate = on_simulate
        response = bridge.Dispatcher(self.root, self.fake.modules).dispatch(request)
        self.assertEqual((response["status"], response["error"]["code"]), ("partial", "cancelled"))
        self.assertEqual(response["result"]["stop_reason"], "cancelled")
        self.assertEqual(response["result"]["steps_completed"], 110)
        self.assertEqual(self.fake.sim_steps, 110)

    def test_cancel_before_the_first_chunk_fails_without_simulating(self):
        self.ok(self.polygon())
        request = self.request({"kind": "simulation.run", "total_steps": 300})
        (self.root / "runtime/cancel").mkdir(parents=True, exist_ok=True)
        (self.root / "runtime/cancel" / (request["operation_id"] + ".json")).write_text("{}")
        response = bridge.Dispatcher(self.root, self.fake.modules).dispatch(request)
        self.assertEqual((response["status"], response["error"]["code"]), ("failed", "cancelled"))
        self.assertEqual(self.calls("simulate"), [])

    def test_results_are_staged_beside_the_watched_outbox(self):
        created = []
        original = bridge.tempfile.mkstemp

        def spy(*args, **kwargs):
            created.append(Path(kwargs["dir"]).name)
            return original(*args, **kwargs)
        bridge.tempfile.mkstemp = spy
        try:
            response = self.ok(self.polygon())
        finally:
            bridge.tempfile.mkstemp = original
        self.assertIn("outbox-tmp", created)
        self.assertNotIn("outbox", created)
        self.assertTrue((self.root / "runtime/outbox" / (response["operation_id"] + ".json")).is_file())

    def test_quality_preset_applied_first_with_readback(self):
        self.ok(self.polygon())
        result = self.ok({"kind": "simulation.run", "total_steps": 20, "quality": "fitting"})["result"]
        self.assertEqual(self.fake.calls.index(self.calls("quality")[0]) < self.fake.calls.index(self.calls("simulate")[0]), True)
        self.assertEqual(result["quality"]["native_arguments"], [2, 0])
        self.assertEqual(result["quality"]["checks"]["quality"]["status"], "matched")

    def test_validation_and_preconditions_never_simulate(self):
        self.assertEqual(self.dispatch({"kind": "simulation.run", "total_steps": 10})["error"]["code"], "precondition_failed")
        self.ok(self.polygon())
        for command in ({"kind": "simulation.run", "total_steps": 0}, {"kind": "simulation.run", "total_steps": 5001},
                        {"kind": "simulation.run", "total_steps": 100, "chunk_steps": 5},
                        {"kind": "simulation.run", "total_steps": 100, "settle_threshold_mm": 1, "convergence_probe": "none"},
                        {"kind": "simulation.run", "total_steps": 100, "min_steps": 200},
                        {"kind": "simulation.run", "total_steps": 100, "quality": "gpu_fast", "mode": "cpu"}):
            self.assertEqual(self.dispatch(command)["status"], "failed", command)
        self.assertEqual(self.calls("simulate"), [])


class SimulationSettingsTests(ExtendedCase):
    def test_set_preset_then_parameters_and_get(self):
        response = self.ok({"kind": "simulation.settings.set", "quality": "animation", "time_step_s": 0.02, "cg_iteration_count": 120,
                            "gravity_mm_s2": -9800, "layer_based_collision": True, "cg_finish_condition": "residual"})
        self.assertEqual(self.fake.quality, (1, 0))
        self.assertEqual(self.fake.sim_settings["SetSimulationTimeStep"], 0.02)
        self.assertEqual(self.fake.sim_settings["SetSimulationCGIterationCount"], 120)
        self.assertEqual(self.fake.sim_settings["SetSimulationCGFinishCondition"], 1)
        self.assertIs(self.fake.sim_settings["SetSimulationLayerBasedCollisionDetection"], True)
        self.assertEqual(response["verification"]["level"], "observed")
        self.assertIn("time_step_s", response["verification"]["unverified"])
        got = self.ok({"kind": "simulation.settings.get"})["result"]
        self.assertEqual(got["quality"]["quality"], "animation")
        self.assertEqual(got["quality"]["mode"], "cpu")

    def test_quality_only_is_verified_and_gpu_mode_defaults(self):
        response = self.ok({"kind": "simulation.settings.set", "quality": "fitting", "mode": "gpu"})
        self.assertEqual(response["verification"]["level"], "verified")
        self.assertEqual(self.fake.quality, (2, 1))
        gpu = self.ok({"kind": "simulation.settings.set", "quality": "gpu_fast"})
        self.assertEqual(self.fake.quality, (3, 1))
        self.assertEqual(gpu["verification"]["level"], "observed")

    def test_readback_mismatch_is_partial_and_invalid_requests_fail(self):
        self.fake.ignore_quality = True
        response = self.dispatch({"kind": "simulation.settings.set", "quality": "fitting"})
        self.assertEqual(response["status"], "partial")
        self.assertEqual(response["error"]["code"], "verification_failed")
        before = len(self.fake.calls)
        for command in ({"kind": "simulation.settings.set"}, {"kind": "simulation.settings.set", "cpu_count": 256},
                        {"kind": "simulation.settings.set", "time_step_s": 0.5}, {"kind": "simulation.settings.set", "quality": "ultra"}):
            self.assertEqual(self.dispatch(command)["status"], "failed", command)
        self.assertEqual(len(self.fake.calls), before)


class PatternPhysicsTests(ExtendedCase):
    def test_readable_properties_verified_per_pattern(self):
        self.two_patterns()
        response = self.ok({"kind": "pattern.physics.set", "indices": [0, 1], "layer": 1, "additional_collision_thickness_mm": 2.5,
                            "grain_direction_deg": -30, "solidify": True, "solidify_strengthen": 0.5, "shrinkage_width_pct": 95,
                            "mesh_type": "Quad", "particle_distance_mm": 10})
        self.assertEqual(response["verification"]["level"], "verified")
        self.assertTrue(all(check["status"] == "matched" for check in response["result"]["checks"].values()))
        self.assertEqual(self.fake.physics[1]["layer"], 1)
        self.assertEqual(self.fake.patterns[0]["pd"], 10)
        physics = self.ok({"kind": "pattern.get", "index": 0})["result"]["physics"]
        self.assertEqual(physics["layer"], 1)
        self.assertEqual(physics["shrinkage_width_pct"], 95.0)
        self.assertEqual(physics["mesh_type"], "Quad")
        self.assertFalse(physics["solidify_strengthen_unset_sentinel"])

    def test_write_only_fields_observed_and_lock_applied_last(self):
        self.two_patterns()
        response = self.ok({"kind": "pattern.physics.set", "index": 0, "lock": True, "freeze": True, "layer": 0})
        self.assertEqual(response["verification"]["level"], "observed")
        self.assertEqual(response["result"]["checks"]["0.freeze"]["status"], "readback_unavailable")
        names = [call[1] for call in self.calls("physics")]
        self.assertEqual(names[-1], "SetPatternLock")
        self.assertIn("freeze", response["verification"]["unverified"])

    def test_all_patterns_particle_distance_uses_bulk_call(self):
        self.two_patterns()
        self.ok({"kind": "pattern.physics.set", "all_patterns": True, "particle_distance_mm": 5})
        self.assertEqual(self.fake.bulk_distance_calls, [5.0])
        self.assertEqual([p["pd"] for p in self.fake.patterns], [5.0, 5.0])

    def test_mismatch_partial_and_invalid_targets_fail_before_mutation(self):
        self.two_patterns()
        self.fake.clamp_layer = 2
        response = self.dispatch({"kind": "pattern.physics.set", "index": 1, "layer": 5})
        self.assertEqual(response["status"], "partial")
        self.assertIn("1.layer", response["error"]["details"]["mismatched"])
        before = len(self.calls("physics"))
        for command in ({"kind": "pattern.physics.set", "layer": 1}, {"kind": "pattern.physics.set", "index": 0, "indices": [1], "layer": 1},
                        {"kind": "pattern.physics.set", "index": 5, "layer": 1}, {"kind": "pattern.physics.set", "indices": [0, 0], "layer": 1},
                        {"kind": "pattern.physics.set", "index": 0}, {"kind": "pattern.physics.set", "all_patterns": False, "layer": 1},
                        {"kind": "pattern.physics.set", "index": 0, "mesh_type": "Hex"}):
            self.assertEqual(self.dispatch(command)["status"], "failed", command)
        self.assertEqual(len(self.calls("physics")), before)


class SceneExportTests(ExtendedCase):
    def test_fbx_binary_geometry_options_and_companions(self):
        self.ok(self.polygon())
        response = self.ok({"kind": "export.fbx", "path": "artifacts/out/skirt.fbx", "weld": "fully_welded", "unified_uv": True,
                            "texture_bake": True, "texture_size": 2048, "bake_maps": {"roughness": True, "metallic_roughness": True},
                            "bake_margin_native": 8, "fbx_cloth_cache_animation": True, "embed_textures": True})
        result = response["result"]
        self.assertEqual(response["verification"]["level"], "verified")
        self.assertEqual(result["file_format"]["encoding"], "binary")
        self.assertEqual(result["content_summary"]["vertex_count"], 3)
        self.assertEqual(result["content_summary"]["polygon_count"], 1)
        self.assertEqual(result["content_summary"]["global_settings"]["UnitScaleFactor"], 1.0)
        self.assertEqual(result["content_summary"]["bounds_file_units"]["y"], [0.0, 200.0])
        options = self.calls("fbx")[0][2]
        self.assertEqual(options["weldType"], 2)
        self.assertTrue(options["bUnifiedRoughnessMap"] and options["bCreateMetallicRoughnessMap"] and options["bCreateClothCacheAnimation"])
        self.assertTrue(options["bUnifiedDiffuseMap"] and options["bUnifiedNormalMap"])
        self.assertEqual(options["unifiedTextureBakeMargin"], 8.0)
        self.assertEqual(options["unifiedTextureSize"], 2048.0)
        self.assertEqual(result["source_options"]["weldType"], "fully_welded")
        target = self.root / "artifacts/out/skirt.fbx"
        self.assertEqual(result["artifact"]["sha256"], hashlib.sha256(target.read_bytes()).hexdigest())
        self.assertTrue((self.root / "artifacts/out/panel_diffuse.png").is_file())
        self.assertEqual(result["companion_files"], 1)
        self.assertFalse(result["resource_paths_rewritten"])

    def test_fbx_default_scale_writes_centimetres_and_reports_physical_size(self):
        self.ok(self.polygon())
        result = self.ok({"kind": "export.fbx", "path": "artifacts/scale/default.fbx"})["result"]
        # MD declares UnitScaleFactor 1 (cm) for millimetre data: the default 0.1 keeps true size.
        self.assertEqual(self.calls("fbx")[0][2]["scale"], 0.1)
        self.assertEqual(result["scale"], 0.1)
        self.assertEqual(len(result["physical_dimensions_m"]), 3)
        self.assertNotIn("unit_warning", result)

    def test_fbx_implausible_extent_is_flagged(self):
        self.ok(self.polygon())
        self.fake.fbx_unit = 1000.0  # 1 unit = 10 m: a 200-unit panel would be 2 km tall
        result = self.ok({"kind": "export.fbx", "path": "artifacts/scale/huge.fbx", "scale": 1})["result"]
        self.assertIn("unit_warning", result)

    def test_identical_companions_are_reused_differing_ones_block(self):
        self.ok(self.polygon())
        bake = {"unified_uv": True, "texture_bake": True}
        first = self.ok({"kind": "export.fbx", "path": "artifacts/shared/a.fbx", **bake})["result"]
        second = self.ok({"kind": "export.fbx", "path": "artifacts/shared/b.fbx", **bake})["result"]
        self.assertTrue(any(item.get("reused_identical_companion") for item in second["artifacts"]))
        self.assertFalse(any(item.get("reused_identical_companion") for item in first["artifacts"]))
        (self.root / "artifacts/shared/panel_diffuse.png").write_bytes(b"different")
        response = self.dispatch({"kind": "export.fbx", "path": "artifacts/shared/c.fbx", **bake})
        self.assertNotEqual(response["status"], "succeeded")

    def test_fbx_bad_magic_is_partial_and_not_published(self):
        self.ok(self.polygon())
        self.fake.export_mode = "garbage"
        response = self.dispatch({"kind": "export.fbx", "path": "artifacts/bad.fbx"})
        self.assertEqual(response["status"], "partial")
        self.assertFalse((self.root / "artifacts/bad.fbx").exists())

    def test_ascii_fbx_is_observed_only(self):
        self.ok(self.polygon())
        self.fake.export_mode = "ascii"
        response = self.ok({"kind": "export.fbx", "path": "artifacts/ascii.fbx"})
        self.assertEqual(response["verification"]["level"], "observed")
        self.assertIn("geometry content (ASCII or unparsed FBX)", response["verification"]["unverified"])

    def test_export_validation_never_calls_native(self):
        self.ok(self.polygon())
        (self.root / "artifacts").mkdir(exist_ok=True)
        (self.root / "artifacts/exists.fbx").write_bytes(b"keep")
        for command, code in (({"kind": "export.fbx", "path": "outside.fbx"}, "unsafe_path"),
                              ({"kind": "export.fbx", "path": "artifacts/a.obj"}, "invalid_path"),
                              ({"kind": "export.fbx", "path": "artifacts/exists.fbx"}, "file_exists"),
                              ({"kind": "export.fbx", "path": "artifacts/a.fbx", "texture_bake": True}, "invalid_arguments"),
                              ({"kind": "export.fbx", "path": "artifacts/a.fbx", "fbx_avatar_joint_animation": True}, "invalid_arguments"),
                              ({"kind": "export.fbx", "path": "artifacts/a.fbx", "axis_x": 0, "axis_y": 0, "axis_z": 2}, "invalid_arguments"),
                              ({"kind": "export.fbx", "path": "artifacts/a.fbx", "bake_maps": {"roughness": True}}, "invalid_arguments")):
            response = self.dispatch(command)
            self.assertEqual(response["status"], "failed", command)
            self.assertEqual(response["error"]["code"], code, command)
        self.assertEqual(self.calls("fbx"), [])
        self.assertEqual((self.root / "artifacts/exists.fbx").read_bytes(), b"keep")

    def test_alembic_ogawa(self):
        self.ok(self.polygon())
        response = self.ok({"kind": "export.alembic", "path": "artifacts/cache.abc", "scale": 0.1, "single_object": True})
        self.assertEqual(response["result"]["file_format"]["backend"], "ogawa")
        self.assertTrue(self.calls("abc")[0][2]["bSingleObject"])
        self.assertEqual(self.calls("abc")[0][2]["scale"], 0.1)

    def test_usda_metadata_readback_and_usd_options(self):
        self.ok(self.polygon())
        response = self.ok({"kind": "export.usd", "path": "artifacts/garment.usda", "meters_per_unit": 0.001, "export_simulation_data": True,
                            "assign_garment": True, "garment_prim_path": "/Garment"})
        usd = self.calls("usd")[0][3]
        self.assertEqual(usd["m_metersPerUnit"], 0.001)
        self.assertTrue(usd["m_bExportSimulationData"])
        self.assertEqual(usd["m_garmentPrimPath"], "/Garment")
        self.assertEqual(response["result"]["content_summary"]["stage_metadata"], {"up_axis": "Y", "meters_per_unit": 0.001})
        self.assertIn("usda_meters_per_unit_matches_request", response["verification"]["checks"])

    def test_usd_metadata_mismatch_and_encoding_mismatch_are_partial(self):
        self.ok(self.polygon())
        self.fake.usd_text = '#usda 1.0\n(\n    metersPerUnit = 0.01\n)\n'
        self.assertEqual(self.dispatch({"kind": "export.usd", "path": "artifacts/m.usda", "meters_per_unit": 0.001})["status"], "partial")
        self.fake.usd_text = None
        Path_ok = self.ok({"kind": "export.usd", "path": "artifacts/c.usdc"})
        self.assertEqual(Path_ok["result"]["file_format"]["encoding"], "usdc")
        self.assertEqual(self.dispatch({"kind": "export.usd", "path": "artifacts/p.usd", "garment_prim_path": "Garment"})["status"], "failed")

    def test_obj_unlocks_all_bake_maps_and_weld_types(self):
        self.ok(self.polygon())
        self.fake.obj = None
        captured = []

        def obj(path, options):
            captured.append(vars(options).copy())
            Path(path).write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n")
            Path(path).with_suffix(".mtl").write_text("newmtl M\nmap_Kd a.png\nmap_bump n.png\nmap_Pr r.png\n")
            for name in ("a.png", "n.png", "r.png"):
                Path(path).with_name(name).write_bytes(png_bytes(8, 8))
            return [path]
        self.fake.modules["export_api"].ExportOBJ = obj
        response = self.ok({"kind": "export.obj", "path": "artifacts/obj/a.obj", "unified_uv": True, "texture_bake": True,
                            "bake_maps": {"roughness": True, "opacity": True}, "bake_margin_native": 6, "bake_fill_seam_size_native": 3,
                            "weld": "default_welded"})
        self.assertEqual(captured[0]["weldType"], 1)
        self.assertTrue(captured[0]["bUnifiedRoughnessMap"] and captured[0]["bUnifiedOpacityMap"])
        result = response["result"]
        self.assertEqual(result["source_options"]["unifiedTextureBakeMargin"], 6.0)
        self.assertEqual(result["source_options"]["unifiedTextureFillSeamSize"], 3)
        self.assertIn("map_pr", result["texture_bake_output_maps_observed"])
        self.assertEqual(result["texture_bake_image_files"], ["a.png", "n.png", "r.png"])
        self.assertIn("requested native values", result["texture_bake_margin_policy"])
        self.assertEqual(self.dispatch({"kind": "export.obj", "path": "artifacts/obj/b.obj", "bake_margin_native": 2})["error"]["code"], "invalid_arguments")


class UVCommandTests(ExtendedCase):
    def uv_obj(self, uvs):
        def export(path, options):
            self.fake.calls.append(("obj", path, vars(options).copy()))
            Path(path).write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\n" + "".join("vt %f %f\n" % uv for uv in uvs) + "f 1/1 2/2 3/3\n")
            return [path]
        self.fake.modules["export_api"].ExportOBJ = export

    def test_pack_reads_back_and_preserves_core(self):
        self.two_patterns()
        self.uv_obj([(0.004, 0.01), (0.996, 0.5), (0.3, 0.996)])
        response = self.ok({"kind": "uv.pack", "padding_native": 0.002, "rotation_angles_deg": [0, 90], "fidelity": 4})
        self.assertEqual(self.calls("uv_pack"), [("uv_pack", True, True, False, 0.002, 4, [0, 90])])
        result = response["result"]
        self.assertTrue(result["all_uvs_within_unit_tile"])
        self.assertEqual(result["exported_uv_range"]["u_range"], [0.004, 0.996])
        self.assertTrue(result["uv_space_bbox_check"]["min_corner_within_unit_tile"])
        self.assertEqual(len(result["patterns"]), 2)
        probe = self.calls("obj")[0][2]
        self.assertTrue(probe["bClothUnifiedUVCoordinates"] and probe["bUnifiedUVCoordinates"])
        self.assertFalse(probe["bExportFabric"] or probe["bCreateUnifiedTexture"] or probe["bExportAvatar"])
        self.assertIn("exported_obj_uvs_within_unit_tile", response["verification"]["checks"])
        self.assertEqual(list((self.root / "runtime/staging" / (response["operation_id"] + "-uvprobe")).iterdir()), [])

    def test_pack_bbox_in_other_units_is_heuristic_only_obj_range_decides(self):
        # Live MD 2026.1.149: exported UVs were 0.004..0.996 while the bbox check said false.
        self.two_patterns()
        self.fake.modules["pattern_api"].GetPatternUVSpace = lambda i: json.dumps({"status": "success", "tile": {"x": 0, "y": 0},
                                                                                     "bbox": {"x": 4.0 + 500 * i, "y": 4.0, "width": 480.0, "height": 990.0}})
        self.uv_obj([(0.004, 0.004), (0.996, 0.996)])
        result = self.ok({"kind": "uv.pack"})["result"]
        self.assertFalse(result["uv_space_bbox_check"]["values_look_normalized"])
        self.assertFalse(result["uv_space_bbox_check"]["min_corner_within_unit_tile"])
        self.assertTrue(result["all_uvs_within_unit_tile"])
        self.assertNotIn("all_bboxes_within_unit_tile", result)
        no_probe = self.ok({"kind": "uv.pack", "verify_with_obj_probe": False})
        self.assertIsNone(no_probe["result"]["all_uvs_within_unit_tile"])
        self.assertIn("exported UV range", no_probe["verification"]["unverified"])
        self.uv_obj([(-0.2, 0.5), (0.5, 1.4)])
        outside = self.ok({"kind": "uv.pack"})
        self.assertFalse(outside["result"]["all_uvs_within_unit_tile"])
        self.assertNotIn("exported_obj_uvs_within_unit_tile", outside["verification"]["checks"])

    def test_pack_false_return_is_partial_and_duplicate_rotation_rejected(self):
        self.two_patterns()
        self.fake.uv_packing_return = False
        self.assertEqual(self.dispatch({"kind": "uv.pack"})["status"], "partial")
        self.fake.calls.clear()
        self.assertEqual(self.dispatch({"kind": "uv.pack", "rotation_angles_deg": [0, 0]})["status"], "failed")
        self.assertEqual(self.dispatch({"kind": "uv.pack", "rotation_angles_deg": [45]})["status"], "failed")
        self.assertEqual(self.calls("uv_pack"), [])

    def test_udim_fit_and_move_verified_by_tile(self):
        self.two_patterns()
        fit = self.ok({"kind": "uv.udim", "operation": "fit_to_udim", "indices": [0], "udim": 1012, "fill_ratio": 0.9})
        self.assertEqual(fit["result"]["expected_tile"], [1, 1])
        self.assertEqual(fit["verification"]["level"], "verified")
        move = self.ok({"kind": "uv.udim", "operation": "move_to_tile", "indices": [0, 1], "tile_x": 2, "tile_y": 0, "padding": 0.01})
        self.assertEqual(move["result"]["patterns"][1]["uv_space"]["tile"], [2, 0])

    def test_udim_wrong_tile_partial_and_mixed_fields_rejected(self):
        self.two_patterns()
        self.fake.modules["pattern_api"].FitPatternUVToUDIM = lambda i, udim, fill: True
        self.assertEqual(self.dispatch({"kind": "uv.udim", "operation": "fit_to_udim", "indices": [0], "udim": 1002})["status"], "partial")
        for command in ({"kind": "uv.udim", "operation": "fit_to_udim", "indices": [0], "udim": 1001, "tile_x": 1},
                        {"kind": "uv.udim", "operation": "move_to_tile", "indices": [0], "tile_x": 1},
                        {"kind": "uv.udim", "operation": "fit_to_udim", "indices": [0]},
                        {"kind": "uv.udim", "operation": "fit_to_udim", "indices": [9], "udim": 1001},
                        {"kind": "uv.udim", "operation": "fit_to_udim", "indices": [0], "udim": 1000}):
            self.assertEqual(self.dispatch(command)["status"], "failed", command)

    def test_reset_expansion_and_get(self):
        self.two_patterns()
        self.ok({"kind": "uv.reset_2d"})
        self.assertEqual(self.calls("uv_reset"), [("uv_reset",)])
        response = self.ok({"kind": "uv.expansion.set", "all_patterns": True, "back": True, "side": False})
        self.assertEqual(response["verification"]["level"], "verified")
        rows = self.ok({"kind": "uv.get", "index": 1})["result"]["patterns"]
        self.assertTrue(rows[0]["back_uv_expansion"])
        self.fake.modules["pattern_api"].SetBackUVExpansion = lambda i, value: None
        self.assertEqual(self.dispatch({"kind": "uv.expansion.set", "index": 0, "back": False})["status"], "partial")
        self.assertEqual(self.dispatch({"kind": "uv.expansion.set", "index": 0})["status"], "failed")


class CaptureTests(ExtendedCase):
    def test_named_views_produce_verified_pngs_under_artifacts(self):
        self.ok(self.polygon())
        response = self.ok({"kind": "view.capture3d", "views": ["front", "back", "three_quarter_left"], "path_prefix": "artifacts/captures/skirt",
                            "final_view": "front"})
        images = response["result"]["images"]
        self.assertEqual([image["view"] for image in images], ["front", "back", "three_quarter_left"])
        self.assertEqual(self.fake.views, [2, 8, 3, 2])
        for image in images:
            path = Path(image["path"])
            self.assertTrue(path.is_absolute() and path.is_file())
            self.assertEqual(path.parent, self.root.resolve() / "artifacts/captures")
            self.assertEqual((image["width"], image["height"]), (640, 480))
            self.assertEqual(image["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertTrue(response["result"]["images_distinct"])
        self.assertEqual(response["verification"]["basis"], "file_verified")
        self.assertEqual(response["before"]["observation_id"], response["after"]["observation_id"])

    def test_capture_failures_are_failed_with_ui_state_flag(self):
        self.ok(self.polygon())
        self.fake.thumbnail_mode = "none"
        response = self.dispatch({"kind": "view.capture3d", "views": ["front"], "path_prefix": "artifacts/x"})
        self.assertEqual(response["status"], "failed")
        self.assertTrue(response["error"]["ui_state_changed"])
        self.fake.thumbnail_mode = "jpeg"
        self.assertEqual(self.dispatch({"kind": "view.capture3d", "views": ["front"], "path_prefix": "artifacts/y"})["error"]["code"], "capture_failed")
        self.fake.thumbnail_mode = "png"
        self.fake.views.clear()
        for command in ({"kind": "view.capture3d", "views": ["front"], "path_prefix": "captures/x"},
                        {"kind": "view.capture3d", "views": ["front", "front"], "path_prefix": "artifacts/z"},
                        {"kind": "view.capture3d", "views": ["sideways"], "path_prefix": "artifacts/z"}):
            self.assertEqual(self.dispatch(command)["status"], "failed", command)
        self.assertEqual(self.fake.views, [])
        self.ok({"kind": "view.capture3d", "views": ["left"], "path_prefix": "artifacts/k"})
        self.assertEqual(self.dispatch({"kind": "view.capture3d", "views": ["left"], "path_prefix": "artifacts/k"})["error"]["code"], "file_exists")


class FabricMaterialTests(ExtendedCase):
    def test_set_front_values_with_readback(self):
        response = self.ok({"kind": "fabric.material.set", "index": 0, "base_color": {"r": 0.5, "g": 0.25, "b": 0.1},
                            "normal_map_intensity_pct": 60, "roughness_type": "map", "roughness_map_intensity": 80, "metalness": 0.2,
                            "opacity_intensity_pct": 90, "displacement": {"amount_mm": 1.5}, "texture_mapping": "unified",
                            "texture_transform": {"map": "normal", "angle_deg": 45, "width_mm": 50}})
        self.assertEqual(response["verification"]["level"], "verified")
        self.assertEqual(self.fake.displacement[0], (1.5, 0.0, 0.0, 0.0, False))
        self.assertEqual(self.fake.mapping[0], 1)
        transform = self.calls("transform")[0]
        self.assertEqual(transform[2], 1)
        self.assertEqual(transform[3]["angle"], 45.0)
        self.assertEqual(transform[3]["heightMm"], 100.0)
        self.assertTrue(all(call[3] == 0 for call in self.calls("material")))
        self.assertTrue(response["result"]["material_properties_json"]["available"])

    def test_get_all_faces_and_transforms(self):
        result = self.ok({"kind": "fabric.material.get", "index": 0, "faces": ["front", "back"], "texture_transform_maps": ["base_color", "roughness"]})["result"]
        self.assertEqual(result["faces"]["front"]["normal_map_intensity_pct"], 30.0)
        self.assertTrue(result["faces"]["back"]["same_material_as_front"])
        self.assertEqual(result["texture_transformations_front"]["roughness"]["values"]["width_mm"], 100.0)
        self.assertEqual(result["fabric"]["texture_mapping"], "repeat")

    def test_side_writes_rejected_mismatch_partial_and_bad_index(self):
        before = len(self.calls("material"))
        for command in ({"kind": "fabric.material.set", "index": 0, "face": "back", "metalness": 0.5},
                        {"kind": "fabric.material.set", "index": 0},
                        {"kind": "fabric.material.set", "index": 3, "metalness": 0.5},
                        {"kind": "fabric.material.set", "index": 0, "base_color": {"r": 2, "g": 0, "b": 0}},
                        {"kind": "fabric.material.set", "index": 0, "texture_transform": {"map": "normal", "width_mm": 5, "width_pct": 50}},
                        {"kind": "fabric.material.set", "index": 0, "texture_transform": {"map": "normal"}}):
            self.assertEqual(self.dispatch(command)["status"], "failed", command)
        self.assertEqual(len(self.calls("material")), before)
        self.fake.ignore_material = True
        response = self.dispatch({"kind": "fabric.material.set", "index": 0, "metalness": 0.7})
        self.assertEqual(response["status"], "partial")
        self.assertIn("metalness", response["error"]["details"]["mismatched"])


if __name__ == "__main__":
    unittest.main()
