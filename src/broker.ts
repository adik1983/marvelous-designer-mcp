import { createServer, type Server, type Socket } from 'node:net';
import { open, chmod, readFile, readdir, unlink, lstat, rename, rm } from 'node:fs/promises';
import { execFile } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHash, randomUUID } from 'node:crypto';
import { z } from 'zod/v4';
import { Config, loadConfig, MdError, errorData, unavailableOption } from './config.js';
import { Catalog, type Command } from './catalog.js';
import { Bridge, atomicJSON, canonicalHashes, confineArtifactPath, confinePath, privateDirectory, processAlive, validateHostResult, type HostResult, type Envelope } from './bridge.js';
import { JsonLineReader } from './ipc.js';
import { annotateDialog, decideDialogAnswer, dialogAnswerSchema, parseDialogs, type DialogAnswerRequest } from './dialog.js';

const operationIdSchema = z.string().regex(/^[A-Za-z0-9][A-Za-z0-9-]{0,95}$/);
const metadataSchema = z.object({
  operation_id: operationIdSchema.optional(),
  document_id: z.string().max(256).optional(), expected_observation: z.string().max(256).optional(),
  timeout_ms: z.number().int().min(1000).max(120000).optional(),
}).strict();
const startSchema = metadataSchema.extend({ commands: z.array(z.unknown()).min(1).max(16) }).strict();
const idSchema = z.object({ operation_id: operationIdSchema }).strict();
const progressKeySchema = z.string().regex(/^[A-Za-z0-9-]{8,64}$/);
// An abort that arrives before its command.apply was admitted waits this long for it.
const ABORT_KEY_TTL_MS = 60000;
export const RESOLUTIONS = ['no_effect', 'applied', 'abandoned'] as const;
const resolveSchema = z.object({ operation_id: operationIdSchema, resolution: z.enum(RESOLUTIONS), note: z.string().max(1000).optional() }).strict();
const hashSchema = z.string().regex(/^[a-f0-9]{64}$/);
const errorSchema = z.object({ code: z.string(), message: z.string(), details: z.unknown().optional() });
export const JOB_STATUSES = ['queued', 'running', 'succeeded', 'failed', 'partial', 'unknown', 'cancelled', 'resolved'] as const;
const jobSchema = metadataSchema.extend({
  operation_id: idSchema.shape.operation_id, arguments_hash: hashSchema,
  commands: z.array(z.unknown()).min(1).max(16), timeout_ms: metadataSchema.shape.timeout_ms.unwrap(),
  requested_document_id: metadataSchema.shape.document_id, requested_observation: metadataSchema.shape.expected_observation,
  status: z.enum(JOB_STATUSES),
  created_at: z.number().finite(), updated_at: z.number().finite(), cancel_requested: z.boolean(),
  results: z.array(z.unknown()).max(16), active_step: z.number().int().min(0).max(15).optional(), active_hash: hashSchema.optional(),
  error: errorSchema.optional(),
  dispatched_at: z.number().finite().optional(), host_finished_at: z.number().finite().optional(),
  resolution: z.enum(RESOLUTIONS).optional(), resolved_at: z.number().finite().optional(), note: z.string().max(1000).optional(),
  reconcile_error: errorSchema.extend({ at: z.number().finite() }).optional(),
  not_dispatched: z.boolean().optional(),
}).strict();
type JobError = { code: string; message: string; details?: unknown };
export type Job = {
  operation_id: string; arguments_hash: string; commands: Command[];
  document_id?: string; expected_observation?: string; timeout_ms: number;
  requested_document_id?: string; requested_observation?: string;
  status: typeof JOB_STATUSES[number];
  created_at: number; updated_at: number; cancel_requested: boolean;
  results: HostResult[]; active_step?: number; active_hash?: string; error?: JobError;
  // Last hand-off of a step to the host (helper or persistent bridge).
  dispatched_at?: number;
  // The host itself reported a final `unknown` result: its native call has returned.
  host_finished_at?: number;
  resolution?: typeof RESOLUTIONS[number]; resolved_at?: number; note?: string;
  reconcile_error?: JobError & { at: number };
  // The failing step provably never reached MD (bridge not running, UI blocked, busy, ...):
  // a retry with the same operation_id and arguments resumes the job instead of replaying it.
  not_dispatched?: boolean;
};
const terminal = new Set<string>(['succeeded', 'failed', 'partial', 'cancelled', 'resolved']);
// IDs the broker generates for reads without an operation_id (admit); only these journals skip the drive-cache flush.
const isReadJobId = (id: string) => /^job-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(id);
// The host refused before any native call (request expired while MD was busy, bridge stopped with the
// request claimed, dispatcher not loadable): the step never ran and may be retried under the same ID.
const notExecuted = (result: HostResult) => result.status === 'failed' && (result.error?.details as { native_execution?: unknown } | undefined)?.native_execution === 'none';
// Commands that check runtime/cancel/<id>.json between native chunks (bridge/dispatcher.py cancel_point).
const COOPERATIVE_CANCEL = new Set(['simulation.run', 'simulation.step']);
const delay = (ms: number) => new Promise<void>(resolve => setTimeout(resolve, ms));
// After timeout_ms + this grace the native call of an unknown job has very likely
// returned, so read-only commands may use MD again. Mutations wait for md_job_resolve.
export const UNKNOWN_READ_GRACE_MS = 30000;
// The host may use its window up to expires_at (whole seconds, rounded down); the broker waits
// this much longer for the result before declaring the outcome unknown.
export const HOST_RESULT_GRACE_MS = 2000;
// command.apply returns after this long at most (the job keeps running; read it with md_job_get).
// Stays below Codex's 130 s tool timeout including a cold broker start.
export const APPLY_WAIT_MS = 100000;
// How often a running step checks that the MD process that took it is still alive.
export const HOST_CHECK_MS = 1000;
const DAY_MS = 24 * 60 * 60 * 1000;

function run(file: string, args: string[]) {
  return new Promise<string | undefined>(resolve => execFile(file, args, { timeout: 3000, maxBuffer: 64 * 1024 }, (error, stdout) => resolve(error ? undefined : String(stdout).trim() || undefined)));
}
// Process identity guards lock recovery against PID reuse (e.g. after a reboot).
async function processIdentity(pid: number) {
  const [started, command, executable] = await Promise.all([run('/bin/ps', ['-p', String(pid), '-o', 'lstart=']), run('/bin/ps', ['-ww', '-p', String(pid), '-o', 'command=']), run('/bin/ps', ['-p', String(pid), '-o', 'comm='])]);
  if (!started || !command || !executable) return undefined;
  return { started, command: command.slice(0, 2048), executable };
}
const isNode = (executable: string) => /^node/i.test(path.basename(executable));

// Last native call the dispatcher traced for an operation (runtime/trace/native-calls.log, written
// before each call): after a host crash or blocking dialog it names the culprit.
export async function lastNativeCall(runtimeDir: string, operationId: string): Promise<{ call: string; at: number } | undefined> {
  try {
    const handle = await open(path.join(runtimeDir, 'trace', 'native-calls.log'), 'r');
    try {
      const { size } = await handle.stat();
      const length = Math.min(size, 256 * 1024);
      const buffer = Buffer.alloc(length);
      await handle.read(buffer, 0, length, size - length);
      const lines = buffer.toString('utf8').split('\n').filter(line => line.split(' ')[1] === operationId);
      const last = lines.at(-1)?.split(' ');
      return last && last.length >= 3 ? { call: last[2], at: Number(last[0]) } : undefined;
    } finally { await handle.close(); }
  } catch { return undefined; }
}

