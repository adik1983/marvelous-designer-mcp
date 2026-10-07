"""Host stub guard: bindings that MD 2026.1.219 implements as constant no-op stubs (config/host.json
stubbed_api) never reach MD. Fakes stand in for MD; they do not prove host behaviour."""
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

import test_dispatcher as base
import test_construction_commands as construction
import test_ext_avatar_tools as avatar
import test_ext_pattern_tools as pattern_tools
import test_ext_project as project

bridge = base.bridge
PROFILE = json.loads((base.ROOT / "config/host.json").read_text())


def trap_stubs(fake):
    """Record every call that reaches a stubbed binding of the fake (there must be none)."""
    reached = []
    for module in fake.modules.values():
        for name in bridge.HOST_STUBBED_API:
            if hasattr(module, name):
                setattr(module, name, lambda *args, name=name: reached.append(name))
    return reached


def stub_reason(name):
    return "host_api_stub: " + name + " is a no-op in this MD build"


class ProfileTests(unittest.TestCase):
    def test_stub_list_is_read_from_the_host_profile(self):
        self.assertEqual(bridge.HOST_STUBBED_API, frozenset(PROFILE["stubbed_api"]))
        self.assertEqual(bridge._profile_names({"stubbed_api": "not a list"}, "stubbed_api"), frozenset())
        self.assertEqual(bridge._profile_names({}, "stubbed_api"), frozenset())

    def test_messages_name_the_host_and_the_known_alternative(self):
        prefix = " is not implemented in MD " + bridge.host_label(bridge.HOST) + " (constant no-op)"
        for name, alternative in (("AddButtonToPattern", "button.pairs (place/distribute)"), ("AddButtonHoleToPattern", "button.pairs"),
                                  ("TraceBaselineAsInternalShape", "internal_line.create (points/offset)"),
                                  ("GetPatternBaselinePoints", "pattern.edit to_internal_line"),
                                  ("CutPatternAlongInternalShapes", "no alternative"), ("MergeSewnPatterns", "no alternative"),
                                  ("SetPatternPieceShirringHeight", "pattern.edge.set elastic or fabric shrinkage"),
                                  ("AddGradingSize", "no grading"), ("SetGradingPairedAvatarSizing", "one MD project per size"),
                                  ("GetPatternOutlinePoints", "GetPatternLineInfo")):
            message = bridge.host_stub_message(name)
            self.assertTrue(message.startswith(name + prefix + "; "), message)
            self.assertIn(alternative, message)
        self.assertEqual(bridge.host_stub_message("ActivateAllPatterns"), "ActivateAllPatterns" + prefix)


