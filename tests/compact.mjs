import test from 'node:test';
import assert from 'node:assert/strict';
import { compactResult } from '../dist/compact.js';

const scene = (observation, patterns) => ({ document_id: 'doc', observation_id: observation, project_name: 'p', project_path: '/x.zprj',
  pattern_count: patterns.length, sewing_count: 1, fabric_count: 1, native_scene: { big: true },
  patterns: patterns.map((name, index) => ({ index, name, native_uuid: 'u' + index, fabric_index: 0, geometry_sha256: 'g' })) });

test('before keeps guards and counts only; unchanged after omits the inventory', () => {
  const out = compactResult({ status: 'succeeded', results: [{ result: { ok: true }, before: scene('o1', ['A', 'B']), after: scene('o1', ['A', 'B']) }] }, false);
  const step = out.results[0];
  assert.deepEqual(step.result, { ok: true });
  assert.equal(step.before.patterns, undefined); assert.equal(step.before.pattern_count, 2); assert.equal(step.before.observation_id, 'o1');
  assert.equal(step.after.patterns_unchanged, true); assert.equal(step.after.patterns, undefined); assert.equal(step.after.native_scene, undefined);
});

test('changed after lists the compact inventory', () => {
  const out = compactResult({ results: [{ before: scene('o1', ['A']), after: scene('o2', ['A', 'B']) }] }, false);
  const after = out.results[0].after;
  assert.equal(after.observation_id, 'o2'); assert.equal(after.patterns_unchanged, undefined);
  assert.deepEqual(after.patterns, [{ index: 0, name: 'A', native_uuid: 'u0', fabric_index: 0 }, { index: 1, name: 'B', native_uuid: 'u1', fabric_index: 0 }]);
});

test('verbose mode returns the value untouched', () => {
  const value = { results: [{ before: scene('o1', ['A']), after: scene('o1', ['A']) }] };
  assert.equal(compactResult(value, true), value);
});
