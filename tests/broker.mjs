import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, rm, mkdir, symlink, stat, readdir, readFile, realpath, writeFile } from 'node:fs/promises';
import { spawnSync } from 'node:child_process';
import path from 'node:path';
import os from 'node:os';
import { loadConfig, MdError } from '../dist/config.js';
import { Catalog } from '../dist/catalog.js';
import { Bridge, atomicJSON, canonicalHash, canonicalHashes, canonicalJSON, confinePath, confineArtifactPath } from '../dist/bridge.js';
import { Broker } from '../dist/broker.js';
import { brokerRequest } from '../dist/client.js';

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
async function fixture(t, runnerFactory) {
  const config = loadConfig();
  config.runtimeDir = await mkdtemp(path.join(config.workspace, 'rtest-'));
  config.socketPath = path.join(config.runtimeDir, 'broker.sock');
  config.timeoutMs = 1000; config.persistentAutostart = false;
  const catalog = await Catalog.load(config);
  const bridge = new Bridge(config, runnerFactory?.(config));
  const broker = new Broker(config, catalog, bridge);
  t.after(async () => { await broker.close(); await rm(config.runtimeDir, { recursive: true, force: true }); });
  await broker.listen();
  return { broker, config, catalog, bridge };
}
const response = envelope => ({ schema_version: '1', operation_id: envelope.operation_id, arguments_hash: envelope.arguments_hash, status: 'succeeded', result: { kind: envelope.command.kind }, after: { document_id: 'doc-test', observation_id: 'obs-test' }, verification: { level: 'verified', checks: ['mock-only'] } });
const fake = config => async envelope => { await sleep(20); await atomicJSON(path.join(config.runtimeDir, 'outbox', `${envelope.operation_id}.json`), response(envelope)); };

test('runtime discovery respects the active home directory and paths with spaces', async t => {
  const home = await mkdtemp(path.join(os.tmpdir(), 'md user-'));
  t.after(() => rm(home, { recursive: true, force: true }));
  const deps = path.join(home, '.cache/codex-runtimes/codex-primary-runtime/dependencies');
  const node = path.join(deps, 'node/bin/node');
  const python = path.join(deps, 'python/bin/python3');
  const options = { cwd: loadConfig().workspace, env: { HOME: home, PATH: home }, encoding: 'utf8' };
  await mkdir(path.dirname(node), { recursive: true });
  await writeFile(node, '#!/bin/sh\necho "bundled $1"\n', { mode: 0o700 });
  const launched = spawnSync('./bin/node-runtime', ['example.js'], options);
  assert.equal(launched.status, 0, launched.stderr);
  assert.equal(launched.stdout.trim(), 'bundled example.js');

  function pythonPath() {
    const result = spawnSync(process.execPath, ['--input-type=module', '-e',
      "import { loadConfig } from './dist/config.js'; console.log(loadConfig().pythonPath)",
    ], options);
    assert.equal(result.status, 0, result.stderr);
    return result.stdout.trim();
  }
  assert.equal(pythonPath(), 'python3');
  await mkdir(path.dirname(python), { recursive: true });
  await symlink('/usr/bin/python3', python);
  assert.equal(pythonPath(), python);
});

test('strict catalog rejects arbitrary commands and schema escape fields', async t => {
  const { broker } = await fixture(t, fake);
  await assert.rejects(broker.start({ commands: [{ kind: 'python.exec', code: 'print(1)' }] }), { code: 'UNSUPPORTED_COMMAND' });
  await assert.rejects(broker.start({ commands: [{ kind: 'state.get', code: 'print(1)' }] }), { code: 'INVALID_COMMAND' });
  await assert.rejects(broker.start({ operation_id: '../attack', commands: [{ kind: 'state.get' }] }));
  await assert.rejects(broker.start({ commands: [{ kind: 'simulation.step', steps: 1 }] }), { code: 'STATE_PRECONDITION_REQUIRED' });
});

