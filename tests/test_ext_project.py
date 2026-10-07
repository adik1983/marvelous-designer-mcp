"""bridge/ext/project.py: project inspection, project files and metadata, MD's global user library.

The fakes model documented signatures and the conservative interpretations named in the
extension; they prove no MD host behaviour.
"""
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
import zipfile

import test_construction_commands as construction
import test_extended_commands as extended

bridge = extended.bridge


class HostZprjOptions(SimpleNamespace):
    def __init__(self):
        super().__init__(bAppend=False, bLoadAvatar=True, bLoadCustomView=True, bLoadDisplaySettings=True, bLoadGarment=True,
                         bLoadRenderProperties=True, bLoadSceneAndProps=True, translationValueX=0.0,
                         translationValueY=0.0, translationValueZ=0.0)

    @property
    def translationUnit(self):
        # Live MD 2026.1.219: the getter's CLO_API_UNIT return type has no Python conversion.
        raise TypeError("Unable to convert function return value to a Python type! (CLO_API_UNIT)")


class HostAlembicOptions(SimpleNamespace):
    def __init__(self):
        super().__init__(aLoadType=0, aScale=1.0, aUnit=0, boolAddArrangementPoints=True, boolAlignBottonToGround=False,
                         boolAutoCreateFittingSuit=False, boolMoveGarmentToStartPosition=False, boolTrace2DPatternsFromUVMap=False,
                         morphingFrameCount=0, translationValueX=0.0, translationValueY=0.0, translationValueZ=0.0)


class HostRgb(SimpleNamespace):
    def __init__(self):
        super().__init__(R=0, G=0, B=0)


