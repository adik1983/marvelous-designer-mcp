import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, mkdir, rm, readFile, writeFile } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import path from 'node:path';
import os from 'node:os';
import { RecipeRunner } from '../dist/recipe.js';

const specs = new Map([
  ['state.get', { kind: 'state.get', mutating: false, input_schema: {} }],
  ['pattern.create', { kind: 'pattern.create', mutating: true, input_schema: {} }],
  ['internal_line.create', { kind: 'internal_line.create', mutating: true, input_schema: {} }],
  ['sewing.create_segment', { kind: 'sewing.create_segment', mutating: true, input_schema: {} }],
  ['pattern.delete', { kind: 'pattern.delete', mutating: true, input_schema: {} }],
  ['pattern.get', { kind: 'pattern.get', mutating: false, input_schema: {} }],
]);

function fakeBroker({ failKind, queueKind, external } = {}) {
  const calls = []; let observation = 0; const jobs = new Map();
  const request = async (method, params) => {
    if (method === 'job.get') { calls.push({ method, ...params }); return jobs.get(params.operation_id); }
    const command = params.commands[0];
    calls.push({ method, ...params });
    if (command.kind === 'state.get') {
      if (external && calls.filter(call => call.commands?.[0].kind === 'state.get').length === external) observation += 10; // another client edited the scene
      return { status: 'succeeded', results: [{ status: 'succeeded', result: { document_id: 'doc', observation_id: `obs-${observation}`, patterns: [{ native_uuid: 'u0' }, { native_uuid: 'u1' }] } }] };
    }
    if (params.expected_observation !== undefined && params.expected_observation !== `obs-${observation}`) return { status: 'failed', results: [{ status: 'failed', error: { code: 'stale_observation' } }] };
    const mutating = specs.get(command.kind).mutating;
    if (mutating) observation += 1;
    const after = { document_id: 'doc', observation_id: `obs-${observation}` };
    if (command.kind === failKind) return { status: 'failed', results: [{ status: 'failed', error: { code: 'verification_failed' }, after }] };
    const result = command.kind === 'internal_line.create' ? { child_index: 2, big: 'x'.repeat(1000) } : { ok: true, echo: command };
    const done = { operation_id: params.operation_id, status: 'succeeded', results: [{ status: 'succeeded', result, verification: { level: 'verified' }, after }] };
    if (command.kind === queueKind) { jobs.set(params.operation_id, { operation_id: params.operation_id, status: 'running' }); setTimeout(() => jobs.set(params.operation_id, done), 30); return { operation_id: params.operation_id, status: 'queued' }; }
    return done;
  };
  return { calls, request };
}

async function finished(runner, id) {
  for (let i = 0; i < 200; i++) { const status = await runner.get(id); if (status.state !== 'running') return status; await new Promise(r => setTimeout(r, 5)); }
  throw new Error('recipe did not finish');
}

test('guards chain from each after-state, placeholders resolved, briefs compact, results saved', async t => {
  const dir = await mkdtemp(path.join(os.tmpdir(), 'recipe-')); t.after(() => rm(dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 20 }));
  const broker = fakeBroker(); const runner = new RecipeRunner(dir, specs, broker.request);
  const started = await runner.start([
    { id: 'panel', kind: 'pattern.create', args: { name: 'A' } },
    { id: 'pocket', kind: 'internal_line.create', args: { pattern_index: 0 } },
    { id: 'sew', kind: 'sewing.create_segment', args: { pattern_b: 0, child_b: '${STEP:pocket.child_index}' } },
    { id: 'del', kind: 'pattern.delete', args: { index: 1, expected_native_uuid: '${UUID:1}' } },
    { id: 'read', kind: 'pattern.get', args: { index: 0, timeout_ms: 90000, operation_id: 'ignored' } },
  ], 'demo');
  const status = await finished(runner, started.recipe_id);
  assert.equal(status.state, 'succeeded'); assert.equal(status.completed_steps, 5);
  const applied = broker.calls.filter(call => call.commands[0].kind !== 'state.get');
  assert.deepEqual(applied.map(call => call.expected_observation), ['obs-0', 'obs-1', 'obs-2', 'obs-3', undefined]);
  // One state.get at the start and one for the ${UUID:1} placeholder, none per mutating step.
  assert.equal(broker.calls.filter(call => call.commands?.[0].kind === 'state.get').length, 2);
  assert.equal(applied[2].commands[0].child_b, 2);
  assert.equal(applied[3].commands[0].expected_native_uuid, 'u1');
  assert.equal(applied[4].timeout_ms, 90000); assert.equal(applied[4].commands[0].timeout_ms, undefined); assert.equal(applied[4].commands[0].operation_id, undefined);
  assert.equal(status.steps[1].brief.child_index, 2); assert.equal(status.steps[1].brief.big, undefined);
  const saved = JSON.parse(await readFile(status.steps[1].result_file, 'utf8'));
  assert.equal(saved.results[0].result.big.length, 1000);
});

