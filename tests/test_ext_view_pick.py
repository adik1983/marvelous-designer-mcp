"""pattern.pick (bridge/ext/view_pick.py): points and scan over a fake view where pattern 0 covers x 100..200 and
pattern 1 covers x 300..400 (y 0..100). It proves the adapter's bookkeeping, not MD's view coordinates."""
import unittest

import test_construction_commands as construction


class ViewPickTests(construction.ConstructionCase):
    def setUp(self):
        super().setUp()
        self.ok(self.polygon("A"))
        self.ok(self.polygon("B", 300))

        def index_at(x, y):
            if 0 <= y <= 100 and 100 <= x <= 200:
                return 0
            if 0 <= y <= 100 and 300 <= x <= 400:
                return 1
            return -1
        self.fake.modules["pattern_api"].GetPatternIndexFrom3DView = index_at
        self.fake.modules["pattern_api"].GetPatternIndexFrom2DView = lambda x, y: 7  # out of range -> no pattern

    def test_points_and_scan(self):
        picks = self.ok({"kind": "pattern.pick", "view": "3d", "points": [{"x": 150, "y": 50}, {"x": 250, "y": 50}]})["result"]["picks"]
        self.assertEqual([(p["pattern"], p["name"]) for p in picks], [(0, "A"), (None, None)])
        regions = self.ok({"kind": "pattern.pick", "view": "3d", "scan": {"x_from": 0, "x_to": 500, "y_from": 0, "y_to": 100, "step": 50}})["result"]["regions"]
        self.assertEqual([(r["name"], r["bbox"]["x_min"], r["bbox"]["x_max"]) for r in regions], [("A", 100, 200), ("B", 300, 400)])
        self.assertEqual(self.ok({"kind": "pattern.pick", "view": "2d", "points": [{"x": 1, "y": 1}]})["result"]["picks"][0]["pattern"], None)

    def test_requests_are_validated(self):
        for command in ({"kind": "pattern.pick", "view": "3d"},
                        {"kind": "pattern.pick", "view": "3d", "points": [{"x": 1, "y": 1}], "scan": {"x_from": 0, "x_to": 1, "y_from": 0, "y_to": 1}},
                        {"kind": "pattern.pick", "view": "3d", "scan": {"x_from": 0, "x_to": 100000, "y_from": 0, "y_to": 100000, "step": 2}}):
            self.assertEqual(self.dispatch(command)["error"]["code"], "invalid_arguments")


if __name__ == "__main__":
    unittest.main()
