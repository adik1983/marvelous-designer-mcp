// MCP progress notifications, client cancellation and tools/list_changed after a catalog reload (src/server.ts).
import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, mkdir, readFile, realpath, rename, rm, writeFile, cp, symlink, access } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { Client } from '@modelcontextprotocol/client';
import { StdioClientTransport } from '@modelcontextprotocol/client/stdio';
import { loadConfig } from '../dist/config.js';
import { Catalog } from '../dist/catalog.js';
import { Bridge, atomicJSON } from '../dist/bridge.js';
import { Broker } from '../dist/broker.js';

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const succeeded = (envelope, result) => ({ schema_version: '1', operation_id: envelope.operation_id, arguments_hash: envelope.arguments_hash, status: 'succeeded', result, after: { document_id: 'doc-test', observation_id: 'obs-next' }, verification: { level: 'observed', checks: ['mock'] } });

// A broker whose mock host plays a chunked simulation: it journals steps_completed like the dispatcher and
// stops early when the broker writes the cooperative cancel file.
async function simulationFixture(t, { chunks = 4, chunkMs = 800 } = {}) {
  const config = loadConfig(); config.runtimeDir = await mkdtemp(path.join(config.workspace, 'rprogress-')); config.socketPath = path.join(config.runtimeDir, 'broker.sock'); config.persistentAutostart = false;
  const seen = { ids: [], cancelled: [] };
  const broker = new Broker(config, await Catalog.load(config), new Bridge(config, async envelope => {
    seen.ids.push(envelope.operation_id);
    const write = (name, value) => atomicJSON(path.join(config.runtimeDir, name, `${envelope.operation_id}.json`), value);
    if (envelope.command.kind !== 'simulation.run') { await write('outbox', succeeded(envelope, { host: 'mock-only' })); return; }
    const total = envelope.command.total_steps; const step = total / chunks;
    await mkdir(path.join(config.runtimeDir, 'dispatcher-journal'), { recursive: true });
    for (let done = step; done <= total; done += step) {
      for (let waited = 0; waited < chunkMs; waited += 50) {
        if (await access(path.join(config.runtimeDir, 'cancel', `${envelope.operation_id}.json`)).then(() => true, () => false)) {
          seen.cancelled.push(envelope.operation_id);
          await write('outbox', { ...succeeded(envelope, { steps_completed: done - step, stop_reason: 'cancelled' }), status: 'partial', error: { code: 'cancelled', message: 'Cancelled at a chunk boundary' } });
          return;
        }
        await sleep(50);
      }
      await write('dispatcher-journal', { state: 'chunk_completed', steps_completed: done, requested_steps: total });
    }
    await write('outbox', succeeded(envelope, { steps_completed: total, stop_reason: 'completed' }));
  }));
  t.after(async () => { await broker.close(); await rm(config.runtimeDir, { recursive: true, force: true }); }); await broker.listen();
  return { config, seen };
}
async function connect(t, workspace, runtimeDir, options = {}) {
  const client = new Client({ name: 'marvelous-progress-test', version: '1.0.0' }, { capabilities: {}, ...options });
  const transport = new StdioClientTransport({ command: process.execPath, args: [path.join(workspace, 'dist/server.js')], cwd: workspace, env: { MD_RUNTIME_DIR: runtimeDir, PATH: process.env.PATH ?? '' }, stderr: 'pipe' });
  await client.connect(transport); t.after(() => client.close());
  return client;
}
const simulation = { document_id: 'doc-test', expected_observation: 'obs-test', total_steps: 400, chunk_steps: 100 };

