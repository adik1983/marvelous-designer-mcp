#!/usr/bin/env python3
"""Generate an offline atomic inventory from observed runtime signatures and registry.

This parses binding metadata; it never imports or calls Marvelous Designer APIs.
Unknown semantics, constructor/property defaults and overload execution stay unknown.
"""
from __future__ import annotations

import argparse
import ast
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = "research/final-audit/runtime-details.json"
REGISTRY = "capabilities/registry.json"
OUTPUT = "capabilities/contracts.json"
GROUPS = ("functions", "overloads", "parameters", "returns", "types", "members", "command_contracts", "source_gaps")
SEMANTIC_GAPS = ["parameter_roles", "units", "constraints", "return_semantics", "side_effects", "error_behavior", "platform_license_requirements", "overload_execution"]


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def pointer(*parts):
    return "/" + "/".join(str(part).replace("~", "~0").replace("/", "~1") for part in parts)


def provenance(source, *parts):
    return {"source": source, "json_pointer": pointer(*parts)}


def split_top_level(text, separator=","):
    """Split binding syntax without splitting nested type/default expressions."""
    stack, quote, escaped, start, parts = [], None, False, 0, []
    pairs = {")": "(", "]": "[", "}": "{", ">": "<"}
    for index, char in enumerate(text):
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = None
            continue
        if char in "\"'":
            quote = char
        elif char in "([{<":
            stack.append(char)
        elif char in ")]}>":
            if not stack or stack.pop() != pairs[char]:
                raise ValueError(f"Unbalanced binding expression: {text!r}")
        elif char == separator and not stack:
            parts.append(text[start:index].strip())
            start = index + 1
    if stack or quote:
        raise ValueError(f"Unbalanced binding expression: {text!r}")
    parts.append(text[start:].strip())
    return parts


def parse_default(raw):
    if raw is None:
        return {"status": "not_declared_in_signature", "raw": None, "value": None,
                "native_default_verified": False}
    try:
        value = ast.literal_eval(raw)
        # JSON output is deliberately limited to portable literal values.
        json.dumps(value, allow_nan=False)
    except (ValueError, SyntaxError, TypeError):
        return {"status": "declared_expression_uninterpreted", "raw": raw, "value": None,
                "native_default_verified": False}
    return {"status": "declared_literal_in_runtime_docstring", "raw": raw, "value": value,
            "native_default_verified": False}


def type_expression(raw, known_types):
    raw = raw.strip()
    match = re.fullmatch(r"([\w.:]+)\[(.*)\]", raw)
    if match:
        return {"raw": raw, "kind": "generic", "container": match[1],
                "arguments": [type_expression(part, known_types) for part in split_top_level(match[2])],
                "conversion_verified": False}
    if raw in {"bool", "int", "float", "str", "bytes", "None", "object"}:
        return {"raw": raw, "kind": "binding_builtin", "runtime_type_id": None,
                "resolution": "literal_binding_type_name", "conversion_verified": False}
    if raw.startswith("ApiTypes.") and raw in known_types:
        return {"raw": raw, "kind": "runtime_type_reference", "runtime_type_id": raw,
                "resolution": "exact_runtime_type_name", "conversion_verified": False}
    candidate = "ApiTypes." + raw.removeprefix("Marvelous::") if raw.startswith("Marvelous::") else None
    return {"raw": raw, "kind": "native_or_unresolved", "runtime_type_id": None,
            "runtime_type_candidate": candidate if candidate in known_types else None,
            "resolution": "name_match_only_namespace_equivalence_unverified" if candidate in known_types else "unresolved",
            "conversion_verified": False}


