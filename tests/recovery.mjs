import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, mkdir, readFile, writeFile, rm, stat, symlink } from 'node:fs/promises';
import { createConnection, createServer } from 'node:net';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import path from 'node:path';
import { loadConfig, MdError } from '../dist/config.js';
import { Bridge, atomicJSON, canonicalHash } from '../dist/bridge.js';
import { Broker } from '../dist/broker.js';
import { Catalog } from '../dist/catalog.js';
import { brokerRequest } from '../dist/client.js';
import { JsonLineReader } from '../dist/ipc.js';

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
async function until(predicate, timeout = 3000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) { if (await predicate()) return; await sleep(20); }
  assert.fail('Condition did not complete before its deadline');
}
async function fixture(t, runnerFactory, listen = true) {
  const config = loadConfig();
  config.runtimeDir = await mkdtemp(path.join(config.workspace, 'rrecovery-'));
  config.socketPath = path.join(config.runtimeDir, 'broker.sock'); config.timeoutMs = 1000; config.persistentAutostart = false;
  const catalog = await Catalog.load(config);
  const bridge = new Bridge(config, runnerFactory?.(config));
  const broker = new Broker(config, catalog, bridge);
  t.after(async () => { await broker.close(); await rm(config.runtimeDir, { recursive: true, force: true }); });
  if (listen) await broker.listen();
  return { config, catalog, bridge, broker };
}
const response = (envelope, status = 'succeeded') => ({
  schema_version: '1', operation_id: envelope.operation_id, arguments_hash: envelope.arguments_hash, status,
  result: { label: 'Größe 😀', kind: envelope.command.kind },
  ...(status !== 'succeeded' && { error: { code: 'native_test', message: 'Controlled contract fixture' } }),
});
const complete = config => async envelope => atomicJSON(path.join(config.runtimeDir, 'outbox', `${envelope.operation_id}.json`), response(envelope));
async function journal(config, id, commands, overrides = {}) {
  return {
    operation_id: id, arguments_hash: await canonicalHash(commands.length === 1 ? commands[0] : { kind: 'broker.batch', commands }, config.pythonPath), commands,
    timeout_ms: 1000, status: 'queued', created_at: Date.now(), updated_at: Date.now(), cancel_requested: false, results: [], ...overrides,
  };
}

test('unknown host result retains its step and concurrent reconciliation commits a late result once', async t => {
  let first; const calls = [];
  const { broker, bridge, config } = await fixture(t, config => async envelope => {
    calls.push(envelope.operation_id);
    if (envelope.operation_id.endsWith('-s1')) first = envelope;
    await atomicJSON(path.join(config.runtimeDir, 'outbox', `${envelope.operation_id}.json`), response(envelope, envelope.operation_id.endsWith('-s1') ? 'unknown' : 'succeeded'));
  });
  const unknown = await broker.apply({ operation_id: 'late-batch', commands: [{ kind: 'state.get' }, { kind: 'sys.info' }] });
  assert.equal(unknown.status, 'unknown'); assert.equal(unknown.active_step, 0); assert.equal(unknown.results.length, 0);
  await atomicJSON(path.join(config.runtimeDir, 'outbox', `${first.operation_id}.json`), response(first));
  const read = bridge.readResult.bind(bridge);
  bridge.readResult = async (...args) => { await sleep(30); return read(...args); };
  await Promise.all(Array.from({ length: 24 }, () => broker.get({ operation_id: 'late-batch' })));
  await until(async () => (await broker.get({ operation_id: 'late-batch' })).status === 'succeeded');
  const finished = await broker.get({ operation_id: 'late-batch' });
  assert.equal(finished.results.length, 2); assert.deepEqual(calls, ['late-batch-s1', 'late-batch-s2']);
});

test('a native partial outcome remains partial even when it is the first step', async t => {
  const { broker } = await fixture(t, config => async envelope => atomicJSON(path.join(config.runtimeDir, 'outbox', `${envelope.operation_id}.json`), response(envelope, 'partial')));
  assert.equal((await broker.apply({ operation_id: 'native-partial', commands: [{ kind: 'state.get' }] })).status, 'partial');
});

test('batch step IDs cannot collide with separately admitted operation IDs in either order', async t => {
  const { broker } = await fixture(t, complete);
  await broker.apply({ operation_id: 'parent', commands: [{ kind: 'state.get' }, { kind: 'sys.info' }] });
  await assert.rejects(broker.start({ operation_id: 'parent-s1', commands: [{ kind: 'state.get' }] }), { code: 'IDEMPOTENCY_CONFLICT' });
  await broker.apply({ operation_id: 'reverse-s1', commands: [{ kind: 'state.get' }] });
  await assert.rejects(broker.start({ operation_id: 'reverse', commands: [{ kind: 'state.get' }, { kind: 'sys.info' }] }), { code: 'IDEMPOTENCY_CONFLICT' });
});

