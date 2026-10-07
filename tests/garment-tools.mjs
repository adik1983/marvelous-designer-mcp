// md_fit_map and md_pattern_block orchestration (src/garment.ts) against a mock broker host. The Python analysis and
// drafting run for real; their geometry is covered by tests/test_fit_map.py and tests/test_blocks.py.
import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtemp, mkdir, readFile, rm, writeFile, access } from 'node:fs/promises';
import path from 'node:path';
import { Client } from '@modelcontextprotocol/client';
import { StdioClientTransport } from '@modelcontextprotocol/client/stdio';
import { loadConfig } from '../dist/config.js';
import { Catalog } from '../dist/catalog.js';
import { Bridge, atomicJSON } from '../dist/bridge.js';
import { Broker } from '../dist/broker.js';

// A 100 x 100 mm square drawn at its rest size (UV 0..0.1 x MD area 10000 mm2 = 1000 mm per UV unit): zero strain.
const SQUARE = 'v 0 0 0\nv 100 0 0\nv 100 100 0\nv 0 100 0\nvt 0 0\nvt 0.1 0\nvt 0.1 0.1\nvt 0 0.1\ng Front\nf 1/1 2/2 3/3\nf 1/1 3/3 4/4\n';
const MEASUREMENTS = { height: 1755.6, waist_height: 1142.5, hip_height: 906.5, knee_height: 438.5, waist_girth: 608.2, hip_girth: 932.2 };

async function fixture(t) {
  const config = loadConfig(); config.runtimeDir = await mkdtemp(path.join(config.workspace, 'rgarment-')); config.socketPath = path.join(config.runtimeDir, 'broker.sock'); config.persistentAutostart = false;
  const commands = [];
  const fv21 = JSON.parse(execFileSync(config.pythonPath, ['-c', 'import json; from garments.blocks_fv21 import FV21_ARRANGEMENT_POINTS as P; print(json.dumps(P))'], { cwd: config.workspace, encoding: 'utf8' }));
  const broker = new Broker(config, await Catalog.load(config), new Bridge(config, async envelope => {
    const { command } = envelope; commands.push(command);
    let result = { host: 'mock-only' };
    const reply = (status, value, error) => atomicJSON(path.join(config.runtimeDir, 'outbox', `${envelope.operation_id}.json`), { schema_version: '1', operation_id: envelope.operation_id, arguments_hash: envelope.arguments_hash, status, result: value, ...(error ? { error } : {}), after: { document_id: 'doc-test', observation_id: 'obs-next' }, verification: { level: 'observed', checks: ['mock'] } });
    if (command.kind === 'fit.capture' && !command.overwrite && await access(`${command.path_prefix}-garment.obj`).then(() => true, () => false)) {
      await reply('failed', null, { code: 'file_exists', message: 'Refusing to overwrite existing artifact' }); return;
    }
    if (command.kind === 'fit.capture') {
      const files = {};
      if (command.include_garment) { files.garment = { path: `${command.path_prefix}-garment.obj` }; await writeFile(files.garment.path, SQUARE); }
      result = { files, patterns: [{ index: 0, name: 'Front', area_mm2: 10000 }], avatar_skipped: 'no avatar in the scene' };
    } else if (command.kind === 'state.get') result = { pattern_count: 3, document_id: 'doc-test', observation_id: 'obs-test' };
    else if (command.kind === 'arrangement.list') result = { arrangements: Object.entries(fv21).map(([name, index]) => ({ index, name })) };
    else if (command.kind === 'fabric.add') result = { index: 1 };
    await reply('succeeded', result);
  }));
  t.after(async () => { await broker.close(); await rm(config.runtimeDir, { recursive: true, force: true }); }); await broker.listen();
  await mkdir(path.join(config.workspace, 'artifacts'), { recursive: true });
  const dir = await mkdtemp(path.join(config.workspace, 'artifacts', 'garment-tools-'));
  t.after(() => rm(dir, { recursive: true, force: true }));
  const client = new Client({ name: 'marvelous-garment-test', version: '1.0.0' }, { capabilities: {} });
  const transport = new StdioClientTransport({ command: process.execPath, args: [path.join(config.workspace, 'dist/server.js')], cwd: config.workspace, env: { MD_RUNTIME_DIR: config.runtimeDir, PATH: process.env.PATH ?? '' }, stderr: 'pipe' });
  await client.connect(transport); t.after(() => client.close());
  return { config, client, dir, commands };
}

