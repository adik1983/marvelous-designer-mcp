"""Read-only names, signatures and descriptors; run inside the official MD editor.
No exported API function is called and no options class is instantiated.
"""
import importlib
import inspect
import json
from pathlib import Path

report = {"checked_on": "2026-10-06", "purpose": "Read-only static introspection; no target function calls or constructors", "modules": {}}
for module_name in ("import_api", "export_api", "pattern_api", "fabric_api", "utility_api", "rest_api", "ApiTypes"):
    module = importlib.import_module(module_name)
    items = {}
    for name in sorted(n for n in dir(module) if not n.startswith("_")):
        obj = getattr(module, name)
        item = {"kind": type(obj).__name__, "callable": callable(obj), "doc": getattr(obj, "__doc__", None) if callable(obj) else None}
        if module_name == "ApiTypes" and inspect.isclass(obj):
            members = {}
            for member_name in sorted(n for n in dir(obj) if not n.startswith("_")):
                member = inspect.getattr_static(obj, member_name)
                members[member_name] = {"kind": type(member).__name__, "doc": getattr(member, "__doc__", None)}
            item["members"] = members
        items[name] = item
    report["modules"][module_name] = items
destination = Path("/Users/adrian/Desktop/Marvelous API/research/final-audit/runtime-details.json")
destination.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
print("Read-only API details saved: " + str(destination))
print(json.dumps({m: len(items) for m, items in report["modules"].items()}))

