"""Observation guard epoch, before-state reuse, per-dispatch trace descriptor, inert cloth binding
and expired envelopes. Fakes pin the dispatcher contracts; they do not prove MD host behaviour."""
import json
import os
from pathlib import Path
import stat
import time
import unittest

import test_dispatcher as base
import test_native_extensions as extension

bridge = base.bridge
INERT_DOC = "GetClothPositions(arg0: List[float]) -> None\n"


class Harness(unittest.TestCase):
    request = base.DispatcherContractTests.request
    dispatch = base.DispatcherContractTests.dispatch
    polygon = staticmethod(base.DispatcherContractTests.polygon)
    tearDown = base.DispatcherContractTests.tearDown

    def setUp(self):
        base.DispatcherContractTests.setUp(self)
        self.fake = extension.ExtendedNative()
        self.fake.populate_cloth = False  # live MD 2026.1.149/219 never fills the list

    def count(self, module, name):
        """Count calls of one fake native function."""
        calls = []
        original = getattr(self.fake.modules[module], name)
        setattr(self.fake.modules[module], name, lambda *args: calls.append(args) or original(*args))
        return calls

    def fresh_state(self):
        return bridge.Dispatcher(self.root, self.fake.modules).state()

    def guarded(self, command, state):
        return bridge.Dispatcher(self.root, self.fake.modules).dispatch(
            self.request(command, guard=False, document_id=state["document_id"], expected_observation=state["observation_id"]))

    def epoch_file(self):
        return self.root / "runtime" / bridge.MUTATION_EPOCH_FILE


class MutationEpochTests(Harness):
    def test_read_only_commands_never_advance_the_epoch(self):
        for command in ({"kind": "state.get"}, {"kind": "sys.info"}):
            response = self.dispatch(command)
            self.assertEqual(response["status"], "succeeded", response)
            self.assertEqual(response["before"]["mutation_epoch"], 0)
            self.assertEqual(response["after"]["observation_id"], response["before"]["observation_id"])
        self.assertFalse(self.epoch_file().exists())

    def test_mutation_advances_the_epoch_before_the_after_state(self):
        response = self.dispatch(self.polygon())
        self.assertEqual(response["status"], "succeeded", response)
        self.assertEqual((response["before"]["mutation_epoch"], response["after"]["mutation_epoch"]), (0, 1))
        stored = json.loads(self.epoch_file().read_text())
        self.assertEqual((stored["epoch"], stored["operation_id"]), (1, response["operation_id"]))
        self.assertEqual(stat.S_IMODE(self.epoch_file().stat().st_mode), 0o600)
        # The reported after-state is exactly what the next request observes.
        self.assertEqual(response["after"]["observation_id"], self.fresh_state()["observation_id"])

    def test_unobserved_3d_mutation_invalidates_a_guard_another_client_still_holds(self):
        self.dispatch(self.polygon())
        shared = self.fresh_state()  # both clients read this observation
        first = self.guarded({"kind": "simulation.step", "steps": 2}, shared)
        self.assertEqual(first["status"], "succeeded", first)
        second = self.guarded({"kind": "simulation.step", "steps": 2}, shared)
        self.assertEqual((second["status"], second["error"]["code"]), ("failed", "stale_observation"))
        self.assertEqual(self.fake.sim_steps, 2)  # the stale second request never reached MD

    def test_partial_and_unknown_outcomes_also_advance_the_epoch(self):
        self.fake.raise_on_create = True
        unknown = self.dispatch(self.polygon())
        self.assertEqual(unknown["status"], "unknown", unknown)
        self.assertEqual(unknown["after"]["mutation_epoch"], 1)
        self.fake.raise_on_create = False
        self.fake.modules["utility_api"].Simulate = lambda steps: False
        partial = self.dispatch({"kind": "simulation.step", "steps": 3})
        self.assertEqual(partial["status"], "partial", partial)
        self.assertEqual((partial["before"]["mutation_epoch"], partial["after"]["mutation_epoch"]), (1, 2))

    def test_rejected_guard_does_not_advance_the_epoch(self):
        state = self.fresh_state()
        response = bridge.Dispatcher(self.root, self.fake.modules).dispatch(
            self.request(self.polygon(), guard=False, document_id=state["document_id"], expected_observation="obs-stale"))
        self.assertEqual(response["error"]["code"], "stale_observation")
        self.assertFalse(self.epoch_file().exists())

    def test_missing_corrupt_or_linked_epoch_file_counts_as_zero(self):
        self.epoch_file().parent.mkdir(parents=True, exist_ok=True)
        for content in ("", "{not json", '{"epoch": -3}', '{"epoch": true}', '{"epoch": 1.5}', "[1]", "NaN"):
            self.epoch_file().write_text(content)
            self.assertEqual(self.fresh_state()["mutation_epoch"], 0, content)
        target = self.root / "elsewhere.json"
        target.write_text('{"epoch": 7}')
        self.epoch_file().unlink()
        self.epoch_file().symlink_to(target)
        self.assertEqual(self.fresh_state()["mutation_epoch"], 0)
        self.epoch_file().unlink()
        self.epoch_file().write_text("{broken")
        response = self.dispatch(self.polygon())
        self.assertEqual(response["status"], "succeeded", response)
        self.assertEqual(json.loads(self.epoch_file().read_text())["epoch"], 1)

    def test_unpersistable_epoch_is_reported_and_keeps_the_after_state_consistent(self):
        self.epoch_file().mkdir(parents=True)  # os.replace onto a directory fails
        response = self.dispatch(self.polygon())
        self.assertEqual(response["status"], "succeeded", response)
        self.assertEqual(response["mutation_epoch_error"]["code"], "mutation_epoch_not_persisted")
        self.assertEqual(response["after"]["mutation_epoch"], 0)
        self.assertEqual(response["after"]["observation_id"], self.fresh_state()["observation_id"])

    def test_core_snapshots_and_reload_comparisons_exclude_the_epoch(self):
        self.dispatch(self.polygon())
        dispatcher = bridge.Dispatcher(self.root, self.fake.modules)
        self.assertNotIn("mutation_epoch", dispatcher.core_snapshot(dispatcher.state()))
        self.assertNotIn("mutation_epoch", dispatcher.observation_snapshot(dispatcher.state()))


