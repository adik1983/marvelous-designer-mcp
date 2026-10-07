"""Read-only host capability probe; run inside the MD Python Editor."""

import importlib
import importlib.util
import json
import platform
import sys
import threading
from pathlib import Path

module_names = (
    "import_api", "export_api", "pattern_api",
    "fabric_api", "utility_api", "rest_api", "ApiTypes",
)
report = {
    "checked_on": "2026-10-06",
    "purpose": "Read-only capability discovery, no garment mutation",
    "python": sys.version,
    "architecture": platform.machine(),
    "thread": threading.current_thread().name,
    "modules": {},
    "qt": {},
}
for module_name in module_names:
    try:
        module = importlib.import_module(module_name)
    except ImportError as error:
        report["modules"][module_name] = {"available": False, "error": str(error)}
        continue
    names = sorted(name for name in dir(module) if not name.startswith("_"))
    callables = [name for name in names if callable(getattr(module, name))]
    report["modules"][module_name] = {
        "available": True, "public_names": names, "callables": callables,
    }
for binding in ("PySide6", "PySide2"):
    try:
        discoverable = importlib.util.find_spec(binding) is not None
    except (ImportError, ValueError) as error:
        discoverable = str(error)
    report["qt"][binding] = {
        "discoverable": discoverable,
        "already_loaded": binding in sys.modules,
    }
utility = sys.modules["utility_api"]
patterns = sys.modules["pattern_api"]
report["version"] = [
    utility.GetMajorVersion(), utility.GetMinorVersion(),
    utility.GetPatchVersion(),
]
report["pattern_count"] = patterns.GetPatternCount()
destination = Path("/Users/adrian/Desktop/Marvelous API/research/runtime-capabilities.json")
destination.write_text(json.dumps(report, indent=2), encoding="utf-8")
summary = {
    "version": report["version"], "python": report["python"],
    "architecture": report["architecture"], "thread": report["thread"],
    "pattern_count": report["pattern_count"], "qt": report["qt"],
    "callable_counts": {
        name: len(info.get("callables", []))
        for name, info in report["modules"].items()
    },
    "evidence": str(destination),
}
print(json.dumps(summary, indent=2))