test('invalid journal hash fails startup before dispatch and releases the newly acquired lock', async t => {
  let calls = 0;
  const { broker, config, catalog } = await fixture(t, () => async () => { calls++; }, false);
  await mkdir(path.join(config.runtimeDir, 'jobs'));
  await atomicJSON(path.join(config.runtimeDir, 'jobs', 'corrupt.json'), await journal(config, 'corrupt', [{ kind: 'state.get' }], { arguments_hash: '0'.repeat(64) }));
  await assert.rejects(broker.listen(), { code: 'JOURNAL_CORRUPT' });
  assert.equal(calls, 0); await assert.rejects(stat(path.join(config.runtimeDir, 'broker.lock')), { code: 'ENOENT' });
  await rm(path.join(config.runtimeDir, 'jobs', 'corrupt.json'));
  const recovered = new Broker(config, catalog, new Bridge(config, complete(config)));
  t.after(() => recovered.close()); await recovered.listen();
  assert.equal((await recovered.apply({ operation_id: 'after-repair', commands: [{ kind: 'state.get' }] })).status, 'succeeded');
});

test('journals from an older command schema never block startup; unfinished ones are kept but never dispatched', async t => {
  const calls = [];
  const runner = config => async envelope => { calls.push(envelope.operation_id); await complete(config)(envelope); };
  const { broker, config, catalog } = await fixture(t, runner, false);
  await mkdir(path.join(config.runtimeDir, 'jobs'));
  const stale = [{ kind: 'state.get', removed_property: true }];
  await atomicJSON(path.join(config.runtimeDir, 'jobs', 'old-done.json'), await journal(config, 'old-done', stale, { status: 'failed' }));
  await broker.listen();
  assert.equal((await broker.get({ operation_id: 'old-done' })).status, 'failed');
  assert.equal((await broker.apply({ operation_id: 'after-schema-change', commands: [{ kind: 'state.get' }] })).status, 'succeeded');
  await broker.close();
  // A catalog update restarts the broker while a queued job and an unknown mutation from the old catalog exist.
  const staleMutation = [{ kind: 'pattern.set', index: 0, name: 'Old', removed_property: true }];
  const staleHash = (await journal(config, 'x', staleMutation)).arguments_hash;
  await atomicJSON(path.join(config.runtimeDir, 'jobs', 'old-queued.json'), await journal(config, 'old-queued', stale, { created_at: 1 }));
  await atomicJSON(path.join(config.runtimeDir, 'jobs', 'old-unknown.json'), await journal(config, 'old-unknown', staleMutation, { status: 'unknown', created_at: 2, active_step: 0, active_hash: staleHash, dispatched_at: 1, error: { code: 'EXECUTION_TIMEOUT', message: 'old' } }));
  const restarted = new Broker(config, catalog, new Bridge(config, runner(config)));
  t.after(() => restarted.close());
  await restarted.listen();
  const queued = await restarted.get({ operation_id: 'old-queued' });
  assert.equal(queued.status, 'failed'); assert.equal(queued.error.code, 'CATALOG_CHANGED');
  const unknown = await restarted.get({ operation_id: 'old-unknown' });
  assert.equal(unknown.status, 'unknown'); assert.equal(unknown.cancel_requested, true);
  assert.equal((await restarted.handle('ping')).writer_blocked, true);
  assert.equal((await restarted.resolve({ operation_id: 'old-unknown', resolution: 'abandoned' })).status, 'resolved');
  assert.equal((await restarted.apply({ operation_id: 'after-update', commands: [{ kind: 'state.get' }] })).status, 'succeeded');
  // Neither job of the old catalog ever reached the host.
  assert.deepEqual(calls, ['after-schema-change', 'after-update']);
});

test('runtime subdirectory symlinks and malformed PID locks fail closed', async t => {
  const { broker, config } = await fixture(t, complete, false);
  const external = await mkdtemp(path.join(config.workspace, 'rexternal-'));
  t.after(() => rm(external, { recursive: true, force: true }));
  await symlink(external, path.join(config.runtimeDir, 'jobs'));
  await assert.rejects(broker.listen(), { code: 'UNSAFE_RUNTIME' });
  await assert.rejects(stat(path.join(config.runtimeDir, 'broker.lock')), { code: 'ENOENT' });
  const other = new Broker(config, await Catalog.load(config), new Bridge(config, complete(config)));
  await atomicJSON(path.join(config.runtimeDir, 'broker.lock'), { pid: 0 });
  await assert.rejects(other.listen(), { code: 'BROKER_LOCK_INVALID' });
  assert.deepEqual(JSON.parse(await readFile(path.join(config.runtimeDir, 'broker.lock'), 'utf8')), { pid: 0 });
});