class StateReuseTests(Harness):
    def setUp(self):
        super().setUp()
        self.dispatch(self.polygon())

    def test_state_get_reads_the_scene_once_and_reports_identical_states(self):
        reads = self.count("pattern_api", "GetSeamlinePairGroupCount")  # once per state() traversal
        response = self.dispatch({"kind": "state.get"})
        self.assertEqual(len(reads), 1)
        self.assertEqual(response["result"], response["before"])
        self.assertEqual(response["after"], response["before"])
        self.assertEqual(response["result"]["observation_id"], self.fresh_state()["observation_id"])

    def test_read_only_command_reuses_the_before_state_as_after_state(self):
        reads = self.count("pattern_api", "GetSeamlinePairGroupCount")
        response = self.dispatch({"kind": "sys.info"})
        self.assertEqual(response["status"], "succeeded", response)
        self.assertEqual(len(reads), 1)
        self.assertEqual(response["after"]["observation_id"], response["before"]["observation_id"])

    def test_ui_state_change_still_reads_a_fresh_after_state(self):
        reads = self.count("pattern_api", "GetSeamlinePairGroupCount")
        dispatcher = bridge.Dispatcher(self.root, self.fake.modules)

        def execute(command):
            dispatcher.ui_changed = True
            return {}, {"level": "observed", "checks": ["fake_ui_call"]}
        dispatcher.execute = execute
        self.assertEqual(dispatcher.dispatch(self.request({"kind": "sys.info"}))["status"], "succeeded")
        self.assertEqual(len(reads), 2)

    def test_mutations_still_read_a_fresh_after_state(self):
        response = self.dispatch(self.polygon("Second", 300))
        self.assertEqual(response["after"]["pattern_count"], response["before"]["pattern_count"] + 1)


