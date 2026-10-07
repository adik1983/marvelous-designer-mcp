import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { Catalog } from '../dist/catalog.js';

const workspace = fileURLToPath(new URL('../', import.meta.url));
const catalog = await Catalog.load({ workspace });
const base = { kind: 'export.obj', path: 'artifacts/isolated-bake/skirt.obj' };

test('OBJ bake contract permits only bounded, explicitly coupled requests', () => {
  assert.deepEqual(catalog.validate({ ...base }), base);
  for (const texture_size of [512, 1024, 2048, 4096]) {
    const command = { ...base, unified_uv: true, texture_bake: true, texture_size };
    assert.deepEqual(catalog.validate(command), command);
  }
  const defaultBake = { ...base, unified_uv: true, texture_bake: true };
  assert.deepEqual(catalog.validate(defaultBake), defaultBake);
  assert.equal(catalog.byKind.get('export.obj').input_schema.properties.texture_size.default, 1024);
  // Defaults are implemented by the adapter; catalog validation must preserve
  // the original command and its canonical operation hash.
  assert.equal(Object.hasOwn(defaultBake, 'texture_size'), false);
});

test('OBJ bake dependencies and types reject requests before broker admission', () => {
  for (const extra of [
    { texture_bake: true },
    { texture_bake: true, unified_uv: false },
    { texture_size: 1024 },
    { texture_size: 1024, texture_bake: false },
    { unified_uv: true, texture_bake: 'true' },
    { unified_uv: true, texture_bake: true, texture_size: '1024' },
    { unified_uv: true, texture_bake: true, texture_size: 1000 },
    { unified_uv: true, texture_bake: true, texture_size: 8192 },
    { unified_uv: true, texture_bake: true, texture_size: true },
    { unified_uv: true, texture_bake: true, native_options: {} },
  ]) assert.throws(() => catalog.validate({ ...base, ...extra }), { code: 'INVALID_COMMAND' });
});

test('every catalog command schema compiles under strict Ajv (lazy compilation must not hide schema errors)', () => {
  assert.equal(catalog.compileAll(), catalog.commands.length);
});
