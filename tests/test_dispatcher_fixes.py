"""Dispatcher robustness fixes F1-F5 with explicit fakes (no MD host)."""
import json
from pathlib import Path
import threading
import time
import unittest

import test_dispatcher as base
import test_native_extensions as extension

bridge = base.bridge


class EnvelopeFailureTests(unittest.TestCase):
    """F1: envelope rejections reach outbox/<operation_id>.json when attributable."""
    request = base.DispatcherContractTests.request
    dispatch = base.DispatcherContractTests.dispatch
    polygon = staticmethod(base.DispatcherContractTests.polygon)
    tearDown = base.DispatcherContractTests.tearDown

    def setUp(self):
        base.DispatcherContractTests.setUp(self)

    def test_wrong_thread_writes_failed_job_result_without_native_calls(self):
        request = self.request({"kind": "sys.info"})
        errors = []

        def worker():
            try:
                bridge.Dispatcher(self.root, self.fake.modules).dispatch(request)
            except bridge.BridgeError as exc:
                errors.append(exc.code)
        thread = threading.Thread(target=worker)
        thread.start()
        thread.join()
        self.assertEqual(errors, ["wrong_thread"])
        outbox = json.loads((self.root / "runtime/outbox" / (request["operation_id"] + ".json")).read_text())
        self.assertEqual(outbox["status"], "failed")
        self.assertEqual(outbox["error"]["code"], "wrong_thread")
        self.assertEqual(outbox["arguments_hash"], request["arguments_hash"])
        self.assertEqual(outbox["error"]["details"]["native_execution"], "none")
        self.assertEqual(self.fake.calls, [])

    def test_existing_journal_or_result_is_never_overwritten(self):
        request = self.request(self.polygon())
        first = bridge.Dispatcher(self.root, self.fake.modules).dispatch(request)
        self.assertEqual(first["status"], "succeeded")
        self.assertIsNone(bridge.write_envelope_failure(self.root, request, "wrong_thread", "late rejection"))
        stored = json.loads((self.root / "runtime/outbox" / (request["operation_id"] + ".json")).read_text())
        self.assertEqual(stored, first)

    def test_invalid_identity_is_not_attributed(self):
        for bad in ({"operation_id": "../x", "arguments_hash": "0" * 64}, {"operation_id": "ok-1", "arguments_hash": "short"}, [], None):
            self.assertIsNone(bridge.write_envelope_failure(self.root, bad, "invalid_request", "bad"))
        self.assertFalse((self.root / "runtime/outbox/ok-1.json").exists())

    def test_inbox_runner_attributes_unexpected_dispatch_errors(self):
        request = self.request({"kind": "sys.info"})
        inbox = self.root / "runtime/inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        (inbox / "request.json").write_text(json.dumps(request))

        class Exploding:
            def __init__(self, root):
                pass

            def dispatch(self, request):
                raise RuntimeError("bridge bug before journal claim")
        result = bridge.run_inbox(self.root, Exploding)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["operation_id"], request["operation_id"])
        self.assertTrue((self.root / "runtime/outbox/bridge-error.json").is_file())
        self.assertEqual(json.loads((self.root / "runtime/outbox" / (request["operation_id"] + ".json")).read_text())["error"]["code"], "bridge_error")

    def test_inbox_runner_success_path_unchanged(self):
        request = self.request({"kind": "sys.info"})
        inbox = self.root / "runtime/inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        (inbox / "request.json").write_text(json.dumps(request))
        result = bridge.run_inbox(self.root, lambda root: bridge.Dispatcher(root, self.fake.modules))
        self.assertEqual(result["status"], "succeeded")