test('queued jobs retain admission order after restart rather than filename order', async t => {
  const calls = [];
  const { broker, config } = await fixture(t, config => async envelope => { calls.push(envelope.operation_id); await complete(config)(envelope); }, false);
  await mkdir(path.join(config.runtimeDir, 'jobs'));
  await atomicJSON(path.join(config.runtimeDir, 'jobs', 'z-first.json'), await journal(config, 'z-first', [{ kind: 'state.get' }], { created_at: 1 }));
  await atomicJSON(path.join(config.runtimeDir, 'jobs', 'a-second.json'), await journal(config, 'a-second', [{ kind: 'sys.info' }], { created_at: 2 }));
  await broker.listen(); await until(async () => (await broker.get({ operation_id: 'a-second' })).status === 'succeeded');
  assert.deepEqual(calls, ['z-first', 'a-second']);
});

test('cancellation during preparation prevents dispatch and cancellation after completion is inert', async t => {
  let release; let reading = false; let calls = 0;
  const { broker, bridge } = await fixture(t, config => async envelope => { calls++; await complete(config)(envelope); });
  const read = bridge.readResult.bind(bridge);
  const gate = new Promise(resolve => { release = resolve; });
  bridge.readResult = async (...args) => { reading = true; await gate; return read(...args); };
  await broker.start({ operation_id: 'cancel-preparing', commands: [{ kind: 'state.get' }] }); await until(() => reading);
  await broker.cancel({ operation_id: 'cancel-preparing' }); release();
  await until(async () => (await broker.get({ operation_id: 'cancel-preparing' })).status === 'cancelled'); assert.equal(calls, 0);
  const done = await broker.apply({ operation_id: 'cancel-completed', commands: [{ kind: 'sys.info' }] }); assert.equal(done.status, 'succeeded');
  const cancelled = await broker.cancel({ operation_id: done.operation_id });
  assert.equal(cancelled.status, 'succeeded'); assert.equal(cancelled.cancellation, 'already_completed'); assert.equal(cancelled.cancel_requested, false);
});

test('inbox write rejection is proven before dispatch and releases the writer', async t => {
  let calls = 0;
  const { broker, config } = await fixture(t, config => async envelope => { calls++; await complete(config)(envelope); });
  await rm(path.join(config.runtimeDir, 'inbox'), { recursive: true });
  const blocked = await broker.apply({ operation_id: 'inbox-failure', commands: [{ kind: 'state.get' }] });
  assert.equal(blocked.status, 'failed'); assert.equal(blocked.error.code, 'INBOX_WRITE_FAILED'); assert.equal(calls, 0);
  await mkdir(path.join(config.runtimeDir, 'inbox'));
  assert.equal((await broker.apply({ operation_id: 'inbox-restored', commands: [{ kind: 'state.get' }] })).status, 'succeeded'); assert.equal(calls, 1);
});

test('dispatch evidence retains only the adapter, identity and bound host PID', async t => {
  const config = loadConfig(); const root = await mkdtemp(path.join(config.workspace, 'revidence-'));
  config.workspace = root; config.runtimeDir = path.join(root, 'runtime'); config.persistentAutostart = false; config.helperDispatch = true;
  t.after(() => rm(root, { recursive: true, force: true }));
  const bridge = new Bridge(config); await bridge.prepare();
  bridge.helper = async () => ({ status: 'triggered', adapter: 'python-plugin', pid: 123, unwanted: 'private UI text' });
  const envelope = { schema_version: '1', operation_id: 'evidence', arguments_hash: 'a'.repeat(64), expires_at: 1, expected_host: config.host, allowed_roots: [], command: { kind: 'state.get' } };
  await bridge.launch(envelope);
  const evidence = JSON.parse(await readFile(path.join(config.runtimeDir, 'dispatch-evidence', 'evidence.json'), 'utf8'));
  assert.deepEqual(Object.keys(evidence).sort(), ['adapter', 'arguments_hash', 'operation_id', 'pid', 'schema_version', 'triggered_at']);
  assert.equal(evidence.adapter, 'python-plugin'); assert.equal(evidence.operation_id, 'evidence'); assert.equal(evidence.pid, 123);
  assert.equal((await stat(path.join(config.runtimeDir, 'dispatch-evidence', 'evidence.json'))).mode & 0o777, 0o600);
});

test('UTF-8 framing preserves split Unicode and rejects invalid or oversized frames', () => {
  const wire = Buffer.from('{"label":"Größe 😀"}\n'); const reader = new JsonLineReader(128, 'request'); let frame;
  for (const byte of wire) frame = reader.push(Buffer.from([byte])) ?? frame;
  assert.deepEqual(JSON.parse(frame), { label: 'Größe 😀' });
  assert.throws(() => new JsonLineReader(128, 'request').push(Buffer.from([0xc3, 10])), { code: 'IPC_INVALID_UTF8' });
  assert.throws(() => new JsonLineReader(3, 'request').push(Buffer.from('four')), { code: 'REQUEST_TOO_LARGE' });
});

test('IPC client preserves a server response split inside a UTF-8 character', async t => {
  const { config } = await fixture(t, complete, false);
  const server = createServer(socket => socket.once('data', async () => {
    const data = Buffer.from(JSON.stringify({ result: { label: 'Größe 😀' } }) + '\n');
    const split = data.indexOf(Buffer.from('😀')) + 1;
    socket.write(data.subarray(0, split)); await sleep(30); socket.end(data.subarray(split));
  }));
  t.after(() => new Promise(resolve => server.close(resolve)));
  await new Promise(resolve => server.listen(config.socketPath, resolve));
  assert.deepEqual(await brokerRequest(config, 'ping'), { label: 'Größe 😀' });
});

