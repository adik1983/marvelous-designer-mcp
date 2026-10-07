import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { Client } from '@modelcontextprotocol/client';
import { StdioClientTransport } from '@modelcontextprotocol/client/stdio';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

async function toolNames(clientName, extraEnv = {}) {
  const env = { ...process.env, MD_PERSISTENT_AUTOSTART: '0', ...extraEnv };
  const client = new Client({ name: clientName, version: '1.0.0' });
  await client.connect(new StdioClientTransport({ command: process.execPath, args: [path.join(root, 'dist/server.js')], cwd: root, env, stderr: 'pipe' }));
  try { return (await client.listTools()).tools.map(tool => tool.name).sort(); } finally { await client.close(); }
}

test('every client, Codex included, gets the full tool list (one tool per command)', async () => {
  const catalog = JSON.parse(await readFile(path.join(root, 'bridge/commands.json'), 'utf8')).commands;
  // Codex 0.160 loads MCP tools deferred, so no reduced list exists any more; a leftover profile variable changes nothing.
  const codex = await toolNames('codex-mcp-client', { MD_TOOL_PROFILE: 'core' });
  const claude = await toolNames('claude-ai');
  assert.deepEqual(codex, claude);
  assert.ok(codex.length > catalog.length);
  for (const name of ['md_button_pairs', 'md_sewing_remove', 'md_render_image', 'md_command_apply', 'md_recipe_start']) assert.ok(codex.includes(name), name);
  // Commands whose MD bindings are constant no-ops on this host are not advertised.
  const host = JSON.parse(await readFile(path.join(root, 'config/host.json'), 'utf8'));
  for (const kind of Object.keys(host.unavailable_commands ?? {})) assert.ok(!codex.includes(`md_${kind.replaceAll('.', '_')}`), kind);
});
