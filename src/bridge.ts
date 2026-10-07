import { execFile } from 'node:child_process';
import { readFile, open, mkdir, chmod, rename, lstat, realpath, unlink } from 'node:fs/promises';
import { constants, existsSync, watch, type FSWatcher } from 'node:fs';
import path from 'node:path';
import { createHash, randomUUID } from 'node:crypto';
import { isWithin, MdError, type Config } from './config.js';
import type { Command } from './catalog.js';

// Node's FileHandle.sync() is F_FULLFSYNC on macOS (~4 ms, twice per write). Durable writes are
// kept for state that must survive a power loss (mutation intent and outcome); hand-off files
// (inbox request, claim, dispatch evidence) and read-only job journals are still written
// atomically (temp file + rename) but without the drive-cache flush: after a power loss MD is
// gone too, and a lost read-only journal cannot hide a scene change.
export async function atomicJSON(file: string, data: unknown, durable = true) {
  const temp = `${file}.${randomUUID()}.tmp`;
  try {
    const handle = await open(temp, 'wx', 0o600);
    try { await handle.writeFile(JSON.stringify(data)); if (durable) await handle.sync(); }
    finally { await handle.close(); }
    await rename(temp, file);
    if (!durable) return;
    const directory = await open(path.dirname(file), 'r');
    try { await directory.sync(); } finally { await directory.close(); }
  } finally { await unlink(temp).catch(() => {}); }
}

// Byte-identical to the dispatcher's canonical_hash: hashlib.sha256(json.dumps(v,
// sort_keys=True, separators=(',',':'), ensure_ascii=True, allow_nan=False)) of the value
// Python reads back from our JSON.stringify output. Computed in-process: no Python spawn
// per admission and step. tests/broker.mjs cross-checks it against CPython.

// Python float repr ('r' format, Py_DTSF_ADD_DOT_0): shortest round-trip digits, exponent
// notation when the decimal exponent is < -4 or >= 16, exponents with sign and two digits.
function pythonFloat(value: number): string {
  const [mantissa, exponentText] = value.toExponential().split('e');
  const negative = mantissa.startsWith('-');
  const digits = mantissa.replace('-', '').replace('.', '');
  const exponent = Number(exponentText);
  const sign = negative ? '-' : '';
  if (exponent < -4 || exponent >= 16) {
    const body = digits.length > 1 ? `${digits[0]}.${digits.slice(1)}` : digits;
    return `${sign}${body}e${exponent < 0 ? '-' : '+'}${String(Math.abs(exponent)).padStart(2, '0')}`;
  }
  const point = exponent + 1;
  if (point <= 0) return `${sign}0.${'0'.repeat(-point)}${digits}`;
  if (point >= digits.length) return `${sign}${digits}${'0'.repeat(point - digits.length)}.0`;
  return `${sign}${digits.slice(0, point)}.${digits.slice(point)}`;
}
function pythonNumber(value: number): string {
  if (!Number.isFinite(value)) throw new MdError('HASH_FAILED', 'Non-finite numbers are not canonical JSON');
  // JSON.stringify writes integral values below 1e21 without '.' or exponent: Python reads an int.
  return Number.isInteger(value) && Math.abs(value) < 1e21 ? String(value === 0 ? 0 : value) : pythonFloat(value);
}
const ESCAPES: Record<string, string> = { '"': '\\"', '\\': '\\\\', '\n': '\\n', '\r': '\\r', '\t': '\\t', '\b': '\\b', '\f': '\\f' };
function pythonString(value: string): string {
  let out = '"';
  for (let i = 0; i < value.length; i++) {
    const char = value[i]; const code = value.charCodeAt(i);
    if (ESCAPES[char]) out += ESCAPES[char];
    else if (code < 0x20 || code > 0x7e) out += `\\u${code.toString(16).padStart(4, '0')}`;
    else out += char;
  }
  return `${out}"`;
}
// Python sorts str keys by code point; JS default sort compares UTF-16 code units.
function byCodePoint(a: string, b: string) {
  const left = [...a]; const right = [...b];
  for (let i = 0; i < Math.min(left.length, right.length); i++) {
    const diff = left[i].codePointAt(0)! - right[i].codePointAt(0)!;
    if (diff) return diff;
  }
  return left.length - right.length;
}
export function canonicalJSON(value: unknown): string {
  if (value === null || value === undefined) return 'null';
  if (typeof value === 'boolean') return value ? 'true' : 'false';
  if (typeof value === 'number') return pythonNumber(value);
  if (typeof value === 'string') return pythonString(value);
  if (Array.isArray(value)) return `[${value.map(item => canonicalJSON(item === undefined || typeof item === 'function' ? null : item)).join(',')}]`;
  if (typeof value === 'object') {
    const entries = Object.entries(value as Record<string, unknown>).filter(([, item]) => item !== undefined && typeof item !== 'function');
    return `{${entries.sort(([a], [b]) => byCodePoint(a, b)).map(([key, item]) => `${pythonString(key)}:${canonicalJSON(item)}`).join(',')}}`;
  }
  throw new MdError('HASH_FAILED', `Unsupported value type ${typeof value}`);
}
export async function canonicalHashes(values: unknown[]): Promise<string[]> {
  return values.map(value => createHash('sha256').update(canonicalJSON(JSON.parse(JSON.stringify(value) ?? 'null'))).digest('hex'));
}