test('stops on the first failure unless continue_on_error; reports completed_with_errors', async t => {
  const dir = await mkdtemp(path.join(os.tmpdir(), 'recipe-')); t.after(() => rm(dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 20 }));
  const runner = new RecipeRunner(dir, specs, fakeBroker({ failKind: 'internal_line.create' }).request);
  const stop = await finished(runner, (await runner.start([{ kind: 'pattern.create' }, { kind: 'internal_line.create' }, { kind: 'pattern.get' }])).recipe_id);
  assert.equal(stop.state, 'failed'); assert.equal(stop.steps.length, 2); assert.equal(stop.error.step, 1);
  const go = await finished(runner, (await runner.start([{ kind: 'pattern.create' }, { kind: 'internal_line.create', continue_on_error: true }, { kind: 'pattern.get' }])).recipe_id);
  assert.equal(go.state, 'completed_with_errors'); assert.equal(go.completed_steps, 2);
});

test('missing placeholder source fails the step clearly', async t => {
  const dir = await mkdtemp(path.join(os.tmpdir(), 'recipe-')); t.after(() => rm(dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 20 }));
  const runner = new RecipeRunner(dir, specs, fakeBroker().request);
  const status = await finished(runner, (await runner.start([{ kind: 'sewing.create_segment', args: { child_b: '${STEP:nope.child_index}' } }])).recipe_id);
  assert.equal(status.state, 'failed'); assert.equal(status.steps[0].error.code, 'RECIPE_PLACEHOLDER');
});

test('a failed guard read reports its cause (e.g. MD closed) instead of a bare guard error', async t => {
  const dir = await mkdtemp(path.join(os.tmpdir(), 'recipe-')); t.after(() => rm(dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 20 }));
  const request = async () => ({ status: 'failed', not_dispatched: true, results: [], error: { code: 'BRIDGE_NOT_RUNNING', message: 'The Marvelous MCP bridge is not running in MD' } });
  const runner = new RecipeRunner(dir, specs, request);
  const status = await finished(runner, (await runner.start([{ kind: 'pattern.create', args: {} }])).recipe_id);
  assert.equal(status.state, 'failed');
  assert.equal(status.error.error.code, 'BRIDGE_NOT_RUNNING');
  assert.match(status.error.error.message, /scene guards failed: The Marvelous MCP bridge is not running/);
});

test('validation, single running recipe, cancel and interrupted state after restart', async t => {
  const dir = await mkdtemp(path.join(os.tmpdir(), 'recipe-')); t.after(() => rm(dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 20 }));
  let release; const gate = new Promise(r => { release = r; });
  const slow = async (method, params) => { if (params.commands[0].kind !== 'state.get') await gate; return fakeBroker().request(method, params); };
  const runner = new RecipeRunner(dir, specs, slow);
  assert.throws(() => runner.validate([{ kind: 'python.exec' }]), { code: 'INVALID_RECIPE' });
  assert.throws(() => runner.validate([{ id: 'a', kind: 'pattern.get' }, { id: 'a', kind: 'pattern.get' }]), { code: 'INVALID_RECIPE' });
  assert.throws(() => runner.validate(Array.from({ length: 501 }, () => ({ kind: 'pattern.get' }))), { code: 'INVALID_RECIPE' });
  const first = await runner.start([{ kind: 'pattern.create' }, { kind: 'pattern.create' }]);
  await assert.rejects(runner.start([{ kind: 'pattern.get' }]), { code: 'RECIPE_BUSY' });
  for (let i = 0; i < 200 && (await runner.get(first.recipe_id)).steps.length < 1; i++) await new Promise(r => setTimeout(r, 2));
  await runner.cancel(first.recipe_id); release();
  const cancelled = await finished(runner, first.recipe_id);
  assert.equal(cancelled.state, 'cancelled'); assert.equal(cancelled.completed_steps, 1);
  const file = path.join(dir, 'recipes', `${first.recipe_id}.json`);
  // The in-memory state turns cancelled just before its final persist; simulate the restart only after it.
  for (let i = 0; i < 200 && JSON.parse(await readFile(file, 'utf8')).state !== 'cancelled'; i++) await new Promise(r => setTimeout(r, 2));
  await writeFile(file, JSON.stringify({ ...cancelled, state: 'running' }));
  const fresh = new RecipeRunner(dir, specs, slow);
  assert.equal((await fresh.get(first.recipe_id)).state, 'interrupted');
  await assert.rejects(fresh.get('recipe-00000000-0000-0000-0000-000000000000'), { code: 'RECIPE_NOT_FOUND' });
});

