"""Extension command modules (bridge/ext): manifest merge, handler wiring and symbol existence."""
import importlib.util
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ExtensionManifestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.builder = _load("build_manifest", ROOT / "scripts/build_manifest.py")
        cls.dispatcher = _load("dispatcher_for_ext_tests", ROOT / "bridge/dispatcher.py")
        cls.manifest = json.loads((ROOT / "bridge/commands.json").read_text())
        runtime = json.loads((ROOT / "research/final-audit/runtime-details.json").read_text())["modules"]
        cls.symbols = {m + "." + n for m, items in runtime.items() for n in items}

    def test_manifest_is_up_to_date_with_fragments(self):
        self.assertEqual(self.builder.build(ROOT), self.manifest, "run scripts/build_manifest.py")

    def test_every_extension_command_has_a_handler_and_vice_versa(self):
        extension_kinds = {c["kind"] for c in self.manifest["commands"] if "extension" in c}
        self.assertEqual(extension_kinds, set(self.dispatcher.EXT_HANDLERS))
        for kind, method in self.dispatcher.EXT_HANDLERS.items():
            with self.subTest(kind=kind):
                self.assertTrue(callable(getattr(self.dispatcher.Dispatcher, method, None)), method)

    def test_commands_bind_only_runtime_symbols(self):
        for command in self.manifest["commands"]:
            for symbol in command["api_symbols"]:
                with self.subTest(kind=command["kind"], symbol=symbol):
                    self.assertIn(symbol, self.symbols)

    def test_extension_kinds_do_not_shadow_core_commands(self):
        core = set(self.dispatcher.Dispatcher.EXTENDED)
        self.assertFalse(core & set(self.dispatcher.EXT_HANDLERS))


if __name__ == "__main__":
    unittest.main()
