# Extension commands: authoring guide

Goal: every MD API symbol is either bound to a command, covered by an alias (W wide-string twin or
superseded overload) or excluded with a written reason (`capabilities/coverage-decisions.json`).
`capabilities/registry.json` → `summary.coverage.open` must reach 0. The planned command for every
open symbol is in `capabilities/coverage-worklist.json` (extension file → command kind → symbols).

## Architecture

- `bridge/dispatcher.py` runs inside MD (MainThread, persistent bridge). Commands are closed and
  allowlisted; there is no arbitrary code path.
- `bridge/ext/<name>.py` holds one extension: `class Commands` (a mixin of `Dispatcher`) and
  `HANDLERS = {"<kind>": "<method name>"}`. The module gets the dispatcher module globals as `core`
  (`core.BridgeError`, `core._native_json`, `core.file_sha256`, `core.POINT_KINDS`, …). Files starting
  with `_` are skipped. `core` is captured before `class Dispatcher` exists: reach Dispatcher statics
  (e.g. `native_status`) through `self`. All mixins share one class namespace, so prefix helper
  methods per extension (`pt_`, `proj_`, `av_`) or keep them as module functions.
- `bridge/ext/<name>.commands.json` is the manifest fragment (a JSON array of command specs, same
  fields as `bridge/commands.json`: `kind`, `description`, `mutating`, `input_schema`, `api_symbols`,
  `verification`). `python3 scripts/build_manifest.py` merges all fragments into
  `bridge/commands.json`; then regenerate the registers:
  `PY=/Users/adrian/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3`,
  `$PY scripts/generate_registry.py && $PY scripts/generate_contracts.py`.
- Every command becomes an MCP tool `md_<kind with . → _>` automatically (src/server.ts). Tool
  descriptions are read by LLM clients: concise, state units (mm, degrees), frames and side effects.

## Handler contract

```python
def my_handler(self, command):
    ...
    return result_dict, self.verification(level, checks, basis, unverified)
```

- Reads: `self.api(module, name, *args)`; optional reads whose failure must be reported:
  `value, reason = self.try_api(...)`.
- Scene/document changes: `self.mutate(module, name, *args)` (journaled, deadline-aware). View/camera
  or display-only state: `self.ui_call(...)`. In loops call `self.check_deadline()`.
- `mutating: true` in the fragment for anything that changes the document, scene, styles, avatars,
  libraries or files MD keeps; the broker then requires fresh `document_id`/`expected_observation`.
  Pure reads and view-only state changes are `mutating: false`.
- Verification levels: `verified` only with a native readback (getter, file parse, count increment);
  otherwise `observed` and list what stays unverified. Never claim more than was read back.
  `self.settle_checks(checks, result, message)` turns per-field checks into a level and raises on
  mismatch. Native `False`/error returns must raise `core.BridgeError("verification_failed", ...)`.
- Arguments: validate in JSON schema (types, enums, ranges, `additionalProperties: false`) **and** in
  the handler for cross-field rules. For multi-function commands use an `action` enum with flat
  optional properties; reject properties that do not belong to the chosen action
  (`self.explicit(command, keys)` returns which of `keys` were given).
- Indices: `self.index(i)` (pattern), compare against counts from `self.before` / native counts.
- Paths: inputs `self.path(value, (".ext",), must_exist=True)`; outputs
  `target = self.artifact_path(value, (".ext",))`, `staged = self.stage_path(target, overwrite)`,
  native writes to `staged`, then `self.promote(staged, target, overwrite)` (atomic, sha256).
  Only workspace paths; outputs only under `artifacts/`.
- Destructive operations (new project, replacing import, deletions of many objects): require a
  `recovery_path` (.zprj) and save first via `self.save({"path": recovery})` (see
  `pattern_json_import` in dispatcher.py).
- Native option structs/enums: `self.native_object("ImportExportOption")`, `self.set_option(obj, field,
  value)` (refuses missing fields), `self.native_enum("NAME")`.
- JSON strings from MD: `core._native_json(value)`.
- Never call excluded symbols (dialogs, progress, widgets, script registration, network, bake).
- Live MD facts already established are recorded in comments in dispatcher.py ("Live MD
  2026.1.149: ..."): reuse them (e.g. pattern index after creation, uuid instability, coordinate frames
  of MovePatternPoint/button positions).

## Semantics sources

- `capabilities/contracts.json` (documented contracts per function/overload/parameter; query via
  `python3 capabilities/contracts_query.py <text> --function <module.Name>`),
- `research/final-audit/runtime-details.json` (MD 2026.1.219 signatures + ApiTypes members),
- `research/md-2026.1.219-new-api.md` (semantics research for the 40 symbols new in 2026.1.219),
- existing commands in `bridge/dispatcher.py` for analogous calls.
Where a parameter meaning is not documented, choose the conservative interpretation, say so in the
tool description ("semantics unverified: …") and record it in the handler result.

## Tests

- `tests/test_ext_<name>.py` with fakes in the style of `tests/test_construction_commands.py`
  (`ConstructionNative` / `detail.DetailNative` / `extended` helpers model the native modules; add the
  functions your commands call). Per command: happy path with readback, argument rejection, native
  failure → error, verification mismatch → error. Fakes model documented contracts only.
- `tests/test_extensions.py` checks manifest freshness, handler wiring and that every `api_symbols`
  entry exists in the runtime inventory.
- `tests/schema.mjs` bounds the advertised tool list: 200 KB for the core tools plus 4 KB per extension
  command on average (its tool and its kind in the generic apply/batch/job tools). Keep descriptions
  short and avoid schema defaults/ranges that only add advertised text.
- Full suites: `$PY -m unittest discover -s tests -p 'test_*.py'` and
  `bin/node-runtime node_modules/typescript/bin/tsc && bin/node-runtime --test tests/*.mjs`.
