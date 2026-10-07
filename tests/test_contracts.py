import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder = load("contract_builder", ROOT / "scripts/generate_contracts.py")
catalog = load("contract_catalog", ROOT / "capabilities/contracts_query.py")


def fixture(root):
    """A tiny source ledger covering missing signatures, defaults and type methods."""
    runtime = {
        "checked_on": "2026-10-06", "modules": {
            "example_api": {
                "Use": {"kind": "builtin_function_or_method", "callable": True,
                        "doc": "Use(*args, **kwargs)\nOverloaded function.\n\n1. Use(arg0: Marvelous::Thing) -> Dict[str, List[int]]\n\n2. Use(arg0: Marvelous::Thing, _name: str = 'None') -> bool\n"},
                "~Internal": {"kind": "builtin_function_or_method", "callable": True, "doc": "~Internal() -> None\n"},
                "Missing": {"kind": "builtin_function_or_method", "callable": True, "doc": None},
            },
            "ApiTypes": {
                "Thing": {"kind": "pybind11_type", "callable": True, "doc": None, "members": {
                    "Get": {"kind": "instancemethod", "doc": "Get(self: ApiTypes.Thing) -> str\n"},
                    "enabled": {"kind": "property", "doc": ""},
                }},
            },
        },
    }
    runtime_path = root / builder.RUNTIME
    runtime_path.parent.mkdir(parents=True)
    runtime_path.write_text(json.dumps(runtime), encoding="utf-8")
    api = [{"id": "example_api." + name, "family": "F01", "source_status": "runtime_only", "command_ids": ["example.use"] if name == "Use" else [],
            "implementation_status": "command_bound" if name == "Use" else "not_implemented",
            "disposition": "binding_internal_do_not_expose" if name.startswith("~") else "domain_candidate"}
           for name in runtime["modules"]["example_api"]]
    registry = {
        "schema_version": "1", "host_profile": {"application": "fixture"},
        "source_hashes": {builder.RUNTIME: hashlib.sha256(runtime_path.read_bytes()).hexdigest()},
        "api_symbols": api,
        "type_entries": [{"id": "ApiTypes.Thing", "members": ["Get", "enabled"], "families": ["F01"],
                          "command_ids": ["example.use"], "implementation_status": "schema_candidate"}],
        "commands": [{"kind": "example.use", "mutating": True, "input_schema": {"type": "object"},
                      "api_symbols": ["example_api.Use", "ApiTypes.Thing"], "implementation_status": "implemented_allowlisted_command",
                      "verification_status": "execution_verified_scoped", "execution_verified": True}],
        "manual_sources": [], "supplemental_sources": [],
    }
    registry_path = root / builder.REGISTRY
    registry_path.parent.mkdir(parents=True)
    registry_path.write_text(json.dumps(registry), encoding="utf-8")
    register = builder.build_contracts(root)
    (root / builder.OUTPUT).write_text(builder.serialize(register), encoding="utf-8")
    return register