export class Broker {
  readonly jobs = new Map<string, Job>();
  // Terminal journals older than maxAgeMs beyond the newest `keep` move to jobs-archive/.
  // `cap` bounds a busy week (recipes queue ~100 jobs per garment): cold start reads every journal.
  rotation = { maxAgeMs: 7 * DAY_MS, keep: 200, cap: 2000 };
  readGraceMs = UNKNOWN_READ_GRACE_MS;
  private queue: string[] = [];
  private draining = false;
  private server?: Server;
  private reconcileTimer?: ReturnType<typeof setInterval>;
  private hasLock = false;
  private pendingAdmissions = 0;
  private closing = false;
  private closeTask?: Promise<void>;
  private reconciliation?: Promise<void>;
  private saves = new Map<string, Promise<void>>();
  private launches = new Set<Promise<void>>();
  private sockets = new Set<Socket>();
  private hostOwners = new Map<string, string>();
  private jobWaiters = new Map<string, Set<() => void>>();
  // MCP progress/cancel: the server tags each blocking command.apply with a random key; job.progress and
  // job.abort find the job by it (derived operation IDs are computed here, the server does not know them).
  private progressKeys = new Map<string, string>();
  private abortedKeys = new Map<string, number>();
  readonly startedAt = Date.now();
  // Set by the broker process itself (never in tests): exit when the adapter code on disk
  // changed and the writer is idle, so the next client request starts the current code.
  restartOnCodeChange = false;
  private codeStamp?: string;
  private codeCheckedAt = 0;
  private rotatedAt = Date.now();
  // Job the drain loop is executing or finalizing; command.apply returns only after it moved on.
  private activeJobId?: string;
  constructor(public config: Config, public catalog: Catalog, public bridge = new Bridge(config)) {}

