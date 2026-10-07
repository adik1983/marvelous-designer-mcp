import { mkdir, readFile, readdir, rename, rm, stat, writeFile } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import path from 'node:path';
import { randomUUID } from 'node:crypto';
import { MdError } from './config.js';

// Server-side recipe runner: executes an ordered list of allowlisted commands asynchronously,
// chaining document/observation guards from each step's after-state (one state.get at the start
// and after a tolerated failure), so a concurrent change by another client or the user stops the
// recipe with stale_observation instead of being silently absorbed. It stops on the first failure
// (unless a step allows continue_on_error), waits for queued jobs to finish, and keeps durable
// progress under runtime/recipes/. Placeholders inside args (whole-string only, types preserved):
//   ${UUID:n}            current native uuid of pattern n (MD rewrites uuids after deletions)
//   ${STEP:<id>.<path>}  a value from an earlier step's result, e.g. ${STEP:pocket-shape.child_index}

export type RecipeStep = { id?: string; kind: string; args?: Record<string, unknown>; continue_on_error?: boolean };
export type CommandSpec = { kind: string; mutating: boolean; input_schema: Record<string, unknown> };
type Request = (method: string, params: Record<string, unknown>) => Promise<unknown>;
type StepRecord = { n: number; id: string; kind: string; status: string; seconds: number; verification?: unknown; brief?: unknown; error?: unknown; result_file?: string };
export type RecipeStatus = { schema_version: '1'; recipe_id: string; name?: string; state: 'running' | 'succeeded' | 'completed_with_errors' | 'failed' | 'cancelled' | 'interrupted';
  total_steps: number; completed_steps: number; current_step: number | null; started_at: number; updated_at: number; steps: StepRecord[]; error?: unknown;
  // MCP server process that runs the recipe: it keeps running after its client disconnects, and every
  // other server reads and cancels it through runtime/recipes/ instead of reporting it as interrupted.
  owner_pid?: number };

export const RECIPE_LIMIT = 500;
const TERMINAL = ['succeeded', 'failed', 'partial', 'unknown', 'cancelled', 'resolved'];
type Reply = { operation_id?: string; status?: string; results?: Array<{ status?: string; result?: unknown; verification?: unknown; error?: unknown; after?: { document_id?: unknown; observation_id?: unknown } }>; error?: unknown };
const PLACEHOLDER = /^\$\{(UUID|STEP):([^}]+)\}$/;
const alive = (pid: unknown) => { if (!Number.isSafeInteger(pid) || (pid as number) <= 0) return false; try { process.kill(pid as number, 0); return true; } catch (error) { return (error as NodeJS.ErrnoException).code === 'EPERM'; } };
// Broker job ID of step n (stable, so any server process can cancel the step that is running).
const stepOperationId = (recipeId: string, n: number) => `${recipeId.slice(7, 31)}-${String(n).padStart(3, '0')}`;

function brief(value: unknown): unknown {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return value;
  return Object.fromEntries(Object.entries(value as Record<string, unknown>)
    .filter(([, item]) => item === null || item === undefined || JSON.stringify(item).length < 300).slice(0, 16));
}

function lookup(value: unknown, dotted: string): unknown {
  return dotted.split('.').reduce<unknown>((current, key) => {
    if (current === null || current === undefined) return undefined;
    return Array.isArray(current) && /^\d+$/.test(key) ? current[Number(key)] : (current as Record<string, unknown>)[key];
  }, value);
}

export class RecipeRunner {
  private running = new Map<string, RecipeStatus>();
  private cancelled = new Set<string>();

  pollMs = 500;
  constructor(private runtimeDir: string, private specs: Map<string, CommandSpec>, private request: Request,
              private prepare: (spec: CommandSpec, command: Record<string, unknown>) => unknown = (_spec, command) => command) {}

