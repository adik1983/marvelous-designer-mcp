import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdir, writeFile, rm } from 'node:fs/promises';
import path from 'node:path';
import { randomUUID } from 'node:crypto';
import { loadConfig } from '../dist/config.js';
import { captureImageResult } from '../dist/media.js';

const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/fkcAAAAASUVORK5CYII=', 'base64');

test('capture returns native MCP image content only for the helper-confirmed confined PNG', async t => {
  const config = loadConfig(); const file = path.join(config.workspace, 'artifacts', `image-test-${randomUUID()}.png`);
  await mkdir(path.dirname(file), { recursive: true }); t.after(() => rm(file, { force: true }));
  const captured = await captureImageResult(config, { path: file }, async ({ path: target }) => {
    await writeFile(target, png, { flag: 'wx' }); return { status: 'captured', path: target, width: 1, height: 1, scope: 'mock-only' };
  });
  assert.equal(captured.content[1].type, 'image'); assert.equal(captured.content[1].mimeType, 'image/png');
  assert.deepEqual(Buffer.from(captured.content[1].data, 'base64'), png); assert.equal(captured.structuredContent.path, file);
  await assert.rejects(captureImageResult(config, { path: file }, async () => ({ status: 'captured', path: '/tmp/elsewhere.png' })), { code: 'CAPTURE_RESULT_MISMATCH' });
  await writeFile(file, 'not png');
  await assert.rejects(captureImageResult(config, { path: file }, async () => ({ status: 'captured', path: file })), { code: 'CAPTURE_RESULT_INVALID' });
});

test('capture creates a missing artifacts/ subfolder before the helper writes', async t => {
  const config = loadConfig(); const dir = path.join(config.workspace, 'artifacts', `capture-dir-${randomUUID()}`, 'nested');
  t.after(() => rm(path.dirname(dir), { recursive: true, force: true }));
  const file = path.join(dir, 'window.png');
  const captured = await captureImageResult(config, { path: file }, async ({ path: target }) => {
    await writeFile(target, png, { flag: 'wx' }); return { status: 'captured', path: target };
  });
  assert.equal(captured.structuredContent.path, file);
});

test('inline images: up to the count limit, PNG/JPEG only, inside artifacts/, never throwing', async t => {
  const { inlineImages, imagePaths } = await import('../dist/media.js');
  const config = loadConfig();
  const dir = path.join(config.workspace, 'artifacts', `inline-test-${randomUUID()}`);
  await mkdir(dir, { recursive: true }); t.after(() => rm(dir, { recursive: true, force: true }));
  const files = [];
  for (let i = 0; i < 7; i++) { const file = path.join(dir, `view-${i}.png`); await writeFile(file, png); files.push(file); }
  const jpeg = path.join(dir, 'view.jpg'); await writeFile(jpeg, Buffer.from([0xff, 0xd8, 0xff, 0xe0, 0, 16, 74, 70, 73, 70]));
  const text = path.join(dir, 'notes.png'); await writeFile(text, 'not an image');
  const big = path.join(dir, 'big.png'); await writeFile(big, Buffer.concat([png.subarray(0, 8), Buffer.alloc(5 * 1024 * 1024)]));
  const value = { results: [
    { result: { images: [{ path: jpeg }, { path: text }, { path: big }, { path: '/tmp/outside.png' }, { path: 42 }] } },
    { result: { images: files.map(file => ({ path: file })) } },
    { result: { images: 'not-a-list' } }, { status: 'failed' },
  ] };
  assert.equal(imagePaths(value).length, 11);
  const inline = await inlineImages(config, value);
  assert.equal(inline.images.length, 6);
  assert.equal(inline.images[0].mimeType, 'image/jpeg'); assert.ok(inline.images.slice(1).every(image => image.mimeType === 'image/png'));
  const reasons = Object.fromEntries(inline.skipped.map(item => [path.basename(item.path), item.reason]));
  assert.match(reasons['notes.png'], /CAPTURE_RESULT_INVALID/); assert.match(reasons['big.png'], /CAPTURE_TOO_LARGE/);
  assert.match(reasons['outside.png'], /PATH_DENIED/); assert.match(reasons['view-5.png'], /limit of 6/); assert.match(reasons['view-6.png'], /limit of 6/);
  assert.deepEqual(await inlineImages(config, { status: 'failed' }), { images: [], attached: [], skipped: [] });
  const budget = await inlineImages(config, { results: [{ result: { images: files.slice(0, 3).map(file => ({ path: file })) } }] }, { count: 6, bytes: 1024, totalBytes: png.length * 2 });
  assert.equal(budget.images.length, 2); assert.match(budget.skipped[0].reason, /total inline budget/);
});

test('capture output must be an artifacts/ path', async () => {
  const config = loadConfig();
  await assert.rejects(captureImageResult(config, { path: path.join(config.workspace, 'docs', 'capture.png') }, async () => assert.fail('helper must not run')), { code: 'PATH_DENIED' });
});