class ProjectNative(construction.ConstructionNative):
    def __init__(self):
        super().__init__()
        u, i, e, f, t = (self.modules[name] for name in ("utility_api", "import_api", "export_api", "fabric_api", "ApiTypes"))
        t.ImportZPRJOption, t.ImportAlembicOption, t.CloApiRgb = HostZprjOptions, HostAlembicOptions, HostRgb
        # Live MD 2026.1.219: AlembicUnit is a class with MEASURE_UNIT_* instance properties (the class attribute is a descriptor).
        t.AlembicUnit = type("AlembicUnit", (), {name: property(lambda self, v=v: v) for name, v in (
            ("MEASURE_UNIT_MM", 0), ("MEASURE_UNIT_CM", 1), ("MEASURE_UNIT_M", 2), ("MEASURE_UNIT_INCH", 3), ("MEASURE_UNIT_FEET", 4), ("MEASURE_UNIT_AUTO", 7))})
        self.dirty, self.metadata, self.api_metadata, self.tabs, self.ignore = True, {"Season": "SS27"}, {}, ["Default"], set()
        original_save = e.ExportZPrj

        def save(path, thumbnail):
            self.dirty = False
            return original_save(path, thumbnail)
        e.ExportZPrj = save
        u.GetActiveWorkspaceFileName = lambda: "jacket.zprj"
        u.GetBasePath = lambda: "/Applications/MarvelousDesigner.app/Contents"
        u.CheckZPRJForUnsavedChanges = lambda: self.dirty
        u.GetAssetShareRoot = lambda: ""
        # Documented: {"isValid": "true"/"false", "fileType": ...} from the file signature.
        u.ValidateCLOFile = lambda path: {"isValid": "true", "fileType": "CLO Fabric"} if Path(path).read_bytes()[:4] == b"zfab" else {"isValid": "false", "fileType": ""}
        u.GetMetaDataForCurrentGarment = lambda: json.dumps(self.metadata)
        u.SetMetaDataForCurrentGarment = lambda text: None if "metadata" in self.ignore else setattr(self, "metadata", json.loads(text))
        u.ChangeMetaDataValueForCurrentGarment = lambda key, value: self.metadata.__setitem__(key, value)
        # Documented: SetAPIMetaData(filePath, jsonStr) -> bool stores API metadata in that FILE; GetAPIMetaData(filePath) -> JSON.
        u.GetAPIMetaData = self.get_file_api_metadata
        u.SetAPIMetaData = self.set_file_api_metadata
        u.NewProject = self.new_project
        u.SaveCLOFileThumbnail = lambda source, target, index: Path(target).write_bytes(extended.png_bytes(256, 256)) and True
        f.GetAPIMetaDataFromFile = lambda path: json.dumps({"vendor": "mill"})
        u.GetColorSwatchLibraryTabList = lambda: list(self.tabs)
        u.AddColorSwatch = self.add_swatch
        u.AddLibraryColorSwatchList = lambda paths, tab: self.calls.append(("swatch_files", list(paths), tab)) or self.tabs.append(tab) or True
        u.LoadLibraryColorSwatchList = lambda paths, tab: self.calls.append(("swatch_load", list(paths), tab)) or None
        u.SetColorSwatchLibraryTabName = lambda old, new: self.tabs.__setitem__(self.tabs.index(old), new) or True
        u.DeleteColorSwatchLibraryTabByName = self.delete_tab
        u.SetColorSwatchListItemName = lambda tab, index, name: True
        u.DeleteColorSwatchListItem = lambda tab, index: True
        u.CreateUserCustomLibrary = lambda: 3
        u.DeleteUserCustomLibrary = lambda index: True
        u.AddUserCustomLibraryFolder = lambda index, folder: self.calls.append(("library_folder", index, folder)) or True
        u.DeleteUserCustomLibraryFolder = lambda index, folder: True
        u.AddStyleToCategory = lambda name, thumb, category, line: (Path(category) / (name + ".zprj")).write_bytes(b"PK") and True
        u.AddLineToCategory = lambda name, thumb, category: self.calls.append(("line", name, thumb, category)) or True
        u.AddBlockTypeToStyle = lambda block, kind, style, category, line: self.calls.append(("block", block, kind, style, category, line)) or True
        i.ImportZprj = self.import_zprj
        i.ImportZpac = lambda path, options: self.calls.append(("zpac", vars(options).copy())) or self.create([(0.0, 0.0, 0), (50.0, 0.0, 0), (50.0, 50.0, 0)]) is not None
        i.ImportFile = self.import_file
        i.ImportAlembic = lambda path, options: self.calls.append(("alembic", vars(options).copy())) or self.avatar_rows.append({"name": "abc", "visible": True, "properties": {}}) or True
        e.ExportZPac = self.export_zpac

    def new_project(self):
        self.calls.append(("new_project",))
        self.patterns, self.seams = [], []
        self.name, self.path = "Untitled", ""

    def import_zprj(self, path, options):
        self.calls.append(("import_zprj", path, vars(options).copy()))
        if not options.bAppend:
            return self.open(path, options)
        if "noop" in self.ignore:
            return True
        with zipfile.ZipFile(path) as archive:
            data = json.loads(archive.read("project.json"))
        self.patterns.extend(data["patterns"])
        return True

    def export_zpac(self, path):
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("garment.json", json.dumps({"patterns": len(self.patterns)}))
        return path

    MARKER = b"\n#APIMETA:"

    def get_file_api_metadata(self, path):
        target = Path(path)
        if not target.is_file():
            return ""
        data = target.read_bytes()
        return data.rsplit(self.MARKER, 1)[1].decode() if self.MARKER in data else ""

    def set_file_api_metadata(self, path, text):
        self.calls.append(("set_api_metadata", path, text))
        if "api_false" in self.ignore or not Path(path).is_file():
            return False
        try:
            data = json.loads(text)
        except ValueError:
            return False
        if not isinstance(data, dict):
            return False
        if "api_noop" not in self.ignore:
            raw = Path(path).read_bytes().split(self.MARKER, 1)[0]
            Path(path).write_bytes(raw + self.MARKER + json.dumps(data).encode())
        return True

    def import_file(self, path, options):
        """Documented overload: obj/fbx/gltf by ImportObjectType (0 avatar, 1 trim)."""
        self.calls.append(("import_file", path, vars(options).copy()))
        if Path(path).suffix.lower() not in (".obj", ".fbx", ".gltf"):
            return False
        if "noop" not in self.ignore and options.ImportObjectType == 0:
            row = {"name": Path(path).stem, "visible": True, "properties": {}}
            self.avatar_rows = self.avatar_rows + [row] if options.bAdd else [row]
        return True

    def add_swatch(self, names, colors, metadata, swatch):
        """Documented: all maps keyed by PLM ID; returns the added .aco file name ("" on failure)."""
        self.calls.append(("add_swatch", dict(names), {k: (v.R, v.G, v.B) for k, v in colors.items()}, dict(metadata), swatch))
        if not names or set(names) != set(colors) or not set(metadata) <= set(names):
            return ""
        self.tabs.append(swatch)
        return swatch + ".aco"

    def delete_tab(self, tab, case_insensitive=True):
        self.calls.append(("delete_tab", tab, case_insensitive))
        self.tabs = [name for name in self.tabs if (name.lower() != tab.lower() if case_insensitive else name != tab)]
        return True