test('a blocking simulation reports increasing native progress to a client that sent a progressToken', async t => {
  const { config } = await simulationFixture(t);
  const client = await connect(t, config.workspace, config.runtimeDir);
  const updates = [];
  const result = await client.callTool({ name: 'md_simulation_run', arguments: simulation }, { onprogress: update => updates.push(update) });
  assert.equal(result.isError, undefined, JSON.stringify(result.structuredContent));
  assert.equal(result.structuredContent.status, 'succeeded');
  assert.ok(updates.length >= 3, JSON.stringify(updates));
  assert.deepEqual(updates[0], { progress: 0, message: 'simulation.run running' });
  for (let i = 1; i < updates.length; i++) assert.ok(updates[i].progress > updates[i - 1].progress, JSON.stringify(updates));
  const native = updates.filter(update => update.total === 400);
  assert.ok(native.length >= 2, JSON.stringify(updates));
  assert.ok(native.every(update => update.progress % 100 === 0 && update.progress <= 400));
  assert.match(native.at(-1).message, /simulation\.run: \d+\/400 simulation steps/);
});

test('a batch reports step progress and a call without progressToken gets no notifications', async t => {
  const { config } = await simulationFixture(t, { chunks: 2, chunkMs: 900 });
  const client = await connect(t, config.workspace, config.runtimeDir);
  const updates = [];
  const result = await client.callTool({ name: 'md_batch_apply', arguments: { document_id: 'doc-test', expected_observation: 'obs-test', commands: [{ kind: 'simulation.run', total_steps: 200, chunk_steps: 100 }, { kind: 'state.get' }] } }, { onprogress: update => updates.push(update) });
  assert.equal(result.structuredContent.status, 'succeeded', JSON.stringify(result.structuredContent));
  assert.ok(updates.length >= 2 && updates.every(update => update.total === 2), JSON.stringify(updates));
  assert.match(updates[0].message, /^step 1\/2 simulation\.run/);
  let unsolicited = 0;
  client.setNotificationHandler('notifications/progress', () => { unsolicited++; });
  const quiet = await client.callTool({ name: 'md_simulation_run', arguments: { ...simulation, total_steps: 200, expected_observation: 'obs-quiet' } });
  assert.equal(quiet.structuredContent.status, 'succeeded');
  assert.equal(unsolicited, 0);
});

test('cancelling the tools/call cancels the running simulation at its next chunk', async t => {
  const { config, seen } = await simulationFixture(t, { chunks: 8, chunkMs: 500 });
  const client = await connect(t, config.workspace, config.runtimeDir);
  const controller = new AbortController();
  const call = client.callTool({ name: 'md_simulation_run', arguments: { ...simulation, total_steps: 800 } }, { signal: controller.signal, onprogress: update => { if (update.total === 800) controller.abort(); } });
  await assert.rejects(call);
  for (let waited = 0; waited < 5000 && !seen.cancelled.length; waited += 50) await sleep(50);
  assert.deepEqual(seen.cancelled, seen.ids);
  let job;
  for (let waited = 0; waited < 5000; waited += 50) {
    job = (await client.callTool({ name: 'md_job_get', arguments: { operation_id: seen.ids[0] } })).structuredContent;
    if (job.status !== 'running') break;
    await sleep(50);
  }
  assert.equal(job.status, 'partial', JSON.stringify(job));
  assert.equal(job.cancel_requested, true);
});

test('an abort that arrives before admission cancels the job as soon as it is admitted', async t => {
  const { config } = await simulationFixture(t);
  const broker = (method, params) => import('../dist/client.js').then(({ brokerRequest }) => brokerRequest(config, method, params));
  const key = 'early-abort-0001';
  assert.equal((await broker('job.abort', { progress_key: key })).cancellation, 'pending_until_admitted');
  const result = await broker('command.apply', { document_id: 'doc-test', expected_observation: 'obs-early', commands: [{ kind: 'simulation.run', total_steps: 400, chunk_steps: 100 }], progress_key: key });
  assert.ok(['cancelled', 'partial'].includes(result.status), JSON.stringify(result));
  assert.equal(result.cancel_requested, true);
  assert.deepEqual(await broker('job.progress', { progress_key: key }), { progress_key: key, known: false });
  await assert.rejects(broker('job.progress', { progress_key: 'x' }));
});