export async function canonicalHash(command: unknown): Promise<string> {
  return (await canonicalHashes([command]))[0];
}

const PROTECTED_METADATA = ['.git', '.agents', '.codex', '.aws'];
const ADAPTER_DIRECTORIES = ['bridge', 'src', 'dist', 'bin', 'build', 'native', 'config', 'capabilities', 'qa', 'tests', 'node_modules'];

// Input paths (open/import/texture sources, QA): anywhere inside the workspace except
// adapter sources, runtime and protected metadata.
export async function confinePath(candidate: string, config: Config): Promise<string> {
  if (!path.isAbsolute(candidate) || candidate.includes('\0')) throw new MdError('PATH_DENIED', 'Paths must be absolute');
  const normalized = path.resolve(candidate);
  if (path.relative(config.workspace, normalized).split(path.sep).some(part => PROTECTED_METADATA.includes(part.toLowerCase()))) throw new MdError('PATH_DENIED', 'Protected workspace metadata is not an artifact path');
  if (!config.allowedRoots.some(root => isWithin(normalized, root))) throw new MdError('PATH_DENIED', 'Path is outside allowed workspace roots');
  let current = normalized;
  const missing: string[] = [];
  while (true) {
    try { await lstat(current); break; }
    catch (error) {
      if ((error as NodeJS.ErrnoException).code !== 'ENOENT') throw error;
      missing.unshift(path.basename(current)); current = path.dirname(current);
    }
  }
  const resolved = path.join(await realpath(current), ...missing);
  const realRoots = await Promise.all(config.allowedRoots.map(root => realpath(root)));
  if (!realRoots.some(root => isWithin(resolved, root))) throw new MdError('PATH_DENIED', 'Path resolves outside allowed roots through a symlink');
  if (path.relative(await realpath(config.workspace), resolved).split(path.sep).some(part => PROTECTED_METADATA.includes(part.toLowerCase()))) throw new MdError('PATH_DENIED', 'Path resolves into protected workspace metadata');
  if (ADAPTER_DIRECTORIES.some(directory => isWithin(resolved.toLowerCase(), path.join(config.workspace, directory).toLowerCase())) || isWithin(resolved.toLowerCase(), config.runtimeDir.toLowerCase())) {
    throw new MdError('PATH_DENIED', 'Artifacts cannot replace adapter source or runtime files');
  }
  return resolved;
}

// Write targets (save/export/checkpoint/recovery/capture outputs) and inline image
// sources: only below <workspace>/artifacts/, never evidence/, docs/, research/ or scripts/.
export async function confineArtifactPath(candidate: string, config: Config): Promise<string> {
  const resolved = await confinePath(candidate, config);
  const artifacts = path.join(config.workspace, 'artifacts');
  let realArtifacts: string;
  try { realArtifacts = await realpath(artifacts); }
  catch (error) {
    if ((error as NodeJS.ErrnoException).code !== 'ENOENT') throw error;
    realArtifacts = path.join(await realpath(config.workspace), 'artifacts');
  }
  if (resolved === realArtifacts || !isWithin(resolved, realArtifacts)) throw new MdError('PATH_DENIED', `Write targets must be inside ${artifacts}${path.sep} (got ${candidate})`);
  return resolved;
}

export interface Envelope {
  schema_version: '1'; operation_id: string; arguments_hash: string; expires_at: number;
  expected_host: Config['host']; allowed_roots: string[]; command: Command;
  document_id?: string; expected_observation?: string;
}
export type HostResult = {
  schema_version?: string; operation_id: string; arguments_hash: string; status: string;
  result?: unknown; error?: { code: string; message: string; details?: unknown }; [key: string]: unknown;
};
export type BridgeRunner = (envelope: Envelope) => Promise<void>;
export type PersistentBridgeStatus = {
  available: boolean; reason?: string; state?: string; pid?: number; heartbeat_age_s?: number;
  served?: number; errors?: number; operation_id?: string; stop_reason?: string; ui_mode?: string; driver?: string;
};

