import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, writeFile, chmod, rm } from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import { loadConfig } from '../dist/config.js';
import { targetImportCheck } from '../dist/target.js';

test('target import check runs the probe with source and report paths and returns its report', async t => {
  const dir = await mkdtemp(path.join(os.tmpdir(), 'md-target-')); t.after(() => rm(dir, { recursive: true, force: true }));
  const fake = path.join(dir, 'blender');
  // Fake Blender: echo the probe arguments into the report path (last argument).
  await writeFile(fake, '#!/bin/sh\nfor last; do :; done\nprintf \'{"passed":true,"argv":"%s"}\' "$*" > "$last"\n'); await chmod(fake, 0o755);
  const config = { ...loadConfig(), blenderPath: fake, runtimeDir: dir };
  const source = path.join(config.workspace, 'artifacts', 'garment.fbx');
  const report = await targetImportCheck(config, source);
  assert.equal(report.passed, true);
  assert.match(report.argv, /--background --factory-startup --python .*qa\/blender_import_probe\.py -- .*garment\.fbx/);
});

test('missing Blender and unsupported formats fail clearly', async () => {
  const config = { ...loadConfig(), blenderPath: '/nonexistent/blender' };
  await assert.rejects(targetImportCheck(config, path.join(config.workspace, 'artifacts', 'a.fbx')), { code: 'TARGET_APP_UNAVAILABLE' });
  await assert.rejects(targetImportCheck(config, path.join(config.workspace, 'artifacts', 'a.zprj')), { code: 'INVALID_PATH' });
});
