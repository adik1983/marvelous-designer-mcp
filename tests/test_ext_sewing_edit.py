"""sewing.remove (bridge/ext/sewing_edit.py): seam deletion through a pattern-JSON round trip.

The fake models the live MD 2026.1.219 observations recorded in the extension docstring (the import
keeps named seam groups and button lists, re-creates patterns with default physics); it proves no
host behaviour.
"""
import json
from pathlib import Path
import unittest

import test_detail_commands as detail


class SeamNative(detail.DetailNative):
    def __init__(self):
        super().__init__()
        self.seam_names = []
        self.drop_on_import = None
        p = self.modules["pattern_api"]
        p.GetSeamlinePairGroupName = lambda n: self.seam_names[n]

    def sew_any(self, *args):
        result = super().sew_any(*args)
        self.seam_names.append("Sewing_%d" % (1000 + len(self.seam_names)))
        return result

    def export_json(self, path):
        self.calls.append(("export_json", path))
        document = {"formatVersion": "1.0", "Unit": "mm", "PatternList": [
            {"Name": p["name"], "ButtonHeadList": [{}] * self.buttons.get(i, 0), "ButtonHoleList": [{}] * self.buttonholes.get(i, 0)}
            for i, p in enumerate(self.patterns)],
            "SeamLinePairGroupList": [{"Name": name, "PairList": [{}]} for name in self.seam_names]}
        Path(path).write_text(json.dumps(document))
        return True

    def import_json(self, path):
        self.calls.append(("import_json", path))
        document = json.loads(Path(path).read_text())
        keep = {group["Name"] for group in document["SeamLinePairGroupList"]}
        if self.drop_on_import:
            keep.discard(self.drop_on_import)
        rows = [(seam, name) for seam, name in zip(self.seams, self.seam_names) if name in keep]
        self.seams, self.seam_names = [row[0] for row in rows], [row[1] for row in rows]
        self.buttons = {i: len(p.get("ButtonHeadList") or []) for i, p in enumerate(document["PatternList"])}
        self.buttonholes = {i: len(p.get("ButtonHoleList") or []) for i, p in enumerate(document["PatternList"])}
        names = [p["Name"] for p in document["PatternList"]]
        used = self.fabric_names_in_use()
        self.patterns, self.physics = [], {}
        for name in names:
            self.create([(0.0, 0.0, 0), (100.0, 0.0, 0), (100.0, 100.0, 0)])
            self.patterns[-1]["name"] = name
        self.replace_fabric_list(used)
        return True


class SewingRemoveTests(detail.DetailCase):
    def setUp(self):
        super().setUp()
        self.fake = SeamNative()
        self.ok(self.polygon("Under"))
        self.ok(self.polygon("Over", 300))
        self.ok(self.polygon("Band", 600))
        for a, b in ((0, 1), (1, 2)):
            self.ok({"kind": "sewing.create", "pattern_a": a, "line_a": 1, "pattern_b": b, "line_b": 3, "direction_a": True, "direction_b": False})

    def remove(self, **args):
        return self.dispatch({"kind": "sewing.remove", "recovery_path": str(self.root / "artifacts/seam/recovery.zprj"), **args})

    def test_removes_seam_between_patterns_and_keeps_the_rest(self):
        self.fake.physics[0] = dict(self.fake.phys(0), layer=2)
        self.fake.patterns[1]["pd"] = 5.0
        response = self.remove(between_patterns=[0, 1])
        self.assertEqual(response["status"], "succeeded", response.get("error"))
        result = response["result"]
        self.assertEqual(result["removed_groups"], [{"index": 0, "name": "Sewing_1000"}])
        self.assertEqual((result["seam_group_count_before"], result["seam_group_count_after"]), (2, 1))
        self.assertEqual(self.fake.seam_names, ["Sewing_1001"])
        self.assertEqual(result["buttons"], {"heads": 0, "holes": 0})
        self.assertEqual(self.fake.phys(0)["layer"], 2)
        self.assertEqual(self.fake.patterns[1]["pd"], 5.0)
        self.assertEqual({(row["index"], row["field"]) for row in result["physics_restored"]}, {(0, "layer"), (1, "particle_distance_mm")})
        self.assertEqual(response["verification"]["level"], "verified")
        self.assertTrue((self.root / "artifacts/seam/recovery.zprj").is_file())
        edited = json.loads(Path(result["edited_json"]["path"]).read_text())
        self.assertEqual([group["Name"] for group in edited["SeamLinePairGroupList"]], ["Sewing_1001"])

    def test_removes_by_group_index(self):
        response = self.remove(group_indices=[1])
        self.assertEqual(response["status"], "succeeded", response.get("error"))
        self.assertEqual(self.fake.seam_names, ["Sewing_1000"])

    def test_rejects_ambiguous_or_missing_selection(self):
        for args, code in (({}, "invalid_arguments"), ({"group_indices": [0], "between_patterns": [0, 1]}, "invalid_arguments"),
                           ({"group_indices": [5]}, "object_not_found"), ({"between_patterns": [0, 2]}, "object_not_found"),
                           ({"between_patterns": [1, 1]}, "invalid_arguments")):
            response = self.remove(**args)
            self.assertEqual(response["status"], "failed", args)
            self.assertEqual(response["error"]["code"], code, args)
        self.assertFalse(self.calls("import_json"))

    def test_documents_with_buttons_are_refused(self):
        self.fake.buttons, self.fake.buttonholes = {0: 3}, {1: 3}
        response = self.remove(between_patterns=[0, 1])
        self.assertEqual(response["error"]["code"], "precondition_failed")
        self.assertIn("buttons", response["error"]["details"])
        self.assertFalse(self.calls("import_json"))

    def test_duplicate_seam_names_are_refused(self):
        self.fake.seam_names[1] = self.fake.seam_names[0]
        response = self.remove(group_indices=[0])
        self.assertEqual(response["error"]["code"], "precondition_failed")
        self.assertFalse(self.calls("import_json"))

    def test_import_that_loses_another_seam_fails_with_recovery(self):
        self.fake.drop_on_import = "Sewing_1001"
        response = self.remove(group_indices=[0])
        self.assertEqual(response["error"]["code"], "verification_failed")
        self.assertIn("recovery", response["error"]["details"])

    def test_existing_edited_json_is_not_overwritten(self):
        target = self.root / "artifacts/seam/recovery.seams-removed.json"
        target.parent.mkdir(parents=True)
        target.write_text("{}")
        response = self.remove(group_indices=[0])
        self.assertEqual(response["error"]["code"], "file_exists")
        self.assertEqual(target.read_text(), "{}")


if __name__ == "__main__":
    unittest.main()