export function validateHostResult(value: unknown, id: string, hash: string): HostResult {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new MdError('RESULT_PROTOCOL_ERROR', 'Host result must be an object');
  const result = value as HostResult;
  if (result.operation_id !== id || result.arguments_hash !== hash) throw new MdError('RESULT_MISMATCH', 'Host result identity/hash mismatch');
  if (result.schema_version !== undefined && result.schema_version !== '1') throw new MdError('RESULT_PROTOCOL_ERROR', 'Unsupported host result schema');
  if (!['succeeded', 'failed', 'partial', 'unknown'].includes(result.status)) throw new MdError('RESULT_PROTOCOL_ERROR', 'Unknown host status');
  if (result.error !== undefined && (!result.error || typeof result.error !== 'object' || typeof result.error.code !== 'string' || typeof result.error.message !== 'string')) throw new MdError('RESULT_PROTOCOL_ERROR', 'Host error requires a code and message');
  if (result.after !== undefined && (!result.after || typeof result.after !== 'object' || Array.isArray(result.after))) throw new MdError('RESULT_PROTOCOL_ERROR', 'Host after state must be an object');
  return result;
}

export async function privateDirectory(directory: string) {
  await mkdir(directory, { recursive: true, mode: 0o700 });
  const info = await lstat(directory);
  if (!info.isDirectory() || info.isSymbolicLink() || info.uid !== process.getuid?.()) throw new MdError('UNSAFE_RUNTIME', 'Runtime directories must be real directories owned by the current user');
  await chmod(directory, 0o700);
}

export function processAlive(pid: number) {
  try { process.kill(pid, 0); return true; }
  catch (error) { return (error as NodeJS.ErrnoException).code === 'EPERM'; }
}

// Error codes the helper raises before it could press Run. Fallback for helpers
// that predate the explicit pre_run flag.
const PRE_RUN_CODES = ['APP_IDENTITY', 'ACCESSIBILITY_REQUIRED', 'MODAL_BLOCKED', 'EDITOR_HAS_USER_CODE', 'UI_PROFILE_MISMATCH', 'REQUEST_MISSING', 'BRIDGE_MISSING', 'EDITOR_UNAVAILABLE', 'EDITOR_WRITE_FAILED'];
const HELPER_ADAPTERS = ['python-plugin', 'python-editor'];
// persistent-start: this request triggered the automatic start of the persistent loop.
export const DISPATCH_ADAPTERS = [...HELPER_ADAPTERS, 'persistent-bridge', 'persistent-start'];
const HEARTBEAT_MAX_AGE_S = 3;
export const AUTOSTART_RETRY_MS = 60000;
// A live bridge that is paused by a menu, window drag or modal dialog (or whose main thread is
// briefly busy) gets this long to come back before the request is refused without dispatch.
export const UI_WAIT_MS = 8000;
// Only a bridge that is certainly not alive may be auto-started.
const LIVE_REASONS = ['busy', 'stopping', 'ui_paused', 'stale_heartbeat', 'unsafe_heartbeat_file'];
// Stopped by the user's plug-in click or md_bridge_stop in the still running MD: never restarted
// behind their back; md_bridge_start does that explicitly.
const DELIBERATE_STOPS = ['plugin_toggle', 'stop_file'];
export function deliberatelyStopped(status: PersistentBridgeStatus) {
  return status.state === 'stopped' && DELIBERATE_STOPS.includes(status.stop_reason ?? '') && !!status.pid && processAlive(status.pid);
}
type AutostartResult = { status?: PersistentBridgeStatus; failure?: { code: string; message: string } };
// A busy loop does not refresh its heartbeat. Past expiry plus this grace it is no
// longer trusted to be the active executor.
const BUSY_GRACE_S = 600;

type HelperOutput = { error?: { message: string; code?: unknown; killed?: boolean }; stdout: string; stderr: string };
export type HelperCommand = 'info' | 'inspect' | 'dispatch' | 'capture' | 'start-persistent' | 'dialog-answer';

const sleep = (ms: number) => new Promise<void>(resolve => setTimeout(resolve, ms));

