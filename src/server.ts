import { McpServer, fromJsonSchema, type CallToolResult, type RegisteredTool, type ServerContext } from '@modelcontextprotocol/server';
import { serveStdio, StdioServerTransport } from '@modelcontextprotocol/server/stdio';
import { z } from 'zod/v4';
import { readFile, mkdir, unlink, readdir, stat } from 'node:fs/promises';
import { watchFile } from 'node:fs';
import { execFile } from 'node:child_process';
import path from 'node:path';
import { randomUUID } from 'node:crypto';
import { loadConfig, errorData, MdError } from './config.js';
import { compactResult } from './compact.js';
import { targetImportCheck } from './target.js';
import { RecipeRunner, RECIPE_LIMIT } from './recipe.js';
import { Catalog, type CommandSpec } from './catalog.js';
import { BrokerClient } from './client.js';
import { atomicJSON, confinePath } from './bridge.js';
import { captureImageResult, inlineImageFiles, inlineImages } from './media.js';
import { GARMENTS, fitMap, fitMapImages, patternBlock } from './garment.js';
import { advertiseSchema, injectConstants } from './schema.js';

const config = loadConfig();
const aaaWorkflow = await readFile(path.join(config.workspace, 'docs/workflows/aaa-garment-workflow.md'), 'utf8').catch(() => '');
let catalog = await Catalog.load(config);
const client = new BrokerClient(config);
const operationIdText = 'Operation ID: letters, digits and hyphens, starting with a letter or digit, at most 96 characters.';
const metadataProperties = {
  // Kept short on purpose: these four repeat on every tool (~60 KB of the tool list); the semantics are in
  // the server instructions. The guard lengths are enforced by the broker, not advertised.
  operation_id: { type: 'string', pattern: '^[A-Za-z0-9][A-Za-z0-9-]{0,95}$', description: 'Idempotency key: reuse only to retry this exact call.' },
  document_id: { type: 'string', description: 'From the latest md_state_get.' },
  expected_observation: { type: 'string', description: 'observation_id from the latest md_state_get.' },
  timeout_ms: { type: 'integer', minimum: 1000, maximum: 120000, description: 'Host timeout per step (ms).' },
};
// Advertised (LLM-friendly) and strict (authoritative) schemas are kept separately.
// Catalog-derived state; adoptCatalog() refills it when bridge/commands.json changes while the server runs.
// The map is refilled in place because the recipe runner holds it.
const specByKind = new Map<string, CommandSpec>();
// Commands whose essential MD bindings are no-ops in this build are not advertised (see config/host.json).
const unavailable = config.unavailableCommands ?? {};
let commandKinds: string[] = [];
let commandInputSchema: Record<string, unknown> = {};
let batchInputSchema: Record<string, unknown> = {};
function commandSchemaFor(kinds: string[]) {
  return {
    type: 'object',
    description: 'One allowlisted command object: kind plus exactly the arguments of the dedicated tool md_<kind with dots replaced by underscores> (without operation_id/document_id/expected_observation/timeout_ms). The broker validates them strictly against the catalog.',
    // Compact on purpose: repeating all command schemas here (and in the batch/job tools)
    // tripled the tool list to ~330 KB; the per-command tools already advertise them. The kinds
    // appear in the enum and once in words (clients that drop enum details), not a third time above.
    properties: { kind: advertiseSchema({ type: 'string', enum: kinds, description: 'Command kind.' }) }, required: ['kind'],
    additionalProperties: true,
  };
}
// Tool annotations (MCP: destructiveHint defaults to true for non-read-only tools). Commands that delete
// objects, replace the scene or discard state are destructive; the rest only add or set values.
const DESTRUCTIVE_KINDS = new Set(['document.open', 'checkpoint.restore', 'pattern.delete', 'sewing.remove', 'graphic.remove', 'arrangement.reset',
  'uv.reset_2d', 'project.manage', 'library.manage', 'fabric.manage', 'avatar.manage', 'pattern.json.import', 'pattern.json.edit', 'pattern.edit', 'import.mesh', 'avatar.import',
  // Pattern-JSON round trips replace the scene (drape reset, write-only flags lost); the others replace or remove objects.
  'pattern.dart', 'pattern.pleats', 'internal_line.fold', 'fabric.physics', 'pattern.files', 'arrangement.tools', 'button.pairs']);
// Not scene mutations (no guards needed), but they change what MD shows.
const UI_CHANGING_KINDS = new Set(['view.display']);
// Actions/properties whose bindings are no-ops in this MD build (config/host.json) are not advertised;
// the broker refuses them with HOST_API_UNAVAILABLE.
function availableSchema(spec: { kind: string; description: string; input_schema: Record<string, unknown> }) {
  const option = config.unavailableOptions?.[spec.kind];
  if (!option) return { description: spec.description, properties: { ...(spec.input_schema.properties as Record<string, unknown>) } };
  const properties = { ...(spec.input_schema.properties as Record<string, Record<string, unknown>>) };
  for (const key of option.properties ?? []) delete properties[key];
  const action = properties.action;
  if (option.actions?.length && action && Array.isArray(action.enum)) {
    const values = (action.enum as unknown[]).filter(value => !option.actions!.includes(String(value)));
    properties.action = { ...action, enum: values, ...(typeof action.description === 'string' && /^Allowed: /.test(action.description) ? { description: `Allowed: ${values.join(', ')}.` } : {}) };
  }
  const hidden = [...(option.actions ?? []).map(name => `action ${name}`), ...(option.properties ?? [])].join(', ');
  return { description: `${spec.description} Not available in MD ${config.host.major}.${config.host.minor}.${config.host.patch}: ${hidden} (${option.reason})`, properties };
}
const advertisedMetadata = advertiseSchema({ type: 'object', properties: metadataProperties }).properties as Record<string, unknown>;
function adoptCatalog(next: Catalog) {
  catalog = next;
  specByKind.clear();
  for (const command of next.commands) specByKind.set(command.kind, command);
  commandKinds = next.commands.map(command => command.kind).filter(kind => !unavailable[kind]);
  const commandSchema = commandSchemaFor(commandKinds);
  commandInputSchema = { type: 'object', properties: { ...advertisedMetadata, command: commandSchema }, required: ['command'], additionalProperties: false };
  batchInputSchema = { type: 'object', properties: { ...advertisedMetadata, commands: { type: 'array', items: commandSchema, minItems: 1, maxItems: 16, description: 'Ordered command objects. List of 1 to 16 items.' } }, required: ['commands'], additionalProperties: false };
}
adoptCatalog(catalog);
const operationId = z.string().regex(/^[A-Za-z0-9][A-Za-z0-9-]{0,95}$/).describe(operationIdText);
const idInput = llm(z.object({ operation_id: operationId }).strict());
// zod validation (with defaults) stays authoritative; only the advertised JSON Schema is
// normalized for clients that drop pattern/length/enum details.
function llm<T extends z.ZodType>(schema: T): T {
  const advertised = advertiseSchema(z.toJSONSchema(schema, { io: 'input', target: 'draft-2020-12' }) as Record<string, unknown>);
  const standard = schema['~standard'];
  return { '~standard': { version: 1, vendor: 'mcp', validate: (value: unknown) => standard.validate(value), jsonSchema: { input: () => advertised, output: () => advertised } } } as unknown as T;
}
const prepareCommand = (command: unknown) => {
  const kind = command && typeof command === 'object' ? (command as { kind?: unknown }).kind : undefined;
  const spec = typeof kind === 'string' ? specByKind.get(kind) : undefined;
  return spec ? injectConstants(spec.input_schema, command) : command;
};
const prepareBatch = (input: Record<string, unknown>) => Array.isArray(input.commands) ? { ...input, commands: input.commands.map(prepareCommand) } : input;