class KnownProgressTests(unittest.TestCase):
    """F2: deadline stops after completed native calls are partial with exact progress."""
    request = base.DispatcherContractTests.request
    polygon = staticmethod(base.DispatcherContractTests.polygon)
    tearDown = base.DispatcherContractTests.tearDown

    def setUp(self):
        base.DispatcherContractTests.setUp(self)
        self.fake = extension.ExtendedNative()

    def dispatch(self, command, **extra):
        return bridge.Dispatcher(self.root, self.fake.modules).dispatch(self.request(command, **extra))

    def test_simulation_step_deadline_after_first_step_is_partial(self):
        self.assertEqual(self.dispatch(self.polygon())["status"], "succeeded")
        dispatcher = bridge.Dispatcher(self.root, self.fake.modules)
        original = self.fake.modules["utility_api"].Simulate

        def simulate(steps):
            result = original(steps)
            dispatcher.expiry = time.time() + 0.05
            return result
        self.fake.modules["utility_api"].Simulate = simulate
        response = dispatcher.dispatch(self.request({"kind": "simulation.step", "steps": 5}))
        self.assertEqual(response["status"], "partial")
        self.assertEqual(response["error"]["code"], "incomplete")
        self.assertEqual(response["result"]["steps_completed"], 1)
        self.assertEqual(response["result"]["completed_steps"], 1)
        self.assertEqual(self.fake.sim_steps, 1)
        journal = json.loads((self.root / "runtime/dispatcher-journal" / (response["operation_id"] + ".json")).read_text())
        self.assertEqual(journal["state"], "partial")
        self.assertEqual(journal["response"], response)

    def test_simulation_step_cancel_between_steps_is_partial(self):
        self.assertEqual(self.dispatch(self.polygon())["status"], "succeeded")
        dispatcher = bridge.Dispatcher(self.root, self.fake.modules)
        request = self.request({"kind": "simulation.step", "steps": 5})
        cancel = self.root / "runtime/cancel" / (request["operation_id"] + ".json")
        original = self.fake.modules["utility_api"].Simulate

        def simulate(steps):
            result = original(steps)
            if self.fake.sim_steps == 2:
                cancel.parent.mkdir(parents=True, exist_ok=True)
                cancel.write_text("{}")
            return result
        self.fake.modules["utility_api"].Simulate = simulate
        response = dispatcher.dispatch(request)
        self.assertEqual((response["status"], response["error"]["code"]), ("partial", "cancelled"))
        self.assertEqual(response["result"]["completed_steps"], 2)
        self.assertEqual(self.fake.sim_steps, 2)

    def test_native_exception_after_mutation_stays_unknown(self):
        self.dispatch(self.polygon())

        def broken(steps):
            raise RuntimeError("native crash mid-step")
        self.fake.modules["utility_api"].Simulate = broken
        self.assertEqual(self.dispatch({"kind": "simulation.step", "steps": 2})["status"], "unknown")

    def test_expiry_before_any_mutation_is_failed(self):
        self.dispatch(self.polygon())
        dispatcher = bridge.Dispatcher(self.root, self.fake.modules)
        request = self.request({"kind": "simulation.step", "steps": 2})
        original = dispatcher.state

        def slow_state(*args, **kwargs):
            state = original(*args, **kwargs)
            if dispatcher.expiry is not None:
                dispatcher.expiry = time.time() - 1
            return state
        dispatcher.state = slow_state
        response = dispatcher.dispatch(request)
        self.assertEqual(response["status"], "failed")
        self.assertEqual(response["error"]["code"], "expired")
        self.assertEqual(self.fake.sim_steps, 0)


class ResultCapTests(unittest.TestCase):
    """F3: oversized results are truncated explicitly below 3 MiB."""

    def test_large_lists_truncated_with_counts(self):
        response = {"status": "succeeded", "result": {"rows": list(range(800000)), "name": "x"}, "after": {"observation_id": "obs-1", "document_id": "doc-1"}}
        capped = bridge.cap_response(response)
        self.assertTrue(capped["truncated"])
        self.assertLessEqual(len(json.dumps(capped)), bridge.MAX_RESULT_BYTES)
        field = next(item for item in capped["truncation"]["fields"] if item["path"] == "$.result.rows")
        self.assertEqual(field["total"], 800000)
        self.assertEqual(capped["after"]["observation_id"], "obs-1")
        self.assertEqual(capped["result"]["name"], "x")

    def test_small_results_unchanged_and_nonfinite_values_reported(self):
        self.assertEqual(bridge.cap_response({"a": [1, 2]}), {"a": [1, 2]})
        capped = bridge.cap_response({"a": float("nan"), "b": (1, 2)})
        self.assertIsNone(capped["a"])
        self.assertEqual(capped["b"], [1, 2])
        self.assertEqual(capped["serialization_notes"]["non_finite_numbers_replaced_with_null"], 1)

    def test_huge_single_string_falls_back_to_minimal_identity(self):
        capped = bridge.cap_response({"status": "succeeded", "operation_id": "x", "result": "y" * (5 * 1024 * 1024),
                                      "after": {"observation_id": "obs", "document_id": "doc", "patterns": []}})
        self.assertLessEqual(len(json.dumps(capped)), bridge.MAX_RESULT_BYTES)
        self.assertTrue(capped["truncated"])
        self.assertEqual(capped["after"]["observation_id"], "obs")

    def test_dispatched_oversized_native_readback_is_capped(self):
        case = base.DispatcherContractTests("test_system_and_state")
        case.setUp()
        try:
            case.dispatch(case.polygon())
            huge = json.dumps({"status": "success", "lines": [{"lineIndex": i, "pad": "x" * 40} for i in range(80000)]})
            case.fake.modules["pattern_api"].GetPatternLineInfo = lambda i: huge
            response = case.dispatch({"kind": "pattern.get", "index": 0})
            self.assertEqual(response["status"], "succeeded")
            self.assertTrue(response["truncated"])
            outbox = case.root / "runtime/outbox" / (response["operation_id"] + ".json")
            self.assertLessEqual(outbox.stat().st_size, 4 * 1024 * 1024)
        finally:
            case.tearDown()