def parse_signatures(name, doc):
    """Return observed overloads, preserving ordinals and duplicate signatures."""
    parsed, issues = [], []
    expression = re.compile(r"^(?:(\d+)\.\s*)?" + re.escape(name) + r"\((.*)\)\s*->\s*(.+)$")
    for line_number, line in enumerate((doc or "").splitlines(), 1):
        line = line.strip()
        if not line or line == "Overloaded function.":
            continue
        match = expression.fullmatch(line)
        if not match:
            # *args/**kwargs is the binding dispatcher header, not an overload.
            if line == name + "(*args, **kwargs)":
                continue
            issues.append({"source_doc_line": line_number, "raw": line, "reason": "unparsed_signature_line"})
            continue
        ordinal, raw_parameters, return_type = match.groups()
        parameters = []
        try:
            for position, raw_parameter in enumerate(split_top_level(raw_parameters) if raw_parameters.strip() else []):
                declaration = split_top_level(raw_parameter, "=")
                if len(declaration) > 2:
                    raise ValueError("Multiple top-level defaults")
                typed_name = declaration[0].split(":", 1)
                if len(typed_name) != 2 or not typed_name[0].strip() or not typed_name[1].strip():
                    raise ValueError("Missing parameter name or type")
                parameter_name, parameter_type = [part.strip() for part in typed_name]
                parameters.append({"position": position, "name": parameter_name, "raw": raw_parameter,
                                   "type_raw": parameter_type, "default": parse_default(declaration[1] if len(declaration) == 2 else None),
                                   "receiver": parameter_name == "self"})
        except ValueError as error:
            issues.append({"source_doc_line": line_number, "raw": line, "reason": str(error)})
            continue
        parsed.append({"ordinal": int(ordinal) if ordinal else 1, "source_doc_line": line_number,
                       "signature": line, "parameters": parameters, "return_type_raw": return_type.strip()})
    ordinals = [item["ordinal"] for item in parsed]
    if ordinals and ordinals != list(range(1, len(parsed) + 1)):
        issues.append({"reason": "noncontiguous_or_duplicate_overload_ordinals", "observed": ordinals})
    if not parsed:
        issues.append({"reason": "signature_not_observed"})
    return parsed, issues


def exposure(entry):
    disposition = entry.get("disposition")
    if disposition == "binding_internal_do_not_expose":
        return "unsupported_internal"
    if disposition in {"account_context_restricted", "integration_helper_restricted"}:
        return disposition
    return "allowlisted_symbol_binding" if entry.get("command_ids") else "unsupported_by_current_allowlist"


def implementation(entry):
    return {"status": entry.get("implementation_status", "not_implemented"),
            "command_ids": list(entry.get("command_ids", [])), "mapping_level": "registry_symbol_reference_only",
            "overload_mapping_verified": False, "parameter_mapping_verified": False,
            "execution_verified": False, "end_to_end_verified": False}


