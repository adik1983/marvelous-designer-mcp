#!/usr/bin/env python3
"""Build the searchable inventory without turning source presence into coverage."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def commands_from_manifest(manifest):
    commands = manifest.get("commands", []) if isinstance(manifest, dict) else manifest
    if isinstance(commands, dict):
        return [dict(value, kind=key) for key, value in commands.items()]
    if not isinstance(commands, list):
        raise ValueError("commands.json must contain commands array or object")
    return commands


def checked_execution_evidence(root: Path):
    """Accept only records tied to stable successful host-result snapshots and hashes."""
    manifest_path = root / "capabilities/execution-evidence.json"
    if not manifest_path.exists():
        return []
    manifest = read_json(manifest_path)
    if manifest.get("schema_version") != "1":
        raise ValueError("Unsupported execution evidence schema")
    records = manifest.get("records", [])
    for record in records:
        evidence = (root / record["evidence_file"]).resolve()
        if not evidence.is_relative_to(root.resolve()):
            raise ValueError("Execution evidence must remain within workspace")
        if hashlib.sha256(evidence.read_bytes()).hexdigest() != record["evidence_sha256"]:
            raise ValueError(f"Execution evidence hash mismatch: {evidence.name}")
        job = read_json(evidence)
        index = record["step_index"]
        if isinstance(index, bool) or not isinstance(index, int) or index < 0:
            raise ValueError("Execution evidence step index must be nonnegative integer")
        if index >= len(job.get("command_kinds", [])) or index >= len(job.get("results", [])):
            raise ValueError("Execution evidence step index is outside result snapshot")
        if job.get("status") != "succeeded" or job["command_kinds"][index] != record["command_kind"]:
            raise ValueError("Execution evidence does not match successful command")
        step = job["results"][index]
        level = step.get("verification", {}).get("level")
        if step.get("status") != "succeeded" or level not in {"verified", "observed"}:
            raise ValueError("Execution evidence lacks completed native step observations")
        if record.get("native_verification_level") != level:
            raise ValueError("Execution evidence native observation level mismatch")
        if not isinstance(record.get("scope"), str) or not record["scope"]:
            raise ValueError("Execution evidence requires a concrete verification scope")
    return records


def host_profile(root):
    """Pinned host from config/host.json (shared with the server and the dispatcher)."""
    host = json.loads((root / "config/host.json").read_text())
    return {"application": host["application"], "version": "%(major)s.%(minor)s.%(patch)s" % host,
            "revision": host.get("revision"), "platform": host["platform"], "bundle_id": host["bundle_id"]}


def build_registry(root: Path = ROOT):
    audit = root / "research/final-audit"
    api = read_json(audit / "api-plan-index.json")["entries"]
    types = read_json(audit / "types-plan-index.json")["entries"]
    manual = read_json(audit / "manual-plan-index.json")["articles"]
    supplemental = read_json(audit / "supplemental-plan-index.json")["articles"]
    details = read_json(audit / "runtime-details.json")["modules"]
    commands_path = root / "bridge/commands.json"
    manifest = read_json(commands_path) if commands_path.exists() else {"commands": []}
    commands = commands_from_manifest(manifest)
    executions = checked_execution_evidence(root)
    references = {}
    seen = set()
    known_symbols = {item["id"] for item in api}
    known_types = {item["id"] for item in types}
    type_references = {}
    normalized_commands = []
    for item in commands:
        kind = item.get("kind") or item.get("id")
        if not kind or kind in seen:
            raise ValueError(f"Missing or duplicate command kind: {kind!r}")
        seen.add(kind)
        symbols = item.get("api_symbols", [])
        if not isinstance(symbols, list) or any(s not in known_symbols | known_types for s in symbols):
            raise ValueError(f"Unknown API reference in {kind}: {symbols!r}")
        for symbol in symbols:
            if symbol in known_symbols:
                references.setdefault(symbol, []).append(kind)
            else:
                type_references.setdefault(symbol, []).append(kind)
        command_evidence = [record for record in executions if record["command_kind"] == kind]
        normalized_commands.append({
            **item,
            "kind": kind,
            "implementation_status": "implemented_allowlisted_command",
            "verification_status": "execution_verified_scoped" if command_evidence else "requires_live_evidence",
            "execution_verified": bool(command_evidence),
            "end_to_end_verified": False,
            "verification_evidence": command_evidence,
        })
    if any(record["command_kind"] not in seen for record in executions):
        raise ValueError("Execution evidence references a command outside the current catalog")
    decisions_path = root / "capabilities/coverage-decisions.json"
    decisions = read_json(decisions_path) if decisions_path.exists() else {"excluded": {}, "superseded": {}}
    for symbol in list(decisions["excluded"]) + list(decisions["superseded"]):
        if symbol not in known_symbols:
            raise ValueError(f"Coverage decision for unknown symbol {symbol}")
        if symbol in references:
            raise ValueError(f"Coverage decision for bound symbol {symbol}")

    def coverage(symbol):
        """command_bound, alias_covered (W wide-string twin or superseded overload bound), excluded or open."""
        if symbol in references:
            return "command_bound", None
        if symbol in decisions["excluded"]:
            return "excluded", decisions["excluded"][symbol]
        replacement = decisions["superseded"].get(symbol)
        if replacement in references:
            return "alias_covered", {"alias_of": replacement, "kind": "superseded_overload"}
        twin = symbol[:-1] if symbol.endswith("W") else symbol + "W"
        if twin in references:
            return "alias_covered", {"alias_of": twin, "kind": "wide_string_twin"}
        return "open", None

    # Bindings that are constant no-ops in the pinned build (static slot analysis, config/host.json).
    stubbed = set(json.loads((root / "config/host.json").read_text()).get("stubbed_api", []))
    entries = []
    for entry in api:
        bound = references.get(entry["id"], [])
        status, decision = coverage(entry["id"])
        entries.append({
            **entry,
            "signature": details[entry["module"]][entry["name"]].get("doc"),
            "source_evidence": "research/final-audit/api-plan-index.json",
            "runtime_evidence": "research/final-audit/runtime-details.json",
            "command_ids": bound,
            "bound_commands_execution_verified": [kind for kind in bound if any(record["command_kind"] == kind for record in executions)],
            "execution_verification_scope": "Concrete bound-command testcases only; this does not establish execution of every symbol overload or branch",
            "implementation_status": "command_bound" if bound else "not_implemented",
            "coverage_status": status,
            "coverage_decision": decision,
            "host_runtime_status": "constant_stub" if entry["name"] in stubbed else "implemented_or_unchecked",
            "verification_status": "runtime_presence_observed",
            "end_to_end_verified": False,
        })
    source_paths = [
        audit / "api-plan-index.json", audit / "types-plan-index.json",
        audit / "manual-plan-index.json", audit / "supplemental-plan-index.json",
        audit / "runtime-details.json",
    ]
    source_paths.append(root / "config/host.json")
    if decisions_path.exists():
        source_paths.append(decisions_path)
    if commands_path.exists():
        source_paths.append(commands_path)
    if (root / "capabilities/execution-evidence.json").exists():
        source_paths.append(root / "capabilities/execution-evidence.json")
    return {
        "schema_version": "1",
        "generated_on": "2026-10-07",
        "host_profile": host_profile(root),
        "coverage_note": (
            "API names, type members and source articles are separate inventory denominators, "
            "not unique end-user functions. Command binding proves implementation only. "
            "Live evidence is published separately; unbound variants and semantic gaps remain open."
        ),
        "summary": {
            "runtime_api_symbols": len(entries),
            "documented_api_symbols": sum(e["source_status"] == "documented_and_runtime_present" for e in entries),
            "raw_symbols_bound_to_commands": len(references),
            "coverage": {status: sum(e["coverage_status"] == status for e in entries)
                         for status in ("command_bound", "alias_covered", "excluded", "open")},
            "open_symbols": sorted(e["id"] for e in entries if e["coverage_status"] == "open"),
            "host_stubbed_symbols": sorted(e["id"] for e in entries if e["host_runtime_status"] == "constant_stub"),
            "implemented_commands": len(normalized_commands),
            "execution_verified_commands": sum(command["execution_verified"] for command in normalized_commands),
            "successful_host_execution_records": len(executions),
            "end_to_end_verified_commands_in_registry": 0,
            "end_to_end_verified_symbols_in_registry": 0,
            "type_entries_and_aliases": len(types),
            "type_classes": sum(bool(e["is_class"]) for e in types),
            "public_type_members": sum(len(e["members"]) for e in types),
            "manual_sources": len(manual),
            "supplemental_sources": len(supplemental),
            "atomic_semantic_inventory_complete": False,
            "full_autonomous_coverage": False,
            "studio_quality_verified": False,
        },
        "source_hashes": {
            str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in source_paths
        },
        "commands": normalized_commands,
        "api_symbols": entries,
        "type_entries": [
            {**entry, "command_ids": type_references.get(entry["id"], []),
             "implementation_status": "schema_candidate", "end_to_end_verified": False}
            for entry in types
        ],
        "manual_sources": manual,
        "supplemental_sources": [
            {**entry, "end_to_end_verified": False} for entry in supplemental
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "capabilities/registry.json")
    args = parser.parse_args()
    registry = build_registry()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(registry, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(args.output), "summary": registry["summary"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