test('ordered close does not wait for an idle IPC connection', async t => {
  const { broker, config } = await fixture(t, complete);
  const socket = createConnection(config.socketPath); await once(socket, 'connect'); t.after(() => socket.destroy());
  await Promise.race([broker.close(), sleep(500).then(() => assert.fail('Idle connection prevented shutdown'))]);
  await assert.rejects(stat(path.join(config.runtimeDir, 'broker.lock')), { code: 'ENOENT' });
});

test('SIGTERM waits for the active step, persists remaining steps and releases the writer afterward', async t => {
  const { config } = await fixture(t, complete, false);
  const program = `
    import { readFile, writeFile } from 'node:fs/promises';
    import path from 'node:path';
    import { loadConfig } from './dist/config.js';
    import { Catalog } from './dist/catalog.js';
    import { Bridge, atomicJSON } from './dist/bridge.js';
    import { Broker } from './dist/broker.js';
    const c = loadConfig(); c.timeoutMs = 2000;
    const runner = async e => {
      await writeFile(path.join(c.runtimeDir, 'started'), e.operation_id);
      while (true) { try { await readFile(path.join(c.runtimeDir, 'permit')); break; } catch { await new Promise(r => setTimeout(r, 10)); } }
      await atomicJSON(path.join(c.runtimeDir, 'outbox', e.operation_id + '.json'), { schema_version: '1', operation_id: e.operation_id, arguments_hash: e.arguments_hash, status: 'succeeded', result: {} });
    };
    const b = new Broker(c, await Catalog.load(c), new Bridge(c, runner));
    process.on('SIGTERM', () => { void b.close().then(() => process.exit(0)); });
    await b.listen(); process.stdout.write('ready\\n');
  `;
  const child = spawn(process.execPath, ['--input-type=module', '-e', program], { cwd: config.workspace, env: { ...process.env, MD_RUNTIME_DIR: config.runtimeDir }, stdio: ['ignore', 'pipe', 'pipe'] });
  let stderr = ''; child.stderr.on('data', chunk => { stderr += chunk; });
  t.after(async () => { if (child.exitCode === null) { await writeFile(path.join(config.runtimeDir, 'permit'), ''); child.kill('SIGTERM'); await once(child, 'exit'); } });
  await once(child.stdout, 'data');
  await brokerRequest(config, 'job.start', { operation_id: 'signal-batch', commands: [{ kind: 'state.get' }, { kind: 'sys.info' }] });
  await until(async () => readFile(path.join(config.runtimeDir, 'started')).then(() => true).catch(() => false));
  const exit = once(child, 'exit'); child.kill('SIGTERM'); await sleep(100);
  assert.equal(child.exitCode, null); assert.equal((await stat(path.join(config.runtimeDir, 'broker.lock'))).isFile(), true);
  await writeFile(path.join(config.runtimeDir, 'permit'), ''); const [code] = await exit; assert.equal(code, 0, stderr);
  const saved = JSON.parse(await readFile(path.join(config.runtimeDir, 'jobs', 'signal-batch.json'), 'utf8'));
  assert.equal(saved.status, 'queued'); assert.equal(saved.results.length, 1); assert.equal(saved.active_step, undefined);
  assert.equal(await readFile(path.join(config.runtimeDir, 'started'), 'utf8'), 'signal-batch-s1');
  await assert.rejects(stat(path.join(config.runtimeDir, 'broker.lock')), { code: 'ENOENT' });
});

test('concurrent processes recovering one dead lock admit exactly one broker writer', async t => {
  const { config } = await fixture(t, complete, false);
  await atomicJSON(path.join(config.runtimeDir, 'broker.lock'), { pid: 2147483647 });
  const program = `
    import { loadConfig } from './dist/config.js';
    import { Catalog } from './dist/catalog.js';
    import { Bridge } from './dist/bridge.js';
    import { Broker } from './dist/broker.js';
    const c = loadConfig(); const b = new Broker(c, await Catalog.load(c), new Bridge(c, async () => {}));
    process.on('SIGTERM', () => { void b.close().then(() => process.exit(0)); });
    try { await b.listen(); process.stdout.write(JSON.stringify({ ready: true, pid: process.pid }) + '\\n'); }
    catch (e) { process.stdout.write(JSON.stringify({ ready: false, code: e.code }) + '\\n'); process.exit(0); }
  `;
  const children = Array.from({ length: 6 }, () => spawn(process.execPath, ['--input-type=module', '-e', program], { cwd: config.workspace, env: { ...process.env, MD_RUNTIME_DIR: config.runtimeDir }, stdio: ['ignore', 'pipe', 'pipe'] }));
  t.after(async () => Promise.all(children.map(async child => { if (child.exitCode === null) { const exit = once(child, 'exit'); child.kill('SIGTERM'); await exit; } })));
  const starts = await Promise.all(children.map(async child => JSON.parse(String((await once(child.stdout, 'data'))[0]).trim())));
  assert.equal(starts.filter(item => item.ready).length, 1);
  assert.ok(starts.filter(item => !item.ready).every(item => ['BROKER_STARTING', 'BROKER_ALREADY_RUNNING'].includes(item.code)));
  assert.equal((await brokerRequest(config, 'ping')).pid, starts.find(item => item.ready).pid);
});