  // command.apply returns early (queued behind another client's job, or past its wait budget):
  // the job still runs, so wait for its terminal status instead of reporting a failure.
  private async settle(reply: Reply, operationId: string, recipeId: string): Promise<Reply> {
    let current = reply; let cancelSent = false;
    while (!TERMINAL.includes(current.status ?? '')) {
      if (!cancelSent && this.isCancelled(recipeId)) { cancelSent = true; await this.request('job.cancel', { operation_id: operationId }).catch(() => {}); }
      await new Promise(resolve => setTimeout(resolve, this.pollMs));
      current = await this.request('job.get', { operation_id: operationId }) as Reply;
    }
    return current;
  }
  private async readGuards() {
    const reply = await this.request('command.apply', { commands: [{ kind: 'state.get' }] }) as Reply;
    const state = reply.results?.[0]?.result as Record<string, unknown> | undefined;
    if (typeof state?.document_id !== 'string' || typeof state?.observation_id !== 'string') {
      // Surface why the guard read failed (e.g. BRIDGE_NOT_RUNNING when MD is closed) instead of a bare guard error.
      const cause = (reply as { error?: { code?: unknown; message?: unknown } }).error ?? reply.results?.[0]?.error as { code?: unknown; message?: unknown } | undefined;
      if (cause && typeof cause.code === 'string') throw new MdError(cause.code, `Reading the scene guards failed: ${String(cause.message ?? cause.code)}`);
      throw new MdError('RECIPE_GUARD', 'state.get returned no document/observation guards');
    }
    return state;
  }

  private dir() { return path.join(this.runtimeDir, 'recipes'); }
  private file(id: string) { return path.join(this.dir(), `${id}.json`); }
  private cancelFile(id: string) { return path.join(this.dir(), `${id}.cancel`); }
  private isCancelled(id: string) { return this.cancelled.has(id) || existsSync(this.cancelFile(id)); }
  // Atomic (temp file + rename): other MCP server processes read the status while it is being updated.
  private async persist(status: RecipeStatus) {
    status.updated_at = Date.now();
    const file = this.file(status.recipe_id);
    const temp = `${file}.${randomUUID()}.tmp`;
    try { await writeFile(temp, JSON.stringify(status, null, 2)); await rename(temp, file); }
    finally { await rm(temp, { force: true }).catch(() => {}); }
  }

  validate(steps: RecipeStep[]) {
    if (!Array.isArray(steps) || steps.length === 0 || steps.length > RECIPE_LIMIT) throw new MdError('INVALID_RECIPE', `A recipe needs 1..${RECIPE_LIMIT} steps`);
    const ids = new Set<string>();
    steps.forEach((step, n) => {
      if (!step || typeof step.kind !== 'string' || !this.specs.has(step.kind)) throw new MdError('INVALID_RECIPE', `Step ${n}: unknown command kind ${String(step?.kind)}`);
      const id = step.id ?? `step-${n}`;
      if (!/^[A-Za-z0-9][A-Za-z0-9-]{0,63}$/.test(id) || ids.has(id)) throw new MdError('INVALID_RECIPE', `Step ${n}: id must be unique letters/digits/hyphens`);
      ids.add(id);
      if (step.args !== undefined && (typeof step.args !== 'object' || Array.isArray(step.args))) throw new MdError('INVALID_RECIPE', `Step ${n}: args must be an object`);
    });
  }

  async start(steps: RecipeStep[], name?: string): Promise<RecipeStatus> {
    this.validate(steps);
    for (const status of this.running.values()) {
      if (status.state === 'running') throw new MdError('RECIPE_BUSY', `Recipe ${status.recipe_id} is still running; read it with md_recipe_get or cancel it`);
    }
    await mkdir(this.dir(), { recursive: true, mode: 0o700 });
    await this.prune();
    const recipeId = `recipe-${randomUUID()}`;
    const status: RecipeStatus = { schema_version: '1', recipe_id: recipeId, ...(name ? { name } : {}), state: 'running', total_steps: steps.length,
      completed_steps: 0, current_step: 0, started_at: Date.now(), updated_at: Date.now(), steps: [], owner_pid: process.pid };
    this.running.set(recipeId, status);
    await this.persist(status);
    void this.run(status, steps).catch(async error => {
      status.state = 'failed'; status.current_step = null;
      status.error = { code: error instanceof MdError ? error.code : 'INTERNAL_ERROR', message: error instanceof Error ? error.message : String(error) };
      await this.persist(status).catch(() => {});
    });
    return status;
  }