function result(value: unknown): CallToolResult {
  const data = value as { status?: string; passed?: boolean; error?: unknown; results?: unknown[] };
  // A resolved job keeps the error of its former unknown outcome for the record only.
  const failed = (data?.error && data?.status !== 'resolved') || ['failed', 'partial', 'unknown'].includes(data?.status ?? '') || data?.passed === false;
  const compact = compactResult(value);
  return { content: [{ type: 'text', text: JSON.stringify(compact) }], structuredContent: compact as Record<string, unknown>, ...(failed ? { isError: true } : {}) };
}
// Claude Code hands only structuredContent to the model when a result has one (extra text blocks are
// dropped), so every note is also added there; the text block mirrors it for clients that read text.
function addNote(output: CallToolResult, key: 'notice' | 'inline_images', value: unknown, text: string) {
  output.content.push({ type: 'text', text });
  if (output.structuredContent && typeof output.structuredContent === 'object') (output.structuredContent as Record<string, unknown>)[key] = value;
}
function failure(error: unknown): CallToolResult {
  return { content: [{ type: 'text' as const, text: JSON.stringify({ error: errorData(error) }) }], isError: true };
}
// An adapter update rewrites bridge/commands.json. The server reloads it, re-registers the command tools and
// sends notifications/tools/list_changed (see refreshCatalog); results carry a notice once after a reload and
// on every call while the file on disk cannot be loaded.
const catalogFile = path.join(config.workspace, 'bridge/commands.json');
const stampOf = (file: string) => stat(file).then(info => `${info.mtimeMs}:${info.size}`, () => '');
let loadedStamp = await stampOf(catalogFile);
let reloadNotice: string | undefined; let reloadFailure: string | undefined;
let checkedAt = 0;
async function withNotice(output: CallToolResult) {
  if (Date.now() - checkedAt >= 5000) { checkedAt = Date.now(); await refreshCatalog().catch(() => {}); }
  const notice = reloadFailure ?? reloadNotice;
  if (!reloadFailure) reloadNotice = undefined;
  if (notice) addNote(output, 'notice', notice, notice);
  return output;
}
async function caught(action: () => Promise<unknown>) {
  try { return await withNotice(result(await action())); }
  catch (error) { return withNotice(failure(error)); }
}
// Command/batch results: PNG/JPEG files listed in results[*].result.images[*].path (inside
// artifacts/ only) follow the JSON text as MCP image content. Images never fail the call.
async function caughtWithImages(action: () => Promise<unknown>) {
  let value: unknown;
  try { value = await action(); }
  catch (error) { return withNotice(failure(error)); }
  const output = await withNotice(result(value));
  const inline = await inlineImages(config, value).catch(error => ({ images: [], attached: [], skipped: [{ path: '*', reason: errorData(error).message }] }));
  if (inline.skipped.length) addNote(output, 'inline_images', { attached: inline.attached.length, skipped: inline.skipped }, `Inline images: attached ${inline.attached.length}; skipped ${inline.skipped.map(item => `${item.path} (${item.reason})`).join('; ')}`);
  output.content.push(...inline.images);
  return output;
}
const toolNames: Record<string, string> = {
  'sys.info': 'md_system_info', 'state.get': 'md_state_get', 'objects.query': 'md_objects_query',
  'pattern.create': 'md_pattern_create', 'pattern.get': 'md_pattern_get', 'pattern.set': 'md_pattern_set',
  'sewing.create': 'md_sewing_create', 'fabric.get': 'md_fabric_get', 'fabric.add': 'md_fabric_add',
  'fabric.assign': 'md_fabric_assign', 'fabric.set': 'md_fabric_set', 'simulation.step': 'md_simulation_step',
  'document.save': 'md_document_save', 'document.open': 'md_document_open',
  'checkpoint.create': 'md_checkpoint_create', 'checkpoint.restore': 'md_checkpoint_restore', 'export.obj': 'md_export_obj',
};

async function qualityCheck(input: { path: string; profile?: Record<string, unknown> }) {
  const file = await confinePath(input.path, config);
  if (!['.obj', '.zprj'].includes(path.extname(file).toLowerCase())) throw new MdError('INVALID_PATH', 'QA supports OBJ and ZPRJ files');
  await mkdir(config.runtimeDir, { recursive: true, mode: 0o700 });
  const profileFile = path.join(config.runtimeDir, `qa-${randomUUID()}.json`);
  if (input.profile) await atomicJSON(profileFile, input.profile);
  try {
    return await new Promise<unknown>((resolve, reject) => {
      execFile(config.pythonPath, [path.join(config.workspace, 'qa/quality.py'), file, ...(input.profile ? ['--profile', profileFile] : [])], { timeout: 30000, maxBuffer: 4 * 1024 * 1024 }, (error, stdout, stderr) => {
        if (error && Number((error as NodeJS.ErrnoException).code) !== 1) {
          // Exit 1 is a well-formed failing QA report, not a broken adapter.
          if (!stdout) { reject(new MdError('QA_FAILED', stderr || error.message)); return; }
        }
        try { resolve(JSON.parse(stdout)); } catch { reject(new MdError('QA_PROTOCOL_ERROR', stderr || 'QA produced no JSON report')); }
      });
    });
  } finally { if (input.profile) await unlink(profileFile).catch(() => {}); }
}