class ProjectCase(construction.ConstructionCase):
    def setUp(self):
        super().setUp()
        self.fake = ProjectNative()

    def fails(self, command, code=None, status="failed"):
        response = self.dispatch(command)
        self.assertEqual(response["status"], status, response.get("error"))
        if code:
            self.assertEqual(response["error"]["code"], code, response["error"])
        return response


class ProjectInspectTests(ProjectCase):
    def test_info_validate_metadata_and_libraries(self):
        info = self.ok({"kind": "project.inspect", "action": "info"})["result"]
        self.assertEqual((info["active_workspace_file_name"], info["unsaved_changes"]), ("jacket.zprj", True))
        (self.root / "fabric.zfab").write_bytes(b"zfab")
        report = self.ok({"kind": "project.inspect", "action": "validate_file", "path": "fabric.zfab"})
        self.assertEqual((report["result"]["is_valid"], report["result"]["file_type"], report["verification"]["level"]), (True, "CLO Fabric", "verified"))
        (self.root / "fake.zprj").write_bytes(b"not a clo file")
        self.assertIs(self.ok({"kind": "project.inspect", "action": "validate_file", "path": "fake.zprj"})["result"]["is_valid"], False)
        metadata = self.ok({"kind": "project.inspect", "action": "metadata"})["result"]
        self.assertEqual(metadata["garment_metadata"], {"Season": "SS27"})
        fabric = self.ok({"kind": "project.inspect", "action": "file_metadata", "path": "fabric.zfab"})["result"]
        self.assertEqual((fabric["api_metadata"], fabric["native_call"]), ({"vendor": "mill"}, "fabric_api.GetAPIMetaDataFromFile"))
        # utility_api.GetAPIMetaData(filePath) reads the metadata stored in a CLO file.
        (self.root / "style.zprj").write_bytes(b"PK" + ProjectNative.MARKER + json.dumps({"plm": "42"}).encode())
        project = self.ok({"kind": "project.inspect", "action": "file_metadata", "path": "style.zprj"})["result"]
        self.assertEqual((project["api_metadata"], project["native_call"]), ({"plm": "42"}, "utility_api.GetAPIMetaData"))
        self.assertEqual(self.ok({"kind": "project.inspect", "action": "libraries"})["result"]["color_swatch_tabs"], ["Default"])

    def test_rejections(self):
        (self.root / "doc.txt").write_text("x")
        for command, code in (({"kind": "project.inspect", "action": "info", "path": "doc.txt"}, "invalid_arguments"),
                              ({"kind": "project.inspect", "action": "validate_file"}, "invalid_arguments"),
                              ({"kind": "project.inspect", "action": "validate_file", "path": "doc.txt"}, "invalid_path"),
                              ({"kind": "project.inspect", "action": "validate_file", "path": "missing.zprj"}, "file_not_found"),
                              ({"kind": "project.inspect", "action": "metadata", "api_keys": ["plm"]}, "invalid_arguments")):
            self.fails(command, code)