test('a concurrent scene change stops the recipe instead of being absorbed', async t => {
  const dir = await mkdtemp(path.join(os.tmpdir(), 'recipe-')); t.after(() => rm(dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 20 }));
  const broker = fakeBroker({ external: 2 }); const runner = new RecipeRunner(dir, specs, broker.request);
  const status = await finished(runner, (await runner.start([
    { id: 'panel', kind: 'pattern.create' },
    { id: 'del', kind: 'pattern.delete', args: { index: 1, expected_native_uuid: '${UUID:1}' } },
    { id: 'more', kind: 'pattern.create' },
  ])).recipe_id);
  assert.equal(status.state, 'failed'); assert.equal(status.steps[1].error.code, 'RECIPE_STALE');
  assert.equal(broker.calls.filter(call => call.commands?.[0].kind === 'pattern.delete').length, 0);
});

test('a job that command.apply returns as queued is awaited via job.get', async t => {
  const dir = await mkdtemp(path.join(os.tmpdir(), 'recipe-')); t.after(() => rm(dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 20 }));
  const broker = fakeBroker({ queueKind: 'internal_line.create' }); const runner = new RecipeRunner(dir, specs, broker.request); runner.pollMs = 10;
  const status = await finished(runner, (await runner.start([{ kind: 'pattern.create' }, { id: 'line', kind: 'internal_line.create' }, { kind: 'pattern.create' }])).recipe_id);
  assert.equal(status.state, 'succeeded'); assert.equal(status.completed_steps, 3);
  assert.ok(broker.calls.some(call => call.method === 'job.get'));
  const applied = broker.calls.filter(call => call.method === 'command.apply' && call.commands[0].kind !== 'state.get');
  assert.deepEqual(applied.map(call => call.expected_observation), ['obs-0', 'obs-1', 'obs-2']);
});

test('a recipe run by another server process is reported as running and can be cancelled from here', async t => {
  const dir = await mkdtemp(path.join(os.tmpdir(), 'recipe-')); t.after(() => rm(dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 20 }));
  const owner = spawn('/bin/sleep', ['30']); t.after(() => owner.kill());
  const id = 'recipe-11111111-2222-3333-4444-555555555555';
  await mkdir(path.join(dir, 'recipes'), { recursive: true });
  await writeFile(path.join(dir, 'recipes', `${id}.json`), JSON.stringify({ schema_version: '1', recipe_id: id, state: 'running', total_steps: 3, completed_steps: 1,
    current_step: 1, started_at: 1, updated_at: 1, steps: [], owner_pid: owner.pid }));
  const calls = [];
  const here = new RecipeRunner(dir, specs, async (method, params) => { calls.push({ method, ...params }); return { cancellation: 'requested_running_step_stops_at_next_chunk' }; });
  assert.equal((await here.get(id)).state, 'running');
  const cancelled = await here.cancel(id);
  assert.equal(cancelled.running_step, 1); assert.equal(cancelled.step_cancellation, 'requested_running_step_stops_at_next_chunk');
  // The running step's broker job is cancelled too (a simulation stops at its next chunk).
  assert.deepEqual(calls, [{ method: 'job.cancel', operation_id: `${id.slice(7, 31)}-001` }]);
  assert.ok(existsSync(path.join(dir, 'recipes', `${id}.cancel`)));
  owner.kill(); await once(owner, 'exit');
  assert.equal((await here.get(id)).state, 'interrupted');
});

test('the owning runner stops when another process requests the cancel', async t => {
  const dir = await mkdtemp(path.join(os.tmpdir(), 'recipe-')); t.after(() => rm(dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 20 }));
  let release; const gate = new Promise(r => { release = r; });
  const slow = async (method, params) => { if (params.commands?.[0].kind !== 'state.get') await gate; return fakeBroker().request(method, params); };
  const runner = new RecipeRunner(dir, specs, slow);
  const started = await runner.start([{ kind: 'pattern.create' }, { kind: 'pattern.create' }]);
  for (let i = 0; i < 200 && (await runner.get(started.recipe_id)).steps.length < 1; i++) await new Promise(r => setTimeout(r, 2));
  await writeFile(path.join(dir, 'recipes', `${started.recipe_id}.cancel`), '{}');
  release();
  const done = await finished(runner, started.recipe_id);
  assert.equal(done.state, 'cancelled'); assert.equal(done.completed_steps, 1); assert.equal(done.owner_pid, process.pid);
});