test('late completion cannot launch another job while its original helper is still active', async t => {
  let release; let first; const calls = [];
  const helper = new Promise(resolve => { release = resolve; });
  const { broker, config, bridge } = await fixture(t, config => async envelope => {
    calls.push(envelope.operation_id);
    if (envelope.operation_id === 'helper-pending') { first = envelope; await helper; }
    else await complete(config)(envelope);
  });
  t.after(() => release());
  bridge.helper = async command => ({ status: 'observed', mocked: command });
  assert.equal((await broker.apply({ operation_id: 'helper-pending', commands: [{ kind: 'state.get' }] })).status, 'unknown');
  await broker.start({ operation_id: 'after-helper', commands: [{ kind: 'sys.info' }] });
  await atomicJSON(path.join(config.runtimeDir, 'outbox', first.operation_id + '.json'), response(first));
  await broker.reconcile(); await sleep(100); assert.deepEqual(calls, ['helper-pending']);
  // Read-only inspection is allowed while the helper is still active (e.g. a modal dialog).
  assert.equal((await broker.handle('ui.inspect', {})).status, 'observed');
  await assert.rejects(broker.handle('ui.capture', { path: path.join(config.workspace, 'artifacts', 'busy.png') }), { code: 'APP_BUSY' });
  release(); await until(async () => (await broker.get({ operation_id: 'after-helper' })).status === 'succeeded');
  assert.deepEqual(calls, ['helper-pending', 'after-helper']);
});

// ---- unknown deadlock (Phase 0) -------------------------------------------------------
const outbox = (config, id) => path.join(config.runtimeDir, 'outbox', `${id}.json`);
const guards = { document_id: 'doc-test', expected_observation: 'obs-test' };

test('a host-final unknown blocks mutations, permits reads, and md_job_resolve releases the writer durably', async t => {
  const calls = [];
  const { broker, config, catalog } = await fixture(t, config => async envelope => {
    calls.push(envelope.operation_id);
    // The dispatcher's own final verdict for a native exception after the first mutation:
    // it is never overwritten later, so nothing but an explicit resolution can clear it.
    await atomicJSON(outbox(config, envelope.operation_id), response(envelope, envelope.operation_id === 'sim-unknown' ? 'unknown' : 'succeeded'));
  });
  const unknown = await broker.apply({ operation_id: 'sim-unknown', ...guards, commands: [{ kind: 'simulation.step', steps: 5 }] });
  assert.equal(unknown.status, 'unknown'); assert.equal(unknown.error.code, 'native_test'); assert.ok(unknown.host_finished_at);
  await broker.reconcile();
  assert.equal((await broker.get({ operation_id: 'sim-unknown' })).status, 'unknown');
  const mutation = { operation_id: 'next-mutation', ...guards, commands: [{ kind: 'simulation.step', steps: 1 }] };
  await assert.rejects(broker.apply(mutation), error => {
    assert.equal(error.code, 'WRITER_BLOCKED_UNKNOWN'); assert.equal(error.details.blocking_operation_id, 'sim-unknown');
    assert.match(error.message, /md_job_resolve/); return true;
  });
  // The error code and details survive the IPC hop to the MCP server.
  await assert.rejects(brokerRequest(config, 'command.apply', mutation), error => error.code === 'WRITER_BLOCKED_UNKNOWN' && error.details.blocking_operation_id === 'sim-unknown');
  await assert.rejects(stat(path.join(config.runtimeDir, 'jobs', 'next-mutation.json')), { code: 'ENOENT' });
  // The host already returned its final result, so read-only commands may run immediately.
  assert.equal((await broker.apply({ operation_id: 'read-while-blocked', commands: [{ kind: 'state.get' }] })).status, 'succeeded');
  assert.equal((await brokerRequest(config, 'ping')).writer_blocked, true);
  await assert.rejects(broker.resolve({ operation_id: 'read-while-blocked', resolution: 'applied' }), { code: 'JOB_NOT_UNKNOWN' });
  await assert.rejects(broker.resolve({ operation_id: 'sim-unknown', resolution: 'maybe' }));
  await assert.rejects(broker.resolve({ operation_id: 'sim-unknown', resolution: 'no_effect', note: 'x'.repeat(1001) }));
  const resolved = await brokerRequest(config, 'job.resolve', { operation_id: 'sim-unknown', resolution: 'no_effect', note: 'state.get observation unchanged' });
  assert.equal(resolved.status, 'resolved'); assert.equal(resolved.resolution, 'no_effect'); assert.ok(resolved.resolved_at); assert.equal(resolved.writer.blocked_by, null);
  const saved = JSON.parse(await readFile(path.join(config.runtimeDir, 'jobs', 'sim-unknown.json'), 'utf8'));
  assert.equal(saved.status, 'resolved'); assert.equal(saved.resolution, 'no_effect'); assert.equal(saved.note, 'state.get observation unchanged'); assert.equal(typeof saved.resolved_at, 'number');
  await assert.rejects(broker.resolve({ operation_id: 'sim-unknown', resolution: 'applied' }), { code: 'JOB_NOT_UNKNOWN' });
  assert.equal((await broker.apply(mutation)).status, 'succeeded');
  assert.deepEqual(calls, ['sim-unknown', 'read-while-blocked', 'next-mutation']);
  await broker.close();
  const restarted = new Broker(config, catalog, new Bridge(config, complete(config)));
  t.after(() => restarted.close()); await restarted.listen();
  assert.equal((await restarted.get({ operation_id: 'sim-unknown' })).status, 'resolved');
  assert.equal((await restarted.handle('ping')).writer_blocked, false);
});