class ProjectManageTests(ProjectCase):
    def test_new_project_saves_recovery_and_refuses_when_still_dirty(self):
        self.two_patterns()
        response = self.ok({"kind": "project.manage", "action": "new", "recovery_path": "artifacts/r-new.zprj"})
        self.assertEqual(response["verification"]["level"], "verified")
        self.assertEqual(self.fake.patterns, [])
        self.assertTrue((self.root / "artifacts/r-new.zprj").is_file())
        self.ok(self.polygon())
        self.fake.modules["export_api"].ExportZPrj = self.fake.save  # save no longer clears the dirty flag
        self.fake.dirty = True
        refused = self.fails({"kind": "project.manage", "action": "new", "recovery_path": "artifacts/r-new2.zprj"}, "verification_failed", "partial")
        self.assertFalse(refused["result"]["new_project_called"])
        self.assertEqual(len(self.calls("new_project")), 1)
        self.assertEqual(len(self.fake.patterns), 1)

    def test_merge_imports_zprj_zpac_file_alembic(self):
        self.ok(self.polygon())
        self.ok({"kind": "checkpoint.create", "path": "artifacts/piece.zprj"})
        merged = self.ok({"kind": "project.manage", "action": "import_zprj", "path": "artifacts/piece.zprj", "recovery_path": "artifacts/r1.zprj"})
        options = self.calls("import_zprj")[0][2]
        self.assertTrue(options["bAppend"] and options["bLoadGarment"])
        self.assertFalse(options["bLoadAvatar"] or options["bLoadSceneAndProps"] or options["bLoadRenderProperties"])
        self.assertEqual((merged["result"]["counts_before"]["pattern_count"], merged["result"]["counts_after"]["pattern_count"]), (1, 2))
        moved = self.ok({"kind": "project.manage", "action": "import_zprj", "path": "artifacts/piece.zprj", "recovery_path": "artifacts/r1b.zprj",
                         "load_scene_and_props": True, "translation_native": {"x": 300}})
        options = self.calls("import_zprj")[1][2]
        self.assertEqual((options["translationValueX"], options["bLoadSceneAndProps"]), (300.0, True))
        self.assertIn("unreadable", moved["result"]["translation"]["native_unit_field"])
        import zipfile
        with zipfile.ZipFile(self.root / "pack.zpac", "w") as archive:
            archive.writestr("clofiles.json", "{}"); archive.writestr("garment.pac", b"pac")
        self.ok({"kind": "project.manage", "action": "import_zpac", "path": "pack.zpac", "recovery_path": "artifacts/r2.zprj"})
        self.assertTrue(self.calls("zpac")[0][1]["bAdd"])
        (self.root / "cloth.abc").write_bytes(b"Ogawa")
        alembic = self.ok({"kind": "project.manage", "action": "import_alembic", "path": "cloth.abc", "recovery_path": "artifacts/r4.zprj",
                           "unit": "cm", "scale": 10, "align_to_ground": True})
        self.assertEqual(self.calls("alembic")[0][1]["aUnit"], 1)
        self.assertEqual(alembic["result"]["options_applied"]["aScale"], 10.0)
        # Live MD 2026.1.219: fitting arrangement points to a non A/T-pose avatar opened a blocking message box.
        self.assertIs(self.calls("alembic")[0][1]["boolAddArrangementPoints"], False)
        self.assertIs(self.calls("alembic")[0][1]["boolAutoCreateFittingSuit"], False)
        self.fails({"kind": "project.manage", "action": "import_zprj", "path": "artifacts/piece.zprj"}, "invalid_arguments")
        self.fails({"kind": "project.manage", "action": "import_zprj", "path": "artifacts/piece.zprj", "recovery_path": "artifacts/piece.zprj"}, "invalid_arguments")

    def test_import_file_is_the_documented_obj_fbx_gltf_by_object_type_overload(self):
        """ImportFile(filePath, ImportExportOption): 'Load File(obj, fbx, gltf) by obj type', 0 avatar / 1 trim."""
        self.ok(self.polygon())
        (self.root / "mesh.obj").write_text("v 0 0 0\n")
        avatars = len(self.fake.avatar_rows)
        avatar = self.ok({"kind": "project.manage", "action": "import_file", "path": "mesh.obj", "recovery_path": "artifacts/r3.zprj", "object_type": "avatar"})
        self.assertEqual(self.calls("import_file")[0][2]["ImportObjectType"], 0)
        self.assertTrue(self.calls("import_file")[0][2]["bAdd"])
        self.assertEqual(avatar["result"]["counts_after"]["avatar_count"], avatars + 1)
        self.assertIn("avatar_count_increment", avatar["verification"]["checks"])
        (self.root / "button.gltf").write_text("{}")
        trim = self.ok({"kind": "project.manage", "action": "import_file", "path": "button.gltf", "recovery_path": "artifacts/r4b.zprj", "object_type": "trim"})
        self.assertEqual(self.calls("import_file")[1][2]["ImportObjectType"], 1)
        self.assertEqual(trim["result"]["counts_after"]["avatar_count"], avatars + 1)
        self.fake.ignore.add("noop")
        self.fails({"kind": "project.manage", "action": "import_file", "path": "mesh.obj", "recovery_path": "artifacts/r5.zprj", "object_type": "avatar"},
                   "verification_failed", "partial")
        self.fails({"kind": "project.manage", "action": "import_file", "path": "mesh.obj", "recovery_path": "artifacts/r6.zprj"}, "invalid_arguments")
        (self.root / "piece.zpac").write_bytes(b"PK")
        self.fails({"kind": "project.manage", "action": "import_file", "path": "piece.zpac", "recovery_path": "artifacts/r7.zprj", "object_type": "trim"}, "invalid_path")
        self.fake.modules["import_api"].ImportFile = lambda path, options: False
        self.fails({"kind": "project.manage", "action": "import_file", "path": "mesh.obj", "recovery_path": "artifacts/r8.zprj", "object_type": "trim"},
                   "verification_failed", "partial")
    def test_modular_block_packages_are_refused_before_the_native_call(self):
        """Live MD 2026.1.219: a renamed Modular .zmdr opened a blocking 'pattern data is corrupted' dialog."""
        import zipfile
        self.ok(self.polygon())
        with zipfile.ZipFile(self.root / "block.zpac", "w") as archive:
            archive.writestr("Jacket_Basic.pac", b"block")
        response = self.dispatch({"kind": "project.manage", "action": "import_zpac", "path": "block.zpac", "recovery_path": "artifacts/blk.zprj"})
        self.assertEqual(response["status"], "failed"); self.assertIn("clofiles.json", response["error"]["message"])
        (self.root / "junk.zpac").write_bytes(b"not a zip")
        self.assertEqual(self.dispatch({"kind": "project.manage", "action": "import_zpac", "path": "junk.zpac", "recovery_path": "artifacts/j.zprj"})["status"], "failed")
        self.assertFalse(self.calls("zpac")); self.assertFalse(self.calls("import_file"))

    def test_packages_with_pose_data_are_refused_when_the_scene_has_an_avatar(self):
        """Live MD 2026.1.219: such a merge opened the blocking 'Open - Pose & Size' dialog."""
        import io
        import zipfile
        self.ok(self.polygon())
        nested = io.BytesIO()
        with zipfile.ZipFile(nested, "w") as inner:
            inner.writestr("clofiles.json", "{}"); inner.writestr("garment.pac", b"pac"); inner.writestr("garment.pos", b"pose")
        (self.root / "artifacts").mkdir(exist_ok=True)
        with zipfile.ZipFile(self.root / "artifacts" / "posed.zprj", "w") as archive:
            archive.writestr("posed.xml", "<x/>"); archive.writestr("posed_0.avt", b"avatar"); archive.writestr("posed.zpac", nested.getvalue())
        (self.root / "posed.zpac").write_bytes(nested.getvalue())
        self.fake.modules["export_api"].GetAvatarCount = lambda: 1
        response = self.dispatch({"kind": "project.manage", "action": "import_zprj", "path": "artifacts/posed.zprj", "recovery_path": "artifacts/pose.zprj"})
        self.assertEqual(response["status"], "failed"); self.assertEqual(response["error"]["code"], "dialog_guard")
        # import_file never takes ZPRJ (the documented options overload is OBJ/FBX/glTF only).
        response = self.dispatch({"kind": "project.manage", "action": "import_file", "path": "artifacts/posed.zprj", "recovery_path": "artifacts/pose-f.zprj", "object_type": "trim"})
        self.assertEqual(response["error"]["code"], "invalid_path")
        self.assertFalse(self.calls("import_zprj")); self.assertFalse(self.calls("import_file"))
        # A ZPAC with only pose data imported without dialog live: no guard.
        self.ok({"kind": "project.manage", "action": "import_zpac", "path": "posed.zpac", "recovery_path": "artifacts/pose-ok.zprj"})

    def test_exports_and_metadata(self):
        self.ok(self.polygon())
        exported = self.ok({"kind": "project.manage", "action": "export_zpac", "path": "artifacts/out/g.zpac"})
        self.assertEqual(exported["verification"]["level"], "verified")
        self.assertTrue(exported["result"]["zip_archive"])
        self.ok({"kind": "checkpoint.create", "path": "artifacts/src.zprj"})
        thumb = self.ok({"kind": "project.manage", "action": "save_thumbnail", "source_path": "artifacts/src.zprj", "path": "artifacts/thumb.png"})
        self.assertEqual(thumb["result"]["artifact"]["width"], 256)
        self.fails({"kind": "project.manage", "action": "export_zpac", "path": "g.zpac"}, "unsafe_path")
        self.fails({"kind": "project.manage", "action": "save_thumbnail", "source_path": "artifacts/src.zprj", "path": "artifacts/thumb.jpg"}, "invalid_path")
        self.fake.modules["export_api"].ExportZPac = lambda path: self.fake.export_zpac(path) and ""
        self.fails({"kind": "project.manage", "action": "export_zpac", "path": "artifacts/out/empty.zpac"}, "verification_failed", "partial")
        self.assertFalse((self.root / "artifacts/out/empty.zpac").exists())
        meta = self.ok({"kind": "project.manage", "action": "set_metadata", "metadata": {"Style": "J-01"}})
        self.assertEqual(meta["verification"]["level"], "verified")
        self.assertEqual(meta["result"]["keys_removed_by_overwrite"], ["Season"])
        self.assertEqual(self.ok({"kind": "project.manage", "action": "change_metadata", "key": "Style", "value": "J-02"})["verification"]["level"], "verified")
        self.fake.ignore.add("metadata")
        self.fails({"kind": "project.manage", "action": "set_metadata", "metadata": {"Style": "X"}}, "verification_failed", "partial")
        self.fails({"kind": "project.manage", "action": "set_metadata", "metadata": {"Style": 5}}, "invalid_arguments")
        self.fails({"kind": "project.manage", "action": "set_metadata", "metadata": {}}, "invalid_arguments")
        self.fails({"kind": "project.manage", "action": "change_metadata", "key": "a", "value": "b", "overwrite": True}, "invalid_arguments")

    def test_file_api_metadata_targets_a_clo_file(self):
        """SetAPIMetaData(filePath, jsonStr): the old (key, value) call returned False live; metadata lives in a file."""
        self.ok(self.polygon())
        self.ok({"kind": "checkpoint.create", "path": "artifacts/style.zprj"})
        target = self.root / "artifacts/style.zprj"
        written = self.ok({"kind": "project.manage", "action": "set_file_api_metadata", "path": "artifacts/style.zprj",
                           "api_metadata": {"plm_style_id": "ST-1001", "season": "AW27"}})
        self.assertEqual(written["verification"]["level"], "verified")
        self.assertTrue(written["result"]["original_replaced"] and written["result"]["file_changed"])
        path, text = self.calls("set_api_metadata")[0][1:]
        self.assertNotEqual(path, str(target))  # MD writes into a staged copy first
        self.assertEqual(json.loads(text), {"plm_style_id": "ST-1001", "season": "AW27"})
        self.assertEqual(json.loads(self.fake.get_file_api_metadata(str(target))), {"plm_style_id": "ST-1001", "season": "AW27"})
        read = self.ok({"kind": "project.inspect", "action": "file_metadata", "path": "artifacts/style.zprj"})["result"]
        self.assertEqual(read["api_metadata"]["plm_style_id"], "ST-1001")
        sha = written["result"]["artifact"]["sha256"]
        self.fake.ignore.add("api_noop")
        self.fails({"kind": "project.manage", "action": "set_file_api_metadata", "path": "artifacts/style.zprj", "api_metadata": {"season": "SS28"}},
                   "verification_failed", "partial")
        self.fake.ignore = {"api_false"}
        self.fails({"kind": "project.manage", "action": "set_file_api_metadata", "path": "artifacts/style.zprj", "api_metadata": {"season": "SS28"}},
                   "verification_failed", "partial")
        self.assertEqual(bridge.file_sha256(target), sha)  # failed writes never replace the original
        (self.root / "outside.zprj").write_bytes(b"PK")
        for command, code in (({"path": "outside.zprj", "api_metadata": {"a": "b"}}, "unsafe_path"),
                              ({"path": "artifacts/missing.zprj", "api_metadata": {"a": "b"}}, "file_not_found"),
                              ({"path": "artifacts/style.zprj", "api_metadata": {}}, "invalid_arguments"),
                              ({"path": "artifacts/style.zprj", "api_metadata": {"a": 1}}, "invalid_arguments")):
            self.fails({"kind": "project.manage", "action": "set_file_api_metadata", **command}, code)
        self.fails({"kind": "project.manage", "action": "set_api_metadata", "key": "plm", "value": "7"}, "invalid_arguments")