  private journalDir() { return path.join(this.config.runtimeDir, 'jobs'); }
  private archiveDir() { return path.join(this.config.runtimeDir, 'jobs-archive'); }
  private quarantineDir() { return path.join(this.config.runtimeDir, 'jobs-quarantine'); }
  // A damaged journal of a finished job is history: set it aside instead of refusing to start
  // (which would stop Claude and Codex alike). Unfinished or unreadable ones still refuse.
  private async quarantine(file: string, reason: string) {
    await privateDirectory(this.quarantineDir());
    await rename(path.join(this.journalDir(), file), path.join(this.quarantineDir(), `${Date.now()}-${file}`));
    process.stderr.write(`${JSON.stringify({ quarantined: file, reason })}\n`);
  }
  private async finishedOnDisk(file: string) {
    try { const raw = JSON.parse(await readFile(path.join(this.journalDir(), file), 'utf8')); return terminal.has(raw?.status); }
    catch { return false; }
  }
  private async readJournal(file: string): Promise<{ job: Job; stale?: string }> {
    const info = await lstat(file);
    if (!info.isFile() || info.isSymbolicLink() || info.size > 72 * 1024 * 1024) throw new Error('Journal must be a regular file below 72 MiB');
    const parsed = jobSchema.parse(JSON.parse(await readFile(file, 'utf8')));
    try {
      return { job: { ...parsed, commands: parsed.commands.map(command => this.catalog.validate(command)) } as Job };
    } catch (error) {
      // Commands recorded under an older catalog (renamed or removed properties) are kept as recorded.
      // Finished jobs are history; unfinished ones are restored for md_job_get/md_job_resolve but never
      // executed again (prepare). Refusing to start here stopped every client after a catalog update.
      return { job: parsed as unknown as Job, ...(terminal.has(parsed.status) ? {} : { stale: error instanceof Error ? error.message : String(error) }) };
    }
  }
  async prepare() {
    await privateDirectory(this.config.runtimeDir);
    await this.bridge.prepare();
    await privateDirectory(this.archiveDir());
    const parsed: Job[] = [];
    const stale = new Map<string, string>();
    for (const file of (await readdir(this.journalDir())).sort()) {
      if (!/^[A-Za-z0-9][A-Za-z0-9-]{0,95}\.json$/.test(file)) continue;
      try {
        const { job, stale: reason } = await this.readJournal(path.join(this.journalDir(), file));
        if (file !== `${job.operation_id}.json` || job.results.length > job.commands.length) throw new Error('Journal filename or result count mismatch');
        if (reason) stale.set(job.operation_id, reason);
        parsed.push(job);
      } catch (error) {
        const reason = error instanceof Error ? error.message : String(error);
        // Broker-generated read IDs (job-<uuid>) are journaled without a drive-cache flush: after a
        // power loss such a file may be empty. A read cannot have changed the scene, so set it aside.
        if (await this.finishedOnDisk(file) || isReadJobId(file.slice(0, -5))) { await this.quarantine(file, reason); continue; }
        throw new MdError('JOURNAL_CORRUPT', `${file}: ${reason}`);
      }
    }
    const kept = await this.rotate(parsed);
    // One Python process hashes every journal value; per-job spawns made cold start slow.
    const values: unknown[] = [];
    const slots = kept.map(job => {
      const at = values.length;
      values.push(job.commands.length === 1 ? job.commands[0] : { kind: 'broker.batch', commands: job.commands });
      for (const command of job.commands) values.push(command);
      return at;
    });
    const hashes = await canonicalHashes(values);
    const restored: Job[] = [];
    const damaged: Array<{ job: Job; reason: string }> = [];
    kept.forEach((job, index) => {
      const jobHash = hashes[slots[index]];
      const stepHash = (step: number) => hashes[slots[index] + 1 + step];
      try {
        if (job.arguments_hash !== jobHash) throw new Error('Journal arguments hash mismatch');
        if ((job.active_step === undefined) !== (job.active_hash === undefined) || (job.active_step !== undefined && (job.active_step !== job.results.length || job.active_step >= job.commands.length))) throw new Error('Journal active step mismatch');
        for (let step = 0; step < job.results.length; step++) {
          validateHostResult(job.results[step], this.stepId(job, step), stepHash(step));
          if (job.results[step].status === 'unknown') throw new Error('Unknown results cannot be committed as completed steps');
          if (step < job.results.length - 1 && job.results[step].status !== 'succeeded') throw new Error('Only successful steps may precede another result');
        }
        if (job.active_step !== undefined && job.active_hash !== stepHash(job.active_step)) throw new Error('Journal active hash mismatch');
        if (job.status === 'succeeded' && (job.results.length !== job.commands.length || job.results.some(result => result.status !== 'succeeded'))) throw new Error('Successful journal has incomplete steps');
        if (job.status === 'queued' && (job.cancel_requested || job.active_step !== undefined || job.results.some(result => result.status !== 'succeeded'))) throw new Error('Queued journal cannot contain active, cancelled or failed steps');
        restored.push(job);
      } catch (error) {
        const reason = error instanceof Error ? error.message : String(error);
        if (!terminal.has(job.status)) throw new MdError('JOURNAL_CORRUPT', `${job.operation_id}.json: ${reason}`);
        damaged.push({ job, reason });
      }
    });
    for (const { job, reason } of damaged) await this.quarantine(`${job.operation_id}.json`, reason);
    for (const job of restored) {
      try { this.reserveHostIds(job); }
      catch (error) { throw new MdError('JOURNAL_CORRUPT', `${job.operation_id}.json: ${error instanceof Error ? error.message : String(error)}`); }
    }
    // Validate the complete journal set before any restored job can reach the host.
    for (const job of restored.sort((a, b) => a.created_at - b.created_at || a.operation_id.localeCompare(b.operation_id))) {
      this.jobs.set(job.operation_id, job);
      if (job.status === 'running') {
        if (job.active_step !== undefined) {
          job.status = 'unknown'; job.error = { code: 'BROKER_RESTARTED', message: 'Execution may have reached MD before broker restart. No automatic retry. Inspect state, then md_job_resolve.' };
        } else if (job.results.length === job.commands.length) {
          // Crash after the last step was committed but before the final status was saved.
          job.status = 'succeeded';
        } else {
          // No step was in flight: completed steps are committed, the rest never reached MD.
          job.status = job.results.length ? 'partial' : 'failed';
          job.error = { code: 'BROKER_RESTARTED_BETWEEN_STEPS', message: `Broker restarted between steps; ${job.results.length} of ${job.commands.length} steps completed and no step was in flight. Remaining steps were not dispatched.` };
        }
        await this.save(job);
      }
      const staleReason = stale.get(job.operation_id);
      if (staleReason && !terminal.has(job.status)) {
        // Recorded under an older command catalog: inspectable and resolvable, never executed again
        // (a late result of an unknown step does not resume later batch steps either).
        job.cancel_requested = true;
        if (job.status === 'queued') {
          job.status = job.results.length ? 'partial' : 'failed';
          job.error = { code: 'CATALOG_CHANGED', message: `The command catalog changed after this job was queued; its remaining steps were not dispatched (${staleReason.slice(0, 300)}). Send the command again with a new operation_id.` };
        }
        await this.save(job);
      }
      if (job.status === 'queued') this.queue.push(job.operation_id);
    }
  }
  // Keeps every non-terminal journal, terminal ones younger than maxAgeMs, and the newest
  // `keep` terminal ones; moves the rest to jobs-archive/ (still readable via job.get).
  private async rotate(jobs: Job[]) {
    const now = Date.now();
    const finished = jobs.filter(job => terminal.has(job.status)).sort((a, b) => b.updated_at - a.updated_at || b.created_at - a.created_at);
    const archive = new Set(finished.filter((job, rank) => rank >= this.rotation.keep && (now - job.updated_at > this.rotation.maxAgeMs || rank >= this.rotation.cap)));
    for (const job of archive) {
      await rename(path.join(this.journalDir(), `${job.operation_id}.json`), path.join(this.archiveDir(), `${job.operation_id}.json`));
      await this.pruneHostFiles(job);
    }
    return jobs.filter(job => !archive.has(job));
  }
  // The archived journal keeps every result: the per-step host copies (outbox, dispatcher
  // journal, dispatch evidence, staging) are duplicates and would grow runtime/ without bound.
  // Archived IDs stay reserved through jobs-archive/ (loadArchived), so nothing can replay them.
  private async pruneHostFiles(job: Pick<Job, 'operation_id' | 'commands'>) {
    for (let step = 0; step < job.commands.length; step++) {
      const id = this.stepId(job, step);
      for (const directory of ['outbox', 'dispatcher-journal', 'dispatch-evidence']) await unlink(path.join(this.config.runtimeDir, directory, `${id}.json`)).catch(() => {});
      await rm(path.join(this.config.runtimeDir, 'staging', id), { recursive: true, force: true }).catch(() => {});
    }
  }
  // Long-lived brokers rotate too (hourly, only while idle): memory and runtime/ stay bounded.
  private async rotateLive() {
    if (this.closing || !this.idle() || Date.now() - this.rotatedAt < 3600000) return;
    this.rotatedAt = Date.now();
    const kept = new Set(await this.rotate([...this.jobs.values()]));
    for (const [id, job] of this.jobs) {
      if (kept.has(job)) continue;
      this.jobs.delete(id);
      for (let step = 0; step < job.commands.length; step++) if (this.hostOwners.get(this.stepId(job, step)) === id) this.hostOwners.delete(this.stepId(job, step));
    }
  }
  private async loadArchived(id: string): Promise<Job | undefined> {
    try { return (await this.readJournal(path.join(this.archiveDir(), `${id}.json`))).job; }
    catch (error) {
      if ((error as NodeJS.ErrnoException).code === 'ENOENT') return undefined;
      throw new MdError('JOURNAL_CORRUPT', `Archived journal ${id}.json: ${error instanceof Error ? error.message : String(error)}`);
    }
  }
  // Resolves when `id` is saved again or after `ms` (command.apply waits on its job).
  private waitJob(id: string, ms: number) {
    return new Promise<void>(resolve => {
      const waiters = this.jobWaiters.get(id) ?? new Set<() => void>();
      this.jobWaiters.set(id, waiters);
      const done = () => { clearTimeout(timer); waiters.delete(done); if (!waiters.size && this.jobWaiters.get(id) === waiters) this.jobWaiters.delete(id); resolve(); };
      const timer = setTimeout(done, ms);
      waiters.add(done);
    });
  }
  private async save(job: Job) {
    for (const wake of [...(this.jobWaiters.get(job.operation_id) ?? [])]) wake();
    job.updated_at = Date.now();
    const copy = structuredClone(job);
    const durable = !(this.readOnly(job) && isReadJobId(job.operation_id));
    const write = (this.saves.get(job.operation_id) ?? Promise.resolve()).catch(() => {}).then(() => atomicJSON(path.join(this.journalDir(), `${job.operation_id}.json`), copy, durable));
    this.saves.set(job.operation_id, write);
    try { await write; }
    finally { if (this.saves.get(job.operation_id) === write) this.saves.delete(job.operation_id); }
  }
  private stepId(job: Pick<Job, 'operation_id' | 'commands'>, step: number) { return job.commands.length === 1 ? job.operation_id : `${job.operation_id}-s${step + 1}`; }
  private reserveHostIds(job: Pick<Job, 'operation_id' | 'commands'>) {
    const ids = job.commands.map((_, step) => this.stepId(job, step));
    for (const id of ids) if (this.hostOwners.has(id) && this.hostOwners.get(id) !== job.operation_id) throw new MdError('IDEMPOTENCY_CONFLICT', `Native operation ${id} is already reserved by another job`);
    for (const id of ids) this.hostOwners.set(id, job.operation_id);
  }
  private scheduleDrain() { if (!this.closing) void this.drain().catch(error => process.stderr.write(`${JSON.stringify(errorData(error))}\n`)); }
  private readOnly(job: Pick<Job, 'commands'>) { return job.commands.every(command => this.catalog.byKind.get(command.kind)?.mutating === false); }
  private settledAt(job: Job) {
    const timed = (job.dispatched_at ?? job.updated_at) + job.timeout_ms + HOST_RESULT_GRACE_MS + this.readGraceMs;
    return job.host_finished_at !== undefined ? Math.min(job.host_finished_at, timed) : timed;
  }
  // Every unknown job blocks mutations until md_job_resolve. Read-only commands may run
  // once each unknown job's native call has (very likely) returned.
  private writerState(now = Date.now()) {
    const blockers = [...this.jobs.values()].filter(job => job.status === 'unknown').sort((a, b) => a.created_at - b.created_at);
    if (!blockers.length) return { blocker: undefined, readsAllowed: true, readsAllowedAt: now };
    const readsAllowedAt = Math.max(...blockers.map(job => this.settledAt(job)));
    return { blocker: blockers[0], blockers, readsAllowed: !this.launches.size && readsAllowedAt <= now, readsAllowedAt };
  }
  private blockedError(readOnly: boolean) {
    const state = this.writerState();
    const blocker = state.blocker!;
    const ids = (state.blockers ?? []).map(job => job.operation_id);
    const wait = Math.max(0, Math.ceil((state.readsAllowedAt - Date.now()) / 1000));
    const reads = readOnly
      ? `Read-only commands are allowed again in about ${wait} s (once the uncertain native call has certainly returned).`
      : 'Mutations stay blocked until every unknown job is resolved.';
    return new MdError('WRITER_BLOCKED_UNKNOWN', `MD writer is blocked by unknown job ${blocker.operation_id}${ids.length > 1 ? ` (all unknown: ${ids.join(', ')})` : ''}. ${reads} Read md_state_get when allowed, compare it with the intended effect of ${blocker.operation_id} (md_job_get), then call md_job_resolve with resolution no_effect, applied or abandoned. Do not repeat the operation with a new ID.`, false, {
      blocking_operation_id: blocker.operation_id, unknown_operation_ids: ids, reads_allowed_at: new Date(state.readsAllowedAt).toISOString(),
      reads_allowed: state.readsAllowed, next_step: 'md_job_resolve',
    });
  }
  private blockedBy(job: Job) {
    if (job.status !== 'queued') return undefined;
    const state = this.writerState();
    if (!state.blocker || (this.readOnly(job) && state.readsAllowed)) return undefined;
    return { operation_id: state.blocker.operation_id, code: 'WRITER_BLOCKED_UNKNOWN', reads_allowed_at: new Date(state.readsAllowedAt).toISOString(), next_step: 'md_job_resolve' };
  }
  private snapshot(job: Job) {
    const { commands, ...rest } = job;
    const blocked = this.blockedBy(job);
    return { ...rest, command_kinds: commands.map(command => command.kind), step_count: commands.length, ...(blocked ? { blocked_by: blocked } : {}) };
  }

