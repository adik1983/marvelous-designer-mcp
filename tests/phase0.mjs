import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, mkdir, readFile, readdir, writeFile, rm, stat, symlink, utimes, unlink } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import path from 'node:path';
import { loadConfig, loadLocalSettings } from '../dist/config.js';
import { Bridge, atomicJSON, canonicalHash, canonicalHashes, confineArtifactPath } from '../dist/bridge.js';
import { Broker } from '../dist/broker.js';
import { Catalog } from '../dist/catalog.js';
import { BrokerClient, brokerRequest } from '../dist/client.js';

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const guards = { document_id: 'doc-test', expected_observation: 'obs-test' };
const success = envelope => ({ schema_version: '1', operation_id: envelope.operation_id, arguments_hash: envelope.arguments_hash, status: 'succeeded', result: { kind: envelope.command.kind } });
const complete = config => async envelope => atomicJSON(path.join(config.runtimeDir, 'outbox', `${envelope.operation_id}.json`), success(envelope));

async function fixture(t, runnerFactory, listen = true) {
  const config = loadConfig();
  config.runtimeDir = await mkdtemp(path.join(config.workspace, 'rphase0-'));
  config.socketPath = path.join(config.runtimeDir, 'broker.sock'); config.timeoutMs = 1000; config.persistentAutostart = false;
  const catalog = await Catalog.load(config);
  const bridge = new Bridge(config, runnerFactory?.(config));
  const broker = new Broker(config, catalog, bridge);
  t.after(async () => { await broker.close(); await rm(config.runtimeDir, { recursive: true, force: true }); });
  if (listen) await broker.listen();
  return { config, catalog, bridge, broker };
}