test('one writer, cross-client deduplication, stable replay, and conflict detection', async t => {
  let active = 0, maximum = 0, calls = 0;
  const { broker, config } = await fixture(t, config => async envelope => {
    calls++; active++; maximum = Math.max(maximum, active);
    await sleep(80); await atomicJSON(path.join(config.runtimeDir, 'outbox', `${envelope.operation_id}.json`), response(envelope)); active--;
  });
  const input = { operation_id: 'dedup-test', commands: [{ kind: 'state.get' }] };
  const results = await Promise.all([brokerRequest(config, 'command.apply', input), brokerRequest(config, 'command.apply', input), brokerRequest(config, 'command.apply', { operation_id: 'parallel-test', commands: [{ kind: 'sys.info' }] })]);
  assert.equal(maximum, 1); assert.equal(calls, 2); assert.ok(results.every(result => result.status === 'succeeded'));
  assert.equal((await broker.apply(input)).status, 'succeeded'); assert.equal(calls, 2);
  await assert.rejects(broker.start({ ...input, commands: [{ kind: 'sys.info' }] }), { code: 'IDEMPOTENCY_CONFLICT' });
  assert.equal((await stat(config.runtimeDir)).mode & 0o777, 0o700);
  assert.equal((await stat(config.socketPath)).mode & 0o777, 0o600);
});

test('mutation batch updates guards without changing retry identity', async t => {
  const { broker } = await fixture(t, fake);
  const input = { operation_id: 'mutation-test', document_id: 'doc-test', expected_observation: 'obs-before', commands: [{ kind: 'simulation.step', steps: 1 }, { kind: 'pattern.set', index: 0, name: 'Test' }] };
  const job = await broker.apply(input);
  assert.equal(job.status, 'succeeded'); assert.equal(job.results.length, 2); assert.equal(job.expected_observation, 'obs-test');
  assert.equal((await broker.apply(input)).status, 'succeeded');
});

test('unknown timeout blocks the writer (not UI inspection) until a late result, with no blind retry', async t => {
  let firstEnvelope; let calls = 0;
  const { broker, config, bridge } = await fixture(t, config => async envelope => {
    calls++;
    if (envelope.operation_id === 'timeout-test') { firstEnvelope = envelope; return; }
    await atomicJSON(path.join(config.runtimeDir, 'outbox', `${envelope.operation_id}.json`), response(envelope));
  });
  // Offline stub: tests never drive the live helper.
  bridge.helper = async command => ({ status: 'observed', mocked: command });
  const unknown = await broker.apply({ operation_id: 'timeout-test', commands: [{ kind: 'state.get' }], timeout_ms: 1000 });
  assert.equal(unknown.status, 'unknown');
  const queued = await broker.start({ operation_id: 'behind-timeout', commands: [{ kind: 'sys.info' }] }); assert.equal(queued.status, 'queued');
  assert.equal(queued.blocked_by.operation_id, 'timeout-test');
  await sleep(100); assert.equal(calls, 1);
  const inspected = await broker.handle('ui.inspect', {});
  assert.equal(inspected.status, 'observed'); assert.equal(inspected.writer.blocked_by, 'timeout-test');
  await assert.rejects(broker.start({ operation_id: 'mutation-behind-timeout', document_id: 'doc-test', expected_observation: 'obs-test', commands: [{ kind: 'simulation.step', steps: 1 }] }), { code: 'WRITER_BLOCKED_UNKNOWN' });
  await atomicJSON(path.join(config.runtimeDir, 'outbox', 'timeout-test.json'), response(firstEnvelope));
  await broker.reconcile();
  assert.equal((await broker.get({ operation_id: 'timeout-test' })).status, 'succeeded');
  for (let i = 0; i < 30 && (await broker.get({ operation_id: 'behind-timeout' })).status !== 'succeeded'; i++) await sleep(100);
  assert.equal(calls, 2);
});

test('proven predispatch rejection fails safely and releases writer', async t => {
  let calls = 0;
  const { broker } = await fixture(t, config => async envelope => {
    if (calls++ === 0) throw new MdError('MODAL_BLOCKED', 'Mock modal before Run', true);
    await atomicJSON(path.join(config.runtimeDir, 'outbox', `${envelope.operation_id}.json`), response(envelope));
  });
  const first = await broker.apply({ operation_id: 'blocked-before-run', commands: [{ kind: 'state.get' }] });
  assert.equal(first.status, 'failed'); assert.equal(first.error.code, 'MODAL_BLOCKED');
  assert.equal((await broker.apply({ operation_id: 'after-safe-rejection', commands: [{ kind: 'sys.info' }] })).status, 'succeeded');
});

