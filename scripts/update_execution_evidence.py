#!/usr/bin/env python3
"""Propose or append scoped successful live-job steps without promoting partial jobs.

Default operation is read-only. --write commits an append-only, hash-checked
manifest update. Native APIs, runtime jobs and source snapshots are never changed.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import tempfile

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = "capabilities/execution-evidence.json"
CATALOG = "bridge/commands.json"
LIVE = "evidence/live"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def safe_file(root, path, within=None):
    path = Path(path)
    path = root / path if not path.is_absolute() else path
    if path.is_symlink():
        raise ValueError("Evidence paths cannot be symbolic links")
    resolved = path.resolve()
    if not resolved.is_relative_to(within or root) or not resolved.is_file():
        raise ValueError("Evidence path must be a regular file inside the required workspace directory")
    return resolved


def registry_validator():
    spec = importlib.util.spec_from_file_location("execution_registry_validator", Path(__file__).with_name("generate_registry.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def record_key(record):
    return record["evidence_file"], record["step_index"]


def scoped_record(source, source_hash, job, index):
    step = job["results"][index]
    kind, level = job["command_kinds"][index], step["verification"]["level"]
    checks = step["verification"].get("checks", [])
    if not isinstance(checks, list) or any(not isinstance(check, str) for check in checks):
        raise ValueError(f"Invalid native verification check list in {source}")
    source_scope = step["verification"].get("scope")
    if source_scope is not None and not isinstance(source_scope, str):
        raise ValueError(f"Invalid native verification scope in {source}")
    arguments_hash = step.get("arguments_hash")
    if arguments_hash is not None and (not isinstance(arguments_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", arguments_hash)):
        raise ValueError(f"Invalid native arguments hash in {source}")
    scope = (
        f"Concrete saved successful job {job['operation_id']}, zero-based step {index}, command {kind}; "
        f"native observation level {level}; saved checks: {', '.join(checks) if checks else 'not declared'}. "
        f"Source scope: {source_scope or 'not declared'}. "
        "This input/testcase only; complete variants/overloads, complete content roundtrip, fit, convergence and studio quality unverified."
    )
    return {"command_kind": kind, "operation_id": step["operation_id"],
            "job_operation_id": job["operation_id"], "evidence_file": source, "evidence_sha256": source_hash,
            "step_index": index, "native_verification_level": level,
            "native_arguments_hash": arguments_hash, "native_checks": checks,
            "source_verification_scope": source_scope, "scope": scope,
            "execution_verified": True, "end_to_end_verified": False}


def build_update(root=ROOT, evidence_files=None):
    root = Path(root).resolve()
    manifest_path = safe_file(root, MANIFEST)
    catalog_path = safe_file(root, CATALOG)
    before_bytes, catalog_bytes = manifest_path.read_bytes(), catalog_path.read_bytes()
    manifest, catalog = json.loads(before_bytes), json.loads(catalog_bytes)
    if not isinstance(manifest, dict) or manifest.get("schema_version") != "1" or not isinstance(manifest.get("records"), list):
        raise ValueError("An existing execution-evidence manifest with schema_version=1 and records is required")
    validator = registry_validator()
    commands = validator.commands_from_manifest(catalog)
    known_commands = {command.get("kind", command.get("id")) for command in commands}
    if None in known_commands or len(known_commands) != len(commands):
        raise ValueError("Catalog has missing or duplicate command names")
    # Reuse the authoritative compatibility check for all existing evidence rows.
    checked = validator.checked_execution_evidence(root)
    if checked != manifest["records"]:
        raise ValueError("Evidence manifest changed while validating existing records")
    existing_by_source, existing_by_operation = {}, {}
    inputs = {MANIFEST: digest(before_bytes), CATALOG: digest(catalog_bytes)}
    for record in manifest["records"]:
        if record["command_kind"] not in known_commands:
            raise ValueError("Existing execution evidence references an unknown command")
        if record.get("end_to_end_verified"):
            raise ValueError("Scoped execution evidence cannot claim complete end-to-end verification")
        key = record_key(record)
        operation_key = record.get("operation_id"), record["command_kind"]
        if key in existing_by_source or operation_key in existing_by_operation:
            raise ValueError("Existing evidence manifest has duplicate source or operation records")
        existing_by_source[key], existing_by_operation[operation_key] = record, record
        # A selected new snapshot must not weaken the commit guard for old rows.
        # All historical sources validated above remain bound to this proposal.
        source = record["evidence_file"]
        if source in inputs and inputs[source] != record["evidence_sha256"]:
            raise ValueError("Existing evidence sources have inconsistent hashes")
        inputs[source] = record["evidence_sha256"]
    live_root = (root / LIVE).resolve()
    if not live_root.is_relative_to(root):
        raise ValueError("Live evidence directory must remain inside workspace")
    all_files = evidence_files is None
    paths = sorted(live_root.glob("*.json")) if all_files else sorted({safe_file(root, path, live_root) for path in evidence_files})
    additions, excluded, unchanged_steps = [], [], 0
    for raw_path in paths:
        path = safe_file(root, raw_path, live_root)
        source = str(path.relative_to(root))
        data = path.read_bytes()
        source_hash = digest(data)
        inputs[source] = source_hash
        try:
            job = json.loads(data)
        except (UnicodeError, json.JSONDecodeError) as error:
            raise ValueError(f"Invalid JSON live evidence: {source}") from error
        if not isinstance(job, dict) or "status" not in job or "results" not in job:
            excluded.append({"evidence_file": source, "reason": "not_a_job_result_snapshot"})
            continue
        if job["status"] != "succeeded":
            results = job.get("results", [])
            excluded.append({"evidence_file": source, "evidence_sha256": source_hash,
                             "reason": "job_not_succeeded", "job_status": job["status"],
                             "successful_step_indices_not_promoted": [index for index, step in enumerate(results) if isinstance(step, dict) and step.get("status") == "succeeded"] if isinstance(results, list) else []})
            continue
        if "command_kinds" not in job and isinstance(job.get("commands"), list):
            # Runtime journals can carry their command-name array in `commands`.
            # Keep their original bytes as negative/unclassified source evidence;
            # only a separately saved canonical MCP view can contribute rows.
            excluded.append({"evidence_file": source, "evidence_sha256": source_hash,
                             "reason": "raw_runtime_snapshot_requires_mcp_view"})
            continue
        kinds, results = job.get("command_kinds"), job.get("results")
        if not isinstance(kinds, list) or not kinds or not isinstance(results, list) or len(kinds) != len(results):
            raise ValueError(f"Succeeded job has missing or inconsistent command/step arrays: {source}")
        if any(not isinstance(kind, str) or kind not in known_commands for kind in kinds):
            raise ValueError(f"Succeeded evidence job references an unknown command: {source}")
        if not isinstance(job.get("operation_id"), str) or not job["operation_id"]:
            raise ValueError(f"Succeeded job lacks concrete operation identity: {source}")
        if "step_count" in job and (isinstance(job["step_count"], bool) or job["step_count"] != len(kinds)):
            raise ValueError(f"Succeeded job step_count differs from arrays: {source}")
        if "commands" in job and (not isinstance(job["commands"], list) or len(job["commands"]) != len(kinds) or any(not isinstance(command, dict) or command.get("kind") != kind for command, kind in zip(job["commands"], kinds))):
            raise ValueError(f"Saved command inputs differ from command_kinds: {source}")
        if any(not isinstance(step, dict) or step.get("status") != "succeeded" or not isinstance(step.get("verification"), dict) or step["verification"].get("level") not in {"verified", "observed"} for step in results):
            excluded.append({"evidence_file": source, "evidence_sha256": source_hash,
                             "reason": "inconsistent_successful_job_or_unverified_step"})
            continue
        if any(not isinstance(step.get("operation_id"), str) or not step["operation_id"] for step in results):
            raise ValueError(f"Succeeded step lacks concrete operation identity: {source}")
        if len({step["operation_id"] for step in results}) != len(results):
            raise ValueError(f"Duplicate step operation identities in successful job: {source}")
        for index in range(len(kinds)):
            key = source, index
            existing = existing_by_source.get(key)
            if existing:
                if existing["evidence_sha256"] != source_hash or existing.get("operation_id") != results[index]["operation_id"]:
                    raise ValueError(f"Existing evidence source or operation identity changed: {source}")
                unchanged_steps += 1
                continue
            record = scoped_record(source, source_hash, job, index)
            operation_key = record["operation_id"], record["command_kind"]
            alias = existing_by_operation.get(operation_key)
            if alias:
                if alias["evidence_sha256"] != source_hash:
                    raise ValueError(f"Conflicting snapshots reuse an operation identity: {source}")
                excluded.append({"evidence_file": source, "reason": "duplicate_snapshot_alias", "step_index": index})
                continue
            additions.append(record)
            existing_by_source[key], existing_by_operation[operation_key] = record, record
    updated = copy.deepcopy(manifest)
    updated["records"].extend(additions)
    for source, expected in inputs.items():
        if digest(safe_file(root, source).read_bytes()) != expected:
            raise ValueError(f"Evidence proposal source changed during scan: {source}")
    if all_files and [str(path.resolve().relative_to(root)) for path in sorted(live_root.glob("*.json"))] != [str(path.resolve().relative_to(root)) for path in paths]:
        raise ValueError("Live evidence file set changed during scan; regenerate proposal")
    return {"manifest": updated, "additions": additions, "excluded": excluded,
            "existing_records": len(manifest["records"]), "unchanged_steps": unchanged_steps,
            "source_hashes": inputs, "all_files": all_files,
            "scanned_files": [str(path.resolve().relative_to(root)) for path in paths],
            "source_authenticity": "Operator-maintained live snapshot directory; no native reexecution or independent host authentication"}


def apply_update(proposal, root=ROOT, before_replace=None):
    """Commit only if manifest, catalog, source snapshots and scanned file set persist."""
    root = Path(root).resolve()
    path = safe_file(root, MANIFEST)
    if not proposal["additions"]:
        return False
    data = (json.dumps(proposal["manifest"], ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    descriptor, temporary_name = tempfile.mkstemp(prefix=".execution-evidence-", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            os.fchmod(stream.fileno(), stat.S_IMODE(path.stat().st_mode))
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if before_replace:
            before_replace()
        for source, expected in proposal["source_hashes"].items():
            source_path = safe_file(root, source)
            if digest(source_path.read_bytes()) != expected:
                raise ValueError(f"Evidence proposal source changed before commit: {source}")
        if proposal["all_files"]:
            current_files = [str(source.resolve().relative_to(root)) for source in sorted((root / LIVE).glob("*.json"))]
            if current_files != proposal["scanned_files"]:
                raise ValueError("Live evidence file set changed before commit; regenerate proposal")
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        if digest(path.read_bytes()) != digest(data):
            raise ValueError("Evidence manifest changed after commit; no unsafe automatic rollback attempted")
    finally:
        temporary.unlink(missing_ok=True)
    return True


def summary(proposal, mode, written=False):
    return {"mode": mode, "written": written, "existing_records": proposal["existing_records"],
            "proposed_records": len(proposal["additions"]), "result_records": len(proposal["manifest"]["records"]),
            "scanned_files": len(proposal["scanned_files"]), "unchanged_steps": proposal["unchanged_steps"],
            "proposed_command_kinds": sorted({record["command_kind"] for record in proposal["additions"]}),
            "excluded": proposal["excluded"], "end_to_end_verified": False,
            "source_authenticity": proposal["source_authenticity"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--evidence-file", type=Path, action="append", help="Select an existing file under evidence/live instead of scanning all JSON snapshots")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Read-only proposal (the default)")
    mode.add_argument("--check", action="store_true", help="Validate and fail if successful eligible steps have not been registered")
    mode.add_argument("--write", action="store_true", help="Explicitly commit the validated append-only proposal")
    args = parser.parse_args()
    try:
        proposal = build_update(args.root, args.evidence_file)
        written = apply_update(proposal, args.root) if args.write else False
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.exit(2, "Evidence update refused: " + str(error) + "\n")
    print(json.dumps(summary(proposal, "write" if args.write else "check" if args.check else "dry-run", written), ensure_ascii=False))
    if args.check and proposal["additions"]:
        parser.exit(1)


if __name__ == "__main__":
    main()
