import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, mkdir, readdir, rm, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { Client } from '@modelcontextprotocol/client';
import { StdioClientTransport } from '@modelcontextprotocol/client/stdio';
import { loadConfig } from '../dist/config.js';
import { Catalog } from '../dist/catalog.js';
import { Bridge, atomicJSON } from '../dist/bridge.js';
import { Broker } from '../dist/broker.js';
import { advertiseSchema, injectConstants } from '../dist/schema.js';

const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/fkcAAAAASUVORK5CYII=', 'base64');

// Every advertised node a client may show to a model needs an explicit type, and no
// keyword that clients are known to drop may carry required information.
function audit(schema, where, problems) {
  if (!schema || typeof schema !== 'object') { problems.push(`${where}: not an object`); return; }
  if (Object.keys(schema).length === 0) problems.push(`${where}: empty schema {}`);
  if (schema.type === undefined) problems.push(`${where}: missing type`);
  for (const key of ['const', 'if', 'then', 'else']) if (key in schema) problems.push(`${where}: uses ${key}`);
  if (Array.isArray(schema.enum) && schema.enum.length && !(/Allowed|Fixed value/.test(String(schema.description ?? '')) && schema.enum.every(value => String(schema.description).includes(String(value))))) problems.push(`${where}: enum values not described`);
  if (schema.pattern && !String(schema.description ?? '').match(/regular expression|letters, digits/)) problems.push(`${where}: pattern not described`);
  for (const [key, value] of Object.entries(schema.properties ?? {})) audit(value, `${where}.${key}`, problems);
  if (schema.items && typeof schema.items === 'object') audit(schema.items, `${where}[]`, problems);
  for (const key of ['anyOf', 'oneOf', 'allOf']) for (const [index, branch] of (schema[key] ?? []).entries()) audit(branch, `${where}.${key}[${index}]`, problems);
}

test('advertised schemas turn const into typed enums, describe constraints and relax fixed fields', async () => {
  const config = loadConfig(); const catalog = await Catalog.load(config);
  const problems = [];
  for (const spec of catalog.commands) audit(advertiseSchema(spec.input_schema, { keepRequired: ['kind'] }), spec.kind, problems);
  assert.deepEqual(problems, []);
  const create = advertiseSchema(catalog.byKind.get('pattern.create').input_schema, { keepRequired: ['kind'] });
  assert.deepEqual(create.properties.kind.enum, ['pattern.create']); assert.ok(create.required.includes('kind'));
  for (const [key, value] of [['units', 'mm'], ['space', 'pattern_2d']]) {
    assert.equal(create.properties[key].type, 'string'); assert.deepEqual(create.properties[key].enum, [value]);
    assert.equal(create.properties[key].default, value); assert.ok(!create.required.includes(key));
  }
  assert.equal(create.properties.outline.items.properties.kind.type, 'string');
  const query = advertiseSchema(catalog.byKind.get('objects.query').input_schema);
  assert.equal(query.properties.object_type.type, 'string'); assert.match(query.properties.object_type.description, /patterns/);
  const exported = advertiseSchema(catalog.byKind.get('export.obj').input_schema);
  assert.equal(exported.properties.weld.type, 'string'); assert.equal(exported.allOf, undefined);
  assert.match(exported.properties.texture_bake.description, /Rule: if texture_bake is true, then unified_uv must be true/);
  assert.match(exported.properties.texture_size.description, /Rule: if texture_size is given, then texture_bake must be true/);
  // Synthetic: a required const in a nested array item is relaxed too and filled back in.
  const strict = { type: 'object', additionalProperties: false, required: ['kind', 'units', 'items'], properties: {
    kind: { const: 'demo' }, units: { const: 'mm' }, items: { type: 'array', items: { type: 'object', required: ['x', 'kind'], properties: { x: { type: 'number' }, kind: { const: 'corner' } } } },
  } };
  const advertised = advertiseSchema(strict, { keepRequired: ['kind'] });
  assert.deepEqual(advertised.required, ['kind', 'items']); assert.deepEqual(advertised.properties.items.items.required, ['x']);
  assert.deepEqual(advertised.properties.items.items.properties.kind, { type: 'string', enum: ['corner'], default: 'corner', description: 'Fixed value "corner". Optional: the server fills in this fixed value when omitted.' });
  assert.deepEqual(injectConstants(strict, { kind: 'demo', items: [{ x: 1 }, { x: 2, kind: 'corner' }] }), { kind: 'demo', units: 'mm', items: [{ x: 1, kind: 'corner' }, { x: 2, kind: 'corner' }] });
  assert.deepEqual(injectConstants({ anyOf: [strict] }, { kind: 'other' }), { kind: 'other' });
  const filled = injectConstants(catalog.byKind.get('pattern.create').input_schema, { kind: 'pattern.create', name: 'Panel', outline: [{ x: 0, y: 0 }, { x: 100, y: 0 }, { x: 100, y: 100 }] });
  assert.equal(filled.units, 'mm'); assert.equal(filled.space, 'pattern_2d');
  assert.deepEqual(catalog.validate(filled), filled);
});