test('queued cancellation never launches, running cancellation remains honest', async t => {
  let firstEnvelope;
  const { broker, config } = await fixture(t, () => async envelope => { firstEnvelope = envelope; });
  await broker.start({ operation_id: 'running-test', commands: [{ kind: 'state.get' }] });
  await sleep(100);
  const running = await broker.cancel({ operation_id: 'running-test' }); assert.equal(running.status, 'running'); assert.match(running.cancellation, /requested_only/);
  await broker.start({ operation_id: 'cancel-queued', commands: [{ kind: 'sys.info' }] });
  assert.equal((await broker.cancel({ operation_id: 'cancel-queued' })).status, 'cancelled');
  await atomicJSON(path.join(config.runtimeDir, 'outbox', 'running-test.json'), response(firstEnvelope));
  await sleep(200);
  assert.equal((await broker.get({ operation_id: 'running-test' })).status, 'succeeded');
});

test('paths reject parent traversal, symlink escapes, and adapter overwrite', async t => {
  const { config } = await fixture(t, fake);
  await assert.rejects(confinePath('/tmp/outside.obj', config), { code: 'PATH_DENIED' });
  await assert.rejects(confinePath(path.join(config.workspace, 'src/attack.obj'), config), { code: 'PATH_DENIED' });
  await assert.rejects(confinePath(path.join(config.workspace, 'SRC/attack.obj'), config), { code: 'PATH_DENIED' });
  await assert.rejects(confinePath(path.join(config.workspace, '.AWS/attack.obj'), config), { code: 'PATH_DENIED' });
  const outside = await mkdtemp(path.join(os.tmpdir(), 'md-path-test-'));
  const link = path.join(config.workspace, `symlink-test-${path.basename(config.runtimeDir)}`);
  await symlink(outside, link); t.after(async () => { await rm(link, { force: true }); await rm(outside, { recursive: true, force: true }); });
  await assert.rejects(confinePath(path.join(link, 'escape.obj'), config), { code: 'PATH_DENIED' });
  assert.equal(await confinePath(path.join(config.workspace, 'artifacts/new.obj'), config), path.join(config.workspace, 'artifacts/new.obj'));
  // Write targets: artifacts/ only.
  assert.equal(await confineArtifactPath(path.join(config.workspace, 'artifacts/new.obj'), config), path.join(config.workspace, 'artifacts/new.obj'));
  for (const directory of ['evidence', 'docs', 'research', 'scripts']) await assert.rejects(confineArtifactPath(path.join(config.workspace, directory, 'overwrite.zprj'), config), { code: 'PATH_DENIED' });
  await assert.rejects(confineArtifactPath(path.join(config.workspace, 'artifacts'), config), { code: 'PATH_DENIED' });
  await assert.rejects(confineArtifactPath(path.join(config.workspace, 'artifacts/../docs/x.obj'), config), { code: 'PATH_DENIED' });
});

test('relative path and recovery_path mean the workspace; the host receives absolute, confined paths', async t => {
  const seen = [];
  const { broker, config } = await fixture(t, config => async envelope => { seen.push(envelope.command); await fake(config)(envelope); });
  const job = await broker.apply({ document_id: 'doc', expected_observation: 'obs', commands: [{ kind: 'document.open', path: 'artifacts/private-fixtures/empty-project.zprj', recovery_path: 'artifacts/rel-test/recovery.zprj' }] });
  assert.equal(job.status, 'succeeded', JSON.stringify(job.error));
  assert.equal(seen[0].path, path.join(config.workspace, 'artifacts/private-fixtures/empty-project.zprj'));
  assert.equal(seen[0].recovery_path, path.join(await realpath(config.workspace), 'artifacts/rel-test/recovery.zprj'));
  await assert.rejects(broker.apply({ document_id: 'doc', expected_observation: 'obs2', commands: [{ kind: 'document.open', path: 'artifacts/x.zprj', recovery_path: '../outside.zprj' }] }), { code: 'PATH_DENIED' });
  await assert.rejects(broker.apply({ document_id: 'doc', expected_observation: 'obs3', commands: [{ kind: 'document.open', path: 'artifacts/x.zprj', recovery_path: 'docs/recovery.zprj' }] }), { code: 'PATH_DENIED' });
});

