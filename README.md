# Marvelous Designer MCP

**Draft, sew and inspect garments in Marvelous Designer from Claude Desktop or Codex.** This local Model Context Protocol (MCP) server connects both clients to one running copy of Marvelous Designer. A shared broker queues edits so the clients can work on the same project in sequence.

[Deutsch](README.de.md) · [Quick start](#quick-start) · [Jacket recipe](acceptance/jacket-recipe.json) · [Garment workflow](docs/workflows/aaa-garment-workflow.md) · [Tool catalog](capabilities/README.md)

[![Ten pieces of the chore jacket pattern. The two highlighted fronts show six button pairs and patch pocket placements.](docs/workflows/jacket-pattern.svg)](docs/workflows/jacket.md)

The [chore jacket](docs/workflows/jacket.md) starts with two flat front panels. The recipe places six button pairs, drapes the jacket open, then fastens it from the top down. The diagram above uses the actual [pattern coordinates](acceptance/jacket-recipe.json). For a smaller project, try the [four-piece T-shirt](docs/workflows/tshirt.md).

| Task | Tools to try |
| --- | --- |
| Draft a T-shirt, bodice, skirt or trousers from measurements | `md_pattern_block` |
| Inspect seam direction and compare edge lengths on a numbered diagram | `md_sewing_check`, `md_pattern_diagram` |
| Simulate the garment and measure fit on an avatar | `md_simulation_run`, `md_fit_map` |
| Check mesh quality, UVs and scale after export | `md_quality_check`, `md_target_import_check` (Blender) |

## Quick start

**Tested host** · [Marvelous Designer Personal 2026.1.219](config/host.json) on macOS with Apple silicon, installed at `/Applications/MarvelousDesigner.app`. The bridge checks the host version. The Swift helper requires macOS. Other builds are outside the current host profile.

### 1. Build and check the server

Use Node.js 22+, pnpm 11.19.0, Python 3.11+ and the Swift compiler from Xcode or its Command Line Tools. Choose a short local path for the broker socket.

```sh
git clone https://github.com/adik1983/marvelous-designer-mcp.git
cd marvelous-designer-mcp
pnpm install --frozen-lockfile --ignore-scripts
pnpm run build
pnpm run build:native
python3 scripts/manage_installation.py doctor
```

Look for `"ok": true`. You can also query the actual MCP server **with Marvelous Designer closed**. This command searches the catalog and should return `md_sewing_check`.

```sh
bin/node-runtime acceptance/mcp-call.mjs md_capabilities_query '{"query":"sewing.check","limit":1}'
```

### 2. Connect a client

Run `pwd` in the repository to get the absolute workspace path. Replace the placeholders in the example for your client, merge the entry into its existing configuration and restart the client.

- **[Codex](config/codex.example.toml)** runs `bin/marvelous-mcp` over stdio. The launcher uses `MARVELOUS_NODE`, then Node on `PATH`, then the current user's bundled Codex runtime.
- **[Claude Desktop](config/claude.example.json)** runs Node directly. Use `command -v node` for the executable and the absolute path to `dist/server.js` for its argument.

The [installation manager](docs/setup/local-installation.md) also supports configuration previews, private backups and rollback.

### 3. Connect Marvelous Designer

1. Open a single instance of Marvelous Designer. In its Plug-in Manager, register [`bridge/launch.py`](bridge/launch.py) as **Marvelous MCP Bridge**.
2. Start the bridge manually via **Plugins → Plug-in → Marvelous MCP Bridge** once per session. Selecting it again stops the bridge.
3. For automatic startup, set `"helper_mode": "app"` in [`config/local.json`](docs/setup/persistent-bridge.md) and grant **Accessibility** to `build/MDHelper.app` in macOS. Recheck that permission after rebuilding the helper. Screen Recording is only needed for window capture.

Try this in your client with a project open.

> Use `md_system_info` and `md_state_get` to report the host version and current document. Leave the project unchanged.

## Before editing a project

- Save your work first. The jacket and T-shirt recipes open an empty project and require two local assets from your own installation. Copy `FV2.1_Mannequin.avt` and `V2_Woven_Poplin_1.zfab` into `artifacts/private-fixtures/` before running either recipe. See [recipe setup](docs/workflows/tshirt.md). Outputs go under `artifacts/`.
- Read `md_state_get` before an edit. Use the current `document_id` and pass `observation_id` as `expected_observation`. Refresh both after edits and Save As.
- After a timeout, check `md_job_get` and compare the actual document with the job before retrying. An `unknown` job blocks further edits until `md_job_resolve`. Reuse an `operation_id` only for an identical retry.

## Development

```sh
pnpm test
python3 -m unittest discover -s tests -p 'test_*.py'
python3 scripts/build_manifest.py --check
python3 scripts/generate_contracts.py --check
```

The [October 2026 host audit](docs/reports/release-audit-2026-10-07.md) records calls to all **128 MCP tools**. The [registry](capabilities/registry.json) tracks 109 underlying commands separately, with live evidence for 105. See [host limitations](docs/reports/md-host-api-limits-2026-10-07.md) for unavailable operations such as grading.

[Write an extension](docs/dev/extension-guide.md) · [Project files](docs/setup/github-versioning.md) · [Test reports and maintenance](docs/HANDOFF.md)
