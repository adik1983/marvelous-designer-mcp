# Incremental execution evidence update

Audit date: 2026-10-06. This report describes an offline updater and a read-only
proposal. It does not freeze the command catalog or certify the implementation
plan, overload coverage, garment fit, simulation convergence or studio quality.

## Implementation

`scripts/update_execution_evidence.py` reads the existing schema-1
`capabilities/execution-evidence.json`, the current `bridge/commands.json` and
saved immediate `evidence/live/*.json` snapshots. It reuses
`generate_registry.py`'s authoritative validation for all historical records.
Existing records, manually reviewed scopes, ordering and manifest metadata are
preserved. New rows append to `records` using the compatible fields required by
the registry generator and additional concrete provenance:

- Saved job and step operation identities, zero-based step index and command.
- Exact source-file SHA-256 and native argument hash when present in the source.
- Original native verification level (`verified` or `observed`), check labels and
  source scope. An observed level remains observed.
- A scope restricted to that saved input/testcase; `end_to_end_verified: false`.

Raw command arguments are not copied into new rows or CLI output. The file hash
binds the entire saved snapshot; the optional argument hash is retained as a
native observation, not recomputed or independently authenticated.

Only a complete `succeeded` job with complete `succeeded` steps and declared
native `verified`/`observed` levels can contribute records. Failed, partial,
unknown, active or cancelled jobs contribute no positive execution records,
including their successful substeps. Their status, source hash and successful
step indices are returned in the separate exclusion report. Input snapshots and
sidecars are explicitly skipped. Unknown commands, malformed successful job
arrays, reused conflicting operation identities, changed historical hashes or
invalid identities fail closed. Exact duplicate snapshot aliases are skipped.

The CLI is read-only by default. `--check` returns 1 if eligible successful steps
remain unregistered, 0 if none remain, and 2 on validation failure. `--write` is
explicit. An atomic sibling-file replacement checks the manifest, catalog, all
historical and scanned source hashes, and the complete scanned file set before
commit. It fsyncs the file and directory and verifies the committed file hash.
Source/runtime files are never changed. A conflicting writer is refused when
detected; there is a small check-to-replace race with a noncooperating writer, so
the live snapshot writer should be quiescent before commit. The updater does
not invoke Marvelous Designer, replay jobs or independently authenticate the
operator-maintained live directory.

## Read-only audit snapshot

The initial live proposal scanned 56 JSON files, preserved 23 existing records
and proposed 64 additional records across 17 command kinds, including the new
`pattern.flip`. This would yield 87 concrete records if committed at that exact
snapshot. Five non-job snapshots were skipped; both
`resume-fabric-add-001.json` and `resume-fabric-add-with-patterns-001.json` had
status `partial` and were excluded. Neither partial job contained a successful
step in its saved results. Counts may change as further live tests are copied.
No write to the actual evidence manifest was performed for this task.

## Usage after the live snapshot writer is quiescent

Use a Python interpreter at least 3.11. From the workspace:

```sh
python3 scripts/update_execution_evidence.py --dry-run
python3 scripts/update_execution_evidence.py --write
python3 scripts/update_execution_evidence.py --check
python3 scripts/generate_registry.py
python3 scripts/generate_contracts.py
python3 scripts/generate_contracts.py --check
```

The registry and contracts must be regenerated sequentially after a committed
evidence update. To review or append a selected new file instead of the complete
directory, repeat `--evidence-file evidence/live/<name>.json`. All historical
record sources remain guarded even for selected-file updates. A selected-file
check certifies only that selection; a final complete-directory check is still
needed to establish that all currently eligible saved steps were registered.

## Verification

`tests/test_execution_evidence.py`: 17 offline tests passed. They cover whole-job
partial exclusion, unknown commands, native observed/verified distinction,
historical scope preservation, source hash tampering, duplicate snapshots,
idempotence, atomic updates in temporary workspaces, concurrent manifest/source/
catalog changes, arriving live files, selective historical-source protection,
CLI defaults and exit statuses, and omission of raw argument values.

The combined owned suites (`tests.test_contracts`, `tests.test_installation`,
`tests.test_execution_evidence`) passed all 65 tests. Commit tests wrote only to
temporary directories. The actual workspace was used only for a read-only
proposal and source inspection.