class CallPathTests(unittest.TestCase):
    setUp = base.DispatcherContractTests.setUp
    tearDown = base.DispatcherContractTests.tearDown

    def dispatcher(self):
        reached = []
        native = {name: SimpleNamespace() for name in bridge.MODULES}
        native["pattern_api"].MergeSewnPatterns = lambda *args: reached.append(args) or True
        native["pattern_api"].GetPatternOutlinePoints = lambda *args: reached.append(args) or []
        native["pattern_api"].GetPatternCount = lambda: 2
        dispatcher = bridge.Dispatcher(self.root, native)
        dispatcher.operation_id = "stub-op"
        return dispatcher, reached

    def test_api_mutate_and_ui_call_refuse_before_trace_journal_and_native_call(self):
        dispatcher, reached = self.dispatcher()
        for call in (dispatcher.api, dispatcher.mutate, dispatcher.ui_call):
            with self.assertRaises(bridge.BridgeError) as raised:
                call("pattern_api", "MergeSewnPatterns", 0, 1)
            self.assertEqual((raised.exception.code, raised.exception.details), ("host_api_stub", {"api": "MergeSewnPatterns"}))
        self.assertEqual(reached, [])
        self.assertFalse(dispatcher.mutated or dispatcher.ui_changed)
        trace = self.root / "runtime/trace/native-calls.log"
        self.assertFalse(trace.exists() and "MergeSewnPatterns" in trace.read_text())
        self.assertEqual(dispatcher.api("pattern_api", "GetPatternCount"), 2)  # unlisted bindings still run

    def test_try_api_reports_the_read_unavailable_instead_of_an_empty_value(self):
        dispatcher, reached = self.dispatcher()
        self.assertEqual(dispatcher.try_api("pattern_api", "GetPatternOutlinePoints", 0), (None, stub_reason("GetPatternOutlinePoints")))
        self.assertEqual(reached, [])

    def test_refusal_after_an_earlier_mutation_is_partial_not_unknown(self):
        fake = base.FakeNative()
        fake.modules["pattern_api"].MergeSewnPatterns = lambda a, b: True
        state = bridge.Dispatcher(self.root, fake.modules).state()
        dispatcher = bridge.Dispatcher(self.root, fake.modules)

        def execute(command):
            dispatcher.mutate("fabric_api", "SetFabricName", 0, "Renamed")
            dispatcher.mutate("pattern_api", "MergeSewnPatterns", 0, 1)
        dispatcher.execute = execute
        command = {"kind": "fabric.set", "index": 0, "name": "Renamed"}
        request = base.DispatcherContractTests.request(self, command, guard=False, document_id=state["document_id"],
                                                       expected_observation=state["observation_id"])
        response = dispatcher.dispatch(request)
        self.assertEqual((response["status"], response["error"]["code"]), ("partial", "host_api_stub"))
        self.assertEqual(response["after"]["mutation_epoch"], 1)


class PatternToolsStubTests(pattern_tools.PatternToolsCase):
    def setUp(self):
        super().setUp()
        self.reached = trap_stubs(self.fake)

    def test_inspect_reports_stubbed_point_reads_as_unavailable(self):
        self.ok(self.polygon("Offset", 300))
        result = self.ok({"kind": "pattern.inspect", "action": "pattern", "pattern_index": 0})["result"]
        self.assertEqual((result["outline_points"], result["internal_shapes"], result["baselines"]), (None, None, None))
        for key, name in (("outline", "GetPatternOutlinePoints"), ("internal_shapes", "GetPatternInternalShapePoints"),
                          ("baselines", "GetPatternBaselinePoints")):
            self.assertEqual(result["read_errors"][key], stub_reason(name))
        self.assertEqual((result["internal_shape_probe"]["available"], result["internal_shape_probe"]["stop"]), (False, "host_api_stub"))
        self.assertEqual(self.reached, [])

    def test_structural_edits_are_refused_before_their_recovery_save(self):
        self.two_patterns()
        self.ok({"kind": "sewing.create", "pattern_a": 0, "line_a": 1, "pattern_b": 1, "line_b": 3})
        saves_before = len(self.calls("save"))
        for command, name in (({"kind": "pattern.edit", "action": "cut", "pattern_index": 0, "shape_index": 0, "recovery_path": "artifacts/r-cut.zprj"},
                               "CutPatternAlongInternalShapes"),
                              ({"kind": "pattern.edit", "action": "merge", "pattern_index": 0, "other_pattern_index": 1, "recovery_path": "artifacts/r-merge.zprj"},
                               "MergeSewnPatterns"),
                              ({"kind": "pattern.edit", "action": "trace_baseline", "pattern_index": 0, "shape_index": 0, "recovery_path": "artifacts/r-trace.zprj"},
                               "TraceBaselineAsInternalShape")):
            response = self.fails(command, "host_api_stub")
            self.assertEqual(response["error"]["details"], {"api": name})
            self.assertIn("(constant no-op)", response["error"]["message"])
            self.assertFalse((self.root / command["recovery_path"]).exists())
        self.assertEqual(len(self.calls("save")), saves_before)
        self.assertEqual(self.reached, [])

    def test_activate_all_is_refused_as_failed(self):
        self.two_patterns()
        response = self.fails({"kind": "pattern.props", "action": "activate_all", "activate": True}, "host_api_stub")
        self.assertNotIn("after", response)  # nothing native ran, so no after-state was read
        self.assertEqual(self.reached, [])

    def test_base_shape_reports_the_baseline_list_as_unreadable(self):
        self.ok(self.polygon())
        response = self.ok({"kind": "pattern.edit", "action": "create_base_shape", "pattern_index": 0,
                            "points": [{"x": 10, "y": 10}, {"x": 90, "y": 150}]})
        result = response["result"]
        self.assertEqual((result["baseline_count_before"], result["baseline_count_after"], result["new_baselines"]), (None, None, None))
        self.assertFalse(result["baseline_probe"]["available"])
        self.assertEqual(response["verification"]["level"], "observed")
        self.assertIn(stub_reason("GetPatternBaselinePoints"), response["verification"]["unverified"][0])
        self.assertEqual(self.reached, [])