  // Finished recipe records older than two weeks are history nobody reads; keep runtime/ bounded.
  private async prune(maxAgeMs = 14 * 24 * 3600 * 1000) {
    const entries = await readdir(this.dir()).catch(() => [] as string[]);
    for (const entry of entries.filter(name => /^recipe-[0-9a-f-]{36}(\.json|\.cancel)?$/.test(name))) {
      const file = path.join(this.dir(), entry);
      const info = await stat(file).catch(() => undefined);
      if (!info || Date.now() - info.mtimeMs < maxAgeMs || this.running.get(entry.replace(/\.(json|cancel)$/, ''))?.state === 'running') continue;
      await rm(file, { recursive: true, force: true }).catch(() => {});
    }
  }
  async get(recipeId: string): Promise<RecipeStatus> {
    if (!/^recipe-[0-9a-f-]{36}$/.test(recipeId)) throw new MdError('INVALID_RECIPE', 'Unknown recipe id format');
    const live = this.running.get(recipeId);
    if (live) return live;
    try {
      const saved = JSON.parse(await readFile(this.file(recipeId), 'utf8')) as RecipeStatus;
      // Still run by another MCP server process (e.g. one whose client disconnected): report it as is.
      // A recipe whose server process ended while it was running is not resumed.
      if (saved.state === 'running' && alive(saved.owner_pid) && saved.owner_pid !== process.pid) return saved;
      return saved.state === 'running' ? { ...saved, state: 'interrupted', current_step: null } : saved;
    } catch { throw new MdError('RECIPE_NOT_FOUND', `No recipe ${recipeId}`); }
  }

  async cancel(recipeId: string) {
    const status = await this.get(recipeId);
    if (status.state !== 'running') throw new MdError('RECIPE_NOT_RUNNING', `Recipe ${recipeId} is not running`);
    if (this.running.has(recipeId)) this.cancelled.add(recipeId);
    else await writeFile(this.cancelFile(recipeId), JSON.stringify({ requested_at: Date.now(), by_pid: process.pid }), { mode: 0o600 });
    // The running step itself: a simulation stops at its next chunk, a queued job is withdrawn.
    const step = status.current_step;
    const job = step === null ? undefined : await this.request('job.cancel', { operation_id: stepOperationId(recipeId, step) }).catch(() => undefined) as { cancellation?: string } | undefined;
    return { recipe_id: recipeId, cancel_requested: true, running_step: step, ...(job?.cancellation ? { step_cancellation: job.cancellation } : {}),
      note: 'Stops before the next step. A running simulation stops at its next chunk (partial); other native calls finish first.' };
  }