async function contractQuery(input: { query?: string; group?: string; family?: string; function_id?: string; command?: string; record_id?: string; unverified?: string; offset: number; limit: number }) {
  const args = [path.join(config.workspace, 'capabilities/contracts_query.py'), input.query ?? '', '--offset', String(input.offset), '--limit', String(input.limit)];
  for (const [key, flag] of [['group', '--group'], ['family', '--family'], ['function_id', '--function'], ['command', '--command'], ['record_id', '--id'], ['unverified', '--unverified']] as const) {
    if (input[key] !== undefined) args.push(flag, input[key]!);
  }
  return new Promise<unknown>((resolve, reject) => {
    execFile(config.pythonPath, args, { timeout: 15000, maxBuffer: 4 * 1024 * 1024 }, (error, stdout, stderr) => {
      if (error) { reject(new MdError('CONTRACT_INVENTORY_UNAVAILABLE', stderr.slice(0, 1500) || error.message)); return; }
      try { resolve(JSON.parse(stdout)); } catch { reject(new MdError('CONTRACT_PROTOCOL_ERROR', 'Atomic inventory did not return JSON')); }
    });
  });
}

async function artifactFiles() {
  const base = path.join(config.workspace, 'artifacts');
  await mkdir(base, { recursive: true });
  const files: string[] = [];
  let visited = 0;
  // An entry that disappears while listing (an export or a cleanup running at the same time) is skipped;
  // every other failure still fails the listing.
  const vanished = (error: unknown) => (error as NodeJS.ErrnoException).code === 'ENOENT';
  async function walk(dir: string) {
    if (++visited > 1000) throw new MdError('ARTIFACT_LIMIT', 'Artifact listing exceeds 1000 directories');
    let entries;
    try { entries = await readdir(dir, { withFileTypes: true }); }
    catch (error) { if (vanished(error)) return; throw error; }
    for (const entry of entries) {
      // Listings never follow links; direct artifact access has its own path policy.
      if (entry.isSymbolicLink()) continue;
      const file = path.join(dir, entry.name);
      try {
        if (entry.isDirectory()) await walk(await confinePath(file, config));
        else if (entry.isFile()) files.push(await confinePath(file, config));
      } catch (error) { if (!vanished(error)) throw error; }
      if (files.length > 10000) throw new MdError('ARTIFACT_LIMIT', 'Artifact listing exceeds 10000 files');
    }
  }
  await walk(await confinePath(base, config));
  return files.sort();
}

const recipes = new RecipeRunner(config.runtimeDir, specByKind as never, (method, params) => client.request(method, params) as Promise<unknown>,
  (spec, command) => injectConstants(spec.input_schema, command));
function recipeInput() {
  const recipeStep = z.object({
    id: z.string().regex(/^[A-Za-z0-9][A-Za-z0-9-]{0,63}$/).optional().describe('Step id, unique within the recipe; referenced by ${STEP:<id>.<path>}.'),
    kind: z.enum(commandKinds as [string, ...string[]]).describe('Allowlisted command kind (same arguments as md_<kind>).'),
    args: z.record(z.string(), z.unknown()).optional().describe('Command arguments without operation_id/document_id/expected_observation. Whole-string placeholders: ${UUID:n} = current native uuid of pattern n; ${STEP:<id>.<dot.path>} = value from an earlier step result.'),
    continue_on_error: z.boolean().optional().describe('Keep going when this step fails (default stop).'),
  }).strict();
  return llm(z.object({ name: z.string().max(128).optional(), steps: z.array(recipeStep).min(1).max(RECIPE_LIMIT) }).strict());
}

// Blocking command calls carry a random progress key: while the broker runs the job, a client that sent a
// progressToken gets notifications/progress (batch steps; native simulation steps of md_simulation_run/step),
// and a client cancel (notifications/cancelled) cancels the job like md_job_cancel.
const PROGRESS_POLL_MS = 1000; const PROGRESS_FIRST_POLL_MS = 300;
type Progress = { known: boolean; status?: string; steps_total?: number; steps_done?: number; active_kind?: string; native?: { completed: number; total: number } };
function progressValue(state: Progress) {
  if (!state.known || state.status !== 'running' || !state.steps_total) return undefined;
  const { native, steps_total: total, steps_done: done = 0 } = state;
  const what = state.active_kind ?? 'command';
  if (total === 1) return native ? { progress: native.completed, total: native.total, message: `${what}: ${native.completed}/${native.total} simulation steps` } : { progress: 0, message: `${what} running` };
  const fraction = native ? native.completed / native.total : 0;
  return { progress: Math.round((done + fraction) * 1000) / 1000, total, message: `step ${done + 1}/${total} ${what}${native ? ` (${native.completed}/${native.total} simulation steps)` : ''}` };
}
// Last progress value sent per tools/call: a tool may run several commands (md_fit_map, md_pattern_block) and MCP
// requires the value to increase across all notifications of one request.
const lastProgress = new WeakMap<object, number>();
async function applyTracked(ctx: ServerContext | undefined, params: Record<string, unknown>) {
  const key = randomUUID();
  const token = ctx?.mcpReq._meta?.progressToken;
  const signal = ctx?.mcpReq.signal;
  let done = false;
  const poll = async () => {
    try {
      const update = progressValue(await client.request('job.progress', { progress_key: key }) as Progress);
      const last = lastProgress.get(ctx!.mcpReq) ?? -1;
      if (update && update.progress > last && token !== undefined && !done) {
        lastProgress.set(ctx!.mcpReq, update.progress);
        await ctx!.mcpReq.notify({ method: 'notifications/progress', params: { progressToken: token, ...update } });
      }
    } catch { /* progress is best effort; the result decides */ }
  };
  // First look soon (a queued or just started job shows up as "running"), then once per PROGRESS_POLL_MS.
  let timer: NodeJS.Timeout | undefined;
  if (token !== undefined) timer = setTimeout(function tick() { void poll().finally(() => { if (timer) timer = setTimeout(tick, PROGRESS_POLL_MS); }); }, PROGRESS_FIRST_POLL_MS);
  const abort = () => void client.request('job.abort', { progress_key: key }).catch(() => {});
  // A cancel that arrived before this call started (same stdin batch) has already fired: send the abort right away.
  if (signal?.aborted) abort(); else signal?.addEventListener('abort', abort, { once: true });
  try { return await client.request('command.apply', { ...params, progress_key: key }); }
  finally { done = true; clearTimeout(timer); timer = undefined; signal?.removeEventListener('abort', abort); }
}

