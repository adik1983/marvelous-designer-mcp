#!/usr/bin/env python3
"""Query the offline atomic register; this interface never executes native APIs."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GROUPS = ("functions", "overloads", "parameters", "returns", "types", "members", "command_contracts", "source_gaps")


def checked_load(root=ROOT):
    root = Path(root)
    register = json.loads((root / "capabilities/contracts.json").read_text(encoding="utf-8"))
    if register.get("schema_version") != "1":
        raise ValueError("Unsupported atomic register schema")
    if set(register.get("source_hashes", {})) != {"research/final-audit/runtime-details.json", "capabilities/registry.json"}:
        raise ValueError("Missing required atomic register source hashes")
    for source, expected in register["source_hashes"].items():
        if hashlib.sha256((root / source).read_bytes()).hexdigest() != expected:
            raise ValueError(f"Atomic register source changed: {source}; run scripts/generate_contracts.py")
    return register


def query(register, text="", group=None, family=None, function=None, command=None, record_id=None,
          unverified=None, offset=0, limit=25):
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ValueError("offset must be a nonnegative integer")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
        raise ValueError("limit must be 1..200")
    if group is not None and group not in GROUPS:
        raise ValueError("Unknown atomic inventory group")
    needle, matches = text.casefold(), []
    for group_name in (group,) if group else GROUPS:
        for record in register[group_name]:
            if needle and needle not in json.dumps(record, ensure_ascii=False).casefold():
                continue
            if record_id and record["id"] != record_id:
                continue
            if family and family not in record.get("families", []):
                continue
            if function and record.get("function_id", record["id"]) != function:
                continue
            commands = record.get("implementation", {}).get("command_ids", [])
            if group_name == "command_contracts":
                commands = [record["id"]]
            if command and command not in commands:
                continue
            if unverified and unverified not in record.get("unverified", []):
                continue
            matches.append({"inventory_group": group_name, **record})
    return {"summary": register["summary"], "total": len(matches), "offset": offset, "limit": limit,
            "next_offset": offset + limit if offset + limit < len(matches) else None,
            "items": matches[offset:offset + limit], "note": register["coverage_note"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("text", nargs="?", default="")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--group", choices=GROUPS)
    parser.add_argument("--family")
    parser.add_argument("--function", help="Exact function/member ID, including its overload and parameter records")
    parser.add_argument("--command", help="Exact registry command binding; binding is not overload execution")
    parser.add_argument("--id", dest="record_id")
    parser.add_argument("--unverified", help="Filter by an explicit unresolved contract field")
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--limit", type=int, default=25)
    args = parser.parse_args()
    try:
        register = checked_load(args.root)
        result = query(register, args.text, args.group, args.family, args.function, args.command,
                       args.record_id, args.unverified, args.offset, args.limit)
    except (ValueError, OSError) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