class SavePlaceholderTests(unittest.TestCase):
    """F4: a failed save never leaves the 0-byte reservation behind."""
    request = base.DispatcherContractTests.request
    dispatch = base.DispatcherContractTests.dispatch
    tearDown = base.DispatcherContractTests.tearDown

    def setUp(self):
        base.DispatcherContractTests.setUp(self)

    def test_native_exception_removes_placeholder(self):
        def broken(path, thumbnail):
            raise RuntimeError("disk full")
        self.fake.modules["export_api"].ExportZPrj = broken
        response = self.dispatch({"kind": "document.save", "path": "artifacts/a.zprj"})
        self.assertEqual(response["status"], "unknown")
        self.assertFalse((self.root / "artifacts/a.zprj").exists())

    def test_empty_native_return_removes_placeholder_and_reports_partial(self):
        self.fake.modules["export_api"].ExportZPrj = lambda path, thumbnail: ""
        response = self.dispatch({"kind": "document.save", "path": "artifacts/b.zprj"})
        self.assertEqual(response["status"], "partial")
        self.assertFalse((self.root / "artifacts/b.zprj").exists())
        # The freed name is reusable once the native save works again.
        self.fake.modules["export_api"].ExportZPrj = self.fake.save
        self.assertEqual(self.dispatch({"kind": "document.save", "path": "artifacts/b.zprj"})["status"], "succeeded")

    def test_bytes_written_by_md_are_kept_as_evidence(self):
        def corrupt(path, thumbnail):
            Path(path).write_bytes(b"not a zip")
            return path
        self.fake.modules["export_api"].ExportZPrj = corrupt
        response = self.dispatch({"kind": "document.save", "path": "artifacts/c.zprj"})
        self.assertEqual(response["status"], "partial")
        self.assertEqual((self.root / "artifacts/c.zprj").read_bytes(), b"not a zip")


class TextureHashCacheTests(unittest.TestCase):
    """F5: texture hashes are cached by path/size/mtime_ns/ctime_ns/inode."""
    request = base.DispatcherContractTests.request
    tearDown = base.DispatcherContractTests.tearDown

    def setUp(self):
        base.DispatcherContractTests.setUp(self)
        self.fake = extension.ExtendedNative()
        self.texture = self.root / "albedo.png"
        self.texture.write_bytes(b"\x89PNG\r\n\x1a\n" + b"a" * 1000)
        self.fake.texture_paths[(0, "base_color")] = str(self.texture)
        self.hashed = []
        self.original = bridge.file_sha256

        def counting(path):
            self.hashed.append(str(path))
            return self.original(path)
        bridge.file_sha256 = counting

    def tearDown(self):
        bridge.file_sha256 = self.original
        base.DispatcherContractTests.tearDown(self)

    def test_repeated_state_reads_hash_once_and_changes_invalidate(self):
        dispatcher = bridge.Dispatcher(self.root, self.fake.modules)
        first = dispatcher.state()
        second = dispatcher.state()
        self.assertEqual(self.hashed, [str(self.texture)])
        self.assertEqual(first["observation_id"], second["observation_id"])
        self.texture.write_bytes(b"\x89PNG\r\n\x1a\n" + b"b" * 1000)
        third = dispatcher.state()
        self.assertEqual(len(self.hashed), 2)
        self.assertNotEqual(first["observation_id"], third["observation_id"])

    def test_cache_persists_across_dispatcher_processes(self):
        response = bridge.Dispatcher(self.root, self.fake.modules).dispatch(self.request({"kind": "state.get"}))
        self.assertEqual(response["status"], "succeeded")
        self.assertTrue((self.root / "runtime/cache/texture-hashes.json").is_file())
        count = len(self.hashed)
        later = bridge.Dispatcher(self.root, self.fake.modules)
        later.state()
        self.assertEqual(len(self.hashed), count)
        self.assertGreater(later.hash_cache_hits, 0)

    def test_corrupt_cache_file_is_ignored(self):
        cache = self.root / "runtime/cache"
        cache.mkdir(parents=True)
        (cache / "texture-hashes.json").write_text("{broken")
        state = bridge.Dispatcher(self.root, self.fake.modules).state()
        maps = state["native_scene"]["fabric_textures"]["data"][0]["maps"]
        self.assertEqual(maps["base_color"]["sha256"], self.original(self.texture))


if __name__ == "__main__":
    unittest.main()