function commandEntry(command: CommandSpecView, proof: Record<string, unknown>, detail: boolean) {
  const evidence = Array.isArray(proof.verification_evidence) ? proof.verification_evidence as Array<Record<string, unknown>> : [];
  const latest = evidence.at(-1);
  const option = config.unavailableOptions?.[command.kind];
  return {
    kind: command.kind, tool: unavailable[command.kind] ? null : toolNames[command.kind] ?? `md_${command.kind.replaceAll('.', '_')}`,
    description: command.description, mutating: command.mutating, ...(command.extension ? { extension: command.extension } : {}),
    api_symbols: command.api_symbols ?? [], verification: command.verification,
    ...(unavailable[command.kind] ? { host_available: false, host_unavailable_reason: unavailable[command.kind] } : { host_available: true }),
    ...(option ? { unavailable_options: option } : {}),
    implementation_status: proof.implementation_status, verification_status: proof.verification_status,
    execution_verified: proof.execution_verified ?? false, end_to_end_verified: proof.end_to_end_verified ?? false,
    live_evidence: { count: evidence.length, ...(latest ? { latest: { operation_id: latest.operation_id, evidence_file: latest.evidence_file, level: latest.native_verification_level } } : {}) },
    ...(detail ? { input_schema: command.input_schema, verification_evidence: evidence } : {}),
  };
}
type CommandSpecView = { kind: string; description: string; mutating: boolean; input_schema: Record<string, unknown>; api_symbols?: string[]; verification: string; extension?: string };

const commandToolName = (kind: string) => toolNames[kind] ?? `md_${kind.replaceAll('.', '_')}`;
function commandTool(spec: CommandSpec) {
  const { description, properties } = availableSchema(spec); delete properties.kind;
  const required = ((spec.input_schema.required as string[]) ?? []).filter(key => key !== 'kind' && key in properties);
  if (spec.mutating) required.push('document_id', 'expected_observation');
  const { allOf } = spec.input_schema as { allOf?: unknown };
  const schema = advertiseSchema({ type: 'object', additionalProperties: false, properties: { ...properties, ...metadataProperties }, required, ...(allOf ? { allOf } : {}) });
  const readOnly = !spec.mutating && !UI_CHANGING_KINDS.has(spec.kind);
  const definition = {
    description: `${description}${spec.mutating ? ' Requires fresh document_id and expected_observation from md_state_get.' : ''}`,
    annotations: { readOnlyHint: readOnly, destructiveHint: !readOnly && DESTRUCTIVE_KINDS.has(spec.kind), idempotentHint: readOnly, openWorldHint: false },
  };
  return { name: commandToolName(spec.kind), signature: JSON.stringify({ ...definition, schema }), config: { ...definition, inputSchema: fromJsonSchema<Record<string, unknown>>(schema) } };
}
// The handler looks the spec up per call, so a reloaded catalog applies without re-registering it.
function commandHandler(kind: string) {
  return async (input: Record<string, unknown>, ctx?: ServerContext) => caughtWithImages(async () => {
    const spec = specByKind.get(kind);
    if (!spec || unavailable[kind]) throw new MdError('UNSUPPORTED_COMMAND', `Command ${kind} is no longer in the catalog`);
    const { operation_id, document_id, expected_observation, timeout_ms, ...args } = input;
    return applyTracked(ctx, { operation_id, document_id, expected_observation, timeout_ms, commands: [injectConstants(spec.input_schema, { kind, ...args })] });
  });
}
type GenericTool = 'command' | 'batch' | 'job' | 'recipe';
type LiveServer = { server: McpServer; commands: Map<string, { tool: RegisteredTool; signature: string }>; generic: Partial<Record<GenericTool, RegisteredTool>> };
const liveServers = new Set<LiveServer>();
const genericSchemas = () => ({ command: fromJsonSchema<Record<string, unknown>>(commandInputSchema), batch: fromJsonSchema<Record<string, unknown>>(batchInputSchema), job: fromJsonSchema<Record<string, unknown>>(batchInputSchema), recipe: recipeInput() });

// Reload bridge/commands.json when it changes: command tools are added, updated or removed in every live server,
// the generic tools get the new kind lists, and the SDK sends one (debounced) notifications/tools/list_changed.
// A file that cannot be loaded (e.g. half written) keeps the current tools; the next change retries.
let refreshing: Promise<void> | undefined;
function refreshCatalog() {
  refreshing ??= reloadCatalog().finally(() => { refreshing = undefined; });
  return refreshing;
}
async function reloadCatalog() {
  const stamp = await stampOf(catalogFile);
  if (!stamp || stamp === loadedStamp) return;
  let next: Catalog; let tools: Map<string, ReturnType<typeof commandTool>>;
  try {
    next = await Catalog.load(config);
    tools = new Map(next.commands.filter(command => !unavailable[command.kind]).map(command => [command.kind, commandTool(command)]));
  } catch (error) {
    reloadFailure = `Notice: bridge/commands.json changed but cannot be loaded (${errorData(error).message.slice(0, 300)}); the ${catalog.commands.length} commands loaded before stay advertised.`;
    return;
  }
  const before = new Set(specByKind.keys());
  adoptCatalog(next);
  const counts = { added: 0, removed: 0, changed: 0 }; const failed: string[] = [];
  for (const live of liveServers) {
    for (const [kind, entry] of live.commands) if (!tools.has(kind)) { entry.tool.remove(); live.commands.delete(kind); }
    for (const [kind, tool] of tools) {
      const entry = live.commands.get(kind);
      if (!entry) {
        try { live.commands.set(kind, { tool: live.server.registerTool(tool.name, tool.config, commandHandler(kind)), signature: tool.signature }); }
        catch (error) { failed.push(`${tool.name}: ${errorData(error).message}`); }
      } else if (entry.signature !== tool.signature) {
        entry.tool.update({ description: tool.config.description, paramsSchema: tool.config.inputSchema, annotations: tool.config.annotations });
        entry.signature = tool.signature;
      }
    }
    const schemas = genericSchemas();
    for (const name of Object.keys(live.generic) as GenericTool[]) live.generic[name]!.update({ paramsSchema: schemas[name] });
  }
  for (const kind of tools.keys()) if (!before.has(kind)) counts.added++;
  for (const kind of before) if (!tools.has(kind) && !unavailable[kind]) counts.removed++;
  loadedStamp = stamp; reloadFailure = undefined;
  reloadNotice = `Notice: the MD command catalog was reloaded (${next.commands.length} commands, ${counts.added} added, ${counts.removed} removed) and the tool list was refreshed (notifications/tools/list_changed). A client without list_changed support shows new tools only after a restart.${failed.length ? ` Not registered: ${failed.join('; ')}` : ''}`;
}
watchFile(catalogFile, { interval: 1000, persistent: false }, () => void refreshCatalog().catch(() => {}));

