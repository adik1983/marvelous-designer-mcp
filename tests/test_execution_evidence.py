import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("execution_evidence_updater", ROOT / "scripts/update_execution_evidence.py")
updater = importlib.util.module_from_spec(spec)
spec.loader.exec_module(updater)


class ExecutionEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        for folder in ("capabilities", "bridge", "evidence/live"):
            (self.root / folder).mkdir(parents=True)
        self.manifest_path = self.root / updater.MANIFEST
        self.manifest_path.write_text(json.dumps({"schema_version": "1", "checked_on": "2026-10-06", "scope_policy": "preserve the original policy", "records": []}))
        (self.root / updater.CATALOG).write_text(json.dumps({"commands": [{"kind": "state.get"}, {"kind": "simulation.step"}]}))

    def job(self, filename="job.json", status="succeeded", levels=("verified",), kinds=None):
        kinds = kinds or ["state.get"] * len(levels)
        operation = filename.removesuffix(".json")
        results = [{"operation_id": operation if len(levels) == 1 else operation + "-s" + str(index + 1),
                    "status": "succeeded", "arguments_hash": "a" * 64,
                    "verification": {"level": level, "checks": ["native_readback"], "scope": "concrete postconditions; quality unverified"}}
                   for index, level in enumerate(levels)]
        data = {"operation_id": operation, "status": status, "commands": [{"kind": kind} for kind in kinds],
                "command_kinds": kinds, "results": results, "step_count": len(levels)}
        path = self.root / updater.LIVE / filename
        path.write_text(json.dumps(data))
        return path, data

    def existing(self, path, data):
        record = {"command_kind": data["command_kinds"][0], "operation_id": data["results"][0]["operation_id"],
                  "evidence_file": str(path.relative_to(self.root)), "evidence_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                  "step_index": 0, "native_verification_level": data["results"][0]["verification"]["level"],
                  "scope": "Manually reviewed exact historical scope; do not rewrite", "execution_verified": True,
                  "end_to_end_verified": False, "additional_old_metadata": "keep"}
        manifest = json.loads(self.manifest_path.read_text())
        manifest["records"].append(record)
        self.manifest_path.write_text(json.dumps(manifest))
        return record

    def test_successful_verified_and_observed_rows_preserve_native_levels(self):
        path, _ = self.job(levels=("verified", "observed"), kinds=["state.get", "simulation.step"])
        proposal = updater.build_update(self.root)
        rows = proposal["additions"]
        self.assertEqual([record["native_verification_level"] for record in rows], ["verified", "observed"])
        self.assertTrue(all(record["execution_verified"] and not record["end_to_end_verified"] for record in rows))
        self.assertEqual(rows[0]["evidence_sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(rows[0]["native_arguments_hash"], "a" * 64)
        self.assertIn("zero-based step 1", rows[1]["scope"])
        self.assertIn("convergence", rows[1]["scope"])

    def test_partial_failed_unknown_and_active_jobs_never_promote_successful_steps(self):
        for status in ("partial", "failed", "unknown", "running", "queued", "cancelled"):
            self.job(filename=status + ".json", status=status)
        proposal = updater.build_update(self.root)
        self.assertFalse(proposal["additions"])
        self.assertEqual(len(proposal["excluded"]), 6)
        self.assertTrue(all(record["successful_step_indices_not_promoted"] == [0] for record in proposal["excluded"]))

    def test_inconsistent_success_job_or_unverified_step_is_excluded_whole(self):
        path, data = self.job(levels=("verified", "observed"))
        data["results"][1]["status"] = "partial"
        path.write_text(json.dumps(data))
        proposal = updater.build_update(self.root)
        self.assertFalse(proposal["additions"])
        self.assertIn("inconsistent_successful_job", proposal["excluded"][0]["reason"])

    def test_raw_runtime_command_array_is_preserved_without_promoting_success(self):
        path, job = self.job(filename="raw-runtime.json")
        del job["command_kinds"]
        job["commands"] = ["state.get"]
        path.write_text(json.dumps(job))
        before_source = path.read_bytes()
        before_manifest = self.manifest_path.read_bytes()
        proposal = updater.build_update(self.root)
        self.assertFalse(proposal["additions"])
        self.assertEqual(proposal["excluded"], [{"evidence_file": str(path.relative_to(self.root)),
                                                "evidence_sha256": hashlib.sha256(before_source).hexdigest(),
                                                "reason": "raw_runtime_snapshot_requires_mcp_view"}])
        self.assertEqual(path.read_bytes(), before_source)
        self.assertEqual(self.manifest_path.read_bytes(), before_manifest)
        malformed_path, malformed = self.job(filename="malformed.json")
        del malformed["command_kinds"]
        del malformed["commands"]
        malformed_path.write_text(json.dumps(malformed))
        with self.assertRaisesRegex(ValueError, "missing or inconsistent"):
            updater.build_update(self.root)
        self.assertEqual(path.read_bytes(), before_source)
        self.assertEqual(self.manifest_path.read_bytes(), before_manifest)

    def test_input_and_sidecar_jsons_are_not_misclassified_as_jobs(self):
        (self.root / updater.LIVE / "input.json").write_text('{"operation_id":"input","commands":[]}')
        (self.root / updater.LIVE / "sidecar.json").write_text('{"scope":"core_snapshot","content":{}}')
        proposal = updater.build_update(self.root)
        self.assertFalse(proposal["additions"])
        self.assertTrue(all(record["reason"] == "not_a_job_result_snapshot" for record in proposal["excluded"]))

    def test_unknown_command_is_rejected_without_manifest_mutation(self):
        self.job(kinds=["unknown.command"])
        before = self.manifest_path.read_bytes()
        with self.assertRaisesRegex(ValueError, "unknown command"):
            updater.build_update(self.root)
        self.assertEqual(before, self.manifest_path.read_bytes())

    def test_old_scopes_fields_order_and_manifest_metadata_are_preserved(self):
        path, data = self.job(filename="old.json")
        old = self.existing(path, data)
        self.job(filename="new.json")
        proposal = updater.build_update(self.root)
        self.assertEqual(proposal["manifest"]["records"][0], old)
        self.assertEqual(proposal["manifest"]["scope_policy"], "preserve the original policy")
        self.assertEqual(len(proposal["additions"]), 1)
        self.assertEqual(proposal["unchanged_steps"], 1)

    def test_tampered_existing_snapshot_hash_fails_closed(self):
        path, data = self.job()
        self.existing(path, data)
        path.write_text(path.read_text() + "\n")
        with self.assertRaisesRegex(ValueError, "hash mismatch"):
            updater.build_update(self.root)

    def test_append_is_idempotent_and_uses_authoritative_registry_validation(self):
        self.job()
        proposal = updater.build_update(self.root)
        self.assertTrue(updater.apply_update(proposal, self.root))
        self.assertEqual(len(updater.registry_validator().checked_execution_evidence(self.root)), 1)
        second = updater.build_update(self.root)
        self.assertFalse(second["additions"])
        self.assertFalse(updater.apply_update(second, self.root))

    def test_concurrent_manifest_or_snapshot_change_is_not_overwritten(self):
        path, _ = self.job()
        proposal = updater.build_update(self.root)
        foreign = self.manifest_path.read_bytes() + b"\n"
        with self.assertRaisesRegex(ValueError, "source changed before commit"):
            updater.apply_update(proposal, self.root, before_replace=lambda: self.manifest_path.write_bytes(foreign))
        self.assertEqual(self.manifest_path.read_bytes(), foreign)
        proposal = updater.build_update(self.root)
        before = self.manifest_path.read_bytes()
        with self.assertRaisesRegex(ValueError, "source changed before commit"):
            updater.apply_update(proposal, self.root, before_replace=lambda: path.write_text(path.read_text() + "\n"))
        self.assertEqual(self.manifest_path.read_bytes(), before)
        self.assertFalse(list(self.manifest_path.parent.glob(".execution-evidence-*")))

    def test_files_arriving_after_proposal_require_a_new_scan(self):
        self.job()
        proposal = updater.build_update(self.root)
        with self.assertRaisesRegex(ValueError, "file set changed"):
            updater.apply_update(proposal, self.root, before_replace=lambda: self.job(filename="later.json"))
        self.assertFalse(json.loads(self.manifest_path.read_text())["records"])

    def test_selected_new_snapshot_still_guards_all_historical_sources(self):
        old_path, old_job = self.job(filename="old.json")
        self.existing(old_path, old_job)
        new_path, _ = self.job(filename="new.json")
        proposal = updater.build_update(self.root, [new_path])
        self.assertIn(str(old_path.relative_to(self.root)), proposal["source_hashes"])
        before = self.manifest_path.read_bytes()
        with self.assertRaisesRegex(ValueError, "source changed before commit"):
            updater.apply_update(proposal, self.root, before_replace=lambda: old_path.write_text(old_path.read_text() + "\n"))
        self.assertEqual(self.manifest_path.read_bytes(), before)

    def test_catalog_change_before_commit_preserves_manifest(self):
        self.job()
        proposal = updater.build_update(self.root)
        before = self.manifest_path.read_bytes()
        catalog_path = self.root / updater.CATALOG
        with self.assertRaisesRegex(ValueError, "source changed before commit"):
            updater.apply_update(proposal, self.root, before_replace=lambda: catalog_path.write_text(catalog_path.read_text() + "\n"))
        self.assertEqual(self.manifest_path.read_bytes(), before)

    def test_duplicate_alias_is_skipped_and_conflicting_operation_reuse_rejected(self):
        path, data = self.job(filename="one.json")
        (self.root / updater.LIVE / "two.json").write_bytes(path.read_bytes())
        proposal = updater.build_update(self.root)
        self.assertEqual(len(proposal["additions"]), 1)
        self.assertTrue(any(item["reason"] == "duplicate_snapshot_alias" for item in proposal["excluded"]))
        data["results"][0]["arguments_hash"] = "b" * 64
        (self.root / updater.LIVE / "two.json").write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "Conflicting snapshots"):
            updater.build_update(self.root)

    def test_command_array_or_step_count_mismatch_is_rejected(self):
        path, data = self.job()
        bad = copy.deepcopy(data)
        bad["commands"] = [{"kind": "simulation.step"}]
        path.write_text(json.dumps(bad))
        with self.assertRaisesRegex(ValueError, "inputs differ"):
            updater.build_update(self.root)
        data["step_count"] = True
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "step_count"):
            updater.build_update(self.root)

    def test_selected_files_must_remain_under_live_and_symlinks_are_rejected(self):
        foreign = self.root / "outside.json"
        foreign.write_text("{}")
        with self.assertRaisesRegex(ValueError, "inside"):
            updater.build_update(self.root, [foreign])
        linked = self.root / updater.LIVE / "link.json"
        linked.symlink_to(foreign)
        with self.assertRaisesRegex(ValueError, "symbolic links"):
            updater.build_update(self.root)

    def test_cli_defaults_to_dry_run_and_check_reports_pending_records(self):
        self.job()
        before = self.manifest_path.read_bytes()
        command = [sys.executable, str(ROOT / "scripts/update_execution_evidence.py"), "--root", str(self.root)]
        preview = subprocess.run(command, text=True, capture_output=True)
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertEqual(json.loads(preview.stdout)["mode"], "dry-run")
        self.assertEqual(before, self.manifest_path.read_bytes())
        check = subprocess.run(command + ["--check"], text=True, capture_output=True)
        self.assertEqual(check.returncode, 1)
        write = subprocess.run(command + ["--write"], text=True, capture_output=True)
        self.assertEqual(write.returncode, 0, write.stderr)
        self.assertTrue(json.loads(write.stdout)["written"])
        done = subprocess.run(command + ["--check"], text=True, capture_output=True)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_summary_and_new_records_do_not_copy_raw_command_input(self):
        path, data = self.job()
        data["commands"][0]["name"] = "PRIVATE_INPUT_SENTINEL"
        path.write_text(json.dumps(data))
        proposal = updater.build_update(self.root)
        self.assertNotIn("PRIVATE_INPUT_SENTINEL", json.dumps(proposal["additions"]))
        self.assertNotIn("PRIVATE_INPUT_SENTINEL", json.dumps(updater.summary(proposal, "dry-run")))


if __name__ == "__main__":
    unittest.main()