// The server reloads bridge/commands.json of its own workspace, so this test runs a copy of the server.
async function workspaceCopy(t) {
  const source = loadConfig().workspace;
  // Real path: the server derives its workspace from its resolved module path (/var -> /private/var on macOS).
  const workspace = await realpath(await mkdtemp(path.join(os.tmpdir(), 'md-mcp-reload-')));
  t.after(() => rm(workspace, { recursive: true, force: true }));
  await cp(path.join(source, 'dist'), path.join(workspace, 'dist'), { recursive: true });
  await mkdir(path.join(workspace, 'bridge')); await mkdir(path.join(workspace, 'config'));
  await cp(path.join(source, 'bridge/commands.json'), path.join(workspace, 'bridge/commands.json'));
  await cp(path.join(source, 'config/host.json'), path.join(workspace, 'config/host.json'));
  await symlink(path.join(source, 'node_modules'), path.join(workspace, 'node_modules'));
  return workspace;
}
async function writeCatalog(file, catalog) {
  await writeFile(`${file}.tmp`, typeof catalog === 'string' ? catalog : JSON.stringify(catalog));
  await rename(`${file}.tmp`, file);
}

test('a changed command catalog re-registers the tools and sends one tools/list_changed', async t => {
  const workspace = await workspaceCopy(t);
  const file = path.join(workspace, 'bridge/commands.json');
  const client = await connect(t, workspace, path.join(workspace, 'runtime'));
  let raw = 0;
  client.setNotificationHandler('notifications/tools/list_changed', () => { raw++; });
  const before = (await client.listTools()).tools;
  const byName = Object.fromEntries(before.map(tool => [tool.name, tool]));
  assert.ok(byName.md_uv_udim && byName.md_pattern_flip && !byName.md_sys_echo);

  const catalog = JSON.parse(await readFile(file, 'utf8'));
  const info = catalog.commands.find(command => command.kind === 'sys.info');
  catalog.commands = catalog.commands.filter(command => command.kind !== 'uv.udim');
  catalog.commands.find(command => command.kind === 'pattern.flip').description = 'Reloaded description.';
  catalog.commands.push({ ...info, kind: 'sys.echo', description: 'Reload probe.', input_schema: { ...info.input_schema, properties: { ...info.input_schema.properties, kind: { const: 'sys.echo' } } } });
  await writeCatalog(file, catalog);
  for (let waited = 0; waited < 8000 && raw === 0; waited += 100) await sleep(100);
  assert.equal(raw, 1, 'one coalesced tools/list_changed notification');
  const after = (await client.listTools()).tools;
  const now = Object.fromEntries(after.map(tool => [tool.name, tool]));
  assert.equal(after.length, before.length);
  assert.ok(now.md_sys_echo && !now.md_uv_udim);
  assert.match(now.md_pattern_flip.description, /^Reloaded description\./);
  assert.ok(now.md_command_apply.inputSchema.properties.command.properties.kind.enum.includes('sys.echo'));
  assert.ok(!now.md_batch_apply.inputSchema.properties.commands.items.properties.kind.enum.includes('uv.udim'));
  assert.ok(JSON.stringify(now.md_recipe_start.inputSchema).includes('sys.echo'));

  const listed = await client.callTool({ name: 'md_artifacts_query', arguments: {} });
  assert.match(listed.structuredContent.notice, /catalog was reloaded \(\d+ commands, 1 added, 1 removed\)/);
  assert.equal((await client.callTool({ name: 'md_artifacts_query', arguments: {} })).structuredContent.notice, undefined, 'the reload notice is shown once');

  await writeCatalog(file, '{"schema_version": "1", "commands": [');
  await sleep(1600);
  const broken = await client.callTool({ name: 'md_artifacts_query', arguments: {} });
  assert.match(broken.structuredContent.notice, /cannot be loaded/);
  assert.equal((await client.listTools()).tools.length, after.length, 'an unreadable catalog keeps the current tools');
  assert.equal(raw, 1);
});