// A private workspace whose runtime/ is the "live" runtime of a Bridge without runner, with a
// fake Swift helper script. Nothing here can reach Marvelous Designer.
async function helperWorkspace(t, startPersistent = 'echo \'{"status":"triggered","adapter":"persistent-start","pid":4242,"pre_run":false}\'', dispatch = 'echo \'{"status":"triggered","adapter":"python-editor","pid":4242,"pre_run":false}\'') {
  const base = loadConfig(); const catalog = await Catalog.load(base);
  const root = await mkdtemp(path.join(base.workspace, 'rhelper-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  const config = { ...base, workspace: root, runtimeDir: path.join(root, 'runtime'), socketPath: path.join(root, 'runtime', 'broker.sock'), helperPath: path.join(root, 'fake-helper.sh'), allowedRoots: [root], persistentAutostart: false, helperDispatch: true, timeoutMs: 1000, helperMode: 'direct' };
  await writeFile(config.helperPath, `#!/bin/sh
dir=$(cd "$(dirname "$0")" && pwd)
echo "$1" >> "$dir/helper-calls"
case "$1" in
  start-persistent) ${startPersistent} ;;
  dispatch) ${dispatch} ;;
  *) echo '{"status":"observed"}' ;;
esac
`, { mode: 0o755 });
  const bridge = new Bridge(config); await bridge.prepare();
  const calls = async () => (await readFile(path.join(root, 'helper-calls'), 'utf8').catch(() => '')).split('\n').filter(Boolean);
  return { config, catalog, bridge, root, calls };
}
const heartbeatFile = config => path.join(config.runtimeDir, 'persistent-bridge.json');
const claimFile = config => path.join(config.runtimeDir, 'inbox', 'persistent-claim.json');
const heartbeat = (config, overrides = {}) => atomicJSON(heartbeatFile(config), { schema_version: '1', state: 'serving', pid: process.pid, started_at: Date.now() / 1000 - 5, heartbeat_at: Date.now() / 1000, served: 3, errors: 0, md_version: [2026, 1, 149], ...overrides });
let sequence = 0;
const envelope = config => ({ schema_version: '1', operation_id: `env-${++sequence}`, arguments_hash: String(sequence % 10).repeat(64), expires_at: Math.ceil(Date.now() / 1000) + 30, expected_host: config.host, allowed_roots: config.allowedRoots, command: { kind: 'state.get' } });
const evidence = async (config, id) => JSON.parse(await readFile(path.join(config.runtimeDir, 'dispatch-evidence', `${id}.json`), 'utf8'));

// ---- Task 2: pre-dispatch helper failures ------------------------------------------------
test('helper failures before Run are predispatch-safe via pre_run; uncertain ones are not', async t => {
  for (const [line, code, predispatch] of [
    ['{"status":"blocked","pre_run":true,"error":{"code":"AX_ACTION_FAILED","message":"menu press failed"}}', 'AX_ACTION_FAILED', true],
    ['{"status":"blocked","pre_run":false,"error":{"code":"AX_ACTION_FAILED","message":"Run press failed"}}', 'AX_ACTION_FAILED', false],
    ['{"status":"blocked","error":{"code":"MODAL_BLOCKED","message":"legacy helper"}}', 'MODAL_BLOCKED', true],
    ['{"status":"blocked","error":{"code":"AX_ACTION_FAILED","message":"legacy helper"}}', 'AX_ACTION_FAILED', false],
    ['{"status":"failed","pre_run":true,"error":{"code":"HELPER_ERROR","message":"thrown before Run"}}', 'HELPER_ERROR', true],
  ]) {
    const { bridge } = await helperWorkspace(t, undefined, `echo '${line}'; exit 1`);
    await assert.rejects(bridge.helper('dispatch'), error => { assert.equal(error.code, code); assert.equal(error.predispatch, predispatch, line); return true; });
  }
  const { bridge } = await helperWorkspace(t, undefined, 'echo "not json"; exit 3');
  await assert.rejects(bridge.helper('dispatch'), error => error.code === 'HELPER_FAILED' && error.predispatch === false);
});

test('a pre_run helper failure removes the inbox request so a later plug-in click cannot run it', async t => {
  const { config, bridge } = await helperWorkspace(t, undefined, `echo '{"status":"blocked","pre_run":true,"error":{"code":"ACCESSIBILITY_REQUIRED","message":"no AX"}}'; exit 1`);
  const inbox = path.join(config.runtimeDir, 'inbox', 'request.json');
  await assert.rejects(bridge.launch(envelope(config)), error => error.code === 'ACCESSIBILITY_REQUIRED' && error.predispatch === true);
  await assert.rejects(readFile(inbox, 'utf8'), error => error.code === 'ENOENT');
  const uncertain = await helperWorkspace(t, undefined, `echo '{"status":"blocked","pre_run":false,"error":{"code":"AX_ACTION_FAILED","message":"Run press failed"}}'; exit 1`);
  await assert.rejects(uncertain.bridge.launch(envelope(uncertain.config)), error => error.predispatch === false);
  assert.ok(await readFile(path.join(uncertain.config.runtimeDir, 'inbox', 'request.json'), 'utf8'), 'an uncertain dispatch keeps its request for reconciliation');
});

test('broker fails a pre_run helper error safely and blocks only on an uncertain one', async t => {
  for (const [preRun, status] of [[true, 'failed'], [false, 'unknown']]) {
    const { config, catalog } = await helperWorkspace(t, undefined, `echo '{"status":"blocked","pre_run":${preRun},"error":{"code":"AX_ACTION_FAILED","message":"fake"}}'; exit 1`);
    const broker = new Broker(config, catalog, new Bridge(config));
    t.after(() => broker.close()); await broker.listen();
    const job = await broker.apply({ operation_id: `ax-${preRun}`, commands: [{ kind: 'state.get' }] });
    assert.equal(job.status, status); assert.equal(job.error.code, 'AX_ACTION_FAILED');
    assert.equal((await broker.handle('ping')).writer_blocked, !preRun);
    await assert.rejects(stat(claimFile(config)), { code: 'ENOENT' });
  }
});

// ---- Task 9: persistent bridge hand-off ---------------------------------------------------
test('a fresh persistent heartbeat replaces the helper with a matching claim and evidence', async t => {
  const { config, bridge, calls } = await helperWorkspace(t);
  await heartbeat(config);
  const first = envelope(config);
  await bridge.launch(first);
  assert.deepEqual(await calls(), []);
  const claim = JSON.parse(await readFile(claimFile(config), 'utf8'));
  assert.equal(claim.schema_version, '1'); assert.equal(claim.operation_id, first.operation_id); assert.equal(claim.arguments_hash, first.arguments_hash);
  assert.equal((await stat(claimFile(config))).mode & 0o777, 0o600);
  const request = JSON.parse(await readFile(path.join(config.runtimeDir, 'inbox', 'request.json'), 'utf8'));
  assert.equal(request.operation_id, first.operation_id);
  const proof = await evidence(config, first.operation_id);
  assert.equal(proof.adapter, 'persistent-bridge'); assert.equal(proof.pid, process.pid);
  // Stale heartbeat: the stale claim of the previous request is removed, the helper is used.
  await heartbeat(config, { heartbeat_at: Date.now() / 1000 - 10 });
  const second = envelope(config);
  await bridge.launch(second);
  assert.deepEqual(await calls(), ['dispatch']);
  await assert.rejects(stat(claimFile(config)), { code: 'ENOENT' });
  assert.equal((await evidence(config, second.operation_id)).adapter, 'python-editor');
});

test('stopped, dead, symlinked or unsafe heartbeats fall back to the helper and never leave a claim', async t => {
  const { config, bridge, calls, root } = await helperWorkspace(t);
  const cases = [
    async () => heartbeat(config, { state: 'stopped', stop_reason: 'plugin_toggle' }),
    async () => heartbeat(config, { pid: 2147483647 }),
    async () => heartbeat(config, { schema_version: '2' }),
    async () => { const target = path.join(root, 'elsewhere.json'); await atomicJSON(target, { schema_version: '1', state: 'serving', pid: process.pid, heartbeat_at: Date.now() / 1000 }); await rm(heartbeatFile(config), { force: true }); await symlink(target, heartbeatFile(config)); },
    async () => { await rm(heartbeatFile(config), { force: true }); },
  ];
  for (const [index, setup] of cases.entries()) {
    // A claim left by an earlier persistent request must not survive into this one.
    await atomicJSON(claimFile(config), { schema_version: '1', operation_id: 'old', arguments_hash: 'f'.repeat(64) });
    await setup();
    const next = envelope(config);
    await bridge.launch(next);
    assert.equal((await calls()).length, index + 1);
    await assert.rejects(stat(claimFile(config)), { code: 'ENOENT' });
    assert.equal((await evidence(config, next.operation_id)).adapter, 'python-editor');
  }
});

test('a busy loop is never bypassed by the helper and a stopping loop is waited for', async t => {
  const { config, bridge, calls } = await helperWorkspace(t);
  await heartbeat(config, { state: 'busy', operation_id: 'long-sim', heartbeat_at: Date.now() / 1000 - 20, busy_until: Date.now() / 1000 + 60 });
  await assert.rejects(bridge.launch(envelope(config)), error => error.code === 'PERSISTENT_BRIDGE_BUSY' && error.predispatch === true);
  assert.deepEqual(await calls(), []); await assert.rejects(stat(claimFile(config)), { code: 'ENOENT' });
  // Busy but fresh is still serving the inbox protocol.
  await heartbeat(config, { state: 'busy', operation_id: 'short' });
  await bridge.launch(envelope(config)); assert.ok(existsSync(claimFile(config)));
  // Stop requested: no new claim until the loop has exited.
  await heartbeat(config);
  await writeFile(path.join(config.runtimeDir, 'persistent-bridge.stop'), '');
  setTimeout(() => { void heartbeat(config, { state: 'stopped', stop_reason: 'stop_file' }).then(() => unlink(path.join(config.runtimeDir, 'persistent-bridge.stop'))); }, 300);
  const next = envelope(config);
  await bridge.launch(next);
  assert.deepEqual(await calls(), ['dispatch']); await assert.rejects(stat(claimFile(config)), { code: 'ENOENT' });
});

// ---- Autostart off: never press MD's menus, wait for a paused bridge -----------------------
test('with autostart off no helper press happens: a missing bridge is refused and the request removed', async t => {
  const { config, bridge, calls } = await helperWorkspace(t);
  config.helperDispatch = false;
  for (const setup of [() => rm(heartbeatFile(config), { force: true }), () => heartbeat(config, { state: 'stopped', stop_reason: 'plugin_toggle' }), () => heartbeat(config, { pid: 2147483647 })]) {
    await setup();
    await assert.rejects(bridge.launch(envelope(config)), error => error.code === 'BRIDGE_NOT_RUNNING' && error.predispatch === true && /Plugins > Plug-in > Marvelous MCP Bridge/.test(error.message));
    await assert.rejects(stat(path.join(config.runtimeDir, 'inbox', 'request.json')), { code: 'ENOENT' });
    await assert.rejects(stat(claimFile(config)), { code: 'ENOENT' });
  }
  assert.deepEqual(await calls(), []);
});

test('a bridge paused by a menu or modal dialog is waited for, then refused without dispatch', async t => {
  const { config, bridge, calls } = await helperWorkspace(t);
  config.helperDispatch = false; bridge.uiWaitMs = 600;
  await heartbeat(config, { state: 'paused', ui_mode: 'NSEventTrackingRunLoopMode', driver: 'runloop-timer' });
  const status = await bridge.persistentStatus();
  assert.equal(status.available, false); assert.equal(status.reason, 'ui_paused'); assert.equal(status.ui_mode, 'NSEventTrackingRunLoopMode');
  // Timer-driven heartbeats are best effort: one may still be writing when the test workspace is removed.
  setTimeout(() => { void heartbeat(config, { driver: 'runloop-timer' }).catch(() => {}); }, 200);
  const resumed = envelope(config);
  await bridge.launch(resumed);
  assert.equal(JSON.parse(await readFile(claimFile(config), 'utf8')).operation_id, resumed.operation_id);
  await heartbeat(config, { state: 'paused', ui_mode: 'NSModalPanelRunLoopMode' });
  const blocked = setInterval(() => { void heartbeat(config, { state: 'paused', ui_mode: 'NSModalPanelRunLoopMode' }).catch(() => {}); }, 100);
  t.after(() => clearInterval(blocked));
  await assert.rejects(bridge.launch(envelope(config)), error => error.code === 'MD_UI_BLOCKED' && error.predispatch === true && /NSModalPanelRunLoopMode/.test(error.message));
  clearInterval(blocked);
  await assert.rejects(stat(path.join(config.runtimeDir, 'inbox', 'request.json')), { code: 'ENOENT' });
  await assert.rejects(stat(claimFile(config)), { code: 'ENOENT' });
  assert.deepEqual(await calls(), []);
});

test('a live bridge whose main thread stops answering is refused as not responding', async t => {
  const { config, bridge, calls } = await helperWorkspace(t);
  config.helperDispatch = false; bridge.uiWaitMs = 300;
  await heartbeat(config, { heartbeat_at: Date.now() / 1000 - 30 });
  await assert.rejects(bridge.launch(envelope(config)), error => error.code === 'MD_NOT_RESPONDING' && error.predispatch === true);
  assert.deepEqual(await calls(), []);
  // A paused bridge can still be stopped.
  await heartbeat(config, { state: 'paused' });
  assert.equal((await bridge.stopPersistent()).stop_requested, true);
});

test('broker exposes persistent bridge status and requests a stop only from an idle broker', async t => {
  const { config, catalog } = await helperWorkspace(t);
  const broker = new Broker(config, catalog, new Bridge(config));
  t.after(() => broker.close()); await broker.listen();
  assert.equal((await broker.handle('bridge.stop', {})).stop_requested, false);
  await heartbeat(config, { served: 7 });
  const status = await brokerRequest(config, 'bridge.status');
  assert.equal(status.writer_blocked, false); assert.equal(status.persistent_bridge.available, true);
  assert.equal(status.persistent_bridge.state, 'serving'); assert.equal(status.persistent_bridge.served, 7); assert.equal(status.persistent_bridge.pid, process.pid);
  assert.equal(typeof status.persistent_bridge.heartbeat_age_s, 'number');
  assert.equal((await brokerRequest(config, 'ping')).persistent_bridge.state, 'serving');
  assert.equal((await broker.handle('ui.info', {})).persistent_bridge.served, 7);
  const stop = await brokerRequest(config, 'bridge.stop');
  assert.equal(stop.stop_requested, true); assert.ok(existsSync(path.join(config.runtimeDir, 'persistent-bridge.stop')));
  assert.equal((await brokerRequest(config, 'bridge.status')).persistent_bridge.reason, 'stopping');
});

// ---- Task 10: automatic start of the persistent loop -------------------------------------
test('autostart starts the loop once, hands this request over, and is throttled afterwards', async t => {
  const writeHeartbeat = `printf '{"schema_version":"1","state":"serving","pid":%s,"heartbeat_at":%s,"served":0}' "$PPID" "$(date +%s)" > "$dir/runtime/persistent-bridge.json"; echo '{"status":"triggered","adapter":"persistent-start","pid":4242,"pre_run":false}'`;
  const { config, bridge, calls } = await helperWorkspace(t, writeHeartbeat);
  config.persistentAutostart = true; bridge.autostartWaitMs = 2000;
  const first = envelope(config);
  await bridge.launch(first);
  assert.deepEqual(await calls(), ['start-persistent']);
  assert.equal((await evidence(config, first.operation_id)).adapter, 'persistent-start');
  assert.equal(JSON.parse(await readFile(claimFile(config), 'utf8')).operation_id, first.operation_id);
  // Loop gone again within 60 s: no second start attempt, per-command helper instead.
  await rm(heartbeatFile(config));
  await bridge.launch(envelope(config));
  assert.deepEqual(await calls(), ['start-persistent', 'dispatch']);
});

test('a slow autostart extends the request expiry before the hand-off', async t => {
  const slowStart = `sleep 1.2; printf '{"schema_version":"1","state":"serving","pid":%s,"heartbeat_at":%s,"served":0}' "$PPID" "$(date +%s)" > "$dir/runtime/persistent-bridge.json"; echo '{"status":"triggered","adapter":"persistent-start","pid":4242,"pre_run":false}'`;
  const { config, bridge } = await helperWorkspace(t, slowStart);
  config.persistentAutostart = true; bridge.autostartWaitMs = 2000;
  const next = envelope(config);
  await bridge.launch(next);
  const request = JSON.parse(await readFile(path.join(config.runtimeDir, 'inbox', 'request.json'), 'utf8'));
  assert.ok(request.expires_at >= next.expires_at + 1, `${request.expires_at} vs ${next.expires_at}`);
  assert.equal(request.operation_id, next.operation_id); assert.equal(request.arguments_hash, next.arguments_hash);
  assert.equal(JSON.parse(await readFile(claimFile(config), 'utf8')).operation_id, next.operation_id);
});

test('autostart falls back to the per-command helper when the start fails before Run or no heartbeat appears', async t => {
  for (const start of [
    `echo '{"status":"blocked","pre_run":true,"error":{"code":"ACCESSIBILITY_REQUIRED","message":"fake"}}'; exit 1`,
    `echo '{"status":"blocked","pre_run":true,"error":{"code":"EDITOR_HAS_USER_CODE","message":"fake"}}'; exit 1`,
    `echo '{"status":"triggered","adapter":"persistent-start","pid":4242,"pre_run":false}'`,
  ]) {
    const { config, bridge, calls } = await helperWorkspace(t, start);
    config.persistentAutostart = true; bridge.autostartWaitMs = 300;
    const next = envelope(config);
    await bridge.launch(next);
    assert.deepEqual(await calls(), ['start-persistent', 'dispatch']);
    assert.equal((await evidence(config, next.operation_id)).adapter, 'python-editor');
    await assert.rejects(stat(claimFile(config)), { code: 'ENOENT' });
  }
  const { config, bridge, calls } = await helperWorkspace(t);
  config.persistentAutostart = false;
  await bridge.launch(envelope(config));
  assert.deepEqual(await calls(), ['dispatch']);
});

const startHeartbeat = `printf '{"schema_version":"1","state":"serving","pid":%s,"heartbeat_at":%s,"served":0}' "$PPID" "$(date +%s)" > "$dir/runtime/persistent-bridge.json"; echo '{"status":"triggered","adapter":"persistent-start","pid":4242,"pre_run":false}'`;

test('autostart is on unless configured off', () => {
  const saved = process.env.MD_PERSISTENT_AUTOSTART;
  try {
    delete process.env.MD_PERSISTENT_AUTOSTART;
    const config = loadConfig();
    assert.equal(config.persistentAutostart, loadLocalSettings(config.workspace).persistent_autostart ?? true);
    process.env.MD_PERSISTENT_AUTOSTART = '0';
    assert.equal(loadConfig().persistentAutostart, false);
  } finally {
    if (saved === undefined) delete process.env.MD_PERSISTENT_AUTOSTART; else process.env.MD_PERSISTENT_AUTOSTART = saved;
  }
});

test('a bridge stopped by the user in this MD session is not auto-restarted; md_bridge_start restarts it', async t => {
  for (const stopReason of ['plugin_toggle', 'stop_file']) {
    const { config, bridge, calls } = await helperWorkspace(t, startHeartbeat);
    config.persistentAutostart = true; config.helperDispatch = false; bridge.autostartWaitMs = 2000;
    await heartbeat(config, { state: 'stopped', stop_reason: stopReason });
    await assert.rejects(bridge.launch(envelope(config)), error => error.code === 'BRIDGE_NOT_RUNNING' && error.predispatch && /md_bridge_start/.test(error.message));
    assert.deepEqual(await calls(), []);
    const started = await bridge.startPersistent();
    assert.equal(started.started, true); assert.equal(started.persistent_bridge.state, 'serving');
    assert.deepEqual(await calls(), ['start-persistent']);
    // Already serving: md_bridge_start never presses the toggle again.
    assert.equal((await bridge.startPersistent()).reason, 'already_running');
    assert.deepEqual(await calls(), ['start-persistent']);
  }
  // A stop that is not the user's (MD quit, interpreter exit) does not block the autostart.
  const { config, bridge, calls } = await helperWorkspace(t, startHeartbeat);
  config.persistentAutostart = true; config.helperDispatch = false; bridge.autostartWaitMs = 2000;
  await heartbeat(config, { state: 'stopped', stop_reason: 'interpreter_exit' });
  await bridge.launch(envelope(config));
  assert.deepEqual(await calls(), ['start-persistent']);
});

test('a start that fails before the press (MD still starting) is retried at once and reported', async t => {
  const { config, bridge, calls } = await helperWorkspace(t, `echo '{"status":"blocked","pre_run":true,"error":{"code":"MD_STARTING","message":"menus locked"}}'; exit 1`);
  config.persistentAutostart = true; config.helperDispatch = false; bridge.autostartWaitMs = 300;
  for (let attempt = 1; attempt <= 2; attempt++) {
    await assert.rejects(bridge.launch(envelope(config)), error => error.code === 'BRIDGE_NOT_RUNNING' && error.details.autostart.code === 'MD_STARTING');
    assert.equal((await calls()).length, attempt);
  }
  await assert.rejects(bridge.startPersistent(), error => error.code === 'BRIDGE_START_FAILED' && error.details.failure.code === 'MD_STARTING');
});

test('concurrent starts press the plug-in entry once', async t => {
  const { config, bridge, calls } = await helperWorkspace(t, `sleep 0.4; ${startHeartbeat}`);
  config.persistentAutostart = true; config.helperDispatch = false; bridge.autostartWaitMs = 3000;
  const [launched, started] = await Promise.all([bridge.launch(envelope(config)), bridge.startPersistent()]);
  // launch resolves with the PID of the MD process that took the request (the started bridge).
  assert.equal(launched, started.persistent_bridge.pid); assert.equal(started.started, true);
  assert.deepEqual(await calls(), ['start-persistent']);
});

// ---- Task 7: write path policy ------------------------------------------------------------
test('write targets are confined to artifacts/ while inputs stay workspace-wide', async t => {
  const { broker, config } = await fixture(t, complete);
  const ws = config.workspace;
  for (const command of [
    { kind: 'document.save', path: path.join(ws, 'evidence', 'overwrite.zprj'), overwrite: true },
    { kind: 'checkpoint.create', path: path.join(ws, 'docs', 'checkpoint.zprj') },
    { kind: 'export.obj', path: path.join(ws, 'research', 'mesh.obj'), overwrite: true },
    { kind: 'export.obj', path: path.join(ws, 'scripts', 'mesh.obj') },
    { kind: 'document.open', path: path.join(ws, 'artifacts', 'input.zprj'), recovery_path: path.join(ws, 'scripts', 'recovery.zprj') },
    { kind: 'avatar.import', path: path.join(ws, 'research', 'avatar.avt'), recovery_path: path.join(ws, 'evidence', 'recovery.zprj') },
    { kind: 'pattern.json.export', path: path.join(ws, 'docs', 'pattern.json') },
    { kind: 'view.capture3d', views: ['front'], path_prefix: 'docs/captures/skirt' },
    { kind: 'view.capture3d', views: ['front'], path_prefix: path.join(ws, 'evidence', 'skirt') },
    { kind: 'avatar.manage', action: 'export_avt', path: path.join(ws, 'docs', 'avatar.avt'), overwrite: true },
    { kind: 'topstitch.style', action: 'export', path: path.join(ws, 'research', 'style.sst'), overwrite: true },
  ]) await assert.rejects(broker.start({ ...guards, commands: [command] }), { code: 'PATH_DENIED' }, JSON.stringify(command));
  // Inputs of multi-action commands stay workspace-wide although their schema has `overwrite`.
  for (const [n, command] of [
    { kind: 'avatar.manage', action: 'import_measurement', path: path.join(ws, 'research', 'measure.csv') },
    { kind: 'topstitch.style', action: 'import', path: path.join(ws, 'research', 'style.sst') },
    { kind: 'fabric.manage', action: 'replace', fabric_index: 0, path: path.join(ws, 'research', 'cotton.zfab') },
  ].entries()) {
    const admitted = await broker.start({ ...guards, operation_id: `input-path-${n}`, commands: [command] });
    assert.equal(admitted.operation_id, `input-path-${n}`, JSON.stringify(command));
  }
  // Relative capture prefixes inside artifacts/ are accepted unchanged; USD prim paths are not files.
  const capture = await broker.start({ ...guards, operation_id: 'capture-prefix', commands: [{ kind: 'view.capture3d', views: ['front'], path_prefix: 'artifacts/captures/skirt' }] });
  assert.equal(capture.status === 'queued' || capture.status === 'running' || capture.status === 'succeeded', true);
  assert.equal(broker.jobs.get('capture-prefix').commands[0].path_prefix, 'artifacts/captures/skirt');
  const usd = await broker.start({ ...guards, operation_id: 'usd-prim', commands: [{ kind: 'export.usd', path: path.join(ws, 'artifacts', 'phase0-usd', 'g.usd'), garment_prim_path: '/Garment' }] });
  assert.equal(broker.jobs.get(usd.operation_id).commands[0].garment_prim_path, '/Garment');
  await assert.rejects(broker.start({ ...guards, commands: [{ kind: 'export.usd', path: path.join(ws, 'docs', 'g.usd'), garment_prim_path: '/Garment' }] }), { code: 'PATH_DENIED' });
  const allowed = await broker.apply({ ...guards, operation_id: 'paths-allowed', commands: [
    { kind: 'document.open', path: path.join(ws, 'research', 'input.zprj'), recovery_path: path.join(ws, 'artifacts', 'phase0-recovery', 'before-open.zprj') },
    { kind: 'export.obj', path: path.join(ws, 'artifacts', 'phase0-export', 'mesh.obj') },
  ] });
  assert.equal(allowed.status, 'succeeded');
  await assert.rejects(broker.handle('ui.capture', { path: path.join(ws, 'docs', 'capture.png') }), { code: 'PATH_DENIED' });
  // A link inside artifacts/ that points elsewhere in the workspace is not a write target.
  const link = path.join(ws, 'artifacts', `phase0-link-${path.basename(config.runtimeDir)}`);
  await mkdir(path.join(ws, 'artifacts'), { recursive: true });
  await symlink(path.join(ws, 'docs'), link); t.after(() => rm(link, { force: true }));
  await assert.rejects(confineArtifactPath(path.join(link, 'escape.obj'), config), { code: 'PATH_DENIED' });
});

// ---- Task 3: cold start, rotation, locks, client wait --------------------------------------
async function terminalJournal(config, id, updatedAt, command = { kind: 'state.get' }, hash) {
  hash ??= await canonicalHash(command, config.pythonPath);
  return { operation_id: id, arguments_hash: hash, commands: [command], timeout_ms: 1000, status: 'succeeded', created_at: updatedAt - 10, updated_at: updatedAt, cancel_requested: false, results: [{ schema_version: '1', operation_id: id, arguments_hash: hash, status: 'succeeded', result: {} }] };
}

test('journal rotation also caps young terminal journals (a busy week stays bounded)', async t => {
  const { broker, config } = await fixture(t, complete, false);
  broker.rotation = { maxAgeMs: 7 * 24 * 3600 * 1000, keep: 1, cap: 2 };
  await mkdir(path.join(config.runtimeDir, 'jobs'));
  for (const [i, id] of ['young-1', 'young-2', 'young-3'].entries()) await atomicJSON(path.join(config.runtimeDir, 'jobs', `${id}.json`), await terminalJournal(config, id, Date.now() - 1000 * (3 - i)));
  await broker.listen();
  assert.deepEqual(await readdir(path.join(config.runtimeDir, 'jobs-archive')), ['young-1.json']);
  assert.equal((await broker.get({ operation_id: 'young-1' })).archived, true);
});

test('journal rotation archives only old terminal jobs, which stay readable and reserved', async t => {
  const { broker, config } = await fixture(t, complete, false);
  broker.rotation = { maxAgeMs: 24 * 3600 * 1000, keep: 1 };
  await mkdir(path.join(config.runtimeDir, 'jobs'));
  const old = Date.now() - 10 * 24 * 3600 * 1000;
  await atomicJSON(path.join(config.runtimeDir, 'jobs', 'old-a.json'), await terminalJournal(config, 'old-a', old));
  await atomicJSON(path.join(config.runtimeDir, 'jobs', 'old-b.json'), await terminalJournal(config, 'old-b', old + 1000));
  await atomicJSON(path.join(config.runtimeDir, 'jobs', 'young-c.json'), await terminalJournal(config, 'young-c', Date.now() - 1000));
  const queuedHash = await canonicalHash({ kind: 'sys.info' }, config.pythonPath);
  await atomicJSON(path.join(config.runtimeDir, 'jobs', 'old-queued.json'), { operation_id: 'old-queued', arguments_hash: queuedHash, commands: [{ kind: 'sys.info' }], timeout_ms: 1000, status: 'queued', created_at: old, updated_at: old, cancel_requested: false, results: [] });
  // Host-side copies of an archived job are pruned; those of kept jobs stay.
  for (const directory of ['outbox', 'dispatcher-journal', 'dispatch-evidence']) {
    await mkdir(path.join(config.runtimeDir, directory), { recursive: true });
    for (const id of ['old-a', 'young-c']) await writeFile(path.join(config.runtimeDir, directory, `${id}.json`), '{}');
  }
  await mkdir(path.join(config.runtimeDir, 'staging', 'old-a'), { recursive: true });
  await broker.listen();
  assert.deepEqual((await readdir(path.join(config.runtimeDir, 'jobs-archive'))).sort(), ['old-a.json', 'old-b.json']);
  for (const directory of ['outbox', 'dispatcher-journal', 'dispatch-evidence']) {
    assert.ok(!existsSync(path.join(config.runtimeDir, directory, 'old-a.json')), directory);
    assert.ok(existsSync(path.join(config.runtimeDir, directory, 'young-c.json')), directory);
  }
  assert.ok(!existsSync(path.join(config.runtimeDir, 'staging', 'old-a')));
  assert.ok(existsSync(path.join(config.runtimeDir, 'jobs', 'young-c.json'))); assert.ok(existsSync(path.join(config.runtimeDir, 'jobs', 'old-queued.json')));
  const archived = await broker.get({ operation_id: 'old-a' });
  assert.equal(archived.archived, true); assert.equal(archived.status, 'succeeded');
  const replay = await broker.apply({ operation_id: 'old-b', commands: [{ kind: 'state.get' }] });
  assert.equal(replay.archived, true); assert.equal(replay.status, 'succeeded');
  await assert.rejects(broker.start({ operation_id: 'old-b', commands: [{ kind: 'sys.info' }] }), { code: 'IDEMPOTENCY_CONFLICT' });
  // A host result left without any journal can never be adopted by a different request.
  await atomicJSON(path.join(config.runtimeDir, 'outbox', 'orphan.json'), { schema_version: '1', operation_id: 'orphan', arguments_hash: queuedHash, status: 'succeeded', result: {} });
  await assert.rejects(broker.start({ operation_id: 'orphan', commands: [{ kind: 'state.get' }] }), { code: 'IDEMPOTENCY_CONFLICT' });
  await until(async () => (await broker.get({ operation_id: 'old-queued' })).status === 'succeeded');
});

async function until(predicate, timeout = 3000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) { if (await predicate()) return; await sleep(20); }
  assert.fail('Condition did not complete before its deadline');
}

test('cold start validates 300 journals quickly', async t => {
  const { broker, config } = await fixture(t, complete, false);
  await mkdir(path.join(config.runtimeDir, 'jobs'));
  const [hash] = await canonicalHashes([{ kind: 'state.get' }], config.pythonPath);
  await Promise.all(Array.from({ length: 300 }, async (_, i) => atomicJSON(path.join(config.runtimeDir, 'jobs', `cold-${i}.json`), await terminalJournal(config, `cold-${i}`, Date.now() - i, { kind: 'state.get' }, hash))));
  const started = Date.now();
  await broker.listen();
  const elapsed = Date.now() - started;
  assert.equal(broker.jobs.size, 300); assert.ok(elapsed < 3000, `cold start took ${elapsed} ms`);
});

test('stale startup gates and reused lock PIDs are recovered; live owners are not', async t => {
  const scenarios = [
    async config => { await writeFile(path.join(config.runtimeDir, 'broker.startup.lock'), JSON.stringify({ pid: process.pid })); const past = new Date(Date.now() - 120000); await utimes(path.join(config.runtimeDir, 'broker.startup.lock'), past, past); },
    async config => writeFile(path.join(config.runtimeDir, 'broker.startup.lock'), JSON.stringify({ pid: 2147483647 })),
    async (config, t) => { const sleeper = spawn('/bin/sleep', ['30']); t.after(() => sleeper.kill()); await sleep(150); await atomicJSON(path.join(config.runtimeDir, 'broker.lock'), { pid: sleeper.pid }); },
    async (config, t) => { const node = spawn(process.execPath, ['-e', 'setTimeout(() => {}, 30000)']); t.after(() => node.kill()); await sleep(150); await atomicJSON(path.join(config.runtimeDir, 'broker.lock'), { pid: node.pid }); },
    async (config, t) => { const node = spawn(process.execPath, ['-e', 'setTimeout(() => {}, 30000)']); t.after(() => node.kill()); await sleep(150); await atomicJSON(path.join(config.runtimeDir, 'broker.lock'), { pid: node.pid, started: 'Thu Jan  1 00:00:00 1970', command: 'node dist/broker.js' }); },
  ];
  for (const setup of scenarios) {
    const { broker, config } = await fixture(t, complete, false);
    await mkdir(config.runtimeDir, { recursive: true }); await setup(config, t);
    await broker.listen();
    assert.equal((await brokerRequest(config, 'ping')).pid, process.pid);
    const lock = JSON.parse(await readFile(path.join(config.runtimeDir, 'broker.lock'), 'utf8'));
    assert.equal(lock.pid, process.pid); assert.equal(typeof lock.started, 'string');
  }
  // A fresh gate owned by a live process is respected.
  const { broker, config } = await fixture(t, complete, false);
  await writeFile(path.join(config.runtimeDir, 'broker.startup.lock'), JSON.stringify({ pid: process.pid }));
  await assert.rejects(broker.listen(), { code: 'BROKER_STARTING' });
  await rm(path.join(config.runtimeDir, 'broker.startup.lock'));
});

test('client start reports a clear error instead of hanging when the broker cannot start', async t => {
  const { config } = await fixture(t, complete, false);
  await mkdir(path.join(config.runtimeDir, 'jobs'), { recursive: true });
  await writeFile(path.join(config.runtimeDir, 'jobs', 'broken.json'), '{not json');
  const client = new BrokerClient(config, 2000);
  const started = Date.now();
  await assert.rejects(client.request('ping'), error => { assert.equal(error.code, 'BROKER_START_FAILED'); assert.match(error.message, /broker\.log/); return true; });
  assert.ok(Date.now() - started < 4000);
  assert.match(await readFile(path.join(config.runtimeDir, 'broker.log'), 'utf8'), /JOURNAL_CORRUPT/);
});

// ---- Task 8: optional LaunchServices helper ------------------------------------------------
test('app helper mode runs MDHelper.app through LaunchServices and reads its result file (read-only info)', { skip: !existsSync(path.join(loadConfig().workspace, 'build/MDHelper.app')) && 'build/MDHelper.app not built' }, async t => {
  const { config } = await fixture(t, complete, false);
  config.helperMode = 'app';
  const bridge = new Bridge(config); await bridge.prepare();
  try {
    const info = await bridge.helper('info');
    assert.equal(info.helper_mode, 'app'); assert.equal(info.status, 'available');
  } catch (error) {
    assert.equal(error.code, 'APP_IDENTITY'); // Marvelous Designer not running on this machine.
  }
  assert.deepEqual(await readdir(path.join(config.runtimeDir, 'helper-results')), []);
  // Without the bundle the direct helper stays in use.
  config.helperAppPath = path.join(config.runtimeDir, 'missing.app'); config.helperPath = path.join(config.runtimeDir, 'missing-helper');
  await assert.rejects(bridge.helper('info'), error => error.code === 'HELPER_FAILED' && error.predispatch === true);
});