test('a timed-out unknown admits reads only after timeout plus grace and keeps queued mutations until resolved', async t => {
  const calls = [];
  const { broker } = await fixture(t, config => async envelope => {
    calls.push(envelope.operation_id);
    if (envelope.operation_id !== 'silent') await complete(config)(envelope);
  });
  broker.readGraceMs = 1500;
  // A mutation: an unknown read-only job is released automatically (next test).
  await broker.start({ operation_id: 'silent', ...guards, commands: [{ kind: 'simulation.step', steps: 1 }], timeout_ms: 1000 });
  // Admitted before the writer was blocked: it must wait for the resolution, not run.
  await broker.start({ operation_id: 'queued-mutation', ...guards, commands: [{ kind: 'pattern.set', index: 0, name: 'After' }] });
  // timeout_ms plus the broker's host-result grace before the outcome becomes unknown.
  await until(async () => (await broker.get({ operation_id: 'silent' })).status === 'unknown', 6000);
  const silent = await broker.get({ operation_id: 'silent' });
  assert.equal(silent.error.code, 'EXECUTION_TIMEOUT'); assert.equal(silent.host_finished_at, undefined); assert.ok(silent.dispatched_at);
  await assert.rejects(broker.apply({ operation_id: 'early-read', commands: [{ kind: 'sys.info' }] }), error => error.code === 'WRITER_BLOCKED_UNKNOWN' && error.details.reads_allowed === false);
  const queuedRead = await broker.start({ operation_id: 'queued-read', commands: [{ kind: 'sys.info' }] });
  assert.equal(queuedRead.status, 'queued'); assert.equal(queuedRead.blocked_by.operation_id, 'silent');
  await until(async () => (await broker.get({ operation_id: 'queued-read' })).status === 'succeeded', 6000);
  assert.equal((await broker.apply({ operation_id: 'late-read', commands: [{ kind: 'state.get' }] })).status, 'succeeded');
  const waiting = await broker.get({ operation_id: 'queued-mutation' });
  assert.equal(waiting.status, 'queued'); assert.equal(waiting.blocked_by.code, 'WRITER_BLOCKED_UNKNOWN');
  await assert.rejects(broker.start({ operation_id: 'new-mutation', ...guards, commands: [{ kind: 'pattern.set', index: 0, name: 'New' }] }), { code: 'WRITER_BLOCKED_UNKNOWN' });
  const cancel = await broker.cancel({ operation_id: 'silent' });
  assert.equal(cancel.status, 'unknown'); assert.match(cancel.cancellation, /md_job_resolve/);
  assert.equal((await broker.resolve({ operation_id: 'silent', resolution: 'abandoned' })).status, 'resolved');
  await until(async () => (await broker.get({ operation_id: 'queued-mutation' })).status === 'succeeded');
  assert.deepEqual(calls, ['silent', 'queued-read', 'late-read', 'queued-mutation']);
});