test('md_fit_map captures the drape, runs the fit analysis, saves the report and inlines the heatmap', async t => {
  const { client, dir, commands } = await fixture(t);
  const prefix = path.join(dir, 'square');
  const result = await client.callTool({ name: 'md_fit_map', arguments: { path_prefix: prefix, profile: { max_strain_pct: 1 } } });
  assert.equal(result.isError, undefined, JSON.stringify(result.structuredContent));
  const value = result.structuredContent;
  assert.equal(value.passed, true);
  assert.deepEqual(commands.map(command => [command.kind, command.include_garment, command.include_avatar]), [['fit.capture', true, true]]);
  assert.ok(Math.abs(value.report.strain.global.stretch_max_pct) < 0.01, JSON.stringify(value.report.strain.global));
  assert.equal(value.report.clearance.available, false);
  assert.equal(value.capture.avatar_skipped, 'no avatar in the scene');
  assert.deepEqual(JSON.parse(await readFile(`${prefix}-fit.json`, 'utf8')).gates, value.report.gates);
  const images = result.content.filter(block => block.type === 'image');
  assert.equal(images.length, 1); assert.equal(images[0].mimeType, 'image/png');
  const again = await client.callTool({ name: 'md_fit_map', arguments: { path_prefix: prefix } });
  assert.equal(again.isError, true, 'fit.capture refuses existing files without overwrite');
  const gated = await client.callTool({ name: 'md_fit_map', arguments: { path_prefix: prefix, overwrite: true, profile: { min_clearance_mm: 1 } } });
  assert.equal(gated.isError, true); assert.match(JSON.stringify(gated.structuredContent ?? gated.content), /need --avatar/);
});

test('md_pattern_block drafts a checked plan from given measurements and starts it only on request', async t => {
  const { client, dir, commands } = await fixture(t);
  const prefix = path.join(dir, 'skirt');
  const result = await client.callTool({ name: 'md_pattern_block', arguments: { garment: 'pencil_skirt', measurements: MEASUREMENTS, path_prefix: prefix } });
  assert.equal(result.isError, undefined, JSON.stringify(result.structuredContent));
  const value = result.structuredContent;
  assert.equal(value.passed, true); assert.equal(value.checks.passed, true);
  assert.deepEqual(value.patterns.map(pattern => pattern.name), ['Pencil_Front', 'Pencil_Back']);
  assert.equal(value.measurements.source, 'given'); assert.equal(value.measurements.used.hip_girth, 932.2);
  assert.equal(value.recipe, undefined); assert.match(value.next, /start=true/);
  assert.deepEqual(commands, [], 'drafting from given measurements does not touch MD');
  const plan = JSON.parse(await readFile(`${prefix}-plan.json`, 'utf8'));
  assert.equal(plan.steps.length, value.steps); assert.equal(plan.steps[0].kind, 'document.open');
  assert.equal(plan.steps[0].continue_on_error, undefined, 'a failed scene reset stops the build');

  const exists = await client.callTool({ name: 'md_pattern_block', arguments: { garment: 'pencil_skirt', measurements: MEASUREMENTS, path_prefix: prefix } });
  assert.equal(exists.isError, true); assert.match(JSON.stringify(exists.content), /FILE_EXISTS/);
  const missing = await client.callTool({ name: 'md_pattern_block', arguments: { garment: 'trousers', measurements: { waist_girth: 600 }, path_prefix: path.join(dir, 'trousers') } });
  assert.equal(missing.isError, true); assert.match(JSON.stringify(missing.content), /MEASUREMENTS_MISSING/);

  const started = await client.callTool({ name: 'md_pattern_block', arguments: { garment: 'pencil_skirt', measurements: MEASUREMENTS, path_prefix: prefix, overwrite: true, start: true, options: { simulate: false } } });
  assert.equal(started.isError, undefined, JSON.stringify(started.structuredContent));
  assert.match(started.structuredContent.recipe.recipe_id, /^recipe-/);
  assert.equal(started.structuredContent.recipe.total_steps, started.structuredContent.steps);
  let recipe;
  for (let waited = 0; waited < 20000; waited += 100) {
    recipe = (await client.callTool({ name: 'md_recipe_get', arguments: { recipe_id: started.structuredContent.recipe.recipe_id } })).structuredContent;
    if (recipe.state !== 'running') break;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  assert.equal(recipe.state, 'succeeded', JSON.stringify(recipe));
  assert.ok(commands.some(command => command.kind === 'sewing.create'));
  // MD wrote the run's recovery files into artifacts/<run_name>/: a second run gets its own folder (fixed file names).
  const runName = started.structuredContent.plan_options.run_name;
  await mkdir(path.join(path.dirname(dir), runName), { recursive: true });
  const again = await client.callTool({ name: 'md_pattern_block', arguments: { garment: 'pencil_skirt', measurements: MEASUREMENTS, path_prefix: prefix, overwrite: true } });
  assert.equal(again.structuredContent.plan_options.run_name, `${runName}-run2`);
});

test('md_pattern_block builds into the current scene after its patterns with its avatar points', async t => {
  const { client, dir, commands } = await fixture(t);
  const prefix = path.join(dir, 'scene');
  const result = await client.callTool({ name: 'md_pattern_block', arguments: { garment: 'pencil_skirt', measurements: MEASUREMENTS, path_prefix: prefix, options: { scene_setup: false } } });
  assert.equal(result.isError, undefined, JSON.stringify(result.structuredContent));
  assert.deepEqual(commands.map(command => command.kind), ['state.get', 'arrangement.list']);
  assert.deepEqual(result.structuredContent.patterns.map(pattern => pattern.index), [3, 4]);
  const plan = JSON.parse(await readFile(`${prefix}-plan.json`, 'utf8'));
  assert.ok(!plan.steps.some(step => step.kind === 'document.open'));
  assert.ok(plan.steps.filter(step => step.kind === 'sewing.create').every(step => step.args.pattern_a >= 3 && step.args.pattern_b >= 3));
  await assert.rejects(access(`${prefix}-measurements.json`));
});
