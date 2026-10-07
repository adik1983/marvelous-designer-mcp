"""Read-only docstrings; run inside MD. Exact-name misses are not global absence."""

import importlib
import json
from pathlib import Path

requests = {
    "utility_api": [
        "RegisterPythonScript", "RegisterPythonScriptW",
        "RegisterPythonScriptFolder", "Simulate", "ValidateCLOFile",
        "GetSimulationQuality", "SetSimulationQuality",
        "GetRenderingProperties", "SetRenderingProperties",
    ],
    "pattern_api": [
        "CreatePatternWithPoints", "AddSeamlinePairGroup",
        "GetPatternOutlinePoints", "GetPatternLineInfo",
        "GenerateZippersFromObj", "MergeSewnPatterns",
        "CutPatternAlongInternalShapes",
    ],
    "export_api": ["ExportZPrjW", "ExportOBJ", "ExportFBX"],
    "import_api": ["ImportZprj", "ImportZPrj", "ImportFile"],
}
result = {
    "checked_on": "2026-10-06",
    "probe": "Read-only __doc__ lookup; target functions were not called",
    "modules": {},
}
for module_name, names in requests.items():
    module = importlib.import_module(module_name)
    result["modules"][module_name] = {
        name: {
            "present": hasattr(module, name),
            "doc": getattr(getattr(module, name, None), "__doc__", None),
        }
        for name in names
    }
destination = Path("/Users/adrian/Desktop/Marvelous API/research/runtime-signatures.json")
destination.write_text(json.dumps(result, indent=2), encoding="utf-8")
print("Read-only docstrings saved: " + str(destination))