  private resolve(value: unknown, state: Record<string, unknown> | undefined, results: Map<string, unknown>): unknown {
    if (typeof value === 'string') {
      const match = value.match(PLACEHOLDER);
      if (!match) return value;
      if (match[1] === 'UUID') {
        const uuid = (state?.patterns as Array<{ native_uuid?: unknown }> | undefined)?.[Number(match[2])]?.native_uuid;
        if (typeof uuid !== 'string') throw new MdError('RECIPE_PLACEHOLDER', `${value}: no pattern ${match[2]} in the current state`);
        return uuid;
      }
      const [stepId, ...rest] = match[2].split('.');
      if (!results.has(stepId)) throw new MdError('RECIPE_PLACEHOLDER', `${value}: step ${stepId} has no result yet`);
      const found = rest.length ? lookup(results.get(stepId), rest.join('.')) : results.get(stepId);
      if (found === undefined) throw new MdError('RECIPE_PLACEHOLDER', `${value}: path not found in step ${stepId}`);
      return found;
    }
    if (Array.isArray(value)) return value.map(item => this.resolve(item, state, results));
    if (value && typeof value === 'object') return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, this.resolve(item, state, results)]));
    return value;
  }

  private async run(status: RecipeStatus, steps: RecipeStep[]) {
    const results = new Map<string, unknown>();
    const stepDir = path.join(this.dir(), status.recipe_id);
    await mkdir(stepDir, { recursive: true, mode: 0o700 });
    // Guards of the scene as this recipe last left it; undefined means "read state.get".
    let chained: { document_id: string; expected_observation: string } | undefined;
    for (const [n, step] of steps.entries()) {
      if (this.isCancelled(status.recipe_id)) { status.state = 'cancelled'; status.current_step = null; await this.persist(status); return; }
      const spec = this.specs.get(step.kind)!;
      const id = step.id ?? `step-${n}`;
      status.current_step = n;
      const started = Date.now();
      const record: StepRecord = { n, id, kind: step.kind, status: 'running', seconds: 0 };
      status.steps.push(record);
      await this.persist(status);
      try {
        let state: Record<string, unknown> | undefined;
        // ${UUID:n} needs the current pattern list; native uuids change after edits.
        if (JSON.stringify(step.args ?? {}).includes('${UUID:')) {
          state = await this.readGuards();
          if (chained && (state.document_id !== chained.document_id || state.observation_id !== chained.expected_observation)) throw new MdError('RECIPE_STALE', 'The scene changed outside this recipe since its previous step; nothing was dispatched for this step');
        }
        if (spec.mutating && !chained) {
          state ??= await this.readGuards();
          chained = { document_id: state.document_id as string, expected_observation: state.observation_id as string };
        }
        // Tool metadata is not part of the command (the dedicated md_<kind> tools strip it the same way).
        const { timeout_ms, operation_id: _op, document_id: _doc, expected_observation: _obs, ...args } = this.resolve(step.args ?? {}, state, results) as Record<string, unknown>;
        const command = this.prepare(spec, { kind: step.kind, ...args });
        const operationId = stepOperationId(status.recipe_id, n);
        const reply = await this.settle(await this.request('command.apply', { operation_id: operationId, ...(spec.mutating ? chained : {}),
          ...(typeof timeout_ms === 'number' ? { timeout_ms } : {}), commands: [command] }) as Reply, operationId, status.recipe_id);
        const first = reply.results?.[0];
        const after = first?.after;
        // Chain the guards from this step's after-state; without one, read state.get next time.
        chained = first?.status === 'succeeded' && typeof after?.document_id === 'string' && typeof after?.observation_id === 'string'
          ? { document_id: after.document_id, expected_observation: after.observation_id } : undefined;
        record.status = first?.status ?? reply.status ?? 'unknown';
        record.verification = first?.verification;
        record.brief = brief(first?.result);
        if (first?.error ?? reply.error) record.error = first?.error ?? reply.error;
        record.result_file = path.join(stepDir, `${String(n).padStart(3, '0')}-${id}.json`);
        await writeFile(record.result_file, JSON.stringify(reply, null, 2));
        if (first?.result !== undefined) results.set(id, first.result);
      } catch (error) {
        record.status = 'failed'; chained = undefined;
        record.error = { code: error instanceof MdError ? error.code : 'INTERNAL_ERROR', message: error instanceof Error ? error.message : String(error) };
      }
      record.seconds = (Date.now() - started) / 1000;
      if (record.status === 'succeeded') status.completed_steps += 1;
      else if (this.isCancelled(status.recipe_id)) {
        // The step was stopped by this cancel (e.g. a simulation at a chunk boundary): not a recipe failure.
        status.state = 'cancelled'; status.current_step = null; await this.persist(status); return;
      }
      else if (!step.continue_on_error) {
        status.state = 'failed'; status.current_step = null; status.error = { step: n, id, error: record.error ?? record.status };
        await this.persist(status); return;
      }
      await this.persist(status);
    }
    // Only continue_on_error steps can have failed when the loop reaches the end.
    status.state = status.steps.every(item => item.status === 'succeeded') ? 'succeeded' : 'completed_with_errors';
    status.current_step = null;
    await this.persist(status);
  }
}
