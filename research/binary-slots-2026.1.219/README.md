# Python binding slots of MD 2026.1.219 (static, read-only)

`slots.json` maps every `pattern_api`/`utility_api`/`export_api`/`fabric_api`/`import_api` Python binding of
Marvelous Designer Personal 2026.1.219 (r58919, macOS arm64) to the `Marvelous::*API` vtable slot it calls and
classifies the slot body as `impl` or as one of four shared constant stubs (`return false`, `return -1`,
empty list/string, plain `ret`). 33 bindings are stubs; they are listed in
[`config/host.json`](../../config/host.json) (`stubbed_api`) and refused by the dispatcher before any native call.

The scripts read a disassembly (`otool -tV`) of the arm64 slices of `MarvelousDesigner_PER` and
`libCloScene.dylib`; vtable addresses (`VT` in `allslots.py`) are specific to this build. Nothing is patched
or executed. After an MD update: re-disassemble, re-derive the five vtable addresses from
`CloSceneLifecycle::Boot()`, re-run `allslots.py`, and update `stubbed_api` / `unavailable_commands`.
Method and cross-checks: [research note](../md-2026.1.219-api-limits-research.md#0-key-finding-33-python-bindings-are-inherited-no-op-stubs-bin).

Inputs (create them outside the repository; they are large):

```sh
lipo -thin arm64 /Applications/MarvelousDesigner.app/Contents/Frameworks/libCloScene.dylib -output clocscene_arm64.dylib
otool -tV clocscene_arm64.dylib > clocscene_dis.txt
lipo -thin arm64 /Applications/MarvelousDesigner.app/Contents/MacOS/MarvelousDesigner_PER -output md_arm64.bin
python3 allslots.py   # writes slots.json
```