class TraceDescriptorTests(Harness):
    def trace(self):
        return self.root / "runtime/trace/native-calls.log"

    def test_each_line_is_on_disk_before_its_native_call_during_dispatch(self):
        seen = []
        original = self.fake.modules["pattern_api"].GetPatternCount

        def probe():
            seen.append(self.trace().read_text().splitlines()[-1])
            return original()
        self.fake.modules["pattern_api"].GetPatternCount = probe
        dispatcher = bridge.Dispatcher(self.root, self.fake.modules)
        response = dispatcher.dispatch(self.request({"kind": "state.get"}))
        self.assertEqual(response["status"], "succeeded", response)
        self.assertTrue(seen)
        self.assertTrue(all(line.endswith(response["operation_id"] + " pattern_api.GetPatternCount") for line in seen), seen)
        self.assertIsNone(dispatcher._trace_fd)

    def test_dispatch_closes_its_descriptor(self):
        self.dispatch({"kind": "state.get"})
        before = len(os.listdir("/dev/fd"))
        for _ in range(25):
            self.dispatch({"kind": "state.get"})
        self.assertEqual(len(os.listdir("/dev/fd")), before)

    def test_log_starts_over_above_the_size_limit(self):
        limit = bridge.TRACE_LIMIT_BYTES
        bridge.TRACE_LIMIT_BYTES = 600
        try:
            for _ in range(3):
                self.assertEqual(self.dispatch({"kind": "state.get"})["status"], "succeeded")
                self.assertLessEqual(self.trace().stat().st_size, 600)
        finally:
            bridge.TRACE_LIMIT_BYTES = limit
        self.assertTrue(self.trace().read_text().endswith("\n"))

    def test_unwritable_trace_never_fails_a_dispatch(self):
        self.trace().parent.mkdir(parents=True, exist_ok=True)
        self.trace().mkdir()
        self.assertEqual(self.dispatch({"kind": "state.get"})["status"], "succeeded")


class InertClothBindingTests(Harness):
    def install(self, doc):
        calls = []

        def binding(values):
            calls.append(len(values))
        binding.__doc__ = doc
        self.fake.modules["utility_api"].GetClothPositions = binding
        return calls

    def test_known_inert_binding_is_skipped_with_unchanged_observations(self):
        for create in (False, True):  # empty scene (available, 0 vertices) and garment scene (unavailable)
            if create:
                self.dispatch(self.polygon())
            probed = self.fresh_state()
            calls = self.install(INERT_DOC)
            skipped = self.fresh_state()
            self.assertEqual(calls, [])
            self.assertEqual(skipped["native_scene"]["cloth_positions"], probed["native_scene"]["cloth_positions"])
            self.assertEqual(skipped["observation_id"], probed["observation_id"])
            self.fake.modules["utility_api"].GetClothPositions = self.fake.cloth_positions
        self.assertEqual(skipped["native_scene"]["cloth_positions"], {"available": False, "reason": bridge.CLOTH_UNFILLED_REASON})

    def test_simulation_probe_reports_the_same_reason_without_a_native_call(self):
        calls = self.install(INERT_DOC)
        dispatcher = bridge.Dispatcher(self.root, self.fake.modules)
        self.assertEqual(dispatcher.sim_probe("cloth_positions"), (None, bridge.CLOTH_UNFILLED_REASON))
        self.assertEqual(calls, [])

    def test_other_bindings_are_still_probed(self):
        calls = self.install("GetClothPositions(arg0: List[float]) -> List[float]\n")
        bridge.Dispatcher(self.root, self.fake.modules).state()
        self.assertEqual(len(calls), 1)
        calls = self.install(INERT_DOC)
        self.fake.modules["ApiTypes"].VectorFloat = list  # an opaque vector type would make the binding usable
        bridge.Dispatcher(self.root, self.fake.modules).state()
        self.assertGreaterEqual(len(calls), 1)


class ExpiredEnvelopeTests(Harness):
    def test_expired_request_gets_an_attributed_failure_without_native_calls(self):
        command = {"kind": "state.get"}
        request = {"schema_version": "1", "operation_id": "expired-op", "arguments_hash": bridge.canonical_hash(command),
                   "expires_at": time.time() - 5, "command": command, "expected_host": bridge.HOST, "allowed_roots": [str(self.root)]}
        inbox = self.root / "runtime/inbox"
        inbox.mkdir(parents=True)
        (inbox / "request.json").write_text(json.dumps(request))
        # No native module at all: any native call would surface as native_exception instead.
        response = bridge.run_inbox(self.root, lambda root: bridge.Dispatcher(root, {}))
        stored = json.loads((self.root / "runtime/outbox/expired-op.json").read_text())
        for result in (response, stored):
            self.assertEqual((result["status"], result["error"]["code"]), ("failed", "expired"))
            self.assertEqual(result["error"]["details"]["native_execution"], "none")
            self.assertEqual((result["operation_id"], result["arguments_hash"]), ("expired-op", request["arguments_hash"]))
        self.assertFalse((self.root / "runtime/dispatcher-journal/expired-op.json").exists())
        trace = self.root / "runtime/trace/native-calls.log"
        self.assertFalse(trace.exists() and "expired-op" in trace.read_text())


if __name__ == "__main__":
    unittest.main()