def build_contracts(root=ROOT):
    root = Path(root)
    runtime, registry = read_json(root / RUNTIME), read_json(root / REGISTRY)
    if registry.get("schema_version") != "1":
        raise ValueError("Unsupported source registry schema")
    source_hashes = {source: hashlib.sha256((root / source).read_bytes()).hexdigest() for source in (RUNTIME, REGISTRY)}
    recorded_hash = registry.get("source_hashes", {}).get(RUNTIME)
    if recorded_hash != source_hashes[RUNTIME]:
        raise ValueError("Registry runtime source hash mismatch; regenerate registry first")
    modules = runtime["modules"]
    api_by_id = {entry["id"]: (index, entry) for index, entry in enumerate(registry["api_symbols"])}
    types_by_id = {entry["id"]: (index, entry) for index, entry in enumerate(registry["type_entries"])}
    api_ids = {f"{module}.{name}" for module, names in modules.items() if module != "ApiTypes" for name in names}
    type_ids = {f"ApiTypes.{name}" for name in modules["ApiTypes"]}
    if len(api_by_id) != len(registry["api_symbols"]) or set(api_by_id) != api_ids:
        raise ValueError("Runtime API and registry symbol inventories differ or contain duplicates")
    if len(types_by_id) != len(registry["type_entries"]) or set(types_by_id) != type_ids:
        raise ValueError("Runtime type and registry type inventories differ or contain duplicates")
    result = {group: [] for group in GROUPS}

    def add_signatures(function_id, name, observed, origin, families, mapping, owner_kind):
        parsed, issues = parse_signatures(name, observed.get("doc"))
        signatures = Counter(re.sub(r"^\d+\.\s*", "", item["signature"]) for item in parsed)
        overload_ids = []
        for item in parsed:
            overload_id = function_id + "#overload-" + str(item["ordinal"])
            overload_ids.append(overload_id)
            parameter_ids = []
            for parameter in item["parameters"]:
                parameter_id = overload_id + "/parameter-" + str(parameter["position"])
                parameter_ids.append(parameter_id)
                default = parameter["default"]
                result["parameters"].append({
                    "id": parameter_id, "function_id": function_id, "overload_id": overload_id,
                    "families": families, "owner_kind": owner_kind, **parameter,
                    "type": type_expression(parameter["type_raw"], type_ids),
                    "binding_required": default["status"] == "not_declared_in_signature" and not parameter["receiver"],
                    "semantic_role": None, "unit": None, "constraints": None,
                    "semantics_verified": False, "native_call_verified": False,
                    "unverified": ["semantic_role", "unit", "constraints", "native_default", "native_call"],
                    "implementation": mapping, "provenance": origin, "source_doc_line": item["source_doc_line"],
                })
            return_id = overload_id + "/return"
            result["returns"].append({
                "id": return_id, "function_id": function_id, "overload_id": overload_id,
                "families": families, "owner_kind": owner_kind,
                "type": type_expression(item["return_type_raw"], type_ids),
                "semantics": None, "unit": None, "constraints": None,
                "semantics_verified": False, "native_call_verified": False,
                "unverified": ["semantics", "unit", "constraints", "native_call"],
                "implementation": mapping, "provenance": origin, "source_doc_line": item["source_doc_line"],
            })
            supplied = [p for p in item["parameters"] if not p["receiver"]]
            duplicate = signatures[re.sub(r"^\d+\.\s*", "", item["signature"])] > 1
            result["overloads"].append({
                "id": overload_id, "function_id": function_id, "ordinal": item["ordinal"],
                "families": families, "owner_kind": owner_kind, "signature": item["signature"],
                "parameter_ids": parameter_ids, "return_id": return_id,
                "minimum_declared_arguments": sum(p["default"]["status"] == "not_declared_in_signature" for p in supplied),
                "maximum_declared_arguments": len(supplied), "duplicate_observed_signature": duplicate,
                "signature_status": "parsed_runtime_docstring", "semantics_verified": False,
                "implementation": mapping, "provenance": origin, "source_doc_line": item["source_doc_line"],
                "unverified": SEMANTIC_GAPS + (["duplicate_overload_distinction"] if duplicate else []),
            })
        return overload_ids, issues

    for module, names in modules.items():
        if module == "ApiTypes":
            continue
        for name, observed in names.items():
            function_id = f"{module}.{name}"
            index, entry = api_by_id[function_id]
            origin = [provenance(RUNTIME, "modules", module, name), provenance(REGISTRY, "api_symbols", index)]
            mapping = implementation(entry)
            families = [entry["family"]]
            overload_ids, issues = add_signatures(function_id, name, observed, origin, families, mapping, "module_function")
            result["functions"].append({
                "id": function_id, "module": module, "name": name, "owner_kind": "module_function",
                "families": families, "observed_kind": observed["kind"], "callable_observed": observed["callable"],
                "raw_doc": observed.get("doc"), "overload_ids": overload_ids, "parse_issues": issues,
                "signature_inventory_complete": not issues, "source_status": entry["source_status"],
                "source_url": entry.get("source_url"), "disposition": entry["disposition"],
                "exposure_status": exposure(entry), "implementation": mapping, "provenance": origin,
                "semantics_verified": False, "unverified": SEMANTIC_GAPS,
            })

    for name, observed in modules["ApiTypes"].items():
        type_id = "ApiTypes." + name
        index, entry = types_by_id[type_id]
        is_class = observed["kind"] == "pybind11_type"
        members = observed.get("members", {})
        if sorted(members) != sorted(entry.get("members", [])):
            raise ValueError(f"Runtime and registry type members differ: {type_id}")
        origin = [provenance(RUNTIME, "modules", "ApiTypes", name), provenance(REGISTRY, "type_entries", index)]
        result["types"].append({
            "id": type_id, "name": name, "observed_kind": observed["kind"], "families": entry["families"],
            "kind": "class" if is_class else "enum_alias", "callable_observed": observed["callable"],
            "member_ids": [type_id + "." + member for member in members], "raw_doc": observed.get("doc"),
            "constructor_signature": None, "constructor_status": "not_observed" if is_class else "not_applicable",
            "alias_type_candidate": "ApiTypes." + observed["kind"] if not is_class else None,
            "alias_identity_verified": False, "value": None, "defaults": None,
            "implementation": implementation(entry), "exposure_status": "schema_dependency_only",
            "semantics_verified": False, "provenance": origin,
            "unverified": ["constructor", "defaults", "field_types", "units", "constraints"] if is_class else ["alias_identity", "numeric_value", "semantics"],
        })
        for member, member_observed in members.items():
            member_id = type_id + "." + member
            member_origin = [provenance(RUNTIME, "modules", "ApiTypes", name, "members", member), provenance(REGISTRY, "type_entries", index, "members", entry["members"].index(member))]
            mapping = {"status": "type_member_not_command_mapped", "command_ids": [],
                       "parent_type_command_ids": list(entry.get("command_ids", [])), "mapping_level": "none",
                       "overload_mapping_verified": False, "parameter_mapping_verified": False,
                       "execution_verified": False, "end_to_end_verified": False}
            kind = member_observed["kind"]
            member_kind = "method" if kind == "instancemethod" else "property" if kind == "property" else "enum_member"
            overload_ids, issues = [], []
            getter_type = None
            if member_kind == "method" or (member_kind == "property" and member_observed.get("doc")):
                owner_kind = "type_method" if member_kind == "method" else "property_getter"
                overload_ids, issues = add_signatures(member_id, member, member_observed, member_origin, entry["families"], mapping, owner_kind)
                if member_kind == "method":
                    result["functions"].append({
                        "id": member_id, "module": "ApiTypes", "parent_type_id": type_id, "name": member,
                        "owner_kind": owner_kind, "families": entry["families"], "observed_kind": kind,
                        "callable_observed": True, "raw_doc": member_observed.get("doc"), "overload_ids": overload_ids,
                        "parse_issues": issues, "signature_inventory_complete": not issues,
                        "source_status": "runtime_member_presence_observed", "source_url": None,
                        "disposition": "schema_dependency_candidate", "exposure_status": "unsupported_by_current_allowlist",
                        "implementation": mapping, "provenance": member_origin, "semantics_verified": False,
                        "unverified": SEMANTIC_GAPS,
                    })
                elif len(overload_ids) == 1:
                    getter_type = result["returns"][-1]["type"]
            result["members"].append({
                "id": member_id, "parent_type_id": type_id, "name": member, "families": entry["families"],
                "kind": member_kind, "observed_kind": kind, "raw_doc": member_observed.get("doc"),
                "getter_overload_ids": overload_ids if member_kind == "property" else [],
                "method_function_id": member_id if member_kind == "method" else None,
                "value_type": getter_type, "value_type_status": "getter_docstring_observed" if getter_type else "not_observed",
                "value": None, "default": {"status": "unobserved", "value": None},
                "writable": None, "unit": None, "constraints": None, "parse_issues": issues,
                "implementation": mapping, "provenance": member_origin, "semantics_verified": False,
                "unverified": ["value_type", "default", "writability", "unit", "constraints", "semantics"] if member_kind != "enum_member" else ["numeric_value", "semantics"],
            })

    for index, command in enumerate(registry["commands"]):
        result["command_contracts"].append({
            "id": command["kind"], "kind": command["kind"], "input_schema": command["input_schema"],
            "mutating": command["mutating"], "api_symbols": command.get("api_symbols", []),
            "implementation_status": command["implementation_status"],
            "execution_evidence_status": command["verification_status"],
            "execution_evidence_scope": "See registry command verification_evidence; no overload or parameter coverage implied",
            "overload_mapping_verified": False, "parameter_mapping_verified": False, "end_to_end_verified": False,
            "provenance": [provenance(REGISTRY, "commands", index)],
            "unverified": ["overload_mapping", "parameter_mapping", "complete_branch_coverage", "end_to_end"],
        })
    for group in ("manual_sources", "supplemental_sources"):
        for index, entry in enumerate(registry[group]):
            result["source_gaps"].append({
                "id": group + ":" + str(entry["id"]), "source_group": group, "source_id": entry["id"],
                "title": entry["title"], "url": entry["url"], "families": entry["families"],
                "body_sha256": entry.get("body_sha256"), "atomic_contract_extracted": False,
                "unverified": ["atomic_semantic_extraction", "build_platform_license_applicability", "native_or_ui_adapter"],
                "provenance": [provenance(REGISTRY, group, index)],
            })
    method_count = sum(item["owner_kind"] == "type_method" for item in result["functions"])
    module_overloads = [item for item in result["overloads"] if item["owner_kind"] == "module_function"]
    summary = {
        "runtime_api_symbols": len(api_ids), "type_method_functions": method_count,
        "functions": len(result["functions"]), "module_function_overloads": len(module_overloads),
        "type_method_overloads": sum(item["owner_kind"] == "type_method" for item in result["overloads"]),
        "property_getter_signatures": sum(item["owner_kind"] == "property_getter" for item in result["overloads"]),
        "overloads_and_getters": len(result["overloads"]), "parameter_atoms_including_receivers": len(result["parameters"]),
        "parameter_atoms_excluding_receivers": sum(not item["receiver"] for item in result["parameters"]),
        "declared_default_atoms": sum(item["default"]["status"] != "not_declared_in_signature" for item in result["parameters"]),
        "return_atoms": len(result["returns"]), "type_classes": sum(item["kind"] == "class" for item in result["types"]),
        "type_aliases": sum(item["kind"] == "enum_alias" for item in result["types"]),
        "type_members": len(result["members"]), "property_members": sum(item["kind"] == "property" for item in result["members"]),
        "enum_members": sum(item["kind"] == "enum_member" for item in result["members"]),
        "command_contracts": len(result["command_contracts"]),
        "command_bound_api_symbols": sum(bool(item["implementation"]["command_ids"]) for item in result["functions"]),
        "internal_symbols": sum(item["exposure_status"] == "unsupported_internal" for item in result["functions"]),
        "duplicate_observed_overload_rows": sum(item["duplicate_observed_signature"] for item in result["overloads"]),
        "source_articles_pending_semantic_extraction": len(result["source_gaps"]),
        "function_parse_issues": sum(len(item["parse_issues"]) for item in result["functions"]),
        "property_parse_issues": sum(len(item["parse_issues"]) for item in result["members"] if item["kind"] == "property"),
        "overload_execution_verified": 0, "parameter_semantics_verified": 0,
        "runtime_signature_inventory_complete": all(item["signature_inventory_complete"] for item in result["functions"]) and not any(item["parse_issues"] for item in result["members"] if item["kind"] == "property"),
        "atomic_semantic_inventory_complete": False, "full_autonomous_coverage": False,
    }
    document = {
        "schema_version": "1", "generated_from_checked_on": runtime["checked_on"],
        "host_profile": registry["host_profile"], "source_hashes": source_hashes,
        "coverage_note": "Complete structural inventory of the recorded public runtime snapshot. Binding signatures are observations, not verified API semantics. Registry command references do not prove overload/parameter execution. Manual and supplemental article contracts remain pending.",
        "summary": summary, **result,
    }
    validate_contracts(document)
    return document


