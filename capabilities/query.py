#!/usr/bin/env python3
"""Small offline query interface over the complete source/capability register."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GROUPS = ("commands", "api_symbols", "type_entries", "manual_sources", "supplemental_sources")


def query(registry, text="", family=None, implemented=None, offset=0, limit=25, group=None):
    if offset < 0 or not 1 <= limit <= 200:
        raise ValueError("offset must be >= 0; limit must be 1..200")
    if group is not None and group not in GROUPS:
        raise ValueError("Unknown inventory group")
    needle = text.casefold()
    matches = []
    for group_name in (group,) if group else GROUPS:
        for record in registry.get(group_name, []):
            if needle and needle not in json.dumps(record, ensure_ascii=False).casefold():
                continue
            families = record.get("families", [record.get("family")])
            if family and family not in families:
                continue
            bound = bool(record.get("command_ids")) or group_name == "commands"
            if implemented is not None and bound != implemented:
                continue
            matches.append({"inventory_group": group_name, **record})
    return {
        "summary": registry["summary"], "total": len(matches), "offset": offset,
        "limit": limit, "next_offset": offset + limit if offset + limit < len(matches) else None,
        "items": matches[offset:offset + limit],
        "note": registry["coverage_note"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("text", nargs="?", default="")
    parser.add_argument("--family")
    parser.add_argument("--group", choices=GROUPS)
    parser.add_argument("--implemented", action="store_true", default=None)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--limit", type=int, default=25)
    args = parser.parse_args()
    registry = json.loads((ROOT / "capabilities/registry.json").read_text(encoding="utf-8"))
    print(json.dumps(query(registry, args.text, args.family, args.implemented, args.offset, args.limit, args.group), ensure_ascii=False))


if __name__ == "__main__":
    main()