test('restart between batch steps is provably safe: partial, failed or succeeded, never unknown', async t => {
  const calls = [];
  const { broker, config } = await fixture(t, config => async envelope => { calls.push(envelope.operation_id); await complete(config)(envelope); }, false);
  await mkdir(path.join(config.runtimeDir, 'jobs'));
  const commands = [{ kind: 'state.get' }, { kind: 'sys.info' }];
  const stepResult = async (id, step) => ({ schema_version: '1', operation_id: `${id}-s${step + 1}`, arguments_hash: await canonicalHash(commands[step], config.pythonPath), status: 'succeeded', result: {} });
  await atomicJSON(path.join(config.runtimeDir, 'jobs', 'between.json'), await journal(config, 'between', commands, { status: 'running', created_at: 1, results: [await stepResult('between', 0)] }));
  await atomicJSON(path.join(config.runtimeDir, 'jobs', 'before-first.json'), await journal(config, 'before-first', commands, { status: 'running', created_at: 2 }));
  await atomicJSON(path.join(config.runtimeDir, 'jobs', 'after-last.json'), await journal(config, 'after-last', commands, { status: 'running', created_at: 3, results: [await stepResult('after-last', 0), await stepResult('after-last', 1)] }));
  await broker.listen();
  const between = await broker.get({ operation_id: 'between' });
  assert.equal(between.status, 'partial'); assert.equal(between.error.code, 'BROKER_RESTARTED_BETWEEN_STEPS'); assert.equal(between.results.length, 1);
  const before = await broker.get({ operation_id: 'before-first' });
  assert.equal(before.status, 'failed'); assert.equal(before.error.code, 'BROKER_RESTARTED_BETWEEN_STEPS');
  assert.equal((await broker.get({ operation_id: 'after-last' })).status, 'succeeded');
  assert.equal((await broker.handle('ping')).writer_blocked, false);
  assert.equal((await broker.apply({ operation_id: 'after-restart', ...guards, commands: [{ kind: 'simulation.step', steps: 1 }] })).status, 'succeeded');
  assert.deepEqual(calls, ['after-restart']);
});

test('an unknown job of read-only commands is released automatically once its native call has returned', async t => {
  const calls = [];
  const { broker } = await fixture(t, config => async envelope => {
    calls.push(envelope.operation_id);
    if (envelope.operation_id !== 'silent-read') await complete(config)(envelope);
  });
  broker.readGraceMs = 1000;
  const unknown = await broker.apply({ operation_id: 'silent-read', commands: [{ kind: 'state.get' }], timeout_ms: 1000 });
  assert.equal(unknown.status, 'unknown');
  // Until the call has certainly returned, mutations stay blocked.
  await assert.rejects(broker.start({ operation_id: 'too-early', ...guards, commands: [{ kind: 'pattern.set', index: 0, name: 'Early' }] }), { code: 'WRITER_BLOCKED_UNKNOWN' });
  await until(async () => (await broker.get({ operation_id: 'silent-read' })).status === 'resolved', 6000);
  const released = await broker.get({ operation_id: 'silent-read' });
  assert.equal(released.resolution, 'abandoned'); assert.match(released.note, /Auto-resolved/);
  assert.equal((await broker.apply({ operation_id: 'after-release', ...guards, commands: [{ kind: 'pattern.set', index: 0, name: 'After' }] })).status, 'succeeded');
  assert.deepEqual(calls, ['silent-read', 'after-release']);
});

test('corrupt, oversized or mismatched late results are recorded per job and never break job.get', async t => {
  const { broker, config } = await fixture(t, config => async envelope => { if (envelope.operation_id !== 'odd-late') await complete(config)(envelope); });
  broker.readGraceMs = 0;
  // A mutation stays unknown until its late result (an unknown read would be released automatically).
  const unknown = await broker.apply({ operation_id: 'odd-late', ...guards, commands: [{ kind: 'simulation.step', steps: 1 }], timeout_ms: 1000 });
  assert.equal(unknown.status, 'unknown');
  const hash = unknown.arguments_hash;
  for (const [content, code] of [
    ['{not json', 'RESULT_PROTOCOL_ERROR'],
    [`{"pad":"${'x'.repeat(4 * 1024 * 1024)}"}`, 'RESULT_TOO_LARGE'],
    [JSON.stringify({ operation_id: 'odd-late', arguments_hash: '0'.repeat(64), status: 'succeeded' }), 'RESULT_MISMATCH'],
  ]) {
    await writeFile(outbox(config, 'odd-late'), content);
    assert.equal((await broker.apply({ operation_id: `healthy-${code.toLowerCase().replaceAll('_', '-')}`, commands: [{ kind: 'sys.info' }] })).status, 'succeeded');
    const odd = await broker.get({ operation_id: 'odd-late' });
    assert.equal(odd.status, 'unknown'); assert.equal(odd.reconcile_error.code, code);
  }
  await atomicJSON(outbox(config, 'odd-late'), { schema_version: '1', operation_id: 'odd-late', arguments_hash: hash, status: 'succeeded', result: {} });
  const healed = await broker.get({ operation_id: 'odd-late' });
  assert.equal(healed.status, 'succeeded'); assert.equal(healed.reconcile_error, undefined);
});

// ---- Retry semantics after a refusal that never reached MD -----------------------------------
const notRunning = () => new MdError('BRIDGE_NOT_RUNNING', 'test: bridge not running', true);

