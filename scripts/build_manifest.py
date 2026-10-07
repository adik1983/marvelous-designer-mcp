"""Merge extension manifest fragments (bridge/ext/*.commands.json) into bridge/commands.json.

Base commands (no "extension" key) keep their order; every extension command is replaced by the
current fragment content and appended in extension-name order. Commands of removed extensions or
removed fragment entries disappear. Run after editing a fragment, then regenerate the registers
(scripts/generate_registry.py, scripts/generate_contracts.py).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = ("kind", "description", "mutating", "input_schema", "api_symbols", "verification")


def build(root: Path = ROOT) -> dict:
    manifest_path = root / "bridge/commands.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    base = [command for command in manifest["commands"] if "extension" not in command]
    kinds = {command["kind"] for command in base}
    merged = list(base)
    for fragment in sorted((root / "bridge/ext").glob("*.commands.json")):
        name = fragment.name[: -len(".commands.json")]
        for command in json.loads(fragment.read_text(encoding="utf-8")):
            missing = [key for key in REQUIRED if key not in command]
            if missing:
                raise ValueError("%s: %s lacks %s" % (fragment.name, command.get("kind"), missing))
            if command["kind"] in kinds:
                raise ValueError("%s: duplicate command kind %s" % (fragment.name, command["kind"]))
            if command["input_schema"].get("properties", {}).get("kind") != {"const": command["kind"]}:
                raise ValueError("%s: %s input_schema must pin kind" % (fragment.name, command["kind"]))
            kinds.add(command["kind"])
            merged.append({**command, "host_verified": command.get("host_verified", False), "extension": name})
    manifest["commands"] = merged
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail when bridge/commands.json is not up to date")
    args = parser.parse_args()
    manifest = build()
    text = json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
    path = ROOT / "bridge/commands.json"
    if args.check:
        if path.read_text(encoding="utf-8") != text:
            raise SystemExit("bridge/commands.json is stale; run scripts/build_manifest.py")
        return
    path.write_text(text, encoding="utf-8")
    print(json.dumps({"commands": len(manifest["commands"]), "extension_commands": sum("extension" in c for c in manifest["commands"])}))


if __name__ == "__main__":
    main()
