import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, mkdir, writeFile, rm } from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import { lastNativeCall } from '../dist/broker.js';

test('lastNativeCall returns the newest traced call of one operation', async t => {
  const dir = await mkdtemp(path.join(os.tmpdir(), 'trace-')); t.after(() => rm(dir, { recursive: true, force: true }));
  await mkdir(path.join(dir, 'trace'));
  await writeFile(path.join(dir, 'trace', 'native-calls.log'),
    '1.0 op-a pattern_api.GetPatternCount\n2.0 op-b utility_api.GetAvatarCount\n3.0 op-a utility_api.GetAvatarTexureMap\n4.0 op-c x.y\n');
  assert.deepEqual(await lastNativeCall(dir, 'op-a'), { call: 'utility_api.GetAvatarTexureMap', at: 3 });
  assert.equal(await lastNativeCall(dir, 'missing'), undefined);
  assert.equal(await lastNativeCall(path.join(dir, 'nope'), 'op-a'), undefined);
});
