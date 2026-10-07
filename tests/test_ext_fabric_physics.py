"""Fabric physics extension (bridge/ext/fabric_physics.py): fabric.physics.get and fabric.physics set/create.

The fake models the behaviour observed live on MD 2026.1.219 (2026-10-07): ExportFabric writes
JSON (and would open a blocking dialog for CLO-SET fabrics, here an assertion), ExportZFab writes the .fab record with or
without a CLO-SET id, AddFabric loads .jfab/.zfab and names the fabric after the file stem, ReplaceFabric accepts only
.zfab, and MD derives fHK itself on load. It proves the adapter's call order and checks, not MD behaviour.
"""
import copy
import json
import math
from pathlib import Path
import unittest
import zipfile

import test_ext_materials as materials

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = json.loads((ROOT / "bridge/templates/default-fabric.jfab").read_text(encoding="utf-8"))
CLOSET = "1c84fdda16954331a5000b1a1a1eab68"


def document(name, density=0.0003):
    fabric = copy.deepcopy(TEMPLATE)
    fabric["qsName"] = name
    fabric["mapPhysical"]["fDensity"] = density
    return fabric


class PhysicsNative(materials.MaterialsNative):
    def __init__(self, workdir):
        super().__init__(workdir)
        self.docs = [document("FABRIC 1"), document("V2_Woven_Poplin_1", 0.000115)]
        self.protected = [False, True]
        self.fabrics = ["FABRIC 1", "V2_Woven_Poplin_1"]
        self.json_exports = []
        self.replace_jfab = False
        f = self.modules["fabric_api"]
        f.GetFabricCount = lambda current=True: len(self.fabrics)
        f.GetFabricName = lambda i: self.fabrics[i]
        f.SetFabricName = lambda i, name: self.fabrics.__setitem__(i, name)
        f.GetFabricInformation = lambda i: {"Owner": "CLO" if self.protected[i] else "None", "SupplierName": "CLO" if self.protected[i] else "None",
                                            "Weight": "%g g/m2" % round(self.docs[i]["mapPhysical"]["fDensity"] * 1e6)}
        f.ExportFabric = self.export_fabric
        f.ExportZFab = self.export_zfab
        f.AddFabric = self.add_fabric
        f.ReplaceFabric = self.replace_fabric
        f.DeleteFabric = self.delete
        f.CombineZfab = self.combine

    def export_fabric(self, path, i):
        if self.protected[i]:
            raise AssertionError("MD opens a blocking 'can't be exported to Json Fabric' dialog here")
        self.json_exports.append(i)
        Path(path).write_text(json.dumps(self.docs[i]), encoding="utf-8")
        return path

    def export_zfab(self, path, i):
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("fabric.fab", b"qsClosetId" + (CLOSET.encode() if self.protected[i] else b"") + b"qsAPIMetaData{}")
            archive.writestr("doc.json", json.dumps({"doc": self.docs[i], "protected": self.protected[i]}))
        return path

    def load(self, path):
        path = Path(path)
        if path.suffix == ".jfab":
            payload = {"doc": json.loads(path.read_text(encoding="utf-8")), "protected": False}
        else:
            with zipfile.ZipFile(path) as archive:
                payload = json.loads(archive.read("doc.json"))
        doc = payload["doc"]
        doc["mapPhysical"]["fHK"] = 5000.0  # live: MD derives fHK on load
        return doc, payload["protected"]

    def add_fabric(self, path):
        doc, protected = self.load(path)
        self.docs.append(doc)
        self.protected.append(protected)
        self.fabrics.append(Path(path).stem)
        self.calls.append(("add", Path(path).suffix))
        return len(self.fabrics) - 1

    def replace_fabric(self, i, path):
        self.calls.append(("replace", i, Path(path).suffix))
        if Path(path).suffix != ".zfab" and not self.replace_jfab:
            return False
        self.docs[i], self.protected[i] = self.load(path)
        self.fabrics[i] = Path(path).stem
        return True

    def delete(self, i):
        self.calls.append(("delete", i))
        for items in (self.docs, self.protected, self.fabrics):
            items.pop(i)
        return True

    def combine(self, path, physical, image):
        with zipfile.ZipFile(physical) as archive:
            doc = json.loads(archive.read("doc.json"))["doc"]
        doc["look"] = "from-image"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("fabric.fab", b"qsClosetIdqsAPIMetaData{}")
            archive.writestr("doc.json", json.dumps({"doc": doc, "protected": False}))
        self.calls.append(("combine",))


