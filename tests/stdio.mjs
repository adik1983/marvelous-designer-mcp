import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, rm, mkdir, writeFile } from 'node:fs/promises';
import { spawn } from 'node:child_process';
import path from 'node:path';
import { Client } from '@modelcontextprotocol/client';
import { StdioClientTransport } from '@modelcontextprotocol/client/stdio';
import { loadConfig } from '../dist/config.js';
import { Catalog } from '../dist/catalog.js';
import { Bridge, atomicJSON } from '../dist/bridge.js';
import { Broker } from '../dist/broker.js';

async function fixture(t) {
  const config = loadConfig(); config.runtimeDir = await mkdtemp(path.join(config.workspace, 'stest-')); config.socketPath = path.join(config.runtimeDir, 'broker.sock');
  const broker = new Broker(config, await Catalog.load(config), new Bridge(config, async envelope => {
    await atomicJSON(path.join(config.runtimeDir, 'outbox', `${envelope.operation_id}.json`), { schema_version: '1', operation_id: envelope.operation_id, arguments_hash: envelope.arguments_hash, status: 'succeeded', result: { host: 'mock-only', document_id: 'doc-test', observation_id: 'obs-test' }, verification: { level: 'observed', checks: ['mock'] } });
  }));
  t.after(async () => { await broker.close(); await rm(config.runtimeDir, { recursive: true, force: true }); }); await broker.listen();
  return config;
}

test('official SDK v2 client negotiates real stdio, validates tools, calls and reads resources/prompts', async t => {
  const config = await fixture(t);
  const client = new Client({ name: 'marvelous-test', version: '1.0.0' }, { capabilities: {}, versionNegotiation: { mode: { pin: '2026-07-28' } } });
  const transport = new StdioClientTransport({ command: process.execPath, args: [path.join(config.workspace, 'dist/server.js')], cwd: config.workspace, env: { MD_RUNTIME_DIR: config.runtimeDir, PATH: process.env.PATH ?? '' }, stderr: 'pipe' });
  let errors = ''; transport.stderr?.on('data', chunk => { errors += chunk; });
  await client.connect(transport); t.after(() => client.close());
  assert.equal(client.getNegotiatedProtocolVersion(), '2026-07-28');
  assert.equal(client.getProtocolEra(), 'modern');
  assert.match(client.getInstructions(), /md_state_get/);
  const tools = await client.listTools();
  assert.ok(tools.tools.some(tool => tool.name === 'md_system_info')); assert.ok(tools.tools.some(tool => tool.name === 'md_quality_check'));
  const pattern = tools.tools.find(tool => tool.name === 'md_pattern_create'); assert.ok(pattern.inputSchema.required.includes('expected_observation')); assert.equal(pattern.annotations.idempotentHint, false);
  const state = await client.callTool({ name: 'md_state_get', arguments: { operation_id: 'stdio-state' } });
  assert.equal(state.isError, undefined); assert.equal(state.structuredContent.status, 'succeeded');
  const bad = await client.callTool({ name: 'md_command_apply', arguments: { command: { kind: 'python.exec', code: 'print(1)' } } });
  assert.equal(bad.isError, true);
  const capabilities = await client.callTool({ name: 'md_capabilities_query', arguments: { query: 'pattern', section: 'commands', limit: 2 } });
  assert.equal(capabilities.structuredContent.entries.length, 2);
  const contract = await client.callTool({ name: 'md_contracts_query', arguments: { function_id: 'pattern_api.CreatePatternWithPoints', group: 'parameters', limit: 2 } });
  assert.equal(contract.isError, undefined); assert.ok(contract.structuredContent.total > 0); assert.ok(contract.structuredContent.items.length > 0 && contract.structuredContent.items.length <= 2);
  assert.ok(contract.structuredContent.items.every(item => item.function_id === 'pattern_api.CreatePatternWithPoints'));
  await mkdir(path.join(config.workspace, 'artifacts'), { recursive: true });
  const artifactDir = await mkdtemp(path.join(config.workspace, 'artifacts', 'atest-'));
  t.after(() => rm(artifactDir, { recursive: true, force: true }));
  await mkdir(path.join(artifactDir, 'nested')); const artifactFile = path.join(artifactDir, 'nested', 'example.obj'); await writeFile(artifactFile, '# offline listing fixture\n');
  const artifacts = await client.callTool({ name: 'md_artifacts_query', arguments: { limit: 100 } });
  assert.equal(artifacts.isError, undefined); assert.ok(artifacts.structuredContent.entries.some(item => item.path === artifactFile));
  const resources = await client.listResources(); assert.equal(resources.resources.length, 4);
  const commands = await client.readResource({ uri: 'marvelous://commands' }); assert.ok(JSON.parse(commands.contents[0].text).commands.length >= 17);
  const prompt = await client.getPrompt({ name: 'marvelous_safe_authoring' }); assert.match(prompt.messages[0].content.text, /md_job_get/);
  assert.equal(errors, '');
});

test('legacy initialize client is served by SDK v2 stdio compatibility path', async t => {
  const config = await fixture(t);
  const child = spawn(process.execPath, [path.join(config.workspace, 'dist/server.js')], { cwd: config.workspace, env: { ...process.env, MD_RUNTIME_DIR: config.runtimeDir }, stdio: ['pipe', 'pipe', 'pipe'] });
  t.after(() => { child.stdin.end(); child.kill(); });
  const pending = new Map(); let buffer = ''; let nextId = 0;
  child.stdout.on('data', chunk => {
    buffer += chunk;
    let newline;
    while ((newline = buffer.indexOf('\n')) >= 0) { const line = buffer.slice(0, newline); buffer = buffer.slice(newline + 1); const msg = JSON.parse(line); if (pending.has(msg.id)) { pending.get(msg.id)(msg); pending.delete(msg.id); } }
  });
  const request = (method, params) => new Promise((resolve, reject) => { const id = ++nextId; const timer = setTimeout(() => reject(new Error('legacy request timeout')), 5000); pending.set(id, msg => { clearTimeout(timer); resolve(msg); }); child.stdin.write(JSON.stringify({ jsonrpc: '2.0', id, method, params }) + '\n'); });
  const initialized = await request('initialize', { protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 'legacy-test', version: '1.0.0' } });
  assert.equal(initialized.result.protocolVersion, '2025-06-18');
  assert.match(initialized.result.instructions, /md_state_get/);
  child.stdin.write(JSON.stringify({ jsonrpc: '2.0', method: 'notifications/initialized' }) + '\n');
  const tools = await request('tools/list', {}); assert.ok(tools.result.tools.some(tool => tool.name === 'md_state_get'));
  const called = await request('tools/call', { name: 'md_state_get', arguments: { operation_id: 'legacy-state' } }); assert.equal(called.result.structuredContent.status, 'succeeded');
});