  async start(input: unknown, mode: 'queue' | 'apply' = 'queue') {
    if (this.closing) throw new MdError('BROKER_CLOSING', 'Broker is shutting down; reconnect and inspect the operation ID');
    const parsed = startSchema.parse(input);
    if (this.queue.length + this.pendingAdmissions >= 128 && !this.jobs.has(parsed.operation_id ?? '')) throw new MdError('QUEUE_FULL', 'Maximum 128 admitted or queued jobs');
    this.pendingAdmissions++;
    try { return await this.admit(parsed, mode); }
    finally { this.pendingAdmissions--; }
  }
  // Filesystem fields of catalog commands. Other *_path fields (e.g. USD prim paths such as
  // export.usd garment_prim_path) are not filesystem paths and are left to the schema.
  private static readonly FILE_KEYS = ['path', 'recovery_path', 'path_prefix', 'output_path', 'output_dir'];
  // Multi-action commands whose `path` is written only by these actions; for every other action
  // it is an input (workspace-wide), e.g. avatar.manage import_measurement or topstitch.style import.
  private static readonly PATH_OUTPUT_ACTIONS: Record<string, string[]> = {
    'avatar.manage': ['export_avt', 'export_pose'],
    'topstitch.style': ['export'],
    'fabric.manage': ['export', 'create_from_textures', 'combine'],
    'pattern.files': ['export_cpx', 'convert_json_to_cpx', 'snapshot_2d'],
    'project.manage': ['export_zpac', 'save_thumbnail', 'set_file_api_metadata'],
    'animation.timeline': ['export_video'],
  };
  private writeTarget(command: Command, key: string) {
    if (key !== 'path') return true; // recovery_path, path_prefix and output_* are always outputs.
    const outputs = Broker.PATH_OUTPUT_ACTIONS[command.kind];
    if (outputs) return outputs.includes(String(command.action));
    const schema = this.catalog.byKind.get(command.kind)?.input_schema as { properties?: Record<string, unknown> } | undefined;
    return ['document.save', 'checkpoint.create'].includes(command.kind) || /^(export|view|render|bake)\./.test(command.kind) || (!!schema?.properties && 'overwrite' in schema.properties);
  }
  // Inputs stay workspace-wide (confinePath); write targets must be inside artifacts/.
  private async confineCommand(command: Command) {
    for (const key of Broker.FILE_KEYS) {
      const value = command[key];
      if (typeof value !== 'string') continue;
      const write = this.writeTarget(command, key);
      if (key === 'path' || key === 'recovery_path' || path.isAbsolute(value)) {
        // A relative path/recovery_path (e.g. "artifacts/run/x.zprj") means the workspace; the command carries the absolute path.
        const candidate = path.isAbsolute(value) ? value : path.resolve(this.config.workspace, value);
        command[key] = write ? await confineArtifactPath(candidate, this.config) : await confinePath(candidate, this.config);
      } else if (write) {
        // Relative outputs (e.g. view.capture3d path_prefix "artifacts/captures/x") are resolved
        // against the workspace by the dispatcher; check them without changing the request.
        await confineArtifactPath(path.resolve(this.config.workspace, value), this.config);
      } else await confinePath(path.resolve(this.config.workspace, value), this.config);
    }
  }
  private async admit(parsed: z.infer<typeof startSchema>, mode: 'queue' | 'apply') {
    const commands = parsed.commands.map(command => this.catalog.validate(command));
    for (const command of commands) {
      const reason = this.config.unavailableCommands?.[command.kind];
      if (reason) throw new MdError('HOST_API_UNAVAILABLE', `${command.kind} cannot run on MD ${this.config.host.major}.${this.config.host.minor}.${this.config.host.patch}: ${reason}`, true, { kind: command.kind });
      const option = unavailableOption(this.config.unavailableOptions, command);
      if (option) throw new MdError('HOST_API_UNAVAILABLE', `${command.kind} ${option.what} cannot run on MD ${this.config.host.major}.${this.config.host.minor}.${this.config.host.patch}: ${option.reason}`, true, { kind: command.kind, option: option.what });
    }
    if (commands.some(command => this.catalog.byKind.get(command.kind)?.mutating) && (!parsed.document_id || !parsed.expected_observation)) {
      throw new MdError('STATE_PRECONDITION_REQUIRED', 'Read md_state_get first; mutations require its document_id and observation_id as expected_observation');
    }
    for (const command of commands) await this.confineCommand(command);
    const values: unknown[] = commands.length === 1 ? [commands[0]] : [{ kind: 'broker.batch', commands }, ...commands];
    const hashes = await canonicalHashes(values);
    const hash = hashes[0];
    // Without an explicit ID a mutation gets one derived from its arguments and state guards:
    // re-sending the same mutation after a client timeout finds the first job instead of
    // applying it twice. Reads stay unique per call.
    const mutating = commands.some(command => this.catalog.byKind.get(command.kind)?.mutating);
    const id = parsed.operation_id ?? (mutating
      ? `auto-${createHash('sha256').update(`${hash}\n${parsed.document_id}\n${parsed.expected_observation}`).digest('hex').slice(0, 40)}`
      : `job-${randomUUID()}`);
    const sameRequest = (job: Job) => job.arguments_hash === hash && job.requested_document_id === parsed.document_id && job.requested_observation === parsed.expected_observation;
    const existing = this.jobs.get(id);
    if (existing) {
      if (!sameRequest(existing)) throw new MdError('IDEMPOTENCY_CONFLICT', 'Operation ID already belongs to different arguments or state preconditions');
      if (existing.not_dispatched && ['failed', 'partial'].includes(existing.status)) await this.requeue(existing);
      return this.snapshot(existing);
    }
    const archived = await this.loadArchived(id);
    if (archived) {
      if (!sameRequest(archived)) throw new MdError('IDEMPOTENCY_CONFLICT', 'Operation ID already belongs to an archived job with different arguments or state preconditions');
      return { ...this.snapshot(archived), archived: true };
    }
    const draft = { operation_id: id, commands };
    // A host result left by an archived or removed job must never be mistaken for this one.
    for (let step = 0; step < commands.length; step++) {
      const stepId = this.stepId(draft, step);
      if (!(await lstat(path.join(this.config.runtimeDir, 'outbox', `${stepId}.json`)).then(() => true, () => false))) continue;
      try { await this.bridge.readResult(stepId, commands.length === 1 ? hash : hashes[step + 1]); }
      catch (error) { throw new MdError('IDEMPOTENCY_CONFLICT', `Native operation ${stepId} already has a different host result; choose a new operation_id (${errorData(error).code})`); }
    }
    // Re-check after the awaits above: a concurrent identical admission may have won.
    const raced = this.jobs.get(id);
    if (raced) {
      if (!sameRequest(raced)) throw new MdError('IDEMPOTENCY_CONFLICT', 'Operation ID already belongs to different arguments or state preconditions');
      if (raced.not_dispatched && ['failed', 'partial'].includes(raced.status)) await this.requeue(raced);
      return this.snapshot(raced);
    }
    const readOnly = commands.every(command => this.catalog.byKind.get(command.kind)?.mutating === false);
    const state = this.writerState();
    if (state.blocker && (!readOnly || (mode === 'apply' && !state.readsAllowed))) throw this.blockedError(readOnly);
    const job: Job = {
      operation_id: id, arguments_hash: hash, commands, document_id: parsed.document_id,
      expected_observation: parsed.expected_observation, timeout_ms: parsed.timeout_ms ?? this.config.timeoutMs,
      requested_document_id: parsed.document_id, requested_observation: parsed.expected_observation,
      status: 'queued', created_at: Date.now(), updated_at: Date.now(), cancel_requested: false, results: [],
    };
    this.reserveHostIds(job);
    this.jobs.set(id, job);
    try { await this.save(job); }
    catch (error) { this.jobs.delete(id); for (let step = 0; step < commands.length; step++) this.hostOwners.delete(this.stepId(job, step)); throw error; }
    this.queue.push(id); this.scheduleDrain();
    return this.snapshot(job);
  }
  // Resume a job whose failing step never reached MD (same ID, same arguments, same guards).
  // Completed steps are kept; only the remaining steps run.
  private async requeue(job: Job) {
    job.status = 'queued'; job.error = undefined; job.not_dispatched = undefined; job.cancel_requested = false;
    for (let step = job.results.length; step < job.commands.length; step++) await this.bridge.clearCancel(this.stepId(job, step));
    await this.save(job);
    if (!this.queue.includes(job.operation_id)) this.queue.push(job.operation_id);
    this.scheduleDrain();
  }
  async get(input: unknown) {
    const { operation_id } = idSchema.parse(input);
    // Reconciliation problems are recorded per job; they never hide another job's status.
    await this.reconcile().catch(error => process.stderr.write(`${JSON.stringify(errorData(error))}\n`));
    const job = this.jobs.get(operation_id);
    if (job) return this.snapshot(job);
    const archived = await this.loadArchived(operation_id);
    if (archived) return { ...this.snapshot(archived), archived: true };
    throw new MdError('JOB_NOT_FOUND', 'Unknown operation ID');
  }
  async cancel(input: unknown) {
    const { operation_id } = idSchema.parse(input);
    const job = this.jobs.get(operation_id);
    if (!job) throw new MdError('JOB_NOT_FOUND', 'Unknown operation ID');
    let cooperative = false;
    if (!terminal.has(job.status)) {
      job.cancel_requested = true;
      if (job.status === 'queued') job.status = 'cancelled';
      await this.save(job);
      // A running simulation/recording stops at its next chunk boundary and reports partial progress.
      const step = job.active_step;
      if (job.status === 'running' && step !== undefined && COOPERATIVE_CANCEL.has(job.commands[step]?.kind)) {
        await this.bridge.requestCancel(this.stepId(job, step)); cooperative = true;
      }
    }
    // For unknown jobs cancel only prevents resuming later batch steps; it cannot release the writer.
    return { ...this.snapshot(job), cancellation: job.status === 'cancelled' ? 'cancelled_before_dispatch' : job.status === 'unknown' ? 'remaining_steps_cancelled_outcome_still_unknown_use_md_job_resolve' : cooperative ? 'requested_running_step_stops_at_next_chunk' : job.cancel_requested ? 'requested_only_native_execution_cannot_be_interrupted' : 'already_completed' };
  }
  async resolve(input: unknown) {
    const { operation_id, resolution, note } = resolveSchema.parse(input);
    await this.reconcile().catch(() => {});
    const job = this.jobs.get(operation_id);
    if (!job) throw new MdError('JOB_NOT_FOUND', 'Unknown operation ID');
    if (job.status !== 'unknown') throw new MdError('JOB_NOT_UNKNOWN', `Only unknown jobs can be resolved; ${operation_id} is ${job.status}`);
    job.status = 'resolved'; job.resolution = resolution; job.resolved_at = Date.now();
    if (note !== undefined) job.note = note;
    await this.save(job);
    this.scheduleDrain();
    const state = this.writerState();
    return { ...this.snapshot(job), writer: state.blocker ? { blocked_by: state.blocker.operation_id, code: 'WRITER_BLOCKED_UNKNOWN' } : { blocked_by: null } };
  }
  async apply(input: unknown) {
    const { progress_key: key, ...request } = (input && typeof input === 'object' ? input : {}) as Record<string, unknown>;
    const progressKey = progressKeySchema.optional().parse(key);
    const started = await this.start(request, 'apply');
    const job = this.jobs.get(started.operation_id);
    if (!job || !progressKey) return this.applyWait(started, job);
    this.progressKeys.set(progressKey, job.operation_id);
    try {
      // The client gave up before the job was known: cancel it now, as job.abort would have.
      if (this.abortedKeys.delete(progressKey)) await this.cancel({ operation_id: job.operation_id });
      return await this.applyWait(started, job);
    } finally { this.progressKeys.delete(progressKey); }
  }
  // job.progress: the running step and, for chunked simulations, the native steps the dispatcher journaled.
  private async progress(input: unknown) {
    const { progress_key } = z.object({ progress_key: progressKeySchema }).strict().parse(input);
    const id = this.progressKeys.get(progress_key);
    const job = id ? this.jobs.get(id) : undefined;
    if (!job) return { progress_key, known: false };
    const step = job.active_step;
    let native: { completed: number; total: number; unit: 'simulation_steps' } | undefined;
    if (job.status === 'running' && step !== undefined && COOPERATIVE_CANCEL.has(job.commands[step]?.kind)) {
      const journal = await readFile(path.join(this.config.runtimeDir, 'dispatcher-journal', `${this.stepId(job, step)}.json`), 'utf8').then(JSON.parse, () => undefined);
      const completed = Number(journal?.steps_completed ?? journal?.completed_steps), total = Number(journal?.requested_steps);
      if (Number.isFinite(completed) && Number.isFinite(total) && total > 0) native = { completed: Math.min(completed, total), total, unit: 'simulation_steps' };
    }
    return { progress_key, known: true, operation_id: job.operation_id, status: job.status, steps_total: job.commands.length, steps_done: job.results.length,
      ...(step !== undefined ? { active_step: step, active_kind: job.commands[step]?.kind } : {}), ...(native ? { native } : {}) };
  }
  // job.abort: the MCP client cancelled its tools/call. Same effect as md_job_cancel on the job behind the key.
  private async abort(input: unknown) {
    const { progress_key } = z.object({ progress_key: progressKeySchema }).strict().parse(input);
    const id = this.progressKeys.get(progress_key);
    if (id) return this.cancel({ operation_id: id });
    const now = Date.now();
    for (const [key, at] of this.abortedKeys) if (now - at > ABORT_KEY_TTL_MS) this.abortedKeys.delete(key);
    this.abortedKeys.set(progress_key, now);
    return { progress_key, cancellation: 'pending_until_admitted' };
  }
  private async applyWait(started: Awaited<ReturnType<Broker['start']>>, job: Job | undefined) {
    if (!job) return started; // archived replay
    const deadline = Date.now() + Math.min(job.timeout_ms * job.commands.length + HOST_RESULT_GRACE_MS + 2000, APPLY_WAIT_MS);
    while (!terminal.has(job.status) && job.status !== 'unknown' && !this.closing && Date.now() < deadline) {
      const blocked = this.blockedBy(job);
      if (blocked && (!this.readOnly(job) || this.writerState().readsAllowedAt > deadline)) break;
      await this.waitJob(job.operation_id, 250);
    }
    // The status is set before its journal write: return once the final state is durable and
    // the drain loop released the writer, so a follow-up observation is not refused as busy.
    while (this.activeJobId === job.operation_id && !this.closing && Date.now() < deadline + 5000) await this.waitJob(job.operation_id, 20);
    await this.saves.get(job.operation_id)?.catch(() => {});
    return this.snapshot(job);
  }
  private async executeStep(job: Job, command: Command, step: number): Promise<HostResult | undefined> {
    const id = this.stepId(job, step);
    const [hash] = await canonicalHashes([command]);
    job.active_step = step; job.active_hash = hash; job.dispatched_at = Date.now(); job.host_finished_at = undefined;
    await this.save(job);
    const prior = await this.bridge.readResult(id, hash);
    if (prior) return prior;
    // A cancel file left by an earlier attempt of this step must not stop the new one.
    if (!job.cancel_requested) await this.bridge.clearCancel(id);
    if (job.cancel_requested || this.closing) {
      job.status = job.cancel_requested ? 'cancelled' : 'queued'; job.active_step = undefined; job.active_hash = undefined;
      if (job.status === 'queued') this.queue.unshift(job.operation_id);
      await this.save(job); return undefined;
    }
    const envelope: Envelope = {
      schema_version: '1', operation_id: id, arguments_hash: hash,
      expires_at: Math.floor((Date.now() + job.timeout_ms) / 1000), expected_host: this.config.host,
      allowed_roots: this.config.allowedRoots, command,
      document_id: job.document_id, expected_observation: job.expected_observation,
    };
    // Save intent before handing the request to the host. Any ambiguity blocks the writer.
    let launchError: unknown;
    job.dispatched_at = Date.now();
    let deadline = Date.now() + job.timeout_ms + HOST_RESULT_GRACE_MS;
    // The host's window starts at the hand-off: an autostart of the persistent bridge or a
    // slow helper must not shorten it, and read-only grace is measured from the hand-off.
    let hostPid: number | undefined;
    const launch = this.bridge.launch(envelope).then(pid => { hostPid = pid; job.dispatched_at = Date.now(); deadline = Math.max(deadline, job.dispatched_at + job.timeout_ms + HOST_RESULT_GRACE_MS); }, error => { launchError = error; });
    this.launches.add(launch);
    void launch.finally(() => { this.launches.delete(launch); this.scheduleDrain(); });
    let hostCheckedAt = Date.now();
    while (Date.now() < deadline) {
      const response = await this.bridge.readResult(id, hash);
      if (response) { await launch; await this.bridge.clearCancel(id); return response; }
      // MD quit or crashed mid-step: decide within about a second instead of waiting out the timeout.
      if (hostPid !== undefined && Date.now() - hostCheckedAt >= HOST_CHECK_MS) {
        hostCheckedAt = Date.now();
        if (!processAlive(hostPid)) {
          const last = await this.bridge.readResult(id, hash);
          if (last) { await this.bridge.clearCancel(id); return last; }
          // Never let a restarted MD pick this request up later.
          await this.bridge.withdrawRequest(envelope);
          if (!(await this.hostStarted(id))) {
            job.status = job.results.length ? 'partial' : 'failed'; job.not_dispatched = true;
            job.error = { code: 'HOST_EXITED', message: 'Marvelous Designer exited before this step reached a native call; nothing ran. Restart MD, then retry with the same operation_id.' };
            job.active_step = undefined; job.active_hash = undefined;
            await this.save(job); return undefined;
          }
          job.error = { code: 'HOST_EXITED', message: 'Marvelous Designer exited while this step was executing; its effect is unknown and the unsaved scene is gone. Restart MD, read md_state_get, then md_job_resolve (usually abandoned). Do not repeat the operation with a new ID.' };
          // The process is gone, so no native call of this step can still be running: reads may resume at once.
          job.host_finished_at = Date.now();
          break;
        }
      }
      if (launchError) {
        job.error = errorData(launchError);
        if (launchError instanceof MdError && launchError.predispatch) {
          // Earlier batch steps may have succeeded: then the batch is partial, never failed.
          job.status = job.results.length ? 'partial' : 'failed'; job.not_dispatched = true;
          job.active_step = undefined; job.active_hash = undefined;
          await this.save(job); return undefined;
        }
        // A helper failure can occur after clicking Run. Do not assume native execution stopped.
        break;
      }
      // The outbox watch (FSEvents via libuv) batches events that follow within 50 ms of an earlier one,
      // which delayed results of back-to-back steps by ~45 ms. A cheap lstat every 5 ms during the
      // first second of a step (when most results arrive) bounds that; later steps fall back to 100 ms.
      const elapsed = Date.now() - (job.dispatched_at ?? Date.now());
      await this.bridge.waitOutbox(Math.max(1, Math.min(elapsed < 1000 ? 5 : elapsed < 5000 ? 20 : 100, deadline - Date.now())));
    }
    void launch;
    job.status = 'unknown';
    const lastCall = await lastNativeCall(this.config.runtimeDir, id);
    job.error ??= { code: 'EXECUTION_TIMEOUT', message: 'MD completion is unknown; writer paused pending a late result. Do not repeat this operation with a new ID. Inspect state, then md_job_resolve.'
      + (lastCall ? ` Last native call before the timeout: ${lastCall.call} (a host crash or modal dialog there is likely).` : ''), ...(lastCall ? { details: { last_native_call: lastCall } } : {}) };
    await this.save(job); return undefined;
  }
  // FIFO normally. While an unknown job blocks the writer, only fully read-only jobs may
  // run, and only after every unknown job's native call has certainly returned.
  private nextRunnable(): Job | undefined {
    const state = this.writerState();
    if (!state.blocker) {
      while (this.queue.length) {
        const job = this.jobs.get(this.queue.shift()!);
        if (job?.status === 'queued') return job;
      }
      return undefined;
    }
    if (!state.readsAllowed) return undefined;
    const index = this.queue.findIndex(id => { const job = this.jobs.get(id); return job?.status === 'queued' && this.readOnly(job); });
    return index < 0 ? undefined : this.jobs.get(this.queue.splice(index, 1)[0]);
  }
  // A host refusal that provably ran nothing (no dispatcher journal for the step) is not committed as a
  // step result: its outbox file moves to outbox-refused/ so that a retry with the same operation_id
  // dispatches the step again instead of replaying the refusal forever.
  private async setAsideRefusal(job: Job, step: number, result: HostResult) {
    const id = this.stepId(job, step);
    if (!notExecuted(result) || await this.hostStarted(id)) return false;
    await privateDirectory(path.join(this.config.runtimeDir, 'outbox-refused'));
    await rename(path.join(this.config.runtimeDir, 'outbox', `${id}.json`), path.join(this.config.runtimeDir, 'outbox-refused', `${id}-${Date.now()}.json`)).catch(() => {});
    job.active_step = undefined; job.active_hash = undefined; job.host_finished_at = undefined;
    job.status = job.results.length ? 'partial' : 'failed'; job.error = result.error; job.not_dispatched = true;
    return true;
  }
  // The dispatcher creates runtime/dispatcher-journal/<id>.json exclusively before the first native
  // mutation of a step; without it no native call of the step can have changed MD.
  private hostStarted(id: string) {
    return lstat(path.join(this.config.runtimeDir, 'dispatcher-journal', `${id}.json`)).then(() => true, (error: NodeJS.ErrnoException) => error.code !== 'ENOENT');
  }
  private async drain() {
    if (this.draining || this.launches.size || this.closing) return;
    this.draining = true;
    try {
      let job: Job | undefined;
      while (!this.launches.size && !this.closing && (job = this.nextRunnable())) {
        this.activeJobId = job.operation_id;
        // Not saved here: executeStep saves the step intent (status running + active step) before the hand-off.
        job.status = 'running';
        try {
          for (let i = job.results.length; i < job.commands.length; i++) {
            if (job.cancel_requested) { job.status = 'cancelled'; break; }
            if (this.closing) { job.status = 'queued'; this.queue.unshift(job.operation_id); break; }
            const response = await this.executeStep(job, job.commands[i], i);
            if (!response) break;
            if (response.status === 'unknown') { job.status = 'unknown'; job.error = response.error; job.host_finished_at = Date.now(); break; }
            if (await this.setAsideRefusal(job, i, response)) break;
            job.results.push(response); job.active_step = undefined; job.active_hash = undefined;
            if (response.status !== 'succeeded') {
              job.status = response.status === 'partial' || job.results.length > 1 ? 'partial' : 'failed';
              job.error = response.error; break;
            }
            const after = response.after as { observation_id?: string; document_id?: string } | undefined;
            if (after?.observation_id) job.expected_observation = after.observation_id;
            if (after?.document_id) job.document_id = after.document_id;
            // The final save after the loop commits the last step.
            if (i < job.commands.length - 1) await this.save(job);
          }
          if (job.status === 'running') job.status = 'succeeded';
        } catch (error) {
          job.status = job.active_step !== undefined ? 'unknown' : job.results.length ? 'partial' : 'failed'; job.error = errorData(error);
        }
        await this.save(job);
        this.activeJobId = undefined;
        for (const wake of [...(this.jobWaiters.get(job.operation_id) ?? [])]) wake();
      }
    } finally { this.draining = false; this.activeJobId = undefined; }
  }
  async reconcile() {
    if (!this.reconciliation) this.reconciliation = this.reconcileOnce().finally(() => { this.reconciliation = undefined; });
    return this.reconciliation;
  }
  private async reconcileJob(job: Job) {
    const step = job.active_step!;
    const id = this.stepId(job, step);
    let result: HostResult | undefined;
    try { result = await this.bridge.readResult(id, job.active_hash!); }
    catch (error) {
      const failure = errorData(error);
      if (job.reconcile_error?.code !== failure.code || job.reconcile_error?.message !== failure.message) {
        job.reconcile_error = { ...failure, at: Date.now() }; await this.save(job);
      }
      return;
    }
    if (job.reconcile_error) { job.reconcile_error = undefined; if (!result) await this.save(job); }
    if (!result) return;
    if (await this.setAsideRefusal(job, step, result)) { await this.save(job); this.scheduleDrain(); return; }
    if (result.status === 'unknown') {
      // The host's own final verdict: it returned, but cannot prove the effect. Stays blocked.
      if (job.host_finished_at === undefined) { job.host_finished_at = Date.now(); job.error = result.error ?? job.error; await this.save(job); }
      return;
    }
    job.results.push(result); job.active_step = undefined; job.active_hash = undefined;
    job.error = result.error; job.host_finished_at = undefined;
    const after = result.after as { observation_id?: string; document_id?: string } | undefined;
    if (after?.observation_id) job.expected_observation = after.observation_id;
    if (after?.document_id) job.document_id = after.document_id;
    // Resume only remaining batch steps, never replay the step whose result arrived late.
    if (result.status === 'succeeded' && job.results.length < job.commands.length && !job.cancel_requested) {
      job.status = 'queued'; this.queue.unshift(job.operation_id);
    } else job.status = result.status === 'succeeded' ? job.results.length < job.commands.length ? 'cancelled' : 'succeeded' : result.status === 'partial' || job.results.length > 1 ? 'partial' : 'failed';
    await this.save(job);
  }
  private async reconcileOnce() {
    for (const job of this.jobs.values()) {
      if (job.status !== 'unknown' || job.active_step === undefined || !job.active_hash) continue;
      // One unreadable, oversized or mismatched result must not stall every other job.
      try { await this.reconcileJob(job); }
      catch (error) { process.stderr.write(`${JSON.stringify({ operation_id: job.operation_id, ...errorData(error) })}\n`); }
    }
    await this.releaseSettledReads();
    this.scheduleDrain();
  }
  // An unknown job made only of read-only commands cannot have changed the scene. Once its native
  // call has certainly returned (the same point at which reads are allowed again) it no longer needs
  // a manual md_job_resolve to unblock mutations; the observation guards still catch any change.
  private async releaseSettledReads(now = Date.now()) {
    for (const job of this.jobs.values()) {
      if (job.status !== 'unknown' || !this.readOnly(job) || this.settledAt(job) > now) continue;
      job.status = 'resolved'; job.resolution = 'abandoned'; job.resolved_at = now;
      job.note = 'Auto-resolved by the broker: read-only commands cannot change the scene and the uncertain native call has returned.';
      await this.save(job);
    }
  }
  // Adapter code the broker executes or validates against: compiled sources and the catalog.
  private async codeFingerprint() {
    // config/local.json holds the broker's machine-local settings (helper mode, autostart); config/host.json the host
    // version and the commands/options it refuses as unavailable.
    const files = ['dist/broker.js', 'dist/bridge.js', 'dist/catalog.js', 'dist/config.js', 'bridge/commands.json', 'config/local.json', 'config/host.json'];
    const stamps = await Promise.all(files.map(file => lstat(path.join(this.config.workspace, file)).then(info => `${file}:${info.mtimeMs}:${info.size}`, () => `${file}:missing`)));
    return stamps.join('|');
  }
  private idle() {
    return !this.draining && !this.launches.size && !this.pendingAdmissions && !this.queue.length && ![...this.jobs.values()].some(job => job.status === 'running' || job.status === 'queued');
  }
  private async restartIfCodeChanged() {
    if (!this.restartOnCodeChange || this.closing || Date.now() - this.codeCheckedAt < 5000) return;
    this.codeCheckedAt = Date.now();
    if (!this.idle() || (await this.codeFingerprint()) === this.codeStamp || !this.idle()) return;
    process.stderr.write(`${JSON.stringify({ event: 'restart_for_code_change', pid: process.pid, at: new Date().toISOString() })}\n`);
    await this.close();
    process.exit(0);
  }
  async status() {
    const state = this.writerState();
    return {
      writer_blocked: !!state.blocker, blocked_by: state.blocker?.operation_id ?? null,
      reads_allowed: state.readsAllowed, queue_length: this.queue.length,
      persistent_bridge: await this.bridge.persistentStatus().catch(error => ({ available: false, reason: errorData(error).code })),
      broker: { pid: process.pid, started_at: new Date(this.startedAt).toISOString(), helper_dispatch: !!this.config.helperDispatch, persistent_autostart: !!this.config.persistentAutostart, helper_mode: this.config.helperMode ?? 'direct' },
    };
  }
  async handle(method: string, input: unknown): Promise<unknown> {
    switch (method) {
      case 'ping': return { ok: true, pid: process.pid, ...(await this.status()) };
      case 'job.start': return this.start(input);
      case 'job.get': return this.get(input);
      case 'job.cancel': return this.cancel(input);
      case 'job.progress': return this.progress(input);
      case 'job.abort': return this.abort(input);
      case 'job.resolve': return this.resolve(input);
      case 'bridge.status': return this.status();
      case 'bridge.stop': {
        if (this.closing) throw new MdError('BROKER_CLOSING', 'Broker is shutting down');
        // Never stop the loop between claiming a request and its pickup.
        if (this.draining || this.launches.size) throw new MdError('APP_BUSY', 'A job is executing; stop the persistent bridge after it finishes');
        return { ...(await this.bridge.stopPersistent()), note: 'The bridge stops at its next idle tick. It stays stopped for this MD session until md_bridge_start (or the plug-in entry) starts it again.' };
      }
      case 'bridge.start': {
        if (this.closing) throw new MdError('BROKER_CLOSING', 'Broker is shutting down');
        return this.bridge.startPersistent();
      }
      case 'command.apply': return this.apply(input);
      case 'ui.info': return { ...(await this.bridge.helper('info')), persistent_bridge: (await this.status()).persistent_bridge };
      // Read-only AX inspection stays available while a job runs or the writer is blocked:
      // that is exactly when a modal dialog may need to be inspected.
      case 'ui.inspect': {
        if (this.closing) throw new MdError('BROKER_CLOSING', 'Broker is shutting down');
        const observed = await this.bridge.helper('inspect');
        const dialogs = parseDialogs(observed.dialogs);
        const { persistent_bridge, ...writer } = await this.status();
        return { ...observed, ...(dialogs ? { dialogs: dialogs.map(annotateDialog) } : { dialog_answering: 'unavailable: this Swift helper reports no dialog fingerprints; rebuild it (sh native/build.sh) and grant Accessibility again' }), persistent_bridge, writer };
      }
      // Like ui.inspect, allowed while a job runs or the writer is blocked: a modal dialog is exactly what blocks them.
      case 'ui.dialog.answer': return this.answerDialog(input);
      case 'ui.capture': return this.observe(async () => {
        const parsed = z.object({ path: z.string() }).strict().parse(input);
        const file = await confineArtifactPath(parsed.path, this.config);
        if (!file.toLowerCase().endsWith('.png')) throw new MdError('INVALID_PATH', 'Capture requires a .png path');
        return this.bridge.helper('capture', [file]);
      });
      default: throw new MdError('METHOD_NOT_FOUND', 'Unknown broker method');
    }
  }
  // One answer at a time. The decision is made on a fresh inspection (src/dialog.ts) and the helper re-checks
  // the fingerprint and button at press time, so an answer never reaches a dialog the caller did not inspect.
  private dialogQueue: Promise<unknown> = Promise.resolve();
  answerDialog(input: unknown) {
    const request = dialogAnswerSchema.parse(input);
    const run = this.dialogQueue.then(() => this.answerDialogOnce(request));
    this.dialogQueue = run.catch(() => {});
    return run;
  }
  private async answerDialogOnce(request: DialogAnswerRequest) {
    if (this.closing) throw new MdError('BROKER_CLOSING', 'Broker is shutting down');
    const observed = await this.bridge.helper('inspect');
    const dialogs = parseDialogs(observed.dialogs);
    if (!dialogs) throw new MdError('HELPER_OUTDATED', 'The Swift helper reports no dialog fingerprints; rebuild it with sh native/build.sh and grant Accessibility again');
    const asked = { fingerprint: request.fingerprint, action: request.action, button: request.button ?? null, confirm: request.confirm };
    let decision;
    try { decision = decideDialogAnswer(dialogs, request); }
    catch (error) { await this.dialogJournal({ event: 'refused', ...asked, error: errorData(error) }); throw error; }
    const dialog = { title: decision.dialog.title, texts: decision.dialog.texts.slice(0, 10), buttons: decision.dialog.buttons.map(button => button.title) };
    await this.dialogJournal({ event: 'pressing', ...asked, dialog, classification: decision.classification });
    let answered: Record<string, unknown>;
    // '_' fills the button slot for escape: `open --args` may drop an empty argument.
    try { answered = await this.bridge.helper('dialog-answer', [request.fingerprint, decision.mode, decision.button ?? '_']); }
    catch (error) { await this.dialogJournal({ event: 'failed', ...asked, error: errorData(error) }); throw error; }
    const gone = answered.dialog_gone === true;
    await this.dialogJournal({ event: gone ? 'answered' : 'pressed_still_open', ...asked, pressed: answered.pressed });
    const remaining = parseDialogs(answered.remaining_dialogs);
    const { persistent_bridge, ...writer } = await this.status();
    return { status: gone ? 'answered' : 'pressed_dialog_still_open', dialog, pressed: answered.pressed, dialog_gone: gone, classification: decision.classification,
      remaining_dialogs: remaining ? remaining.map(annotateDialog) : answered.remaining_dialogs, persistent_bridge, writer,
      journal: 'runtime/ui-dialog-journal.jsonl' };
  }
  private async dialogJournal(entry: Record<string, unknown>) {
    const file = path.join(this.config.runtimeDir, 'ui-dialog-journal.jsonl');
    const info = await lstat(file).catch(() => undefined);
    if (info && (!info.isFile() || info.isSymbolicLink())) throw new MdError('UNSAFE_RUNTIME', 'The dialog journal must be a regular file');
    if (info && info.size > 1024 * 1024) await rename(file, `${file}.1`);
    const handle = await open(file, 'a', 0o600);
    try { await handle.write(`${JSON.stringify({ at: new Date().toISOString(), ...entry })}\n`); await handle.sync(); }
    finally { await handle.close(); }
  }
  private async observe(action: () => Promise<unknown>) {
    if (this.closing) throw new MdError('BROKER_CLOSING', 'Broker is shutting down');
    const state = this.writerState();
    if (state.blocker && !state.readsAllowed) throw this.blockedError(true);
    // A job that is just finishing (journal write, launch cleanup) gets a moment before refusing.
    for (const until = Date.now() + 3000; (this.draining || this.launches.size) && !this.closing && Date.now() < until;) await delay(20);
    if (this.draining || this.launches.size) throw new MdError('APP_BUSY', 'MD writer is currently occupied');
    this.draining = true;
    try { return await action(); }
    finally { this.draining = false; this.scheduleDrain(); }
  }
  private async lockIsStale(prior: { pid: number; started?: unknown; command?: unknown }) {
    if (!processAlive(prior.pid)) return true;
    const identity = await processIdentity(prior.pid);
    if (!identity) return false; // Cannot prove reuse; keep the lock.
    if (!isNode(identity.executable)) return true;
    if (typeof prior.started === 'string' && typeof prior.command === 'string') return identity.started !== prior.started || identity.command !== prior.command;
    // Legacy lock without identity: only a node process running dist/broker.js may own it.
    return !identity.command.includes('dist/broker.js');
  }
  // The startup gate serializes lock recovery. A gate left by a crashed starter is cleared
  // when its owner is gone or it is older than 60 s.
  private async clearStaleGate(gate: string) {
    let info;
    try { info = await lstat(gate); }
    catch (error) { if ((error as NodeJS.ErrnoException).code === 'ENOENT') return true; throw error; }
    if (!info.isFile() || info.isSymbolicLink() || info.size > 1024) return false;
    let pid: number | undefined;
    try { const owner = JSON.parse(await readFile(gate, 'utf8')); if (Number.isSafeInteger(owner?.pid) && owner.pid > 0) pid = owner.pid; } catch {}
    const stale = Date.now() - info.mtimeMs > 60000 || (pid !== undefined && pid !== process.pid && !processAlive(pid));
    if (!stale) return false;
    const again = await lstat(gate).catch(() => undefined);
    if (!again) return true;
    if (again.ino !== info.ino || again.mtimeMs !== info.mtimeMs) return false;
    await unlink(gate).catch(() => {});
    return true;
  }
  private async acquireLock() {
    const lock = path.join(this.config.runtimeDir, 'broker.lock');
    // Serialize stale-lock recovery too; an unchecked unlink can remove a new owner's lock.
    const gate = path.join(this.config.runtimeDir, 'broker.startup.lock');
    const openGate = () => open(gate, 'wx', 0o600);
    let gateHandle;
    try { gateHandle = await openGate(); }
    catch (error) {
      if ((error as NodeJS.ErrnoException).code !== 'EEXIST') throw error;
      if (await this.clearStaleGate(gate)) {
        try { gateHandle = await openGate(); }
        catch (retry) { if ((retry as NodeJS.ErrnoException).code !== 'EEXIST') throw retry; }
      }
      if (!gateHandle) throw new MdError('BROKER_STARTING', 'Another broker is acquiring the writer. A broker.startup.lock older than 60 s or owned by a dead process is cleared automatically.');
    }
    try {
      await gateHandle.writeFile(JSON.stringify({ pid: process.pid })); await gateHandle.sync();
      const claim = async () => {
        const handle = await open(lock, 'wx', 0o600); this.hasLock = true;
        try {
          const identity = await processIdentity(process.pid);
          await handle.writeFile(JSON.stringify({ pid: process.pid, ...(identity ? { started: identity.started, command: identity.command } : {}) })); await handle.sync();
        } finally { await handle.close(); }
      };
      try { await claim(); }
      catch (error) {
        if ((error as NodeJS.ErrnoException).code !== 'EEXIST') throw error;
        let prior: { pid: number; started?: unknown; command?: unknown };
        try {
          const info = await lstat(lock);
          if (!info.isFile() || info.isSymbolicLink() || info.size > 16 * 1024) throw new Error('Invalid lock file');
          prior = JSON.parse(await readFile(lock, 'utf8'));
        } catch { throw new MdError('BROKER_LOCK_INVALID', 'Broker lock is unreadable or unsafe; inspect it manually'); }
        if (!Number.isSafeInteger(prior?.pid) || prior.pid <= 0) throw new MdError('BROKER_LOCK_INVALID', 'Broker lock requires a positive process ID');
        if (prior.pid === process.pid || !(await this.lockIsStale(prior))) throw new MdError('BROKER_ALREADY_RUNNING', `Broker process ${prior.pid} owns the writer`);
        await unlink(lock); await claim();
      }
    } catch (error) {
      if (this.hasLock) { await unlink(lock).catch(() => {}); this.hasLock = false; }
      throw error;
    } finally {
      await gateHandle.close(); await unlink(gate);
    }
  }
  async listen() {
    await privateDirectory(this.config.runtimeDir);
    try { await this.acquireLock(); await this.prepare();
    try { await unlink(this.config.socketPath); } catch (error) { if ((error as NodeJS.ErrnoException).code !== 'ENOENT') throw error; }
    this.server = createServer(socket => this.connection(socket));
    await new Promise<void>((resolve, reject) => { this.server!.once('error', reject); this.server!.listen(this.config.socketPath, resolve); });
    await chmod(this.config.socketPath, 0o600);
    this.codeStamp = await this.codeFingerprint();
    this.reconcileTimer = setInterval(() => {
      void this.reconcile().catch(error => process.stderr.write(`${JSON.stringify(errorData(error))}\n`));
      void this.restartIfCodeChanged().catch(() => {});
      void this.rotateLive().catch(error => process.stderr.write(`${JSON.stringify(errorData(error))}\n`));
    }, 1000);
    await this.reconcile();
    } catch (error) { await this.close(); throw error; }
  }
  private connection(socket: Socket) {
    // A batch may carry 16 commands of up to 128 KiB each.
    const reader = new JsonLineReader(4 * 1024 * 1024, 'request'); let handled = false;
    this.sockets.add(socket); socket.once('close', () => this.sockets.delete(socket));
    socket.setTimeout(130000, () => socket.destroy());
    socket.on('error', () => {});
    socket.on('data', chunk => {
      if (handled) return;
      let frame: string | undefined;
      try { frame = reader.push(chunk); }
      catch (error) { socket.end(JSON.stringify({ error: errorData(error) }) + '\n'); handled = true; return; }
      if (frame === undefined) return;
      handled = true;
      void (async () => {
        try {
          const request = z.object({ method: z.string().max(40), params: z.unknown().optional() }).strict().parse(JSON.parse(frame));
          socket.end(JSON.stringify({ result: await this.handle(request.method, request.params ?? {}) }) + '\n');
        } catch (error) { socket.end(JSON.stringify({ error: errorData(error) }) + '\n'); }
      })();
    });
  }
  async close() {
    if (!this.closeTask) this.closeTask = this.closeOnce();
    return this.closeTask;
  }
  private async closeOnce() {
    this.closing = true;
    if (this.reconcileTimer) clearInterval(this.reconcileTimer);
    // Complete the current native step, keep remaining jobs durable, then relinquish the writer.
    while (this.draining || this.pendingAdmissions) await delay(20);
    if (this.reconciliation) await this.reconciliation.catch(() => {});
    await Promise.allSettled([...this.launches, ...this.saves.values()]);
    this.bridge.close();
    for (const socket of this.sockets) socket.destroy();
    if (this.server?.listening) await new Promise<void>(resolve => this.server!.close(() => resolve()));
    if (this.hasLock) {
      await unlink(path.join(this.config.runtimeDir, 'broker.lock')).catch(() => {});
      await unlink(this.config.socketPath).catch(() => {}); this.hasLock = false;
    }
  }
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const config = loadConfig(); const broker = new Broker(config, await Catalog.load(config));
  broker.restartOnCodeChange = true;
  const shutdown = () => { void broker.close().then(() => process.exit(0)); };
  process.on('SIGINT', shutdown); process.on('SIGTERM', shutdown);
  await broker.listen();
}