function createServer() {
  const server = new McpServer({ name: 'marvelous-designer-local', version: '0.1.0' }, {
    // A catalog reload updates many tools at once; the SDK coalesces their list_changed notifications.
    debouncedNotificationMethods: ['notifications/tools/list_changed'],
    capabilities: { tools: { listChanged: true }, resources: {}, prompts: {} },
    instructions: `Control the open Marvelous Designer ${config.host.major}.${config.host.minor}.${config.host.patch}` + ' through typed local commands. Start with md_system_info, md_state_get and md_capabilities_query. Mutations require the returned document_id and observation_id as expected_observation; every mutation changes the observation, so chain the after.observation_id of a result or read md_state_get again. operation_id: reuse it only to retry exactly the same call; a refusal that never reached MD (BRIDGE_NOT_RUNNING, MD_UI_BLOCKED, MD_NOT_RESPONDING, PERSISTENT_BRIDGE_BUSY) resumes on such a retry. Without an operation_id a mutation gets one derived from its arguments and guards, so an identical re-send returns the first job instead of applying it twice. The broker starts the MD bridge itself when needed (no click in MD); BRIDGE_NOT_RUNNING: retry once or call md_bridge_start, and only if that fails ask the user to start Plugins > Plug-in > Marvelous MCP Bridge once in MD. HOST_API_UNAVAILABLE: this MD build cannot do it; use the named alternative. After timeouts, query md_job_get; unknown blocks mutations (WRITER_BLOCKED_UNKNOWN) and must not be blindly retried: read md_state_get, compare, then md_job_resolve. Save projects, exports and captures under artifacts/ (other write targets are refused); file paths are absolute or relative to the workspace (md_system_info root); lengths are millimetres. Prefer the dedicated md_<command> tools (md_command_apply/md_batch_apply are fallbacks). A modal MD dialog blocks the bridge (MD_UI_BLOCKED): md_ui_inspect, then md_ui_dialog_answer. Garment builds: follow the aaa_garment_workflow prompt. Read native results and run md_quality_check. Feature coverage and studio quality remain separate claims.',
  });
  const live: LiveServer = { server, commands: new Map(), generic: {} };
  // One tool per command for every client (Codex 0.160 loads MCP tools deferred; live: all tools reachable).
  for (const spec of catalog.commands.filter(command => !unavailable[command.kind])) {
    const tool = commandTool(spec);
    live.commands.set(spec.kind, { tool: server.registerTool(tool.name, tool.config, commandHandler(spec.kind)), signature: tool.signature });
  }
  // The generic tools can run any allowlisted command, including deleting ones.
  const anyCommand = { readOnlyHint: false, destructiveHint: true, idempotentHint: false, openWorldHint: false };
  const schemas = genericSchemas();
  live.generic.command = server.registerTool('md_command_apply', { description: 'Fallback: prefer the dedicated md_<command> tool. Execute one strict allowlisted command. Mutations require fresh document and observation guards. No arbitrary code or API names. Sends progress notifications when the call carries a progressToken; cancelling the call cancels the job.', inputSchema: schemas.command, annotations: anyCommand }, async (input, ctx) => caughtWithImages(() => {
    const { command, ...metadata } = input; return applyTracked(ctx, { ...metadata, commands: [prepareCommand(command)] });
  }));
  live.generic.batch = server.registerTool('md_batch_apply', { description: 'Apply up to 16 allowlisted steps in order with one writer; stops on failure. Not a transaction; partial effects are reported. Sends progress notifications when the call carries a progressToken; cancelling the call cancels the remaining steps.', inputSchema: schemas.batch, annotations: anyCommand }, async (input, ctx) => caughtWithImages(() => applyTracked(ctx, prepareBatch(input))));
  live.generic.job = server.registerTool('md_job_start', { description: 'Queue one command batch and return operation ID immediately. md_job_cancel stops a running simulation at its next chunk; other native calls run to completion. Mutations require fresh scene guards.', inputSchema: schemas.job, annotations: anyCommand }, async input => caught(() => client.request('job.start', prepareBatch(input))));
  server.registerTool('md_job_get', { description: 'Read durable job status and reconcile a late host result. unknown is not safe to retry: it blocks mutations until md_job_resolve. Archived (rotated) jobs are still readable.', inputSchema: idInput, annotations: { readOnlyHint: true, openWorldHint: false } }, async input => caughtWithImages(() => client.request('job.get', input)));
  server.registerTool('md_job_cancel', { description: 'Cancel queued work or remaining batch steps. A running md_simulation_run/md_simulation_step stops at its next chunk boundary (status partial, progress reported); other running native calls finish first. Cancel cannot release an unknown job; use md_job_resolve.', inputSchema: idInput, annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true, openWorldHint: false } }, async input => caught(() => client.request('job.cancel', input)));
  server.registerTool('md_job_resolve', {
    description: 'Release the MD writer from a job whose status is unknown (its native effect could not be confirmed). Only unknown jobs can be resolved; the status becomes resolved (terminal) and remaining batch steps are NOT resumed. Before calling: (1) read md_job_get for the job to see which step was uncertain; (2) read fresh state with md_state_get (read-only commands are allowed again shortly after the uncertain call has certainly finished; mutations stay blocked with WRITER_BLOCKED_UNKNOWN); (3) compare that state with the intended effect. Then choose resolution "no_effect" (state proves the step did not happen), "applied" (state proves it happened) or "abandoned" (cannot tell; accept the current scene as the new baseline). Never re-run the operation under a new ID before resolving. Afterwards use the new observation_id from md_state_get for further mutations.',
    inputSchema: llm(z.object({
      operation_id: operationId,
      resolution: z.enum(['no_effect', 'applied', 'abandoned']).describe('Allowed values: "no_effect", "applied", "abandoned".'),
      note: z.string().max(1000).optional().describe('What you compared and why you chose this resolution. Length: at most 1000 characters.'),
    }).strict()),
    annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: false },
  }, async input => caught(() => client.request('job.resolve', input)));
  server.registerTool('md_capabilities_query', { description: 'Search current executable command contracts or the full inventoried API. Implemented and live verified are separate. Command entries are compact (tool name, purpose, API symbols, availability, live-evidence count); detail=true adds the input schema and every evidence record.', inputSchema: llm(z.object({ query: z.string().max(256).optional(), section: z.enum(['commands', 'api_symbols', 'type_entries', 'manual_sources', 'supplemental_sources']).default('commands'), detail: z.boolean().default(false), offset: z.number().int().min(0).default(0), limit: z.number().int().min(1).max(100).default(30) }).strict()), annotations: { readOnlyHint: true, openWorldHint: false } }, async input => caught(async () => {
    const registry = JSON.parse(await readFile(path.join(config.workspace, 'capabilities/registry.json'), 'utf8'));
    const proofByKind = new Map<string, Record<string, unknown>>((registry.commands ?? []).map((entry: Record<string, unknown>) => [entry.kind, entry]));
    // Compact by default: the full evidence lists and input schemas made a default call ~400 KB
    // (twice, as text and structuredContent); the schemas are already in the tool list.
    const entries = input.section === 'commands' ? catalog.commands.map(command => commandEntry(command, proofByKind.get(command.kind) ?? {}, input.detail)) : registry[input.section] ?? [];
    const query = input.query?.toLowerCase();
    const searchable = (entry: Record<string, unknown>) => input.section === 'commands' ? [entry.kind, entry.tool, entry.description, ...(entry.api_symbols as string[] ?? [])].join(' ') : JSON.stringify(entry);
    const matches = entries.filter((entry: Record<string, unknown>) => !query || searchable(entry).toLowerCase().includes(query));
    return { section: input.section, total: matches.length, offset: input.offset, entries: matches.slice(input.offset, input.offset + input.limit), next_offset: input.offset + input.limit < matches.length ? input.offset + input.limit : null, summary: registry.summary, coverage_note: registry.coverage_note };
  }));
  server.registerTool('md_ui_inspect', { description: 'Inspect only the bound Marvelous Designer application through the Swift accessibility helper (windows, open dialogs). Each open dialog lists title, texts, buttons, a fingerprint for md_ui_dialog_answer and per button whether an answer needs confirm (destructive_hint flags likely data loss). Allowed while a job is running or the writer is blocked, e.g. to inspect a blocking modal dialog. Also reports writer and persistent-bridge status.', inputSchema: llm(z.object({}).strict()), annotations: { readOnlyHint: true, openWorldHint: false } }, async () => caught(() => client.request('ui.inspect')));
  server.registerTool('md_ui_dialog_answer', { description: 'Answer the open Marvelous Designer dialog that a fresh md_ui_inspect listed. Pass its fingerprint: a dialog that closed or changed since is refused (DIALOG_CHANGED), nothing is pressed. action "escape" (default: presses the dialog\'s Cancel, else sends Escape) or "button" with the exact title. Only Cancel and the sole OK/Close of a notice are answered without confirm=true; every other answer needs it, because MD does not mark irreversible answers (Don\'t Save, Delete, Overwrite, Replace, Discard, Yes/No on such questions; Escape on a Yes/No question means No). md_ui_inspect shows needs_confirm and destructive_hint for escape and each button. Only the bound MD app; dialogs with password fields are never answered. Allowed while a job runs or the writer is blocked. Every attempt is journaled (runtime/ui-dialog-journal.jsonl); the result says whether the dialog closed and reports writer and bridge state.', inputSchema: llm(z.object({
    fingerprint: z.string().regex(/^[a-f0-9]{64}$/).describe('fingerprint of the dialog from the latest md_ui_inspect (64 hex characters).'),
    action: z.enum(['escape', 'button']).default('escape').describe('Allowed values: "escape" (close like Cancel/Escape), "button" (press the button named in button).'),
    button: z.string().min(1).max(200).optional().describe('Exact button title from md_ui_inspect; only with action "button". Length: 1 to 200 characters.'),
    confirm: z.boolean().default(false).describe('Required true for every answer except Cancel and the sole OK/Close of a notice (see needs_confirm in md_ui_inspect).'),
  }).strict()), annotations: { readOnlyHint: false, destructiveHint: true, idempotentHint: false, openWorldHint: false } }, async input => caught(() => client.request('ui.dialog.answer', input)));
  server.registerTool('md_bridge_status', { description: 'Read-only: writer state (blocked_by an unknown job, reads_allowed, queue_length) and the MD bridge heartbeat (state serving/busy/paused/stopped, heartbeat_age_s, served, pid; paused = a menu, modal dialog or window drag is open in MD). Does not touch MD.', inputSchema: llm(z.object({}).strict()), annotations: { readOnlyHint: true, openWorldHint: false } }, async () => caught(() => client.request('bridge.status')));
  server.registerTool('md_bridge_stop', { description: 'Ask the MD bridge to stop at its next idle tick. Non-destructive: the scene is untouched. While stopped, MD commands fail with BRIDGE_NOT_RUNNING (no automatic restart in this MD session) until md_bridge_start starts it again. Refused while a job is executing.', inputSchema: llm(z.object({}).strict()), annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true, openWorldHint: false } }, async () => caught(() => client.request('bridge.stop')));
  server.registerTool('md_bridge_start', { description: 'Start the MD bridge without the user: presses Plugins > Plug-in > Marvelous MCP Bridge on the closed menu via Accessibility (no menu opens, MD stays in the background) and waits for its serving heartbeat. Needed only after md_bridge_stop or a plug-in stop click; otherwise the broker starts the bridge automatically. A running bridge is never toggled off. Scene untouched.', inputSchema: llm(z.object({}).strict()), annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true, openWorldHint: false } }, async () => caught(() => client.request('bridge.start')));
  server.registerTool('md_contracts_query', { description: 'Search hash-bound atomic API overloads, typed parameters, explicit defaults and unresolved semantics. These are documentation contracts, not executable commands or verified feature coverage.', inputSchema: llm(z.object({
    query: z.string().max(256).optional(), group: z.enum(['functions', 'overloads', 'parameters', 'returns', 'types', 'members', 'command_contracts', 'source_gaps']).optional(),
    family: z.string().max(64).optional(), function_id: z.string().max(512).optional(), command: z.string().max(128).optional(), record_id: z.string().max(1024).optional(), unverified: z.string().max(128).optional(),
    offset: z.number().int().min(0).default(0), limit: z.number().int().min(1).max(100).default(25),
  }).strict()), annotations: { readOnlyHint: true, openWorldHint: false } }, async input => caught(() => contractQuery(input)));
  server.registerTool('md_view_capture', { description: 'Capture the bound MD window to a new artifacts/ PNG path and return its image inline. Requires macOS Screen Recording permission.', inputSchema: llm(z.object({ path: z.string().max(4096).describe('Absolute path of a new .png file inside the workspace artifacts/ directory. Length: at most 4096 characters.') }).strict()), annotations: { readOnlyHint: true, openWorldHint: false } }, async input => {
    try { return await captureImageResult(config, input, args => client.request('ui.capture', args)); }
    catch (error) { return { content: [{ type: 'text' as const, text: JSON.stringify({ error: errorData(error) }) }], isError: true }; }
  });
  server.registerTool('md_quality_check', { description: 'Independently inspect a saved OBJ or ZPRJ against numeric/file budgets. OBJ reports include per-material UV layout metrics (overlap, mirrored faces, islands, utilisation, texel density spread between pieces, sliver triangles); profile {"preset":"aaa_game_asset"} turns them into game-asset gates (explicit profile keys override). Stacked tiling UVs of topstitch/button/zipper materials are reported, not judged. Not a garment studio-quality certification.', inputSchema: llm(z.object({ path: z.string().max(4096).describe('Saved .obj or .zprj inside the workspace (normally under artifacts/).'), profile: z.record(z.string(), z.unknown()).optional().describe('Optional gates, e.g. {"preset":"aaa_game_asset"}; explicit keys override the preset.') }).strict()), annotations: { readOnlyHint: true, openWorldHint: false } }, async input => caught(() => qualityCheck(input)));
  const prefixText = 'Path prefix under artifacts/ (absolute, or relative to the workspace), e.g. artifacts/fit/jacket-01.';
  server.registerTool('md_fit_map', { description: 'Fit map of the current drape (MD has no strain/fit API): exports the garment and avatar OBJ (fit.capture, scene unchanged), then measures per triangle the stretch/compression against the 2D pattern shape and the signed garment-to-body clearance. Returns per-pattern statistics, hotspots with body region, optional gates, and two heatmap PNGs (<prefix>-strain.png, <prefix>-clearance.png) inline; the report is saved as <prefix>-fit.json. Geometric strain only (no N/m stress, no comfort or visual fit approval).', inputSchema: llm(z.object({
    path_prefix: z.string().min(1).max(4000).describe(prefixText),
    include_avatar: z.boolean().default(true).describe('Also export the avatar for clearance and body regions (default true).'),
    overwrite: z.boolean().default(false),
    hotspot_threshold_pct: z.number().min(0.5).max(100).default(6).describe('Stretch percent that starts a hotspot (default 6).'),
    hotspots: z.number().int().min(1).max(50).default(10).describe('Hotspots listed per kind (default 10).'),
    tight_mm: z.number().min(0).max(100).default(6).describe('Clearance below this counts as tight (default 6: MD keeps cloth about 4.4 mm off the FV2.1 skin, so smaller values never trigger).'),
    loose_mm: z.number().min(1).max(500).default(50).describe('Clearance above this counts as loose (default 50).'),
    profile: z.record(z.string(), z.number()).optional().describe('Optional gates: max_p95_strain_pct, max_strain_pct, max_scale_deviation_pct, max_penetration_area_mm2, max_penetration_vertices, min_clearance_mm.'),
    timeout_ms: z.number().int().min(1000).max(120000).optional().describe('Host timeout of the capture (ms).'),
  }).strict()), annotations: { readOnlyHint: true, openWorldHint: false } }, async (input, ctx) => {
    let value: unknown;
    try { value = await fitMap(config, params => applyTracked(ctx, params), input); }
    catch (error) { return withNotice(failure(error)); }
    const output = await withNotice(result(value));
    const inline = await inlineImageFiles(config, fitMapImages(value));
    if (inline.skipped.length) addNote(output, 'inline_images', { attached: inline.attached.length, skipped: inline.skipped }, `Inline images: attached ${inline.attached.length}; skipped ${inline.skipped.map(item => `${item.path} (${item.reason})`).join('; ')}`);
    output.content.push(...inline.images);
    return output;
  });
  server.registerTool('md_pattern_block', { description: `Draft a parametric pattern block from body measurements (simplified Aldrich/Armstrong blocks: ${GARMENTS.join(', ')}) into a checked MD build plan: outlines with darts, named lines, seams with line indices and directions, arrangement points, fabric, coarse drape. measure_avatar=true measures the scene's avatar first (girths, heights, lengths from its OBJ; given measurements override). The plan is saved as <prefix>-plan.json; start=true runs its steps as a recipe (poll md_recipe_get). Default plan options open artifacts/private-fixtures/empty-project.zprj (current scene saved to a recovery file first) and import the FV2.1 mannequin; options.scene_setup=false builds into the current scene after its existing patterns, using its avatar's arrangement points.`, inputSchema: llm(z.object({
    garment: z.enum(GARMENTS).describe(`Block to draft. Allowed: ${GARMENTS.join(', ')}.`),
    measurements: z.record(z.string(), z.number().positive().nullable()).optional().describe('Body measurements in mm (null = unknown): height, neck_base_height, shoulder_height, chest_height, waist_height, hip_height, crotch_height, knee_height, chest_girth, waist_girth, hip_girth, neck_girth, upper_arm_girth, wrist_girth, thigh_girth, knee_girth, ankle_girth, shoulder_width (tip to tip), back_length (nape to waist), front_length, arm_length (shoulder tip to wrist), inseam (crotch to floor), across_back, bust_point_distance.'),
    measure_avatar: z.boolean().default(false).describe('Measure the avatar of the current scene first (default false).'),
    options: z.record(z.string(), z.unknown()).optional().describe('Garment options (ease_mm, lengths, dart shares, cap_ease_pct, ...; unknown names are refused) and plan options (scene_setup, base_index, fabric, fabric_path, particle_distance_mm, simulate, simulation, shape_style, arrangement_overrides, run_name). The saved plan lists every resolved value.'),
    path_prefix: z.string().min(1).max(4000).describe(prefixText),
    overwrite: z.boolean().default(false),
    start: z.boolean().default(false).describe('Start the plan as a recipe when all checks pass (default false: draft only).'),
    recipe_name: z.string().max(128).optional(),
    timeout_ms: z.number().int().min(1000).max(120000).optional().describe('Host timeout of the MD reads/capture (ms).'),
  }).strict()), annotations: { readOnlyHint: false, destructiveHint: true, idempotentHint: false, openWorldHint: false } }, async (input, ctx) => caught(() =>
    patternBlock(config, params => applyTracked(ctx, params), (steps, name) => recipes.start(steps as never, name), input)));
  server.registerTool('md_target_import_check', { description: 'Import a saved garment export (OBJ, FBX, USD, Alembic) into a fresh background Blender and report what a DCC/engine pipeline sees: mesh objects, triangle count, size in metres, Z-up orientation, UV layers, material slots and image textures (file presence, colour space, normal-map wiring). Checks: imported_meshes, plausible_metric_size (0.02-2.5 m), z_up_orientation, all_meshes_have_uvs, all_image_files_present. Read-only; MD is not involved.', inputSchema: llm(z.object({ path: z.string().max(4096).describe('Saved export inside the workspace artifacts/ directory.') }).strict()), annotations: { readOnlyHint: true, openWorldHint: false } }, async input => caught(async () => targetImportCheck(config, await confinePath(input.path, config))));
  live.generic.recipe = server.registerTool('md_recipe_start', { description: `Run an ordered garment recipe (1..${RECIPE_LIMIT} allowlisted steps) asynchronously on the server: fresh document/observation guards are fetched before every mutating step, the run stops on the first failure (unless continue_on_error) and progress is durable. Returns recipe_id immediately; poll md_recipe_get. One recipe runs at a time per server.`, inputSchema: schemas.recipe, annotations: anyCommand }, async input => caught(async () => {
    const status = await recipes.start(input.steps, input.name);
    return { recipe_id: status.recipe_id, state: status.state, total_steps: status.total_steps };
  }));
  server.registerTool('md_recipe_get', { description: 'Read a recipe run: state (running, succeeded, completed_with_errors, failed, cancelled, interrupted), completed/total steps, current step, the failing step error and compact per-step briefs (steps: last | failed | all | none; all is paginated). Full step results are saved under runtime/recipes/<recipe_id>/.', inputSchema: llm(z.object({ recipe_id: z.string().max(64), steps: z.enum(['last', 'failed', 'all', 'none']).default('last'), offset: z.number().int().min(0).default(0), limit: z.number().int().min(1).max(100).default(25) }).strict()), annotations: { readOnlyHint: true, openWorldHint: false } }, async input => caught(async () => {
    const status = await recipes.get(input.recipe_id);
    const steps = input.steps === 'none' ? [] : input.steps === 'last' ? status.steps.slice(-1)
      : input.steps === 'failed' ? status.steps.filter(step => step.status !== 'succeeded') : status.steps.slice(input.offset, input.offset + input.limit);
    return { ...status, steps, steps_total: status.steps.length };
  }));
  server.registerTool('md_recipe_cancel', { description: 'Stop a running recipe (also one started by another MCP client process) before its next step; a running simulation step stops at its next chunk, other native calls finish first.', inputSchema: llm(z.object({ recipe_id: z.string().max(64) }).strict()), annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true, openWorldHint: false } }, async input => caught(async () => recipes.cancel(input.recipe_id)));
  server.registerTool('md_artifacts_query', { description: 'List saved artifact files recursively with stable pagination; links are excluded.', inputSchema: llm(z.object({ offset: z.number().int().min(0).default(0), limit: z.number().int().min(1).max(100).default(30) }).strict()), annotations: { readOnlyHint: true, openWorldHint: false } }, async input => caught(async () => {
    const files = await artifactFiles(); const entries = [];
    for (const file of files.slice(input.offset, input.offset + input.limit)) {
      const info = await stat(file).catch(error => { if ((error as NodeJS.ErrnoException).code === 'ENOENT') return undefined; throw error; });
      if (info) entries.push({ path: file, size_bytes: info.size, modified_at: info.mtime.toISOString() });
    }
    return { total: files.length, entries, next_offset: input.offset + input.limit < files.length ? input.offset + input.limit : null };
  }));
  for (const [name, uri, file] of [
    ['commands', 'marvelous://commands', 'bridge/commands.json'],
    ['capabilities', 'marvelous://capabilities', 'capabilities/registry.json'],
    ['contracts', 'marvelous://contracts', 'capabilities/contracts.json'],
    ['garment-workflow', 'marvelous://workflow', 'docs/workflows/aaa-garment-workflow.md'],
  ]) server.registerResource(name, uri, { mimeType: file.endsWith('.json') ? 'application/json' : 'text/markdown', description: name === 'contracts' ? 'Atomic contract index; use md_contracts_query for paginated records.' : name === 'capabilities' ? 'Coverage summary; use md_capabilities_query for paginated records.' : name === 'garment-workflow' ? 'AAA garment build protocol (the text of the aaa_garment_workflow prompt).' : 'Merged command catalog (all command schemas, ~360 KB).' }, async url => {
    let body: string;
    if (name === 'contracts') {
      const overview = await contractQuery({ offset: 0, limit: 1 }) as Record<string, unknown>;
      body = JSON.stringify({ schema_version: '1', summary: overview.summary, coverage_note: overview.note, query_tool: 'md_contracts_query', groups: ['functions', 'overloads', 'parameters', 'returns', 'types', 'members', 'command_contracts', 'source_gaps'] });
    } else if (name === 'capabilities') {
      // The full registry is ~2.9 MB (would flood a client context when attached); its records are paginated by md_capabilities_query.
      const registry = JSON.parse(await readFile(path.join(config.workspace, file), 'utf8'));
      body = JSON.stringify({ schema_version: registry.schema_version, generated_on: registry.generated_on, host_profile: registry.host_profile, summary: registry.summary, coverage_note: registry.coverage_note,
        query_tool: 'md_capabilities_query', sections: Object.fromEntries(['commands', 'api_symbols', 'type_entries', 'manual_sources', 'supplemental_sources'].map(section => [section, (registry[section] ?? []).length])) });
    } else body = await readFile(path.join(config.workspace, file), 'utf8');
    return { contents: [{ uri: url.href, mimeType: file.endsWith('.json') ? 'application/json' : 'text/markdown', text: body }] };
  });
  if (aaaWorkflow) server.registerPrompt('aaa_garment_workflow', { description: 'Step-by-step protocol for building detailed, production-ready garments with these tools (target profile, drafting with splines, sewing, drape, construction details, UV, export, QA).' }, () => ({ messages: [{ role: 'user', content: { type: 'text', text: aaaWorkflow } }] }));
  server.registerPrompt('marvelous_safe_authoring', { description: 'Guarded local authoring and evidence workflow.' }, () => ({ messages: [{ role: 'user', content: { type: 'text', text: 'Read md_system_info and md_state_get. Search md_capabilities_query before choosing a command. Use millimetres and scene guards for mutations, stable operation IDs for deduplication, and md_job_get after timeouts; resolve unknown jobs with md_job_resolve only after comparing fresh state. Save a ZPRJ checkpoint before replacing a document. Read back pattern geometry, fabric and sewing. Use bounded simulation steps. Export into artifacts/, run md_quality_check, and report what was verified versus what remains unknown. Full feature coverage and studio quality require their separate acceptance evidence.' } }] }));
  liveServers.add(live);
  return server;
}

serveStdio(createServer, { legacy: 'serve', transport: new StdioServerTransport(process.stdin, process.stdout, { maxBufferSize: 16 * 1024 * 1024 }), onerror: error => process.stderr.write(`${JSON.stringify(errorData(error))}\n`) });