async function brokerFixture(t, onEnvelope) {
  const config = loadConfig(); config.runtimeDir = await mkdtemp(path.join(config.workspace, 'rschema-')); config.socketPath = path.join(config.runtimeDir, 'broker.sock'); config.persistentAutostart = false;
  const broker = new Broker(config, await Catalog.load(config), new Bridge(config, async envelope => {
    const result = (await onEnvelope?.(envelope)) ?? { host: 'mock-only' };
    await atomicJSON(path.join(config.runtimeDir, 'outbox', `${envelope.operation_id}.json`), { schema_version: '1', operation_id: envelope.operation_id, arguments_hash: envelope.arguments_hash, status: 'succeeded', result, after: { document_id: 'doc-test', observation_id: 'obs-next' }, verification: { level: 'observed', checks: ['mock'] } });
  }));
  t.after(async () => { await broker.close(); await rm(config.runtimeDir, { recursive: true, force: true }); }); await broker.listen();
  return config;
}
async function connect(t, config) {
  const client = new Client({ name: 'marvelous-schema-test', version: '1.0.0' }, { capabilities: {} });
  const transport = new StdioClientTransport({ command: process.execPath, args: [path.join(config.workspace, 'dist/server.js')], cwd: config.workspace, env: { MD_RUNTIME_DIR: config.runtimeDir, PATH: process.env.PATH ?? '' }, stderr: 'pipe' });
  await client.connect(transport); t.after(() => client.close());
  return client;
}

test('MCP handshake and tools/list never wait for or start the broker (lazy connect)', async t => {
  const config = loadConfig(); config.runtimeDir = await mkdtemp(path.join(config.workspace, 'rschema-'));
  t.after(() => rm(config.runtimeDir, { recursive: true, force: true }));
  const started = Date.now();
  const client = await connect(t, config);
  const tools = await client.listTools();
  assert.ok(Date.now() - started < 8000);
  assert.ok(tools.tools.some(tool => tool.name === 'md_job_resolve'));
  assert.deepEqual((await readdir(config.runtimeDir)).filter(name => name.startsWith('broker')), []);
});

