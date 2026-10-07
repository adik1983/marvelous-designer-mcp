"""The pinned MD host lives in config/host.json; every other copy must agree with it."""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class HostProfileTests(unittest.TestCase):
    def setUp(self):
        self.host = json.loads((ROOT / "config/host.json").read_text())
        self.label = "%(major)s.%(minor)s.%(patch)s" % self.host

    def test_command_manifest_host_matches(self):
        manifest = json.loads((ROOT / "bridge/commands.json").read_text())
        self.assertEqual(manifest["host"], {key: self.host[key] for key in ("major", "minor", "patch")})

    def test_generated_registers_match(self):
        for name in ("capabilities/registry.json", "capabilities/contracts.json"):
            with self.subTest(name=name):
                self.assertEqual(json.loads((ROOT / name).read_text())["host_profile"]["version"], self.label)

    def test_no_hard_coded_host_pin_in_runtime_code(self):
        pin = re.compile(r"[\"']?patch[\"']?\s*[:=]\s*\d+")
        for name in ("src/config.ts", "bridge/dispatcher.py"):
            with self.subTest(name=name):
                self.assertIsNone(pin.search((ROOT / name).read_text()), name + " must read config/host.json")


if __name__ == "__main__":
    unittest.main()


class NativeTraceTests(unittest.TestCase):
    def test_every_native_call_is_traced_before_it_runs(self):
        import importlib.util
        import tempfile
        from types import SimpleNamespace
        spec = importlib.util.spec_from_file_location("dispatcher_trace", ROOT / "bridge/dispatcher.py")
        bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bridge)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            seen = []
            def crashy():
                seen.append((root / "runtime/trace/native-calls.log").read_text())
                raise RuntimeError("host crash")
            native = {name: SimpleNamespace() for name in bridge.MODULES}
            native["utility_api"].GetAvatarTexureMap = crashy
            dispatcher = bridge.Dispatcher(root, native)
            dispatcher.operation_id = "op-1"
            with self.assertRaises(RuntimeError):
                dispatcher.api("utility_api", "GetAvatarTexureMap")
            self.assertTrue(seen[0].strip().endswith("op-1 utility_api.GetAvatarTexureMap"))

    def test_known_host_crashers_are_refused_before_the_native_call(self):
        import importlib.util
        import tempfile
        from types import SimpleNamespace
        spec = importlib.util.spec_from_file_location("dispatcher_guard", ROOT / "bridge/dispatcher.py")
        bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bridge)
        self.assertIn("utility_api.GetAvatarOpacityMaps", bridge.HOST_CRASHING_SYMBOLS)
        calls = []
        native = {name: SimpleNamespace() for name in bridge.MODULES}
        native["utility_api"].GetAvatarOpacityMaps = lambda: calls.append("called")
        with tempfile.TemporaryDirectory() as tmp:
            dispatcher = bridge.Dispatcher(Path(tmp), native)
            with self.assertRaises(bridge.BridgeError) as ctx:
                dispatcher.api("utility_api", "GetAvatarOpacityMaps")
        self.assertEqual(ctx.exception.code, "host_crash_guard")
        self.assertEqual(calls, [])
        decisions = json.loads((ROOT / "capabilities/coverage-decisions.json").read_text())["excluded"]
        for symbol in bridge.HOST_CRASHING_SYMBOLS:
            self.assertEqual(decisions[symbol]["reason_code"], "crashes_host")