class SignatureParserTests(unittest.TestCase):
    def test_nested_types_and_quoted_commas_are_not_split_as_parameters(self):
        signatures, issues = builder.parse_signatures("Example", "Example(arg0: Dict[str, List[Tuple[int, float]]], name: str = 'a,b', values: List[int] = [0, 1]) -> Tuple[str, List[int]]\n")
        self.assertFalse(issues)
        self.assertEqual(len(signatures[0]["parameters"]), 3)
        self.assertEqual(signatures[0]["parameters"][1]["default"]["value"], "a,b")
        self.assertEqual(signatures[0]["parameters"][2]["default"]["value"], [0, 1])
        tree = builder.type_expression(signatures[0]["parameters"][0]["type_raw"], set())
        self.assertEqual(tree["arguments"][1]["arguments"][0]["container"], "Tuple")

    def test_missing_default_none_and_string_none_remain_distinct(self):
        self.assertEqual(builder.parse_default(None)["status"], "not_declared_in_signature")
        self.assertEqual(builder.parse_default("None")["status"], "declared_literal_in_runtime_docstring")
        self.assertIsNone(builder.parse_default("None")["value"])
        self.assertEqual(builder.parse_default("'None'")["value"], "None")
        self.assertEqual(builder.parse_default("False")["value"], False)
        self.assertEqual(builder.parse_default("-1")["value"], -1)

    def test_nonliteral_default_is_retained_without_evaluation(self):
        default = builder.parse_default("Example.VALUE")
        self.assertEqual(default["raw"], "Example.VALUE")
        self.assertEqual(default["status"], "declared_expression_uninterpreted")
        self.assertIsNone(default["value"])
        self.assertFalse(default["native_default_verified"])

    def test_duplicate_overloads_remain_separate_and_dispatch_header_is_skipped(self):
        parsed, issues = builder.parse_signatures("Example", "Example(*args, **kwargs)\nOverloaded function.\n\n1. Example(arg0: int) -> bool\n\n2. Example(arg0: int) -> bool\n")
        self.assertFalse(issues)
        self.assertEqual([item["ordinal"] for item in parsed], [1, 2])
        self.assertEqual([item["source_doc_line"] for item in parsed], [4, 6])

    def test_bad_signature_is_preserved_as_issue_instead_of_fabricated(self):
        parsed, issues = builder.parse_signatures("Example", "Example(arg0) -> bool\n")
        self.assertFalse(parsed)
        self.assertEqual(issues[0]["raw"], "Example(arg0) -> bool")
        self.assertTrue(any(item["reason"] == "signature_not_observed" for item in issues))

    def test_noncontiguous_ordinals_and_unbalanced_defaults_stay_open(self):
        _, issues = builder.parse_signatures("Example", "2. Example(arg0: int) -> bool\n")
        self.assertEqual(issues[0]["reason"], "noncontiguous_or_duplicate_overload_ordinals")
        with self.assertRaises(ValueError):
            builder.split_top_level("List[int], [1, 2")

    def test_native_namespace_equivalence_is_only_a_candidate(self):
        tree = builder.type_expression("Marvelous::Thing", {"ApiTypes.Thing"})
        self.assertIsNone(tree["runtime_type_id"])
        self.assertEqual(tree["runtime_type_candidate"], "ApiTypes.Thing")
        self.assertIn("unverified", tree["resolution"])
        self.assertEqual(builder.type_expression("ApiTypes.Thing", {"ApiTypes.Thing"})["runtime_type_id"], "ApiTypes.Thing")
        self.assertEqual(builder.type_expression("QWidget", set())["resolution"], "unresolved")


class ContractFixtureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.register = fixture(self.root)

    def test_missing_signature_is_kept_and_prevents_completeness_claim(self):
        missing = catalog.query(self.register, record_id="example_api.Missing")["items"][0]
        self.assertFalse(missing["signature_inventory_complete"])
        self.assertFalse(missing["overload_ids"])
        self.assertFalse(self.register["summary"]["runtime_signature_inventory_complete"])
        self.assertFalse(self.register["summary"]["atomic_semantic_inventory_complete"])

    def test_symbol_command_evidence_is_not_inherited_by_overloads(self):
        rows = catalog.query(self.register, group="overloads", command="example.use")["items"]
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row["implementation"]["command_ids"] == ["example.use"] for row in rows))
        self.assertTrue(all(not row["implementation"]["execution_verified"] for row in rows))
        self.assertTrue(all(not row["implementation"]["overload_mapping_verified"] for row in rows))
        self.assertEqual(self.register["command_contracts"][0]["execution_evidence_status"], "execution_verified_scoped")

    def test_type_command_binding_does_not_claim_method_binding_or_property_default(self):
        method = catalog.query(self.register, group="functions", record_id="ApiTypes.Thing.Get")["items"][0]
        self.assertFalse(method["implementation"]["command_ids"])
        self.assertEqual(method["implementation"]["parent_type_command_ids"], ["example.use"])
        self.assertEqual(catalog.query(self.register, group="parameters", function="ApiTypes.Thing.Get")["items"][0]["receiver"], True)
        property_record = catalog.query(self.register, group="members", record_id="ApiTypes.Thing.enabled")["items"][0]
        self.assertEqual(property_record["default"], {"status": "unobserved", "value": None})
        self.assertIsNone(property_record["writable"])
        self.assertIsNone(property_record["value_type"])

    def test_internal_destructor_is_unsupported_and_json_pointer_escaped(self):
        internal = catalog.query(self.register, group="functions", record_id="example_api.~Internal")["items"][0]
        self.assertEqual(internal["exposure_status"], "unsupported_internal")
        self.assertIn("~0Internal", internal["provenance"][0]["json_pointer"])

    def test_source_drift_is_rejected_by_cli_loader_and_generator(self):
        path = self.root / builder.RUNTIME
        path.write_text(path.read_text() + "\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "source changed"):
            catalog.checked_load(self.root)
        with self.assertRaisesRegex(ValueError, "runtime source hash mismatch"):
            builder.build_contracts(self.root)

    def test_registry_change_is_rejected_until_regeneration(self):
        path = self.root / builder.REGISTRY
        path.write_text(path.read_text() + "\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "source changed"):
            catalog.checked_load(self.root)
        rebuilt = builder.build_contracts(self.root)
        self.assertNotEqual(rebuilt["source_hashes"][builder.REGISTRY], self.register["source_hashes"][builder.REGISTRY])

    def test_inventory_mismatch_and_unknown_bindings_are_rejected(self):
        path = self.root / builder.REGISTRY
        original = json.loads(path.read_text())
        broken = copy.deepcopy(original)
        broken["api_symbols"].pop()
        path.write_text(json.dumps(broken))
        with self.assertRaisesRegex(ValueError, "inventories differ"):
            builder.build_contracts(self.root)
        original["api_symbols"][0]["command_ids"] = ["nonexistent"]
        path.write_text(json.dumps(original))
        with self.assertRaisesRegex(ValueError, "Unknown implementation command"):
            builder.build_contracts(self.root)

    def test_dangling_atom_and_false_verified_claim_are_rejected(self):
        broken = copy.deepcopy(self.register)
        broken["parameters"].pop()
        with self.assertRaisesRegex(ValueError, "dangling or misbound parameter"):
            builder.validate_contracts(broken)
        broken = copy.deepcopy(self.register)
        broken["overloads"][0]["implementation"]["execution_verified"] = True
        with self.assertRaisesRegex(ValueError, "cannot establish"):
            builder.validate_contracts(broken)

    def test_query_filters_and_bounds(self):
        page = catalog.query(self.register, group="functions", family="F01", limit=2)
        self.assertEqual(page["total"], 4)
        self.assertEqual(page["next_offset"], 2)
        page = catalog.query(self.register, group="parameters", function="example_api.Use", unverified="semantic_role")
        self.assertEqual(page["total"], 3)
        self.assertTrue(all(item["inventory_group"] == "parameters" for item in page["items"]))
        for arguments in ({"offset": -1}, {"offset": True}, {"limit": 201}, {"limit": False}, {"group": "arbitrary"}):
            with self.assertRaises(ValueError):
                catalog.query(self.register, **arguments)

    def test_check_mode_detects_missing_or_changed_output(self):
        command = [sys.executable, str(ROOT / "scripts/generate_contracts.py"), "--root", str(self.root), "--check"]
        good = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(good.returncode, 0, good.stderr)
        (self.root / builder.OUTPUT).write_text("{}\n")
        bad = subprocess.run(command, capture_output=True, text=True)
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("stale", bad.stderr)


class RealSnapshotContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.register = builder.build_contracts(ROOT)

    def test_runtime_denominators_are_preserved_and_every_signature_parses(self):
        summary = self.register["summary"]
        # MD 2026.1.219 runtime snapshot (research/final-audit/runtime-details.json; 2026.1.149 had 656 symbols).
        for key, expected in {"runtime_api_symbols": 680, "type_method_functions": 12,
                              "module_function_overloads": 786, "property_getter_signatures": 13,
                              "parameter_atoms_including_receivers": 1464, "declared_default_atoms": 42,
                              "type_classes": 69, "type_aliases": 81, "type_members": 580}.items():
            self.assertEqual(summary[key], expected, key)
        self.assertEqual(summary["function_parse_issues"], 0)
        self.assertEqual(summary["property_parse_issues"], 0)
        self.assertTrue(summary["runtime_signature_inventory_complete"])
        self.assertFalse(summary["atomic_semantic_inventory_complete"])
        self.assertEqual(summary["duplicate_observed_overload_rows"], 4)

    def test_defaults_and_distinct_overload_return_types_match_snapshot(self):
        defaults = catalog.query(self.register, group="parameters", function="export_api.ExportTurntableImages")["items"]
        declared = {item["name"]: item["default"]["value"] for item in defaults if item["default"]["status"] != "not_declared_in_signature"}
        self.assertEqual(declared, {"_width": 2500, "_height": 2500, "_startIndex": 0})
        returns = catalog.query(self.register, group="returns", function="fabric_api.SetBaseTextureMapImageGivenFilePath")["items"]
        self.assertEqual([item["type"]["raw"] for item in returns], ["None", "None", "str"])
        self.assertTrue(all(item["semantics"] is None for item in returns))

    def test_every_provenance_pointer_resolves_to_current_input(self):
        sources = {path: json.loads((ROOT / path).read_text()) for path in self.register["source_hashes"]}
        for group in builder.GROUPS:
            for record in self.register[group]:
                for origin in record["provenance"]:
                    node = sources[origin["source"]]
                    for part in origin["json_pointer"].split("/")[1:]:
                        key = part.replace("~1", "/").replace("~0", "~")
                        node = node[int(key)] if isinstance(node, list) else node[key]

    def test_generation_is_deterministic(self):
        self.assertEqual(builder.serialize(self.register), builder.serialize(builder.build_contracts(ROOT)))


if __name__ == "__main__":
    unittest.main()