test('canonical hash matches Python for Unicode, floats and nested sorted keys', async t => {
  const { config } = await fixture(t, fake);
  const command = { kind: 'test', z: 1e-7, a: 'ä😀', nested: { b: 2.0, a: [-0, 1e20] } };
  // Golden independently generated from the exact JSON wire numbers in Python.
  assert.equal(await canonicalHash(command, config.pythonPath), '7bee156ed910c128ba969ca4ebb353337e2a5475034cb3952dc060ca2fde0edd');
  // The batched form used at broker start must be byte-identical per element.
  const batch = [command, { kind: 'state.get' }, { kind: 'broker.batch', commands: [{ kind: 'state.get' }, { kind: 'sys.info' }] }];
  const hashes = await canonicalHashes(batch, config.pythonPath);
  assert.equal(hashes[0], '7bee156ed910c128ba969ca4ebb353337e2a5475034cb3952dc060ca2fde0edd');
  for (let i = 0; i < batch.length; i++) assert.equal(hashes[i], await canonicalHash(batch[i], config.pythonPath));
  assert.deepEqual(await canonicalHashes([], config.pythonPath), []);
});

test('in-process canonical JSON is byte-identical to CPython json.dumps for edge cases and random values', async () => {
  const config = loadConfig();
  const values = [
    0, -0, 1, -1, 1.5, 0.1, 1e-4, 1e-5, 0.00012, 123456789012345.6, 1e15, 1e16, 1.5e16, 2 ** 60, 1e21, 1e22, -1e-7, 5e-324, 1.7976931348623157e308,
    'Größe 😀', 'quote " backslash \\ nl \n tab \t cr \r bs \b ff \f', '\u0000\u001f\u007f\u0080\uffff', '\ud800 lone', "it's",
    { b: 1, a: [1, 2, { z: null, y: true, x: false }], 'ä': 1, Z: 2, '\uE000': 3, '\ud83d\ude00': 4 }, [undefined, null], { u: undefined, n: null },
  ];
  let seed = 7; const next = () => (seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648;
  for (let i = 0; i < 1500; i++) {
    const r = next();
    values.push(r < 0.3 ? next() * 10 ** Math.floor(next() * 44 - 22) * (next() < 0.5 ? -1 : 1) : r < 0.5 ? Math.floor(next() * 1e12) : r < 0.7 ? String.fromCharCode(...Array.from({ length: 6 }, () => Math.floor(next() * 0x10000))) : { [`k${next()}`]: [next() * 1e-6, next() * 1e17], v: next() > 0.5 });
  }
  const program = "import sys,json\nfor v in json.load(sys.stdin): print(json.dumps(v,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False))";
  const python = spawnSync(config.pythonPath, ['-c', program], { input: JSON.stringify(values), encoding: 'utf8', maxBuffer: 64 * 1024 * 1024 });
  assert.equal(python.status, 0, python.stderr);
  const lines = python.stdout.trimEnd().split('\n');
  assert.equal(lines.length, values.length);
  values.forEach((value, i) => assert.equal(canonicalJSON(JSON.parse(JSON.stringify(value) ?? 'null')), lines[i], JSON.stringify(value)));
});

test('singleton rejects a second broker before reading or dispatching jobs', async t => {
  const { config, catalog } = await fixture(t, fake);
  const other = new Broker(config, catalog, new Bridge(config, fake(config)));
  await assert.rejects(other.listen(), { code: 'BROKER_ALREADY_RUNNING' });
  assert.equal((await brokerRequest(config, 'ping')).ok, true);
});

test('restart treats an interrupted journal as unknown and only reconciles its exact late result', async t => {
  const { broker, config, catalog } = await fixture(t, fake);
  await broker.close();
  const hash = await canonicalHash({ kind: 'state.get' }, config.pythonPath);
  await atomicJSON(path.join(config.runtimeDir, 'jobs/interrupted-test.json'), {
    operation_id: 'interrupted-test', arguments_hash: hash, commands: [{ kind: 'state.get' }],
    timeout_ms: 1000, status: 'running', created_at: Date.now(), updated_at: Date.now(),
    cancel_requested: false, results: [], active_step: 0, active_hash: hash,
  });
  let calls = 0;
  const restarted = new Broker(config, catalog, new Bridge(config, async () => { calls++; }));
  t.after(() => restarted.close()); await restarted.listen();
  assert.equal((await restarted.get({ operation_id: 'interrupted-test' })).status, 'unknown'); assert.equal(calls, 0);
  await atomicJSON(path.join(config.runtimeDir, 'outbox/interrupted-test.json'), { operation_id: 'interrupted-test', arguments_hash: hash, status: 'succeeded', result: { late: true } });
  assert.equal((await restarted.get({ operation_id: 'interrupted-test' })).status, 'succeeded'); assert.equal(calls, 0);
});

// ---- Audit 2026-10-07 (evening): refusals, host exit, cooperative cancel, no-op options ----
const guarded = { document_id: 'doc-test', expected_observation: 'obs-test' };
const refusal = (envelope, code = 'expired') => ({ schema_version: '1', operation_id: envelope.operation_id, arguments_hash: envelope.arguments_hash, status: 'failed',
  error: { code, message: 'Request expired before dispatch; nothing ran', details: { native_execution: 'none', stage: 'envelope' } } });

test('a host refusal that provably ran nothing is resumable under the same operation_id', async t => {
  let attempts = 0;
  const { broker, config } = await fixture(t, config => async envelope => {
    attempts++;
    const outbox = path.join(config.runtimeDir, 'outbox', `${envelope.operation_id}.json`);
    if (envelope.operation_id === 'refused-started') {
      // The dispatcher created its journal: the step may have reached MD, so the failure is final.
      await mkdir(path.join(config.runtimeDir, 'dispatcher-journal'), { recursive: true });
      await writeFile(path.join(config.runtimeDir, 'dispatcher-journal', `${envelope.operation_id}.json`), '{}');
      await atomicJSON(outbox, refusal(envelope));
    } else await atomicJSON(outbox, attempts === 1 ? refusal(envelope) : response(envelope));
  });
  const input = { operation_id: 'refused-once', ...guarded, commands: [{ kind: 'simulation.step', steps: 1 }] };
  const first = await broker.apply(input);
  assert.equal(first.status, 'failed'); assert.equal(first.error.code, 'expired'); assert.equal(first.not_dispatched, true); assert.equal(first.results.length, 0);
  assert.equal((await broker.handle('ping')).writer_blocked, false);
  assert.equal((await readdir(path.join(config.runtimeDir, 'outbox-refused'))).length, 1);
  const second = await broker.apply(input);
  assert.equal(second.status, 'succeeded'); assert.equal(attempts, 2);
  const started = await broker.apply({ ...input, operation_id: 'refused-started' });
  assert.equal(started.status, 'failed'); assert.equal(started.not_dispatched, undefined); assert.equal(started.results.length, 1);
});

test('MD exiting mid-step is detected within seconds, not after the timeout', async t => {
  const dead = spawnSync('/usr/bin/true').pid;
  const { broker, bridge, config } = await fixture(t, () => async () => {});
  const launch = bridge.launch.bind(bridge);
  let started = false;
  bridge.launch = async envelope => {
    await launch(envelope);
    if (started) {
      await mkdir(path.join(config.runtimeDir, 'dispatcher-journal'), { recursive: true });
      await writeFile(path.join(config.runtimeDir, 'dispatcher-journal', `${envelope.operation_id}.json`), '{}');
    }
    return dead;
  };
  const input = { operation_id: 'md-gone', ...guarded, commands: [{ kind: 'simulation.step', steps: 1 }], timeout_ms: 60000 };
  const begin = Date.now();
  const gone = await broker.apply(input);
  assert.ok(Date.now() - begin < 5000, `took ${Date.now() - begin} ms`);
  assert.equal(gone.status, 'failed'); assert.equal(gone.error.code, 'HOST_EXITED'); assert.equal(gone.not_dispatched, true);
  // The hand-off was withdrawn: a restarted MD can never pick it up.
  await assert.rejects(stat(path.join(config.runtimeDir, 'inbox', 'request.json')), { code: 'ENOENT' });
  started = true;
  const mid = await broker.apply({ ...input, operation_id: 'md-gone-mid' });
  assert.ok(Date.now() - begin < 10000);
  assert.equal(mid.status, 'unknown'); assert.equal(mid.error.code, 'HOST_EXITED');
  // No native call can still run in a dead process: reads are allowed again at once, mutations wait for md_job_resolve.
  const status = await broker.handle('bridge.status');
  assert.equal(status.writer_blocked, true); assert.equal(status.reads_allowed, true);
});

test('cancelling a running simulation asks the host to stop at its next chunk', async t => {
  let seen;
  const { broker, config } = await fixture(t, () => async envelope => { seen = envelope; });
  await broker.start({ operation_id: 'long-sim', ...guarded, commands: [{ kind: 'simulation.run', total_steps: 1000 }], timeout_ms: 30000 });
  for (let i = 0; i < 100 && !seen; i++) await sleep(20);
  const cancel = await broker.cancel({ operation_id: 'long-sim' });
  assert.equal(cancel.cancellation, 'requested_running_step_stops_at_next_chunk');
  const file = path.join(config.runtimeDir, 'cancel', 'long-sim.json');
  assert.equal(JSON.parse(await readFile(file, 'utf8')).operation_id, 'long-sim');
  await atomicJSON(path.join(config.runtimeDir, 'outbox', 'long-sim.json'), { schema_version: '1', operation_id: 'long-sim', arguments_hash: seen.arguments_hash, status: 'partial',
    error: { code: 'cancelled', message: 'Cancelled by md_job_cancel after 110 of 1000 simulation steps' }, result: { steps_completed: 110 } });
  for (let i = 0; i < 100 && (await broker.get({ operation_id: 'long-sim' })).status === 'running'; i++) await sleep(20);
  const done = await broker.get({ operation_id: 'long-sim' });
  assert.equal(done.status, 'partial'); assert.equal(done.error.code, 'cancelled');
  await assert.rejects(stat(file), { code: 'ENOENT' });
  // Other running commands cannot be interrupted and say so.
  seen = undefined;
  await broker.start({ operation_id: 'plain-running', commands: [{ kind: 'state.get' }] });
  for (let i = 0; i < 100 && !seen; i++) await sleep(20);
  assert.match((await broker.cancel({ operation_id: 'plain-running' })).cancellation, /requested_only/);
  await atomicJSON(path.join(config.runtimeDir, 'outbox', 'plain-running.json'), response(seen));
});

test('actions and properties that rely on no-op MD bindings are refused before dispatch', async t => {
  let calls = 0;
  const { broker } = await fixture(t, config => async envelope => { calls++; await fake(config)(envelope); });
  await assert.rejects(broker.start({ ...guarded, commands: [{ kind: 'pattern.edit', action: 'cut', pattern_index: 0, shape_index: 0 }] }),
    error => error.code === 'HOST_API_UNAVAILABLE' && /action cut/.test(error.message) && error.predispatch === true);
  await assert.rejects(broker.start({ ...guarded, commands: [{ kind: 'pattern.edge.set', pattern_index: 0, line_index: 0, shirring: { enabled: true } }] }),
    error => error.code === 'HOST_API_UNAVAILABLE' && /property shirring/.test(error.message));
  await assert.rejects(broker.start({ commands: [{ kind: 'avatar.inspect', action: 'grading' }] }), { code: 'HOST_API_UNAVAILABLE' });
  assert.equal((await broker.apply({ ...guarded, commands: [{ kind: 'pattern.edge.set', pattern_index: 0, line_index: 0, elastic: { enabled: true } }] })).status, 'succeeded');
  assert.equal(calls, 1);
});
