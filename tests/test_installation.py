import hashlib
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("installation_manager", ROOT / "scripts/manage_installation.py")
manager = importlib.util.module_from_spec(spec)
spec.loader.exec_module(manager)


class InstallationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.workspace = self.root / "workspace"
        (self.workspace / "bin").mkdir(parents=True)
        launcher = self.workspace / "bin/marvelous-mcp"
        launcher.write_text("#!/bin/sh\nexit 0\n")
        launcher.chmod(0o700)
        (self.workspace / "dist").mkdir()
        (self.workspace / "dist/server.js").write_text("fixture")
        self.node = self.root / "node"
        self.node.write_text("#!/bin/sh\nexit 0\n")
        self.node.chmod(0o700)
        self.config = self.root / "client-config"
        self.backups = self.root / "backups"

    def configure(self, host, **kwargs):
        if host == "claude":
            kwargs.setdefault("node", self.node)
        return manager.configure(self.config, host, self.workspace, self.backups, **kwargs)

    def rollback(self, host, result, **kwargs):
        return manager.unconfigure(self.config, host, result["receipt_path"], self.workspace, **kwargs)

    def test_json_preserves_unrelated_bytes_and_exact_original_rollback(self):
        original = '{\n "private": "SECRET_SENTINEL",\n "mcpServers" : {"other": {"command":"unchanged", "args" : ["a", "b"]}},\n "theme" :  "dark"\n}\n'
        self.config.write_text(original)
        self.config.chmod(0o640)
        result = self.configure("claude")
        changed = self.config.read_text()
        self.assertIn('"private": "SECRET_SENTINEL"', changed)
        self.assertIn('"other": {"command":"unchanged", "args" : ["a", "b"]}', changed)
        self.assertIn('"theme" :  "dark"', changed)
        self.assertNotIn("SECRET_SENTINEL", json.dumps(result))
        self.assertEqual(stat.S_IMODE(self.config.stat().st_mode), 0o640)
        self.assertEqual(json.loads(changed)["mcpServers"][manager.SERVER], {"command": str(self.node), "args": [str(self.workspace / "dist/server.js")]})
        self.rollback("claude", result)
        self.assertEqual(self.config.read_text(), original)

    def test_backup_and_receipt_are_private_and_hash_bound(self):
        self.config.write_text('{"secret":"PRIVATE_VALUE"}\n')
        result = self.configure("claude")
        for path in (Path(result["receipt_path"]), Path(result["backup_path"])):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.backups.stat().st_mode), 0o700)
        receipt = json.loads(Path(result["receipt_path"]).read_text())
        self.assertEqual(receipt["state"], "committed")
        self.assertEqual(receipt["before_sha256"], hashlib.sha256(Path(result["backup_path"]).read_bytes()).hexdigest())
        self.assertEqual(receipt["after_sha256"], hashlib.sha256(self.config.read_bytes()).hexdigest())
        Path(result["backup_path"]).write_text("tampered")
        with self.assertRaisesRegex(manager.InstallationError, "backup is missing, changed"):
            self.rollback("claude", result)

    def test_differing_existing_entry_requires_explicit_replace(self):
        original = {"mcpServers": {manager.SERVER: {"command": "/foreign/server", "env": {"TOKEN": "secret"}}, "other": {"command": "preserve"}}}
        self.config.write_text(json.dumps(original))
        before = self.config.read_bytes()
        with self.assertRaisesRegex(manager.InstallationError, "--replace"):
            self.configure("claude")
        self.assertEqual(self.config.read_bytes(), before)
        result = self.configure("claude", replace=True)
        self.rollback("claude", result)
        self.assertEqual(json.loads(self.config.read_text()), original)

    def test_repeated_configure_is_idempotent_without_adopting_foreign_receipt(self):
        first = self.configure("claude")
        original_count = len(list(self.backups.iterdir()))
        second = self.configure("claude")
        self.assertFalse(second["changed"])
        self.assertNotIn("receipt_path", second)
        self.assertEqual(len(list(self.backups.iterdir())), original_count)
        self.rollback("claude", first)

    def test_claude_rollback_does_not_depend_on_node_binary_remaining_installed(self):
        result = self.configure("claude")
        self.node.unlink()
        self.rollback("claude", result)
        self.assertEqual(json.loads(self.config.read_text()), {})

    def test_claude_node_must_be_absolute_and_executable(self):
        with self.assertRaisesRegex(manager.InstallationError, "absolute executable Node"):
            self.configure("claude", node=Path("relative-node"))
        self.node.chmod(0o600)
        with self.assertRaisesRegex(manager.InstallationError, "absolute executable Node"):
            self.configure("claude")

    def test_json_rollback_preserves_later_foreign_changes(self):
        self.config.write_text('{"theme":"dark","mcpServers":{"other":{"command":"old"}}}\n')
        result = self.configure("claude")
        changed = self.config.read_text().replace('"theme":"dark"', '"theme":"light"').replace('"command":"old"', '"command":"new"')
        self.config.write_text(changed)
        rollback = self.rollback("claude", result)
        self.assertTrue(rollback["unrelated_changes_preserved"])
        parsed = json.loads(self.config.read_text())
        self.assertEqual(parsed, {"theme": "light", "mcpServers": {"other": {"command": "new"}}})
        self.assertIn('"theme":"light"', self.config.read_text())
        self.assertIn('"command":"new"', self.config.read_text())

    def test_json_removal_preserves_foreign_entries_after_external_key_reordering(self):
        self.config.write_text('{"mcpServers":{"first":{"command":"one"},"last":{"command":"two"}}}')
        result = self.configure("claude")
        entry = json.loads(self.config.read_text())["mcpServers"][manager.SERVER]
        foreign = {"first": {"command": "one"}, "last": {"command": "two"}}
        self.config.write_text(json.dumps({"mcpServers": {manager.SERVER: entry, **foreign}, "external": 3}))
        self.rollback("claude", result)
        self.assertEqual(json.loads(self.config.read_text()), {"mcpServers": foreign, "external": 3})

    def test_external_change_to_managed_entry_is_never_removed(self):
        result = self.configure("claude")
        parsed = json.loads(self.config.read_text())
        parsed["mcpServers"][manager.SERVER]["env"] = {"USER_CHOICE": "keep"}
        self.config.write_text(json.dumps(parsed))
        before = self.config.read_bytes()
        with self.assertRaisesRegex(manager.InstallationError, "changed externally"):
            self.rollback("claude", result)
        self.assertEqual(self.config.read_bytes(), before)

    def test_new_config_rollback_keeps_valid_file_and_does_not_delete_assets(self):
        asset = self.workspace / "asset.zprj"
        asset.write_bytes(b"fixture asset")
        result = self.configure("claude", expected_sha256="missing")
        self.rollback("claude", result)
        self.assertTrue(self.config.is_file())
        self.assertEqual(json.loads(self.config.read_text()), {})
        self.assertEqual(asset.read_bytes(), b"fixture asset")
        self.assertTrue(Path(result["backup_path"]).exists())

    def test_configure_dry_run_has_no_filesystem_effects(self):
        result = self.configure("claude", dry_run=True)
        self.assertTrue(result["changed"])
        self.assertFalse(self.config.exists())
        self.assertFalse(self.backups.exists())
        self.assertFalse(list(self.root.glob(".*.lock")))

    def test_rollback_dry_run_and_repeated_rollback_are_safe(self):
        result = self.configure("claude")
        before = self.config.read_bytes()
        preview = self.rollback("claude", result, dry_run=True)
        self.assertTrue(preview["changed"])
        self.assertEqual(self.config.read_bytes(), before)
        self.rollback("claude", result)
        again = self.rollback("claude", result)
        self.assertFalse(again["changed"])

    def test_hash_guard_rejects_external_changes_before_configure(self):
        self.config.write_text('{"x":1}')
        with self.assertRaisesRegex(manager.InstallationError, "Expected config hash differs"):
            self.configure("claude", expected_sha256="missing")
        with self.assertRaisesRegex(manager.InstallationError, "Expected config hash differs"):
            self.configure("claude", expected_sha256="0" * 64)

    def test_external_writer_before_atomic_commit_is_preserved(self):
        self.config.write_text('{"x":1}')
        foreign = b'{"x":2,"foreign":true}'
        with self.assertRaisesRegex(manager.InstallationError, "changed before commit"):
            self.configure("claude", before_replace=lambda: self.config.write_bytes(foreign))
        self.assertEqual(self.config.read_bytes(), foreign)
        self.assertEqual([path.name for path in self.root.glob(".client-config.marvelous-*")], [".client-config.marvelous-mcp.lock"])

    def test_external_writer_before_rollback_commit_is_preserved(self):
        result = self.configure("claude")
        foreign = b'{"foreign":true}'
        with self.assertRaisesRegex(manager.InstallationError, "changed before commit"):
            self.rollback("claude", result, before_replace=lambda: self.config.write_bytes(foreign))
        self.assertEqual(self.config.read_bytes(), foreign)

    def test_symlink_hardlink_and_invalid_configs_are_refused(self):
        destination = self.root / "foreign.json"
        destination.write_text("{}")
        self.config.symlink_to(destination)
        with self.assertRaisesRegex(manager.InstallationError, "symbolic-link"):
            self.configure("claude")
        self.config.unlink()
        os.link(destination, self.config)
        with self.assertRaisesRegex(manager.InstallationError, "hard links"):
            self.configure("claude")
        self.config.unlink()
        for text in ('{"duplicate":1,"duplicate":2}', '{"mcpServers":[]}', '[]', '{invalid'):
            self.config.write_text(text)
            with self.assertRaises(manager.InstallationError):
                self.configure("claude")
            self.assertEqual(self.config.read_text(), text)

    def test_nonprivate_backup_dir_and_wrong_receipt_target_are_refused(self):
        self.backups.mkdir(mode=0o755)
        with self.assertRaisesRegex(manager.InstallationError, "private"):
            self.configure("claude")
        self.assertFalse(self.config.exists())
        self.backups.chmod(0o700)
        result = self.configure("claude")
        with self.assertRaisesRegex(manager.InstallationError, "different config"):
            manager.unconfigure(self.root / "other-config", "claude", result["receipt_path"], self.workspace)

    def test_incomplete_receipt_and_unproven_prepared_rollback_are_refused(self):
        result = self.configure("claude")
        receipt_path = Path(result["receipt_path"])
        receipt = json.loads(receipt_path.read_text())
        receipt_path.write_text('{}')
        with self.assertRaisesRegex(manager.InstallationError, "Incomplete installation receipt"):
            self.rollback("claude", result)
        receipt["state"] = "prepared"
        receipt_path.write_text(json.dumps(receipt))
        self.config.write_text(self.config.read_text() + "\n")
        with self.assertRaisesRegex(manager.InstallationError, "does not prove a committed config"):
            self.rollback("claude", result)

    def test_codex_tables_preserve_comments_foreign_bytes_and_exact_rollback(self):
        original = '# Keep comment\nmodel = "existing-model"\n\n[mcp_servers.other]\ncommand = "/foreign/path"\nargs = ["--flag"] # keep\n\n[profiles.work]\nmodel = "profile-model"\n'
        self.config.write_text(original)
        result = self.configure("codex")
        self.assertTrue(self.config.read_text().startswith(original))
        parsed = tomllib.loads(self.config.read_text())
        self.assertEqual(parsed["mcp_servers"][manager.SERVER]["tool_timeout_sec"], 130)
        self.assertEqual(parsed["profiles"]["work"]["model"], "profile-model")
        self.rollback("codex", result)
        self.assertEqual(self.config.read_text(), original)

    def test_codex_replace_restores_quoted_header_and_nested_env(self):
        original = 'model = "unchanged"\n[mcp_servers."marvelous_designer"]\ncommand = "/old"\n[mcp_servers."marvelous_designer".env]\nTOKEN = "secret"\n[mcp_servers.other]\ncommand = "/preserve"\n'
        self.config.write_text(original)
        with self.assertRaisesRegex(manager.InstallationError, "--replace"):
            self.configure("codex")
        result = self.configure("codex", replace=True)
        parsed = tomllib.loads(self.config.read_text())
        self.assertNotIn("env", parsed["mcp_servers"][manager.SERVER])
        self.assertEqual(parsed["mcp_servers"]["other"]["command"], "/preserve")
        self.rollback("codex", result)
        self.assertEqual(self.config.read_text(), original)

    def test_codex_rollback_preserves_later_foreign_table_and_root_change(self):
        self.config.write_text('model = "old"\n')
        result = self.configure("codex")
        self.config.write_text(self.config.read_text().replace('model = "old"', 'model = "new"') + '\n[mcp_servers.added]\ncommand = "/later"\n')
        self.rollback("codex", result)
        parsed = tomllib.loads(self.config.read_text())
        self.assertEqual(parsed["model"], "new")
        self.assertEqual(parsed["mcp_servers"], {"added": {"command": "/later"}})
        self.assertIn('[mcp_servers.added]\ncommand = "/later"\n', self.config.read_text())

    def test_codex_dotted_or_inline_target_rejected_without_reformatting(self):
        for text in ('mcp_servers = { marvelous_designer = { command = "/foreign" }, other = { command = "/keep" } }\n',
                     'mcp_servers.marvelous_designer.command = "/foreign"\n'):
            self.config.write_text(text)
            with self.assertRaisesRegex(manager.InstallationError, "inline/dotted"):
                self.configure("codex", replace=True)
            self.assertEqual(self.config.read_text(), text)

    def test_header_scanner_ignores_fake_tables_in_multiline_strings_and_arrays(self):
        original = 'text = """fake\n[mcp_servers.marvelous_designer]\ncommand = "/fake"\n"""\nvalues = [\n "[mcp_servers.marvelous_designer]",\n [1, 2]\n]\n'
        self.config.write_text(original)
        result = self.configure("codex")
        self.assertEqual(len(manager.toml_owned_sections(self.config.read_text())), 1)
        self.assertTrue(self.config.read_text().startswith(original))
        self.rollback("codex", result)
        self.assertEqual(self.config.read_text(), original)

    def test_cli_requires_explicit_config_path_and_does_not_print_values(self):
        command = [sys.executable, str(ROOT / "scripts/manage_installation.py"), "--workspace", str(self.workspace), "configure", "--host", "claude"]
        missing = subprocess.run(command, capture_output=True, text=True)
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("--config-path", missing.stderr)
        self.config.write_text('{"private":"SECRET_SENTINEL"}')
        preview = subprocess.run(command + ["--config-path", str(self.config), "--node", str(self.node), "--dry-run"], capture_output=True, text=True)
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertNotIn("SECRET_SENTINEL", preview.stdout + preview.stderr)
        self.assertFalse(self.backups.exists())


class DoctorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        for folder in ("bin", "build", "src", "dist", "bridge", "capabilities", "runtime/jobs"):
            (self.root / folder).mkdir(parents=True)
        for executable in ("bin/marvelous-mcp", "bin/node-runtime", "build/md-helper"):
            path = self.root / executable
            path.write_text("fixture")
            path.chmod(0o700)
        (self.root / "src/server.ts").write_text("server.registerTool('md_test', {});\n")
        self.source = self.root / "bridge/commands.json"
        self.source.write_text(json.dumps({"commands": [{"kind": "fixture", "input_schema": {"type": "object", "properties": {"kind": {"const": "fixture"}}, "required": ["kind"]}}]}))
        for output in ("server.js", "broker.js", "catalog.js", "config.js", "bridge.js", "media.js", "client.js"):
            (self.root / "dist" / output).write_text("fixture output")
        for ledger in ("registry.json", "contracts.json"):
            (self.root / "capabilities" / ledger).write_text(json.dumps({"source_hashes": {"bridge/commands.json": hashlib.sha256(self.source.read_bytes()).hexdigest()}}))
        (self.root / "capabilities/execution-evidence.json").write_text('{"records":[]}')

    def test_doctor_is_read_only_and_scope_is_metadata_only(self):
        before = {str(path.relative_to(self.root)): path.read_bytes() for path in self.root.rglob("*") if path.is_file()}
        report = manager.doctor(self.root)
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["release_scope"]["allowlisted_commands"], 1)
        self.assertEqual(report["release_scope"]["mcp_tools_static_declared"], 2)
        self.assertFalse(report["live_host_and_permissions_verified"])
        after = {str(path.relative_to(self.root)): path.read_bytes() for path in self.root.rglob("*") if path.is_file()}
        self.assertEqual(before, after)

    def test_doctor_detects_hash_drift_unfinished_jobs_and_avoids_payload_disclosure(self):
        self.source.write_text(self.source.read_text() + "\n")
        (self.root / "runtime/jobs/example.json").write_text('{"status":"unknown","commands":[{"secret":"SECRET_SENTINEL"}]}')
        report = manager.doctor(self.root)
        self.assertFalse(report["ok"])
        failures = [item["check"] for item in report["checks"] if not item["ok"]]
        self.assertIn("unfinished_jobs", failures)
        self.assertIn("source_hashes:capabilities/registry.json", failures)
        self.assertNotIn("SECRET_SENTINEL", json.dumps(report))

    def test_doctor_rejects_hash_paths_outside_workspace_and_bad_job_status(self):
        foreign = self.root.parent / (self.root.name + "-foreign")
        foreign.write_text("outside")
        self.addCleanup(lambda: foreign.unlink(missing_ok=True))
        (self.root / "capabilities/registry.json").write_text(json.dumps({"source_hashes": {str(foreign): hashlib.sha256(foreign.read_bytes()).hexdigest()}}))
        (self.root / "runtime/jobs/invalid.json").write_text('{"status":"unsupported"}')
        report = manager.doctor(self.root)
        self.assertFalse(report["ok"])
        self.assertIn("source_hashes:capabilities/registry.json", [item["check"] for item in report["checks"] if not item["ok"]])
        job_check = next(item for item in report["checks"] if item["check"] == "unfinished_jobs")
        self.assertEqual(job_check["invalid_files"], ["invalid.json"])


if __name__ == "__main__":
    unittest.main()
