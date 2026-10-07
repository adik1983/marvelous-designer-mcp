# Local installation verification

Checked on 2026-10-06. These findings describe this Mac and are not a functional acceptance of a completed MCP.

## Confirmed environment

| Item | Result | Evidence |
|---|---|---|
| Application | Marvelous Designer Personal | Live application window |
| Version | 2026.1.149, revision r58486 | Live window and version API |
| Bundle | com.clovirtualfashion.MarvelousDesigner_PER | Installed Info.plist |
| Installation | /Applications/MarvelousDesigner.app | Local filesystem |
| Host | Apple M6, 32 GB RAM, arm64 | Selected system_profiler fields; no device identifiers retained |
| macOS | 27.0.1 | sw_vers |
| Embedded Python | 3.11.8, Clang 16 | Live Python Editor probe |
| Execution thread | MainThread | threading.current_thread().name |
| Python modules | import_api, export_api, pattern_api, fabric_api, utility_api, rest_api, ApiTypes | Successful imports inside MD |
| PySide2/PySide6 | Neither discoverable nor already loaded at probe time | find_spec and sys.modules; no Qt bindings installed or imported |
| Current scene | Untitled project; pattern count 0 | Window and read-only GetPatternCount |
| GUI tooling | Plugin Manager, Python Editor and API Reference entries available | Live Plugins menu |
| AX observations | Named toolbar controls, menu entries, object browser tabs, properties panels and editor controls are exposed | Native application accessibility tree |

The installed application and libCLOAPIInterface.dylib are universal Mach-O binaries containing arm64 and x86_64 slices. A bundled internal library is not evidence of a supported external SDK or permission to load it independently.

Info.plist declares document types com.clo.zpac and com.clo.zprj, with no CFBundleURLTypes entry. This does not prove that no other IPC mechanisms exist; a remote-control URI scheme was not established.

## Runtime discovery

See [runtime-capabilities.json](runtime-capabilities.json) and the reproducible [runtime-probe.py](runtime-probe.py). A second, targeted read-only lookup saved [runtime-signatures.json](runtime-signatures.json), reproducible with [runtime-signature-probe.py](runtime-signature-probe.py). Docstrings establish types/overloads, not units, meaning or successful execution. An exact-name miss is scoped to the queried module and case; GenerateZippersFromObj is present in utility_api in the full inventory, although its targeted pattern_api lookup was negative.

| Module | Public callable names |
|---|---:|
| import_api | 22 |
| export_api | 37 |
| pattern_api | 183 |
| fabric_api | 112 |
| utility_api | 299 |
| rest_api | 3 |
| Total across these six module namespaces | 656 |
| ApiTypes, separately | 65 |

These are callable names obtained with dir/callable, not 656 individually verified operations. Names can include aliases or types, and presence proves neither successful arguments nor full GUI feature coverage. The research identified three internal destructor exports among the 656 names. Only imports, version getters and pattern count were called as part of the first probe; the second only inspected docstrings.

## Actions and limits

The official Python Editor was reached through the application UI. A short locally authored diagnostic script imported modules, enumerated names, read the version and pattern count, and wrote the JSON research artifact. It did not simulate, import, save, export, change garment geometry, create a listener or register a plugin.

The initially empty editor was cleared after the probe and closed. The final application state again showed the original untitled project. No claim is made that application preferences or transient UI history are byte-for-byte unchanged.

The user-provided screenshot independently matches the version. It was inspected and was not copied into this project.

The public manufacturer page https://www.marvelousdesigner.com/de was also opened in a temporary in-app browser. It advertised 2026.1 and showed Sign In; this browser did not inherit the user's logged-in website session. Account pages and credentials were not accessed. Public developer/support documentation and the installed licensed host provided the research evidence.

## What remains to prove during implementation

1. Exact signatures, units, supported ranges and read/write behavior for each callable used.
2. Sewing and advanced features beyond the basic read-only API probe.
3. Reliable short batch dispatch via a registered Python plugin and/or Python Editor, including repeated invocation, main-thread behavior, completion detection and modal handling.
4. Plugin lifecycle, native extension support, and any supported callback/event mechanism on this specific MD build.
5. CPU/GPU simulation performance and result quality on this Mac.
6. Complete function inventory, canvas interaction, error recovery, exports and downstream quality acceptance.