class LibraryTests(ProjectCase):
    def test_swatch_tabs_verified_and_exact_delete(self):
        added = self.ok({"kind": "library.manage", "action": "add_swatch", "tab_name": "Brand", "colors": [
            {"name": "Navy", "r": 10, "g": 20, "b": 80, "plm_id": "PLM-19-4024", "api_metadata": {"pantone": "19-4024"}},
            {"name": "Sand", "r": 200, "g": 180, "b": 140}]})
        self.assertEqual(added["verification"]["level"], "verified")
        self.assertEqual(added["result"]["swatch_file"], "Brand.aco")
        names, colors, metadata, swatch = self.calls("add_swatch")[0][1:]
        sand = added["result"]["plm_ids"][1]["plm_id"]
        self.assertEqual(names, {"PLM-19-4024": "Navy", sand: "Sand"})  # every map keyed by PLM ID
        self.assertEqual(colors, {"PLM-19-4024": (10, 20, 80), sand: (200, 180, 140)})
        self.assertEqual((json.loads(metadata["PLM-19-4024"]), swatch), ({"pantone": "19-4024"}, "Brand"))
        self.assertEqual(sand, "MCP-" + hashlib.sha256("Brand\x00Sand".encode()).hexdigest()[:12].upper())  # stable generated ID
        self.fails({"kind": "library.manage", "action": "add_swatch", "tab_name": "Brand", "colors": [{"name": "A", "r": 1, "g": 1, "b": 1}]}, "precondition_failed")
        for tab, colors in (("a/b", [{"name": "A", "r": 1, "g": 1, "b": 1}]),
                            ("Dup", [{"name": "A", "r": 1, "g": 1, "b": 1}, {"name": "A", "r": 2, "g": 2, "b": 2}]),
                            ("Dup", [{"name": "A", "r": 1, "g": 1, "b": 1, "plm_id": "X"}, {"name": "B", "r": 2, "g": 2, "b": 2, "plm_id": "X"}])):
            self.fails({"kind": "library.manage", "action": "add_swatch", "tab_name": tab, "colors": colors}, "invalid_arguments")
        renamed = self.ok({"kind": "library.manage", "action": "rename_tab", "tab_name": "Brand", "new_name": "Brand 2027"})
        self.assertEqual(renamed["result"]["tabs_after"], ["Default", "Brand 2027"])
        self.fake.tabs.append("default")
        self.ok({"kind": "library.manage", "action": "delete_tab", "tab_name": "Default"})
        self.assertEqual(self.calls("delete_tab")[0][1:], ("Default", False))
        self.assertIn("default", self.fake.tabs)
        self.fails({"kind": "library.manage", "action": "delete_tab", "tab_name": "Nope"}, "object_not_found")
        self.fails({"kind": "library.manage", "action": "rename_tab", "tab_name": "default", "new_name": "Brand 2027"}, "precondition_failed")
        self.fails({"kind": "library.manage", "action": "add_swatch", "tab_name": "X", "colors": [{"name": "A", "r": 1, "g": 1, "b": 1}], "color_info": {"A": "x"}}, "invalid_arguments")
        self.assertEqual(self.ok({"kind": "library.manage", "action": "delete_item", "tab_name": "default", "item_index": 0})["verification"]["level"], "observed")
        (self.root / "brand.ase").write_bytes(b"ASEF")
        files = self.ok({"kind": "library.manage", "action": "add_swatch_files", "tab_name": "Imported", "paths": ["brand.ase"]})
        self.assertEqual(files["verification"]["level"], "verified")
        loaded = self.ok({"kind": "library.manage", "action": "load_swatch_files", "tab_name": "Loaded", "paths": ["brand.ase"]})
        self.assertEqual(loaded["verification"]["level"], "observed")
        self.fake.modules["utility_api"].AddColorSwatch = lambda names, colors, metadata, swatch: ""
        ghost = self.fails({"kind": "library.manage", "action": "add_swatch", "tab_name": "Ghost", "colors": [{"name": "A", "r": 1, "g": 1, "b": 1}]},
                           "verification_failed", "partial")
        self.assertNotIn("Ghost", ghost["result"]["tabs_after"])

    def test_custom_libraries_and_modular_categories(self):
        created = self.ok({"kind": "library.manage", "action": "create_library"})
        self.assertEqual((created["result"]["library_index"], created["verification"]["level"]), (3, "observed"))
        (self.root / "assets").mkdir()
        self.ok({"kind": "library.manage", "action": "add_folder", "library_index": 3, "folder_path": "assets"})
        self.assertEqual(self.calls("library_folder")[0][2], str((self.root / "assets").resolve()))
        for folder, code in (("missing", "file_not_found"), ("bridge", "unsafe_path"), ("../outside", "unsafe_path")):
            self.fails({"kind": "library.manage", "action": "add_folder", "library_index": 3, "folder_path": folder}, code)
        style = self.ok({"kind": "library.manage", "action": "add_style", "style_name": "Bomber", "category_path": "artifacts/modular/jackets"})
        self.assertEqual(style["result"]["files_added"], ["Bomber.zprj"])
        self.assertIn("category_folder_changed", style["verification"]["checks"])
        self.fails({"kind": "library.manage", "action": "add_style", "style_name": "Bomber", "category_path": "assets"}, "unsafe_path")
        self.ok({"kind": "library.manage", "action": "add_block_type", "block_name": "Sleeve", "block_type": 2, "style_name": "Bomber", "category_path": "artifacts/modular/jackets"})
        self.assertEqual(self.calls("block")[0][1:4], ("Sleeve", 2, "Bomber"))
        self.fake.modules["utility_api"].AddLineToCategory = lambda *args: False
        self.fails({"kind": "library.manage", "action": "add_line", "line_name": "Outerwear", "category_path": "artifacts/modular"}, "verification_failed", "partial")
        self.fails({"kind": "library.manage", "action": "delete_library"}, "invalid_arguments")


if __name__ == "__main__":
    unittest.main()