class ConstructionStubTests(construction.ConstructionCase):
    def failed(self, command):
        response = self.dispatch(command)
        self.assertEqual((response["status"], response["error"]["code"]), ("failed", "host_api_stub"), response.get("error"))
        return response

    def test_edge_set_with_shirring_is_refused_before_any_setter(self):
        self.ok(self.polygon())
        reached = trap_stubs(self.fake)
        response = self.failed({"kind": "pattern.edge.set", "pattern_index": 0, "line_index": 2, "verify_with_pattern_json": False,
                                "elastic": {"enabled": True, "strength": 30}, "shirring": {"enabled": True, "height_mm": 4}})
        self.assertEqual(response["error"]["details"], {"api": "SetPatternPieceShirring"})
        self.assertEqual((self.fake.edges, reached), ([], []))  # elastic was not half-applied
        self.ok({"kind": "pattern.edge.set", "pattern_index": 0, "line_index": 2, "verify_with_pattern_json": False,
                 "elastic": {"enabled": True, "strength": 30}})
        self.assertEqual(self.fake.edges[0][0], "SetPatternPieceElastic")

    def test_button_add_is_refused_before_loading_a_default_style(self):
        self.ok(self.polygon())
        loads = []
        self.fake.modules["utility_api"].OpenButtonHeadStyleFileByIndex = lambda *args: loads.append(args) or True
        reached = trap_stubs(self.fake)
        for kind, name in (("button.add", "AddButtonToPattern"), ("buttonhole.add", "AddButtonHoleToPattern")):
            response = self.failed({"kind": kind, "pattern_index": 0, "x_mm": 50, "y_mm": 100})
            self.assertEqual(response["error"]["details"], {"api": name})
            self.assertIn("button.pairs", response["error"]["message"])
        self.assertEqual((loads, reached), ([], []))


class ProjectStubTests(project.ProjectCase):
    def test_info_reports_stubbed_paths_as_unavailable(self):
        reached = trap_stubs(self.fake)
        result = self.ok({"kind": "project.inspect", "action": "info"})["result"]
        self.assertEqual((result["base_path"], result["asset_share_root"]), (None, None))
        self.assertEqual(result["read_errors"]["base_path"], stub_reason("GetBasePath"))
        self.assertEqual(result["read_errors"]["asset_share_root"], stub_reason("GetAssetShareRoot"))
        self.assertEqual(reached, [])


class GradingStubTests(avatar.AvatarCase):
    def test_grading_writers_are_refused_before_any_native_call(self):
        reached = trap_stubs(self.fake)
        for command, name in (({"kind": "grading", "action": "add_size_group"}, "AddGradingSizeGroup"),
                              ({"kind": "grading", "action": "add_size", "size_group_index": 0, "size_name": "M"}, "AddGradingSize"),
                              ({"kind": "grading", "action": "paired_avatar", "size_index": 0, "avatar_name": "FV2.1"}, "SetGradingPairedAvatar")):
            response = self.fails(command, "host_api_stub")
            self.assertEqual(response["error"]["details"], {"api": name})
            self.assertIn("no grading", response["error"]["message"])
        self.assertEqual(reached, [])


if __name__ == "__main__":
    unittest.main()