class FabricPhysicsTests(materials.MaterialsCase):
    def setUp(self):
        super().setUp()
        self.fake = PhysicsNative(self.root / "native-out")

    def test_get_reads_named_raw_and_render_values(self):
        result = self.ok({"kind": "fabric.physics.get", "fabric_index": 0})["result"]
        self.assertAlmostEqual(result["physical"]["weight_gsm"], 300.0)
        self.assertEqual(result["physical"]["stretch_weft"], TEMPLATE["mapPhysical"]["fSuK"])
        self.assertIn("fBuK_v2", result["raw_physical"])
        self.assertIn("fFurLength", result["render"])
        self.assertFalse(result["protection"]["protected"])

    def test_protected_fabric_is_refused_before_any_json_export(self):
        for command in ({"kind": "fabric.physics.get", "fabric_index": 1},
                        {"kind": "fabric.physics", "action": "set", "fabric_index": 1, "physical": {"weight_gsm": 200}}):
            response = self.failed(command, "protected_fabric")
            self.assertEqual(response["error"]["details"]["closet_id"], "present")
        self.assertEqual(self.fake.json_exports, [])

    def test_set_replaces_in_place_keeps_name_and_twins_proportional(self):
        bending, twin = TEMPLATE["mapPhysical"]["fBuK"], TEMPLATE["mapPhysical"]["fBuK_v2"]
        result = self.ok({"kind": "fabric.physics", "action": "set", "fabric_index": 0, "expected_name": "FABRIC 1",
                          "physical": {"bending_weft": bending * 4, "weight_gsm": 420}, "render": {"fFurLength": 3.5},
                          "width_mm": 1400, "shrinkage_weft_pct": 1.5})["result"]
        self.assertEqual(self.fake.fabrics, ["FABRIC 1", "V2_Woven_Poplin_1"])  # temporary fabric removed, name kept
        physical = self.fake.docs[0]["mapPhysical"]
        self.assertEqual(physical["fBuK"], bending * 4)
        self.assertTrue(math.isclose(physical["fBuK_v2"], twin * 4))
        self.assertTrue(math.isclose(physical["fDensity"], 420e-6))
        self.assertEqual(self.fake.docs[0]["fWidth"], 1400.0)
        self.assertEqual(self.fake.docs[0]["mapMaterial2D"]["listFaceMaterial"][0]["fFurLength"], 3.5)
        for colorway in self.fake.docs[0]["mapColorwayInfo"]["listColorwayInfo"]:
            self.assertEqual(colorway["listFaceMaterial"][0]["fFurLength"], 3.5)
        self.assertTrue(all(check["status"] == "matched" for check in result["checks"].values()))
        self.assertIn(("replace", 0, ".zfab"), self.fake.calls)

    def test_value_md_recomputes_on_load_is_reported_as_partial(self):
        response = self.dispatch({"kind": "fabric.physics", "action": "set", "fabric_index": 0, "raw_physical": {"fHK": 6000}})
        self.assertEqual(response["status"], "partial")
        self.assertEqual(response["error"]["details"]["mismatched"]["mapPhysical.fHK"]["actual"], 5000.0)

    def test_rejected_replacement_leaves_target_and_removes_temporary_fabric(self):
        self.fake.modules["fabric_api"].ReplaceFabric = lambda i, path: False
        before = copy.deepcopy(self.fake.docs[0])
        response = self.dispatch({"kind": "fabric.physics", "action": "set", "fabric_index": 0, "physical": {"weight_gsm": 200}})
        self.assertEqual(response["error"]["code"], "verification_failed")
        self.assertEqual(len(self.fake.fabrics), 2)
        self.assertEqual(self.fake.docs[0], before)

    def test_invalid_values_are_refused_before_any_mutation(self):
        for values, code in (({"raw_physical": {"fNope": 1}}, "invalid_arguments"),
                             ({"raw_physical": {"bEband": 3}}, "invalid_arguments"),
                             ({"render": {"fFurLength": "long"}}, "invalid_arguments"),
                             ({"render": {"iFurType": 2.5}}, "invalid_arguments"),
                             ({}, "invalid_arguments"),
                             ({"name": "x", "physical": {"weight_gsm": 100}}, "invalid_arguments")):
            self.failed({"kind": "fabric.physics", "action": "set", "fabric_index": 0, **values}, code)
        self.failed({"kind": "fabric.physics", "action": "create", "physical": {"weight_gsm": 100}}, "invalid_arguments")
        self.assertEqual(len(self.fake.fabrics), 2)
        self.assertFalse(any(call[0] in ("add", "replace") for call in self.fake.calls))

    def test_create_from_template_and_with_protected_look(self):
        plain = self.ok({"kind": "fabric.physics", "action": "create", "name": "Denim", "physical": {"weight_gsm": 420, "bending_warp": 3200}})
        self.assertEqual(plain["result"]["fabric_index"], 2)
        self.assertEqual(self.fake.fabrics[2], "Denim")
        self.assertEqual(plain["verification"]["level"], "verified")
        combined = self.ok({"kind": "fabric.physics", "action": "create", "name": "Poplin Stiff", "look_from_fabric_index": 1,
                            "physical": {"weight_gsm": 250}})["result"]
        self.assertEqual(combined["fabric_index"], 3)
        self.assertEqual(self.fake.docs[3]["look"], "from-image")
        self.assertTrue(math.isclose(self.fake.docs[3]["mapPhysical"]["fDensity"], 250e-6))
        self.assertEqual(self.fake.fabrics, ["FABRIC 1", "V2_Woven_Poplin_1", "Denim", "Poplin Stiff"])
        self.failed({"kind": "fabric.physics", "action": "create", "name": "X", "base_fabric_index": 1}, "protected_fabric")
        # An out-of-range look source is refused before AddFabric (review finding: it used to leave an orphan fabric).
        self.failed({"kind": "fabric.physics", "action": "create", "name": "Y", "look_from_fabric_index": 9}, "object_not_found")
        self.assertEqual(self.fake.fabrics, ["FABRIC 1", "V2_Woven_Poplin_1", "Denim", "Poplin Stiff"])


if __name__ == "__main__":
    unittest.main()