def validate_contracts(document):
    """Check atom links, partition counts and conservative verification assertions."""
    ids = {}
    for group in GROUPS:
        records = document[group]
        ids[group] = {item["id"]: item for item in records}
        if len(ids[group]) != len(records):
            raise ValueError(f"Duplicate contract IDs in {group}")
    for function in document["functions"]:
        if any(item not in ids["overloads"] or ids["overloads"][item]["function_id"] != function["id"] for item in function["overload_ids"]):
            raise ValueError("Function has dangling or misbound overload")
    property_ids = {item["id"] for item in document["members"] if item["kind"] == "property"}
    used_parameters, used_returns, used_overloads, used_members = set(), set(), set(), set()
    for function in document["functions"]:
        used_overloads.update(function["overload_ids"])
    for member in document["members"]:
        if member["parent_type_id"] not in ids["types"]:
            raise ValueError("Member parent type is missing")
        if member["method_function_id"] and member["method_function_id"] not in ids["functions"]:
            raise ValueError("Member method function is missing")
        for overload_id in member["getter_overload_ids"]:
            if overload_id not in ids["overloads"] or ids["overloads"][overload_id]["function_id"] != member["id"]:
                raise ValueError("Property has dangling or misbound getter")
        used_overloads.update(member["getter_overload_ids"])
    if used_overloads != set(ids["overloads"]):
        raise ValueError("Orphan overload atoms")
    for overload in document["overloads"]:
        if overload["function_id"] not in ids["functions"] and overload["function_id"] not in property_ids:
            raise ValueError("Overload owner is not a function or property")
        if overload["implementation"]["execution_verified"] or overload["semantics_verified"]:
            raise ValueError("Signature observations cannot establish native semantics or overload execution")
        parameters = []
        for parameter_id in overload["parameter_ids"]:
            parameter = ids["parameters"].get(parameter_id)
            if parameter is None or parameter["overload_id"] != overload["id"] or parameter["function_id"] != overload["function_id"]:
                raise ValueError("Overload has dangling or misbound parameter")
            parameters.append(parameter)
            used_parameters.add(parameter_id)
        if [item["position"] for item in parameters] != list(range(len(parameters))):
            raise ValueError("Parameter positions are not contiguous")
        return_record = ids["returns"].get(overload["return_id"])
        if return_record is None or return_record["overload_id"] != overload["id"] or return_record["function_id"] != overload["function_id"]:
            raise ValueError("Overload has dangling or misbound return")
        used_returns.add(overload["return_id"])
    if used_parameters != set(ids["parameters"]) or used_returns != set(ids["returns"]):
        raise ValueError("Orphan parameter or return atoms")
    for type_record in document["types"]:
        if any(item not in ids["members"] or ids["members"][item]["parent_type_id"] != type_record["id"] for item in type_record["member_ids"]):
            raise ValueError("Type has dangling or misbound member")
        used_members.update(type_record["member_ids"])
    if used_members != set(ids["members"]):
        raise ValueError("Orphan member atoms")
    for parameter in document["parameters"]:
        if parameter["semantics_verified"] or parameter["native_call_verified"] or parameter["default"]["native_default_verified"]:
            raise ValueError("Parameter docstrings cannot establish native verification")
    for group in GROUPS:
        for record in document[group]:
            if record.get("semantics_verified") or record.get("native_call_verified"):
                raise ValueError("Source-only atoms cannot establish native verification")
            if not record["provenance"] or any(origin["source"] not in document["source_hashes"] or not origin["json_pointer"].startswith("/") for origin in record["provenance"]):
                raise ValueError("Missing source provenance")
            if any(command not in ids["command_contracts"] for command in record.get("implementation", {}).get("command_ids", [])):
                raise ValueError("Unknown implementation command binding")
    for command in document["command_contracts"]:
        if any(symbol not in ids["functions"] and symbol not in ids["types"] for symbol in command["api_symbols"]):
            raise ValueError("Unknown command API symbol reference")
    if document["summary"]["atomic_semantic_inventory_complete"] or document["summary"]["full_autonomous_coverage"]:
        raise ValueError("Source-only contracts cannot claim full semantic coverage")
    return True


def serialize(document):
    return json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--check", action="store_true", help="Validate sources and fail if the generated register is stale")
    args = parser.parse_args()
    output = args.output or args.root / OUTPUT
    document = build_contracts(args.root)
    data = serialize(document)
    if args.check:
        if not output.exists() or output.read_text(encoding="utf-8") != data:
            parser.exit(1, f"Atomic register is missing or stale: {output}\n")
    else:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(data, encoding="utf-8")
    print(json.dumps({"output": str(output), "checked": args.check, "summary": document["summary"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