export class Bridge {
  // Wait for the first fresh heartbeat after `md-helper start-persistent` (live: ~2 s when MD's
  // interpreter starts with it, ~60 ms afterwards).
  autostartWaitMs = 10000;
  uiWaitMs = UI_WAIT_MS;
  lastAutostartAt = 0;
  // One press at a time: the plug-in entry toggles, and only the press that consumes the
  // start-only marker is guaranteed not to stop a bridge another press just started.
  private starting?: Promise<AutostartResult>;
  private outboxWatcher?: FSWatcher;
  private outboxWaiters = new Set<() => void>();
  constructor(public config: Config, private runner?: BridgeRunner) {}
  // Resolves on the next outbox change or after `ms`, whichever comes first. Watch events can
  // be coalesced or lost, so callers re-read the result file after every wake (poll fallback).
  waitOutbox(ms: number) {
    this.watchOutbox();
    return new Promise<void>(resolve => {
      const done = () => { clearTimeout(timer); this.outboxWaiters.delete(done); resolve(); };
      const timer = setTimeout(done, ms);
      this.outboxWaiters.add(done);
    });
  }
  private watchOutbox() {
    if (this.outboxWatcher) return;
    try {
      const watcher = watch(path.join(this.config.runtimeDir, 'outbox'), { persistent: false }, () => { for (const wake of [...this.outboxWaiters]) wake(); });
      watcher.on('error', () => { watcher.close(); if (this.outboxWatcher === watcher) this.outboxWatcher = undefined; });
      this.outboxWatcher = watcher;
    } catch { /* No watcher: waitOutbox degrades to its timeout. */ }
  }
  close() { this.outboxWatcher?.close(); this.outboxWatcher = undefined; for (const wake of [...this.outboxWaiters]) wake(); }
  async prepare() {
    for (const dir of ['inbox', 'outbox', 'jobs', 'dispatch-evidence', 'cancel']) await privateDirectory(path.join(this.config.runtimeDir, dir));
  }
  // Cooperative stop for a running step: the dispatcher checks runtime/cancel/<id>.json only at
  // safe points (between simulation chunks, recorded frames), never inside a native call.
  private cancelFile(id: string) { return path.join(this.config.runtimeDir, 'cancel', `${id}.json`); }
  async requestCancel(id: string) { await atomicJSON(this.cancelFile(id), { schema_version: '1', operation_id: id, requested_at: Date.now() }, false); }
  async clearCancel(id: string) { await unlink(this.cancelFile(id)).catch(() => {}); }
  private appMode() { return this.config.helperMode === 'app' && !!this.config.helperAppPath && existsSync(this.config.helperAppPath); }
  // Live MD 2026.1.219: `inspect` takes ~5 s since its editor search is time-bounded (was ~18 s);
  // a busy MD main thread fails each AX request after 1.5 s instead of hanging.
  // dialog-answer walks the dialogs twice and waits up to 3 s for the answered one to close.
  private helperTimeout(command: string) { return command === 'inspect' || command === 'dialog-answer' ? 25000 : 15000; }
  private runDirect(command: string, extra: string[]) {
    return new Promise<HelperOutput>(resolve => {
      execFile(this.config.helperPath, [command, ...extra], { cwd: this.config.workspace, timeout: this.helperTimeout(command), maxBuffer: 2 * 1024 * 1024 }, (error, stdout, stderr) => resolve({ error: error ?? undefined, stdout: String(stdout), stderr: String(stderr) }));
    });
  }
  // LaunchServices launch: macOS attributes Accessibility to MDHelper.app itself, regardless
  // of whether Codex, Claude or Terminal started the broker. The app cannot use our stdout,
  // so it writes its JSON to a private result file.
  private async runApp(command: string, extra: string[]): Promise<HelperOutput> {
    const directory = path.join(this.config.runtimeDir, 'helper-results');
    await privateDirectory(directory);
    const resultFile = path.join(directory, `${randomUUID()}.json`);
    const launched = await new Promise<HelperOutput>(resolve => {
      execFile('/usr/bin/open', ['-n', '-g', '-W', '-a', this.config.helperAppPath!, '--args', command, ...extra, '--result-file', resultFile], { timeout: this.helperTimeout(command) + 15000, maxBuffer: 1024 * 1024 }, (error, stdout, stderr) => resolve({ error: error ?? undefined, stdout: String(stdout), stderr: String(stderr) }));
    });
    try {
      const handle = await open(resultFile, constants.O_RDONLY | constants.O_NOFOLLOW);
      try {
        const info = await handle.stat();
        if (!info.isFile() || info.size > 2 * 1024 * 1024) throw new MdError('HELPER_PROTOCOL_ERROR', 'Helper result file is invalid');
        return { stdout: await handle.readFile('utf8'), stderr: launched.stderr };
      } finally { await handle.close(); }
    } catch (error) {
      if (error instanceof MdError) throw error;
      // No result: the helper may or may not have reached Run. Never assume it did not.
      return { error: launched.error ?? Object.assign(new Error('MDHelper.app produced no result file'), { code: 'NO_RESULT' }), stdout: '', stderr: launched.stderr };
    } finally { await unlink(resultFile).catch(() => {}); }
  }
  async helper(command: HelperCommand, extra: string[] = []) {
    const { error, stdout, stderr } = this.appMode() ? await this.runApp(command, extra) : await this.runDirect(command, extra);
    let response: unknown;
    try { response = JSON.parse(stdout); } catch { response = undefined; }
    const report = response && typeof response === 'object' && !Array.isArray(response) ? response as { error?: { code?: unknown; message?: unknown }; pre_run?: unknown } : undefined;
    if (report?.error && typeof report.error.code === 'string') {
      // pre_run:true proves the helper failed before pressing Run (or picking the plug-in entry).
      const predispatch = report.pre_run === true || (report.pre_run === undefined && PRE_RUN_CODES.includes(report.error.code));
      throw new MdError(report.error.code, typeof report.error.message === 'string' ? report.error.message : 'Swift helper failed', predispatch, { pre_run: report.pre_run === true });
    }
    if (error) {
      const exit = error as NodeJS.ErrnoException & { signal?: string | null };
      // A silent non-zero exit is how macOS ends the helper when the broker's starting process lacks Accessibility.
      const hint = !stderr && !stdout ? ' (no output: grant Accessibility to the app that started the broker, or set MD_HELPER_MODE=app)' : '';
      throw new MdError('HELPER_FAILED', `${error.message.trim()}${exit.signal ? ` [signal ${exit.signal}]` : ''}${stderr ? `: ${stderr.slice(0, 1000)}` : hint}`,
        error.code === 'ENOENT', { pre_run: error.code === 'ENOENT', exit_code: typeof exit.code === 'number' ? exit.code : null, signal: exit.signal ?? null });
    }
    if (!report) throw new MdError('HELPER_PROTOCOL_ERROR', 'Swift helper did not return a success object');
    return report as Record<string, unknown>;
  }
  // Heartbeat of bridge/persistent_bridge.py (opt-in loop inside MD). Fresh means the
  // loop will execute a claimed request without any Accessibility interaction.
  async persistentStatus(): Promise<PersistentBridgeStatus> {
    const file = path.join(this.config.runtimeDir, 'persistent-bridge.json');
    let raw: string;
    try {
      const handle = await open(file, constants.O_RDONLY | constants.O_NOFOLLOW);
      try {
        const info = await handle.stat();
        if (!info.isFile() || info.size > 64 * 1024 || info.uid !== process.getuid?.()) return { available: false, reason: 'unsafe_heartbeat_file' };
        raw = await handle.readFile('utf8');
      } finally { await handle.close(); }
    } catch (error) {
      const code = (error as NodeJS.ErrnoException).code;
      return { available: false, reason: code === 'ENOENT' ? 'not_started' : code === 'ELOOP' ? 'unsafe_heartbeat_file' : 'unreadable_heartbeat' };
    }
    let data: Record<string, unknown>;
    try { data = JSON.parse(raw); } catch { return { available: false, reason: 'invalid_heartbeat' }; }
    if (!data || typeof data !== 'object' || Array.isArray(data) || data.schema_version !== '1' || typeof data.heartbeat_at !== 'number' || !Number.isFinite(data.heartbeat_at) || typeof data.state !== 'string') return { available: false, reason: 'invalid_heartbeat' };
    const now = Date.now() / 1000;
    const age = now - data.heartbeat_at;
    const pid = Number.isSafeInteger(data.pid) && (data.pid as number) > 0 ? data.pid as number : undefined;
    const status: PersistentBridgeStatus = {
      available: false, state: data.state, pid, heartbeat_age_s: Math.round(age * 1000) / 1000,
      ...(typeof data.served === 'number' ? { served: data.served } : {}), ...(typeof data.errors === 'number' ? { errors: data.errors } : {}),
      ...(typeof data.operation_id === 'string' ? { operation_id: data.operation_id } : {}), ...(typeof data.stop_reason === 'string' ? { stop_reason: data.stop_reason } : {}),
      ...(typeof data.ui_mode === 'string' ? { ui_mode: data.ui_mode } : {}), ...(typeof data.driver === 'string' ? { driver: data.driver } : {}),
    };
    if (!['serving', 'busy', 'paused'].includes(data.state)) return { ...status, reason: 'not_serving' };
    if (!pid || !processAlive(pid)) return { ...status, reason: 'process_gone' };
    if (age <= HEARTBEAT_MAX_AGE_S && age >= -HEARTBEAT_MAX_AGE_S) {
      // A requested stop is honoured at the bridge's next idle tick: never hand it new work.
      if (existsSync(this.stopFile())) return { ...status, reason: 'stopping' };
      // Menu tracking, window drag or modal dialog: the bridge executes nothing until it ends.
      if (data.state === 'paused') return { ...status, reason: 'ui_paused' };
      return { ...status, available: true };
    }
    const busyUntil = typeof data.busy_until === 'number' ? data.busy_until : data.heartbeat_at;
    if (data.state === 'busy' && now <= busyUntil + BUSY_GRACE_S) return { ...status, reason: 'busy' };
    return { ...status, reason: 'stale_heartbeat' };
  }
  stopFile() { return path.join(this.config.runtimeDir, 'persistent-bridge.stop'); }
  // Asks a running loop to exit at its next idle tick (frees MD's main thread).
  async stopPersistent() {
    const status = await this.persistentStatus();
    if (!status.pid || !['serving', 'busy', 'paused'].includes(status.state ?? '') || status.reason === 'process_gone') return { stop_requested: false, reason: 'not_running', persistent_bridge: status };
    await atomicJSON(this.stopFile(), { schema_version: '1', requested_at: Date.now() });
    return { stop_requested: true, persistent_bridge: status };
  }
  private async waitPersistent(accept: (status: PersistentBridgeStatus) => boolean, timeoutMs: number) {
    const deadline = Date.now() + timeoutMs;
    let status = await this.persistentStatus();
    while (!accept(status) && Date.now() < deadline) { await sleep(100); status = await this.persistentStatus(); }
    return status;
  }
  // Starts bridge/persistent_bridge.py inside MD: md-helper presses the registered plug-in entry
  // on the closed menu (no menu opens, MD stays in the background). Throttled only after a
  // press; failures before it (MD_STARTING, MODAL_BLOCKED, ACCESSIBILITY_REQUIRED) retry at once.
  private autostart(explicit = false): Promise<AutostartResult> {
    if (!explicit && (this.config.persistentAutostart !== true || Date.now() - this.lastAutostartAt < AUTOSTART_RETRY_MS)) {
      return Promise.resolve({ failure: this.config.persistentAutostart !== true
        ? { code: 'AUTOSTART_DISABLED', message: 'persistent_autostart is off (config/local.json or MD_PERSISTENT_AUTOSTART=0)' }
        : { code: 'AUTOSTART_THROTTLED', message: 'an automatic start was attempted less than 60 s ago without a heartbeat; md_bridge_start retries at once' } });
    }
    this.starting ??= this.pressBridgeEntry().finally(() => { this.starting = undefined; });
    return this.starting;
  }
  private async pressBridgeEntry(): Promise<AutostartResult> {
    try {
      const started = await this.helper('start-persistent') as { status?: unknown; adapter?: unknown };
      this.lastAutostartAt = Date.now();
      if (started.status !== 'triggered' || started.adapter !== 'persistent-start') return { failure: { code: 'HELPER_PROTOCOL_ERROR', message: 'start-persistent did not report a triggered persistent-start' } };
    } catch (error) {
      const failure = { code: error instanceof MdError ? error.code : 'HELPER_FAILED', message: error instanceof Error ? error.message : String(error) };
      if (error instanceof MdError && error.predispatch) return { failure };
      // The press may have happened: treat it like one and look for the heartbeat.
      this.lastAutostartAt = Date.now();
    }
    const status = await this.waitPersistent(item => item.available && item.state === 'serving', this.autostartWaitMs);
    return status.available ? { status } : { status, failure: { code: 'NO_HEARTBEAT', message: `the plug-in entry was pressed but no serving heartbeat appeared within ${Math.round(this.autostartWaitMs / 1000)} s` } };
  }
  // md_bridge_start: explicit start, also after a deliberate stop; not throttled.
  async startPersistent() {
    let status = await this.persistentStatus();
    if (status.reason === 'stopping') status = await this.waitPersistent(item => item.reason !== 'stopping', 3000);
    if (status.available || LIVE_REASONS.includes(status.reason ?? '')) return { started: false, reason: status.available ? 'already_running' : status.reason, persistent_bridge: status };
    const result = await this.autostart(true);
    if (result.status?.available) return { started: true, persistent_bridge: result.status };
    throw new MdError('BRIDGE_START_FAILED', `The Marvelous MCP bridge did not start (${result.failure?.code}: ${result.failure?.message}). If this persists, start it once via Plugins > Plug-in > Marvelous MCP Bridge in MD.`, true, { failure: result.failure, persistent_bridge: result.status ?? await this.persistentStatus() });
  }
  // Removes an undelivered hand-off (claim first: the bridge executes nothing without it) so that a
  // restarted MD can never pick up a request whose job was already settled.
  async withdrawRequest(envelope: Pick<Envelope, 'operation_id' | 'arguments_hash'>) {
    const inbox = path.join(this.config.runtimeDir, 'inbox');
    for (const name of ['persistent-claim.json', 'request.json']) {
      const file = path.join(inbox, name);
      try {
        const current = JSON.parse(await readFile(file, 'utf8'));
        if (current?.operation_id === envelope.operation_id && current?.arguments_hash === envelope.arguments_hash) await unlink(file);
      } catch { /* absent or replaced by a newer request */ }
    }
  }
  // Resolves with the PID of the MD process that took the request (undefined for test runners).
  async launch(envelope: Envelope): Promise<number | undefined> {
    const startedAt = Date.now();
    const request = path.join(this.config.runtimeDir, 'inbox/request.json');
    if (!this.runner && this.config.runtimeDir !== path.join(this.config.workspace, 'runtime')) throw new MdError('RUNTIME_MISMATCH', 'Live Swift helper uses the fixed workspace/runtime directory', true);
    const claim = path.join(this.config.runtimeDir, 'inbox', 'persistent-claim.json');
    // The persistent bridge executes only a request whose claim matches. Remove any older
    // claim first so a request abandoned on the helper path can never run later.
    try { await unlink(claim); }
    catch (error) { if ((error as NodeJS.ErrnoException).code !== 'ENOENT') throw new MdError('INBOX_WRITE_FAILED', `Cannot clear persistent claim: ${(error as Error).message}`, true); }
    try { await atomicJSON(request, envelope, false); }
    catch (error) { throw new MdError('INBOX_WRITE_FAILED', error instanceof Error ? error.message : String(error), true); }
    if (this.runner) { await this.runner(envelope); return undefined; }
    try { return await this.handOff(envelope, request, claim, startedAt); }
    catch (error) {
      // "Not dispatched" must stay true: remove the request so a later plug-in click (which
      // answers an unanswered inbox request once) can never execute it.
      if (error instanceof MdError && error.predispatch) await unlink(request).catch(() => {});
      throw error;
    }
  }
  private async handOff(envelope: Envelope, request: string, claim: string, startedAt: number): Promise<number> {
    // Waiting for a paused or stopping bridge or an autostart must not eat the host's execution
    // window: shift expires_at by the delay before the hand-off (no claim exists yet, so neither
    // the bridge nor the helper can be running this request).
    const refresh = async () => {
      const delayS = Math.floor((Date.now() - startedAt) / 1000);
      if (delayS < 1) return;
      try { await atomicJSON(request, { ...envelope, expires_at: envelope.expires_at + delayS }, false); }
      catch (error) { throw new MdError('INBOX_WRITE_FAILED', error instanceof Error ? error.message : String(error), true); }
    };
    let persistent = await this.persistentStatus();
    if (persistent.reason === 'stopping') persistent = await this.waitPersistent(item => item.reason !== 'stopping', 3000);
    // A menu, window drag or modal dialog in MD (or a briefly busy main thread): wait for the
    // user instead of touching MD's UI. Never click through it.
    const waitable = (item: PersistentBridgeStatus) => item.reason === 'ui_paused' || (item.reason === 'stale_heartbeat' && !this.config.helperDispatch);
    if (waitable(persistent)) persistent = await this.waitPersistent(item => !waitable(item), this.uiWaitMs);
    let adapter = 'persistent-bridge';
    let autostart: AutostartResult['failure'];
    const stoppedByUser = deliberatelyStopped(persistent);
    if (!persistent.available && !LIVE_REASONS.includes(persistent.reason ?? '') && !stoppedByUser) {
      const started = await this.autostart();
      if (started.status?.available) { persistent = started.status; adapter = 'persistent-start'; }
      else autostart = started.failure;
    }
    if (persistent.available) {
      await refresh();
      try { await atomicJSON(claim, { schema_version: '1', operation_id: envelope.operation_id, arguments_hash: envelope.arguments_hash, claimed_at: Date.now() }, false); }
      catch (error) {
        // Without a visible claim the bridge cannot have taken the request.
        const visible = await lstat(claim).then(() => true, () => false);
        if (visible) await unlink(claim).catch(() => {});
        throw new MdError('PERSISTENT_CLAIM_FAILED', error instanceof Error ? error.message : String(error), !visible);
      }
      await this.evidence(envelope, adapter, persistent.pid!);
      return persistent.pid!;
    }
    const details = { persistent_bridge: persistent, ...(autostart ? { autostart } : {}) };
    if (persistent.reason === 'busy' || persistent.reason === 'stopping') throw new MdError('PERSISTENT_BRIDGE_BUSY', persistent.reason === 'busy' ? `The persistent MD bridge is still executing ${persistent.operation_id ?? 'an earlier request'}; nothing was dispatched. Retry with the same operation_id later.` : 'The persistent MD bridge is stopping; nothing was dispatched. Retry with the same operation_id.', true, details);
    if (persistent.reason === 'ui_paused') throw new MdError('MD_UI_BLOCKED', `Marvelous Designer has a menu, a modal dialog or a window drag open (run-loop mode ${persistent.ui_mode ?? 'unknown'}); nothing was dispatched. Close it in MD (md_ui_inspect lists open dialogs), then retry with the same operation_id.`, true, details);
    if (!this.config.helperDispatch) {
      if (persistent.reason === 'stale_heartbeat') throw new MdError('MD_NOT_RESPONDING', `Marvelous Designer's main thread has not served the bridge for ${Math.round(persistent.heartbeat_age_s ?? 0)} s (a long operation started in MD, a script running in the Python Editor, or a hang); nothing was dispatched. Retry with the same operation_id once MD responds.`, true, details);
      if (stoppedByUser) throw new MdError('BRIDGE_NOT_RUNNING', `The Marvelous MCP bridge was stopped in this MD session (${persistent.stop_reason}); nothing was dispatched. Start it again with md_bridge_start (no click in MD needed) or via Plugins > Plug-in > Marvelous MCP Bridge, then retry with the same operation_id.`, true, details);
      throw new MdError('BRIDGE_NOT_RUNNING', `The Marvelous MCP bridge is not running in MD and the automatic start did not succeed (${autostart?.code ?? 'unknown'}: ${autostart?.message ?? 'no detail'}); nothing was dispatched. Retry with the same operation_id or call md_bridge_start; if it keeps failing, start it once via Plugins > Plug-in > Marvelous MCP Bridge.`, true, details);
    }
    await refresh();
    const result = await this.helper('dispatch') as { status?: unknown; adapter?: unknown; pid?: unknown };
    if (result.status !== 'triggered' || !HELPER_ADAPTERS.includes(result.adapter as string) || !Number.isSafeInteger(result.pid) || (result.pid as number) <= 0) throw new MdError('HELPER_PROTOCOL_ERROR', 'Dispatch helper requires a known adapter and positive host PID');
    await this.evidence(envelope, result.adapter as string, result.pid as number);
    return result.pid as number;
  }
  private async evidence(envelope: Envelope, adapter: string, pid: number) {
    if (!DISPATCH_ADAPTERS.includes(adapter) || !Number.isSafeInteger(pid) || pid <= 0) throw new MdError('HELPER_PROTOCOL_ERROR', 'Dispatch evidence requires a known adapter and positive host PID');
    await atomicJSON(path.join(this.config.runtimeDir, 'dispatch-evidence', `${envelope.operation_id}.json`), {
      schema_version: '1', operation_id: envelope.operation_id, arguments_hash: envelope.arguments_hash,
      adapter, pid, triggered_at: Date.now(),
    }, false);
  }
  async readResult(id: string, hash: string): Promise<HostResult | undefined> {
    const file = path.join(this.config.runtimeDir, 'outbox', `${id}.json`);
    try {
      const info = await lstat(file);
      if (!info.isFile() || info.isSymbolicLink()) throw new MdError('RESULT_PROTOCOL_ERROR', 'Host result must be a regular file');
      if (info.size > 4 * 1024 * 1024) throw new MdError('RESULT_TOO_LARGE', 'Host result exceeds 4 MiB');
      let parsed: unknown;
      try { parsed = JSON.parse(await readFile(file, 'utf8')); }
      catch (error) { if (error instanceof SyntaxError) throw new MdError('RESULT_PROTOCOL_ERROR', `Host result is not valid JSON: ${error.message}`); throw error; }
      return validateHostResult(parsed, id, hash);
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === 'ENOENT') return undefined;
      throw error;
    }
  }
}
