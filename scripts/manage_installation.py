#!/usr/bin/env python3
"""Diagnose this workspace or manage one explicitly selected local MCP config entry.

Python 3.11 standard library only. No default global config path, native calls,
asset cleanup, broker startup, model changes or configuration value disclosure.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager
import copy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import tomllib
import uuid

ROOT = Path(__file__).resolve().parents[1]
SERVER = "marvelous_designer"
OWNER = "marvelous-designer-mcp"
TERMINAL = {"succeeded", "failed", "partial", "cancelled", "resolved"}
MAX_CONFIG_BYTES = 16 * 1024 * 1024


class InstallationError(ValueError):
    pass


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def local_path(path):
    path = Path(path).expanduser().absolute()
    if path.is_symlink():
        raise InstallationError("Refusing a symbolic-link target")
    return path


def snapshot(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return {"exists": False, "data": b"", "sha256": None, "identity": None, "mode": 0o600}
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise InstallationError("Config, backup and receipt targets must be regular files without hard links")
    if info.st_size > MAX_CONFIG_BYTES:
        raise InstallationError("Configuration exceeds the supported size budget")
    data = path.read_bytes()
    after = path.lstat()
    identity = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_mode)
    if identity != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_mode):
        raise InstallationError("File changed while reading; retry after the external writer completes")
    return {"exists": True, "data": data, "sha256": sha256(data), "identity": identity,
            "mode": stat.S_IMODE(info.st_mode)}


def guard_expected(before, expected):
    if expected is not None and expected != (before["sha256"] if before["exists"] else "missing"):
        raise InstallationError("Expected config hash differs; refusing external changes")


def atomic_write(path, data, before, mode=None, before_replace=None):
    """Use a sibling temp file, fsync and optimistic byte/stat checks before replace."""
    descriptor, name = tempfile.mkstemp(prefix="." + path.name + ".marvelous-", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            os.fchmod(stream.fileno(), before["mode"] if mode is None else mode)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if before_replace:
            before_replace()
        current = snapshot(path)
        if current["exists"] != before["exists"] or current["sha256"] != before["sha256"] or current["identity"] != before["identity"]:
            raise InstallationError("Config changed before commit; no replacement was made")
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        if snapshot(path)["sha256"] != sha256(data):
            raise InstallationError("External writer changed config after commit; no unsafe full-file rollback was attempted")
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def config_lock(path):
    lock = path.parent / ("." + path.name + ".marvelous-mcp.lock")
    descriptor = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise InstallationError("Invalid config lock file")
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


def private_directory(path):
    path = local_path(path)
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = path.stat()
    if not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode) & 0o077:
        raise InstallationError("Backup directory must be private (mode 0700); choose a new private directory")
    return path


def no_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InstallationError("Duplicate JSON keys are not supported")
        result[key] = value
    return result


def parse_config(data, host):
    try:
        text = data.decode("utf-8")
        parsed = json.loads(text, object_pairs_hook=no_duplicate_keys) if host == "claude" else tomllib.loads(text)
    except (UnicodeError, json.JSONDecodeError, tomllib.TOMLDecodeError) as error:
        raise InstallationError("Invalid UTF-8 or config syntax; no values were printed") from error
    if not isinstance(parsed, dict):
        raise InstallationError("Config root must be an object/table")
    parent = parsed.get("mcpServers" if host == "claude" else "mcp_servers", {})
    if not isinstance(parent, dict):
        raise InstallationError("MCP server container must be an object/table")
    return text, parsed


def json_object_spans(text, start=0):
    decoder = json.JSONDecoder()
    cursor = start
    while cursor < len(text) and text[cursor].isspace():
        cursor += 1
    if cursor >= len(text) or text[cursor] != "{":
        raise InstallationError("Expected JSON object")
    opening, entries = cursor, []
    cursor += 1
    while True:
        while text[cursor].isspace():
            cursor += 1
        if text[cursor] == "}":
            return opening, cursor, entries
        key_start = cursor
        key, cursor = decoder.raw_decode(text, cursor)
        while text[cursor].isspace():
            cursor += 1
        if text[cursor] != ":":
            raise InstallationError("Invalid JSON object separator")
        cursor += 1
        while text[cursor].isspace():
            cursor += 1
        value_start = cursor
        _, cursor = decoder.raw_decode(text, cursor)
        entries.append({"key": key, "key_start": key_start, "value_start": value_start, "value_end": cursor})
        while text[cursor].isspace():
            cursor += 1
        if text[cursor] == ",":
            cursor += 1
        elif text[cursor] == "}":
            return opening, cursor, entries
        else:
            raise InstallationError("Invalid JSON object termination")


def json_patch_member(text, object_start, key, value, remove=False):
    opening, closing, entries = json_object_spans(text, object_start)
    found = next((index for index, entry in enumerate(entries) if entry["key"] == key), None)
    if found is not None:
        entry = entries[found]
        if not remove:
            replacement = json.dumps(value, ensure_ascii=False, allow_nan=False)
            return text[:entry["value_start"]] + replacement + text[entry["value_end"]:]
        if len(entries) == 1:
            start, end = entry["key_start"], entry["value_end"]
        elif found < len(entries) - 1:
            start, end = entry["key_start"], entries[found + 1]["key_start"]
        else:
            start, end = entries[found - 1]["value_end"], entry["value_end"]
        return text[:start] + text[end:]
    if remove:
        return text
    insertion = json.dumps(key) + ": " + json.dumps(value, ensure_ascii=False, allow_nan=False)
    at = entries[-1]["value_end"] if entries else opening + 1
    return text[:at] + (", " if entries else "") + insertion + text[at:]


def json_entry_patch(text, value, remove=False, remove_empty_parent=False):
    _, _, entries = json_object_spans(text)
    parent = next((entry for entry in entries if entry["key"] == "mcpServers"), None)
    if parent is None:
        return text if remove else json_patch_member(text, 0, "mcpServers", {SERVER: value})
    changed = json_patch_member(text, parent["value_start"], SERVER, value, remove)
    if remove and remove_empty_parent and not json.loads(changed)["mcpServers"]:
        changed = json_patch_member(changed, 0, "mcpServers", None, remove=True)
    return changed


def probe_header_path(line):
    """Use tomllib to parse quoted/dotted header keys, never split them heuristically."""
    try:
        parsed = tomllib.loads(line + "\n__marvelous_header_probe__ = 1\n")
    except tomllib.TOMLDecodeError:
        return None

    def find(node, path=()):
        if isinstance(node, dict):
            if "__marvelous_header_probe__" in node:
                return path
            for key, value in node.items():
                found = find(value, path + (key,))
                if found is not None:
                    return found
        elif isinstance(node, list):
            for value in node:
                found = find(value, path)
                if found is not None:
                    return found
        return None

    return find(parsed)


def toml_sections(text):
    """Find actual headers while ignoring strings, comments and multiline arrays."""
    headers, offset, quote, triple, depth = [], 0, None, False, 0
    for line in text.splitlines(keepends=True):
        if quote is None and depth == 0 and line.lstrip().startswith("["):
            path = probe_header_path(line)
            if path is not None:
                headers.append((offset, path))
                offset += len(line)
                continue
        index = 0
        while index < len(line):
            char = line[index]
            if quote:
                if quote == '"' and char == "\\":
                    index += 2
                    continue
                terminator = quote * (3 if triple else 1)
                if line.startswith(terminator, index):
                    index += len(terminator)
                    if triple:
                        # TOML permits one or two content quotes at a closing delimiter.
                        while index < len(line) and line[index] == quote:
                            index += 1
                    quote, triple = None, False
                    continue
            elif char == "#":
                break
            elif char in "\"'":
                quote = char
                triple = line.startswith(char * 3, index)
                index += 3 if triple else 1
                continue
            elif char in "[{":
                depth += 1
            elif char in "]}":
                depth -= 1
            index += 1
        offset += len(line)
    return [{"start": start, "end": headers[index + 1][0] if index + 1 < len(headers) else len(text), "path": path}
            for index, (start, path) in enumerate(headers)]


def toml_owned_sections(text):
    return [section for section in toml_sections(text) if section["path"][:2] == ("mcp_servers", SERVER)]


def toml_remove_sections(text):
    sections = toml_owned_sections(text)
    fragments = [text[section["start"]:section["end"]] for section in sections]
    for section in reversed(sections):
        text = text[:section["start"]] + text[section["end"]:]
    return text, fragments


def toml_append(text, fragment):
    if not fragment:
        return text
    return text + ("" if not text else "\n" if text.endswith("\n") else "\n\n") + fragment


def resolve_node(node=None):
    if node is not None:
        candidates = [Path(node).expanduser()]
    elif os.environ.get("MARVELOUS_NODE"):
        candidates = [Path(os.environ["MARVELOUS_NODE"]).expanduser()]
    else:
        bundled = Path.home() / ".cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node"
        candidates = [bundled]
        found = shutil.which("node")
        if found:
            candidates.append(Path(found))
    for candidate in candidates:
        if candidate.is_absolute() and candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate.resolve()
    raise InstallationError("No absolute executable Node binary was resolved; provide --node ABS for Claude")


def desired_entry(workspace, host, node=None):
    if host == "claude":
        if node is None or not Path(node).is_absolute():
            raise InstallationError("Claude requires an absolute direct Node executable")
        return {"command": str(node), "args": [str(workspace / "dist/server.js")]}
    return {"command": str(workspace / "bin/marvelous-mcp"), "startup_timeout_sec": 10, "tool_timeout_sec": 130}


def canonical_toml(entry):
    return f"[mcp_servers.{SERVER}]\ncommand = {json.dumps(entry['command'], ensure_ascii=False)}\nstartup_timeout_sec = 10\ntool_timeout_sec = 130\n"


def foreign_fields(parsed, host):
    cloned = copy.deepcopy(parsed)
    key = "mcpServers" if host == "claude" else "mcp_servers"
    if key in cloned:
        cloned[key].pop(SERVER, None)
        if not cloned[key]:
            cloned.pop(key)
    return cloned


def plan_configure(before, host, workspace, replace=False, node=None):
    data = before["data"] if before["exists"] else b"{}\n" if host == "claude" else b""
    text, parsed = parse_config(data, host)
    parent_key = "mcpServers" if host == "claude" else "mcp_servers"
    parent = parsed.get(parent_key, {})
    entry = desired_entry(workspace, host, node)
    if SERVER in parent and parent[SERVER] == entry:
        return {"changed": False, "data": before["data"], "entry": entry}
    if SERVER in parent and not replace:
        raise InstallationError("An existing marvelous_designer entry differs; use --replace only after explicit review")
    fragments = []
    if host == "claude":
        changed = json_entry_patch(text, entry)
    else:
        stripped, fragments = toml_remove_sections(text)
        if SERVER in parent and not fragments:
            raise InstallationError("Existing Codex server uses inline/dotted value layout; regular table headers are required for safe edits")
        changed = toml_append(stripped, canonical_toml(entry))
    _, after = parse_config(changed.encode("utf-8"), host)
    if foreign_fields(parsed, host) != foreign_fields(after, host):
        raise InstallationError("Proposed edit changes unrelated config fields")
    return {"changed": True, "data": changed.encode("utf-8"), "entry": entry,
            "before_entry_present": SERVER in parent, "before_entry": parent.get(SERVER),
            "before_parent_present": parent_key in parsed, "before_toml_fragments": fragments}


def configure(config_path, host, workspace=ROOT, backup_dir=None, replace=False, expected_sha256=None,
              dry_run=False, before_replace=None, node=None):
    if host not in {"claude", "codex"}:
        raise InstallationError("Unsupported client host")
    workspace = Path(workspace).resolve()
    config = local_path(config_path)
    chosen_node = resolve_node(node) if host == "claude" else None
    if host == "claude":
        if not (workspace / "dist/server.js").is_file():
            raise InstallationError("Compiled server is missing; build the workspace first")
    else:
        if node is not None:
            raise InstallationError("--node applies to direct Claude startup; Codex uses the workspace launcher")
        launcher = workspace / "bin/marvelous-mcp"
        if not launcher.is_file() or not os.access(launcher, os.X_OK):
            raise InstallationError("Workspace MCP launcher is missing or not executable")
    before = snapshot(config)
    guard_expected(before, expected_sha256)
    plan = plan_configure(before, host, workspace, replace, chosen_node)
    common = {"action": "configure", "host": host, "config_path": str(config), "server": SERVER,
              "before_sha256": before["sha256"], "after_sha256": sha256(plan["data"]) if plan["changed"] else before["sha256"],
              "changed": plan["changed"], "dry_run": dry_run}
    if dry_run or not plan["changed"]:
        return common
    config.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with config_lock(config):
        current = snapshot(config)
        if current["sha256"] != before["sha256"] or current["identity"] != before["identity"]:
            raise InstallationError("Config changed while acquiring installation lock")
        directory = private_directory(backup_dir or workspace / "runtime/installation-backups")
        token = uuid.uuid4().hex
        backup = directory / ("config-" + token + ".before")
        receipt_path = directory / ("install-" + token + ".json")
        atomic_write(backup, before["data"], snapshot(backup), mode=0o600)
        receipt = {"schema_version": "1", "owner": OWNER, "state": "prepared", "host": host,
                   "workspace": str(workspace), "config_path": str(config), "server": SERVER,
                   "node_path": str(chosen_node) if chosen_node else None,
                   "before_config_existed": before["exists"], "before_sha256": before["sha256"],
                   "after_sha256": sha256(plan["data"]), "backup_path": str(backup),
                   "backup_sha256": sha256(before["data"]), "installed_entry": plan["entry"],
                   "before_entry_present": plan["before_entry_present"], "before_entry": plan["before_entry"],
                   "before_parent_present": plan["before_parent_present"], "before_toml_fragments": plan["before_toml_fragments"],
                   "installed_toml_fragments": [plan["data"].decode("utf-8")[section["start"]:section["end"]] for section in toml_owned_sections(plan["data"].decode("utf-8"))] if host == "codex" else []}
        atomic_write(receipt_path, (json.dumps(receipt, ensure_ascii=False, indent=2) + "\n").encode(), snapshot(receipt_path), mode=0o600)
        atomic_write(config, plan["data"], before, before_replace=before_replace)
        receipt["state"] = "committed"
        atomic_write(receipt_path, (json.dumps(receipt, ensure_ascii=False, indent=2) + "\n").encode(), snapshot(receipt_path), mode=0o600)
        return {**common, "backup_path": str(backup), "receipt_path": str(receipt_path)}


def read_receipt(receipt_path, config, host, workspace):
    path = local_path(receipt_path)
    receipt_snapshot = snapshot(path)
    if not receipt_snapshot["exists"] or receipt_snapshot["mode"] & 0o077:
        raise InstallationError("Installation receipt is missing or is not private")
    try:
        receipt = json.loads(receipt_snapshot["data"])
    except (UnicodeError, json.JSONDecodeError) as error:
        raise InstallationError("Invalid installation receipt") from error
    required = {"schema_version", "owner", "state", "host", "workspace", "config_path", "server", "node_path",
                "before_config_existed", "before_sha256", "after_sha256", "backup_path", "backup_sha256", "installed_entry",
                "before_entry_present", "before_entry", "before_parent_present", "before_toml_fragments", "installed_toml_fragments"}
    if not isinstance(receipt, dict) or not required.issubset(receipt):
        raise InstallationError("Incomplete installation receipt")
    if receipt.get("schema_version") != "1" or receipt.get("owner") != OWNER or receipt.get("server") != SERVER:
        raise InstallationError("Unsupported installation receipt")
    if receipt.get("config_path") != str(config) or receipt.get("host") != host or receipt.get("workspace") != str(workspace):
        raise InstallationError("Receipt belongs to a different config, host or workspace")
    if receipt.get("installed_entry") != desired_entry(workspace, host, receipt.get("node_path")):
        raise InstallationError("Receipt does not describe this workspace's managed entry")
    backup = local_path(receipt["backup_path"])
    if backup.parent != path.parent:
        raise InstallationError("Receipt backup must remain in the same private backup directory")
    backup_snapshot = snapshot(backup)
    if not backup_snapshot["exists"] or backup_snapshot["mode"] & 0o077 or backup_snapshot["sha256"] != receipt.get("backup_sha256"):
        raise InstallationError("Private backup is missing, changed or has unsafe permissions")
    if receipt["before_config_existed"] and backup_snapshot["sha256"] != receipt["before_sha256"]:
        raise InstallationError("Original config backup hash mismatch")
    source = backup_snapshot["data"] if receipt["before_config_existed"] else b"{}" if host == "claude" else b""
    original_text, original = parse_config(source, host)
    key = "mcpServers" if host == "claude" else "mcp_servers"
    parent = original.get(key, {})
    if (SERVER in parent) != receipt["before_entry_present"] or parent.get(SERVER) != receipt["before_entry"] or (key in original) != receipt["before_parent_present"]:
        raise InstallationError("Receipt entry history differs from the original backup")
    if host == "codex":
        _, fragments = toml_remove_sections(original_text)
        if fragments != receipt["before_toml_fragments"]:
            raise InstallationError("Receipt table history differs from the original backup")
    return path, receipt_snapshot, receipt, backup_snapshot


def unconfigure(config_path, host, receipt_path, workspace=ROOT, expected_sha256=None, dry_run=False,
                before_replace=None):
    if host not in {"claude", "codex"}:
        raise InstallationError("Unsupported client host")
    workspace, config = Path(workspace).resolve(), local_path(config_path)
    path, receipt_snapshot, receipt, backup = read_receipt(receipt_path, config, host, workspace)
    before = snapshot(config)
    guard_expected(before, expected_sha256)
    if receipt.get("state") == "rolled_back":
        return {"action": "unconfigure", "host": host, "config_path": str(config), "server": SERVER,
                "changed": False, "dry_run": dry_run, "before_sha256": before["sha256"], "after_sha256": before["sha256"]}
    if receipt.get("state") not in {"committed", "prepared"}:
        raise InstallationError("Receipt cannot be rolled back in its current state")
    if not before["exists"]:
        raise InstallationError("Config disappeared; refusing to reconstruct unrelated configuration")
    if receipt["state"] == "prepared" and before["sha256"] != receipt["after_sha256"]:
        raise InstallationError("Prepared receipt does not prove a committed config; refusing rollback")
    text, parsed = parse_config(before["data"], host)
    key = "mcpServers" if host == "claude" else "mcp_servers"
    if parsed.get(key, {}).get(SERVER) != receipt["installed_entry"]:
        raise InstallationError("Managed entry changed externally; refusing to remove or restore it")
    if host == "codex":
        stripped, current_fragments = toml_remove_sections(text)
        if [fragment.rstrip() for fragment in current_fragments] != [fragment.rstrip() for fragment in receipt["installed_toml_fragments"]]:
            raise InstallationError("Managed TOML section changed externally; refusing rollback")
    if before["sha256"] == receipt["after_sha256"] and receipt["before_config_existed"]:
        changed = backup["data"]
    elif host == "claude":
        changed = json_entry_patch(text, receipt["before_entry"], remove=not receipt["before_entry_present"],
                                   remove_empty_parent=not receipt["before_parent_present"]).encode("utf-8")
    else:
        changed = toml_append(stripped, "".join(receipt["before_toml_fragments"])).encode("utf-8")
    _, after = parse_config(changed, host)
    if foreign_fields(parsed, host) != foreign_fields(after, host):
        raise InstallationError("Rollback would change unrelated config fields")
    result = {"action": "unconfigure", "host": host, "config_path": str(config), "server": SERVER,
              "changed": changed != before["data"], "dry_run": dry_run, "before_sha256": before["sha256"],
              "after_sha256": sha256(changed), "receipt_path": str(path),
              "unrelated_changes_preserved": before["sha256"] != receipt["after_sha256"]}
    if dry_run:
        return result
    with config_lock(config):
        if snapshot(path)["sha256"] != receipt_snapshot["sha256"]:
            raise InstallationError("Installation receipt changed before rollback")
        atomic_write(config, changed, before, before_replace=before_replace)
        receipt.update({"state": "rolled_back", "rollback_before_sha256": before["sha256"], "rollback_after_sha256": sha256(changed)})
        atomic_write(path, (json.dumps(receipt, ensure_ascii=False, indent=2) + "\n").encode(), receipt_snapshot, mode=0o600)
    return result


def doctor(workspace=ROOT):
    workspace = Path(workspace).resolve()
    checks, scope = [], {}

    def check(name, ok, **details):
        checks.append({"check": name, "ok": bool(ok), **details})

    for relative in ("bin/marvelous-mcp", "bin/node-runtime", "build/md-helper"):
        path = workspace / relative
        check("executable:" + relative, path.is_file() and os.access(path, os.X_OK))
    try:
        node = resolve_node()
        check("node_runtime", True, executable=str(node), version_verified=False,
              claude_startup="Direct binary with args=[workspace/dist/server.js]; shell indirection can change macOS TCC responsibility")
    except InstallationError:
        check("node_runtime", False, action="Resolve an absolute executable Node 22+ path")
    outputs = [workspace / "dist" / name for name in ("server.js", "broker.js", "catalog.js", "config.js", "bridge.js", "media.js", "client.js")]
    check("compiled_server", all(path.is_file() for path in outputs), missing=[str(path.relative_to(workspace)) for path in outputs if not path.is_file()])
    inputs = list((workspace / "src").glob("*.ts")) + [workspace / "tsconfig.json", workspace / "package.json"]
    present_inputs = [path for path in inputs if path.is_file()]
    if all(path.is_file() for path in outputs) and present_inputs:
        check("build_freshness", max(path.stat().st_mtime_ns for path in present_inputs) <= min(path.stat().st_mtime_ns for path in outputs), method="timestamp_heuristic_only")
    try:
        manifest = json.loads((workspace / "bridge/commands.json").read_text())
        commands = manifest["commands"]
        kinds = [command["kind"] for command in commands]
        valid = len(set(kinds)) == len(kinds) and all(isinstance(command.get("input_schema"), dict) and command["input_schema"].get("type") == "object" and command["input_schema"].get("properties", {}).get("kind", {}).get("const") == command["kind"] and "kind" in command["input_schema"].get("required", []) for command in commands)
        check("command_schema_shape", valid, command_count=len(commands), validation_scope="object/kind/required/unique names; native semantics unverified")
        scope["allowlisted_commands"] = len(commands)
        server_source = (workspace / "src/server.ts").read_text()
        scope["mcp_tools_static_declared"] = len(commands) + len(re.findall(r"registerTool\(\s*['\"]", server_source))
        scope["runtime_tool_registration_verified"] = False
    except (OSError, ValueError, KeyError, TypeError):
        check("command_schema_shape", False, error="Missing or invalid local command catalog/source")
    for relative in ("capabilities/registry.json", "capabilities/contracts.json"):
        try:
            ledger = json.loads((workspace / relative).read_text())
            hashes = ledger["source_hashes"]
            bad = []
            for source, expected in hashes.items():
                path = (workspace / source).resolve()
                if not path.is_relative_to(workspace) or not path.is_file() or sha256(path.read_bytes()) != expected:
                    bad.append(source)
            check("source_hashes:" + relative, bool(hashes) and not bad, changed_sources=bad)
        except (OSError, ValueError, KeyError, TypeError):
            check("source_hashes:" + relative, False, error="Missing or invalid hash ledger")
    try:
        manifest = json.loads((workspace / "capabilities/execution-evidence.json").read_text())
        records, failed = manifest["records"], 0
        for record in records:
            evidence = (workspace / record["evidence_file"]).resolve()
            if not evidence.is_relative_to(workspace) or not evidence.is_file() or sha256(evidence.read_bytes()) != record["evidence_sha256"]:
                failed += 1
        check("execution_snapshot_hashes", failed == 0, records=len(records), failed_records=failed)
    except (OSError, ValueError, KeyError, TypeError):
        check("execution_snapshot_hashes", False, error="Missing or invalid execution evidence manifest")
    statuses, unfinished, invalid = Counter(), [], []
    for path in sorted((workspace / "runtime/jobs").glob("*.json")):
        try:
            job = json.loads(path.read_text())
            status = job["status"]
            if status not in TERMINAL | {"queued", "running", "unknown"}:
                raise ValueError("Invalid status")
            statuses[status] += 1
            if status not in TERMINAL:
                unfinished.append({"file": path.name, "status": status})
        except (OSError, ValueError, KeyError, TypeError):
            invalid.append(path.name)
    check("unfinished_jobs", not unfinished and not invalid, statuses=dict(statuses), unfinished=unfinished, invalid_files=invalid,
          action="Inspect existing jobs through MCP; this doctor never retries, cancels or deletes them")
    return {"ok": all(item["ok"] for item in checks), "workspace": str(workspace), "checks": checks,
            "release_scope": scope, "configuration_values_disclosed": False,
            "live_host_and_permissions_verified": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=ROOT)
    subparsers = parser.add_subparsers(dest="action", required=True)
    subparsers.add_parser("doctor", help="Read-only workspace diagnostics; no global config reads")
    configure_parser = subparsers.add_parser("configure", help="Manage one explicitly chosen client config")
    remove_parser = subparsers.add_parser("unconfigure", aliases=["rollback"], help="Undo only the entry described by a private receipt")
    for command in (configure_parser, remove_parser):
        command.add_argument("--host", choices=("claude", "codex"), required=True)
        command.add_argument("--config-path", type=Path, required=True)
        command.add_argument("--expected-sha256", help="Optional current config hash, or 'missing' for a new file")
        command.add_argument("--dry-run", action="store_true", help="Report hashes and paths without any writes")
    configure_parser.add_argument("--backup-dir", type=Path)
    configure_parser.add_argument("--node", type=Path, help="Claude: direct absolute Node executable, avoiding shell TCC indirection")
    configure_parser.add_argument("--replace", "--replace-existing", action="store_true", help="Explicitly authorize replacing a differing existing server entry")
    remove_parser.add_argument("--receipt-path", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.action == "doctor":
            result = doctor(args.workspace)
        elif args.action == "configure":
            result = configure(args.config_path, args.host, args.workspace, args.backup_dir, args.replace, args.expected_sha256, args.dry_run, node=args.node)
        else:
            result = unconfigure(args.config_path, args.host, args.receipt_path, args.workspace, args.expected_sha256, args.dry_run)
    except (InstallationError, OSError) as error:
        parser.exit(2, "Installation operation refused: " + str(error) + "\n")
    print(json.dumps(result, ensure_ascii=False))
    if args.action == "doctor" and not result["ok"]:
        parser.exit(1)


if __name__ == "__main__":
    main()