test('tools/list advertises typed, described schemas; the server injects fixed values and inlines images', async t => {
  const seen = [];
  const config = await brokerFixture(t, async envelope => {
    seen.push(envelope.command);
    if (envelope.operation_id === 'images-state') return { images: [...images.map(file => ({ path: file, view: 'front' })), { path: path.join(config.workspace, 'docs', 'outside.png') }, { path: path.join(imageDir, 'missing.png') }] };
    return undefined;
  });
  await mkdir(path.join(config.workspace, 'artifacts'), { recursive: true });
  const imageDir = await mkdtemp(path.join(config.workspace, 'artifacts', 'schema-images-'));
  t.after(() => rm(imageDir, { recursive: true, force: true }));
  const images = [path.join(imageDir, 'front.png'), path.join(imageDir, 'back.png')];
  for (const file of images) await writeFile(file, png);
  const client = await connect(t, config);
  const { tools } = await client.listTools();
  const problems = [];
  for (const tool of tools) audit(tool.inputSchema, tool.name, problems);
  assert.deepEqual(problems, []);
  const byName = Object.fromEntries(tools.map(tool => [tool.name, tool]));
  const create = byName.md_pattern_create.inputSchema;
  assert.deepEqual(create.properties.units.enum, ['mm']); assert.deepEqual(create.properties.space.enum, ['pattern_2d']);
  assert.ok(!create.required.includes('units') && !create.required.includes('space'));
  assert.ok(create.required.includes('expected_observation'));
  assert.match(create.properties.operation_id.description, /regular expression/);
  assert.equal(byName.md_objects_query.inputSchema.properties.object_type.type, 'string');
  assert.ok(byName.md_objects_query.inputSchema.properties.object_type.enum.includes('patterns'));
  assert.equal(byName.md_export_obj.inputSchema.properties.weld.type, 'string');
  const command = byName.md_command_apply.inputSchema.properties.command;
  assert.equal(command.type, 'object'); assert.ok(command.properties.kind.enum.includes('pattern.create'));
  assert.equal(command.anyOf, undefined); assert.deepEqual(command.required, ['kind']);
  // Every catalog command (bridge/ext extensions included) is its own tool, so the budget scales with
  // the tool count: compact on average and no single oversized tool.
  assert.ok(JSON.stringify(tools).length < 3000 * tools.length, 'tool list must stay compact');
  for (const tool of tools) assert.ok(JSON.stringify(tool).length < 10000, `${tool.name} must stay compact`);
  assert.equal(byName.md_job_resolve.inputSchema.properties.resolution.type, 'string');
  assert.deepEqual(byName.md_job_resolve.inputSchema.properties.resolution.enum, ['no_effect', 'applied', 'abandoned']);
  assert.match(byName.md_job_resolve.description, /md_state_get/);
  assert.equal(byName.md_bridge_status.annotations.readOnlyHint, true);
  assert.ok(byName.md_bridge_stop);
  // Annotations: deleting/replacing tools are destructive, reads read-only, every tool annotated.
  for (const tool of tools) assert.ok(tool.annotations, `${tool.name} has annotations`);
  for (const name of ['md_pattern_delete', 'md_sewing_remove', 'md_document_open', 'md_project_manage', 'md_command_apply', 'md_batch_apply', 'md_job_start', 'md_recipe_start']) assert.equal(byName[name].annotations.destructiveHint, true, name);
  for (const name of ['md_pattern_set', 'md_fabric_assign', 'md_job_cancel']) assert.equal(byName[name].annotations.destructiveHint, false, name);
  assert.equal(byName.md_state_get.annotations.readOnlyHint, true); assert.equal(byName.md_state_get.annotations.idempotentHint, true);
  assert.equal(byName.md_view_display.annotations.readOnlyHint, false);
  // Options whose MD bindings are no-ops in this build are not offered.
  assert.ok(!byName.md_pattern_edit.inputSchema.properties.action.enum.includes('cut'));
  assert.ok(!byName.md_pattern_edit.inputSchema.properties.action.description.includes('trace_baseline'));
  assert.ok(byName.md_pattern_edit.inputSchema.properties.action.enum.includes('delete_line'));
  assert.match(byName.md_pattern_edit.description, /Not available in MD .*action cut/);
  assert.equal(byName.md_pattern_edge_set.inputSchema.properties.shirring, undefined);
  assert.ok(byName.md_pattern_edge_set.inputSchema.properties.elastic);
  // The kind list is not repeated in the command description.
  assert.ok(!byName.md_command_apply.inputSchema.properties.command.description.includes('pattern.create'));

  const outline = [{ x: 0, y: 0 }, { x: 100, y: 0 }, { x: 100, y: 100 }];
  const created = await client.callTool({ name: 'md_pattern_create', arguments: { operation_id: 'schema-create', document_id: 'doc-test', expected_observation: 'obs-test', name: 'Panel', outline } });
  assert.equal(created.isError, undefined, JSON.stringify(created.content));
  assert.deepEqual(seen.at(-1), { kind: 'pattern.create', name: 'Panel', outline, units: 'mm', space: 'pattern_2d' });
  const applied = await client.callTool({ name: 'md_command_apply', arguments: { operation_id: 'schema-apply', document_id: 'doc-test', expected_observation: 'obs-next', command: { kind: 'pattern.create', name: 'Panel 2', outline } } });
  assert.equal(applied.isError, undefined, JSON.stringify(applied.content));
  assert.equal(seen.at(-1).units, 'mm');
  const batch = await client.callTool({ name: 'md_batch_apply', arguments: { operation_id: 'schema-batch', document_id: 'doc-test', expected_observation: 'obs-next', commands: [{ kind: 'pattern.create', name: 'Panel 3', outline }, { kind: 'state.get' }] } });
  assert.equal(batch.isError, undefined, JSON.stringify(batch.content));
  assert.equal(seen.at(-2).space, 'pattern_2d');

  const notUnknown = await client.callTool({ name: 'md_job_resolve', arguments: { operation_id: 'schema-create', resolution: 'applied', note: 'wiring check' } });
  assert.equal(notUnknown.isError, true); assert.match(notUnknown.content[0].text, /JOB_NOT_UNKNOWN/);
  const badResolution = await client.callTool({ name: 'md_job_resolve', arguments: { operation_id: 'schema-create', resolution: 'maybe' } });
  assert.equal(badResolution.isError, true);
  const bridgeStatus = await client.callTool({ name: 'md_bridge_status', arguments: {} });
  assert.equal(bridgeStatus.isError, undefined); assert.equal(bridgeStatus.structuredContent.writer_blocked, false);
  assert.equal(bridgeStatus.structuredContent.persistent_bridge.available, false);
  const state = await client.callTool({ name: 'md_state_get', arguments: { operation_id: 'images-state' } });
  assert.equal(state.isError, undefined);
  assert.equal(state.content[0].type, 'text'); assert.equal(JSON.parse(state.content[0].text).status, 'succeeded');
  // Full before/after states are summarized to guards + inventory (full state via md_state_get).
  const after = JSON.parse(state.content[0].text).results[0].after;
  assert.equal(after.observation_id, 'obs-next'); assert.equal(after.document_id, 'doc-test'); assert.equal(after.summarized, 'full state: md_state_get');
  const pictures = state.content.filter(item => item.type === 'image');
  assert.equal(pictures.length, 2); assert.ok(pictures.every(item => item.mimeType === 'image/png'));
  assert.deepEqual(Buffer.from(pictures[0].data, 'base64'), png);
  const note = state.content.find(item => item.type === 'text' && item.text.startsWith('Inline images:'));
  assert.match(note.text, /outside\.png \(PATH_DENIED/); assert.match(note.text, /missing\.png \(IMAGE_MISSING/);
  // Claude Code passes only structuredContent to the model: the note must be there too.
  assert.equal(state.structuredContent.inline_images.attached, 2);
  assert.deepEqual(state.structuredContent.inline_images.skipped.map(item => item.reason.split(':')[0]).sort(), ['IMAGE_MISSING', 'PATH_DENIED']);

  // md_capabilities_query is compact by default (it was ~400 KB) and complete on request.
  const capabilities = await client.callTool({ name: 'md_capabilities_query', arguments: {} });
  assert.equal(capabilities.isError, undefined);
  assert.ok(capabilities.content[0].text.length < 48 * 1024, `default capabilities query is ${capabilities.content[0].text.length} bytes`);
  const first = capabilities.structuredContent.entries[0];
  assert.equal(first.input_schema, undefined); assert.equal(first.verification_evidence, undefined);
  assert.ok(first.tool.startsWith('md_')); assert.equal(typeof first.live_evidence.count, 'number');
  const detailed = await client.callTool({ name: 'md_capabilities_query', arguments: { query: 'md_pattern_create', detail: true, limit: 1 } });
  assert.equal(detailed.structuredContent.entries[0].kind, 'pattern.create'); assert.ok(detailed.structuredContent.entries[0].input_schema);
  const edit = await client.callTool({ name: 'md_capabilities_query', arguments: { query: 'pattern.edit', limit: 5 } });
  assert.deepEqual(edit.structuredContent.entries.find(entry => entry.kind === 'pattern.edit').unavailable_options.actions, ['cut', 'merge', 'trace_baseline']);
  const resource = await client.readResource({ uri: 'marvelous://capabilities' });
  assert.ok(resource.contents[0].text.length < 16 * 1024, 'capabilities resource is a summary');
  assert.equal(JSON.parse(resource.contents[0].text).query_tool, 'md_capabilities_query');
});