test('a not-dispatched refusal is resumed by a retry with the same operation_id', async t => {
  let refuse = true; const calls = [];
  const { broker } = await fixture(t, config => async envelope => {
    calls.push(envelope.operation_id);
    if (refuse) throw notRunning();
    await complete(config)(envelope);
  });
  const first = await broker.apply({ operation_id: 'retry-me', commands: [{ kind: 'state.get' }] });
  assert.equal(first.status, 'failed'); assert.equal(first.not_dispatched, true); assert.equal(first.error.code, 'BRIDGE_NOT_RUNNING');
  refuse = false;
  const second = await broker.apply({ operation_id: 'retry-me', commands: [{ kind: 'state.get' }] });
  assert.equal(second.status, 'succeeded'); assert.equal(second.not_dispatched, undefined); assert.equal(second.error, undefined);
  assert.deepEqual(calls, ['retry-me', 'retry-me']);
  // A dispatched failure is never replayed by the same ID.
  const failedHost = await fixture(t, config => async envelope => atomicJSON(path.join(config.runtimeDir, 'outbox', `${envelope.operation_id}.json`), response(envelope, 'failed')));
  assert.equal((await failedHost.broker.apply({ operation_id: 'host-failed', commands: [{ kind: 'state.get' }] })).status, 'failed');
  const again = await failedHost.broker.apply({ operation_id: 'host-failed', commands: [{ kind: 'state.get' }] });
  assert.equal(again.status, 'failed'); assert.equal(again.not_dispatched, undefined);
});

test('a batch refused at step 2 is partial and its retry runs only the remaining step', async t => {
  let refuse = true; const calls = [];
  const { broker } = await fixture(t, config => async envelope => {
    calls.push(envelope.operation_id);
    if (envelope.operation_id.endsWith('-s2') && refuse) throw notRunning();
    await complete(config)(envelope);
  });
  const first = await broker.apply({ operation_id: 'half', commands: [{ kind: 'state.get' }, { kind: 'sys.info' }] });
  assert.equal(first.status, 'partial'); assert.equal(first.results.length, 1); assert.equal(first.not_dispatched, true);
  refuse = false;
  const second = await broker.apply({ operation_id: 'half', commands: [{ kind: 'state.get' }, { kind: 'sys.info' }] });
  assert.equal(second.status, 'succeeded'); assert.equal(second.results.length, 2);
  assert.deepEqual(calls, ['half-s1', 'half-s2', 'half-s2']);
});

test('a mutation without operation_id gets an ID from its arguments and guards, reads stay unique', async t => {
  let calls = 0;
  const { broker } = await fixture(t, config => async envelope => { calls++; await complete(config)(envelope); });
  const command = { kind: 'simulation.step', steps: 3 };
  const first = await broker.apply({ ...guards, commands: [command] });
  const second = await broker.apply({ ...guards, commands: [command] });
  assert.match(first.operation_id, /^auto-[0-9a-f]{40}$/); assert.equal(second.operation_id, first.operation_id); assert.equal(calls, 1);
  const other = await broker.apply({ ...guards, expected_observation: 'obs-other', commands: [command] });
  assert.notEqual(other.operation_id, first.operation_id); assert.equal(calls, 2);
  const readA = await broker.apply({ commands: [{ kind: 'state.get' }] });
  const readB = await broker.apply({ commands: [{ kind: 'state.get' }] });
  assert.notEqual(readA.operation_id, readB.operation_id); assert.equal(calls, 4);
});

test('a result that arrives within the host grace after the deadline is not unknown', async t => {
  const { broker } = await fixture(t, config => async envelope => {
    setTimeout(() => { void complete(config)(envelope); }, 1500); // timeout_ms is 1000
  });
  assert.equal((await broker.apply({ operation_id: 'late-but-fine', commands: [{ kind: 'state.get' }] })).status, 'succeeded');
});

test('a damaged journal of a finished job is quarantined instead of blocking the start', async t => {
  const { broker, config } = await fixture(t, complete, false);
  await mkdir(path.join(config.runtimeDir, 'jobs'));
  await atomicJSON(path.join(config.runtimeDir, 'jobs', 'old-done.json'), await journal(config, 'old-done', [{ kind: 'state.get' }], { status: 'succeeded', arguments_hash: '0'.repeat(64) }));
  await writeFile(path.join(config.runtimeDir, 'jobs', 'half-written.json'), JSON.stringify({ status: 'failed', operation_id: 'half-written' }));
  await broker.listen();
  assert.equal((await broker.apply({ operation_id: 'after-quarantine', commands: [{ kind: 'state.get' }] })).status, 'succeeded');
  const quarantined = (await import('node:fs/promises')).readdir(path.join(config.runtimeDir, 'jobs-quarantine'));
  assert.equal((await quarantined).length, 2);
});

test('commands that this MD build cannot execute are refused before admission with the alternative', async t => {
  let calls = 0;
  const { broker, config } = await fixture(t, config => async envelope => { calls++; await complete(config)(envelope); });
  config.unavailableCommands = { 'button.add': 'AddButtonToPattern is a constant no-op. Use md_button_pairs.' };
  await assert.rejects(broker.start({ ...guards, commands: [{ kind: 'state.get' }, { kind: 'button.add', pattern_index: 0, x_mm: 10, y_mm: 10 }] }),
    error => error.code === 'HOST_API_UNAVAILABLE' && error.predispatch === true && /md_button_pairs/.test(error.message));
  assert.equal(calls, 0); assert.equal(broker.jobs.size, 0);
});
