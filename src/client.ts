import { createConnection } from 'node:net';
import { spawn } from 'node:child_process';
import { mkdir, open, rename, stat } from 'node:fs/promises';
import path from 'node:path';
import { Config, MdError } from './config.js';
import { JsonLineReader } from './ipc.js';

export async function brokerRequest(config: Config, method: string, params: unknown = {}): Promise<any> {
  return new Promise((resolve, reject) => {
    const socket = createConnection(config.socketPath);
    // A job snapshot carries every step result (up to 16 steps of at most 3 MiB each).
    const reader = new JsonLineReader(64 * 1024 * 1024, 'response');
    let complete = false;
    socket.setTimeout(130000, () => { socket.destroy(); reject(new MdError('BROKER_TIMEOUT', 'Broker request timed out; check its operation ID before retrying')); });
    socket.on('error', reject);
    socket.on('connect', () => socket.write(JSON.stringify({ method, params }) + '\n'));
    socket.on('data', chunk => {
      try {
        const frame = reader.push(chunk);
        if (frame === undefined) return;
        complete = true; socket.destroy();
        const response = JSON.parse(frame);
        if (!response || typeof response !== 'object' || Array.isArray(response) || (!('result' in response) && !('error' in response))) throw new MdError('BROKER_PROTOCOL_ERROR', 'Broker response requires result or error');
        if (response.error) reject(new MdError(response.error.code, response.error.message, false, response.error.details && typeof response.error.details === 'object' ? response.error.details : undefined));
        else resolve(response.result);
      } catch (error) { complete = true; socket.destroy(); reject(error); }
    });
    socket.on('end', () => { if (!complete) reject(new MdError('BROKER_DISCONNECTED', 'Broker closed before a response; inspect job status')); });
  });
}

// Broker cold start validates every job journal; Codex's 10 s startup window is not
// affected because the MCP handshake never waits for the broker (lazy connect).
export const BROKER_START_TIMEOUT_MS = 20000;

export class BrokerClient {
  private starting?: Promise<void>;
  constructor(public config: Config, private startTimeoutMs = BROKER_START_TIMEOUT_MS) {}
  async ensure() {
    try { await brokerRequest(this.config, 'ping'); return; }
    catch (error) {
      if (!['ENOENT', 'ECONNREFUSED'].includes((error as NodeJS.ErrnoException).code ?? '')) throw error;
    }
    if (!this.starting) this.starting = this.start().finally(() => { this.starting = undefined; });
    await this.starting;
  }
  private async start() {
    await mkdir(this.config.runtimeDir, { recursive: true, mode: 0o700 });
    const logFile = path.join(this.config.runtimeDir, 'broker.log');
    // One previous generation is kept; the broker log otherwise only grows.
    if (((await stat(logFile).catch(() => undefined))?.size ?? 0) > 5 * 1024 * 1024) await rename(logFile, `${logFile}.1`).catch(() => {});
    const log = await open(logFile, 'a', 0o600);
    const child = spawn(process.execPath, [path.join(this.config.workspace, 'dist/broker.js')], {
      detached: true, cwd: this.config.workspace,
      env: { ...process.env, MD_RUNTIME_DIR: this.config.runtimeDir }, stdio: ['ignore', log.fd, log.fd],
    });
    child.unref(); await log.close();
    let launchError: Error | undefined;
    let exitCode: number | null | undefined; let exitedAt = 0;
    child.on('error', error => { launchError = error; });
    child.on('exit', code => { exitCode = code; exitedAt = Date.now(); });
    const started = Date.now();
    const deadline = started + this.startTimeoutMs;
    let lastError: unknown;
    while (Date.now() < deadline) {
      if (launchError) throw new MdError('BROKER_START_FAILED', `Cannot spawn the broker (${process.execPath}): ${launchError.message}`);
      // A child that exits may simply have lost the race to another client's broker; keep
      // pinging for a few seconds before reporting its failure.
      try { await brokerRequest(this.config, 'ping'); return; } catch (error) { lastError = error; }
      if (exitedAt && Date.now() - exitedAt > Math.min(5000, this.startTimeoutMs / 4)) break;
      await new Promise(resolve => setTimeout(resolve, 100));
    }
    throw new MdError('BROKER_START_FAILED', `Broker did not answer within ${Math.round((Date.now() - started) / 1000)} s${exitCode !== undefined ? ` (spawned broker exited with code ${exitCode})` : ''}; last error: ${lastError instanceof Error ? lastError.message : String(lastError)}. Inspect ${logFile} (corrupt journal, BROKER_LOCK_INVALID or a stuck broker.startup.lock are the usual causes).`);
  }
  // No ping first (it cost a round trip per call): a refused connection (ENOENT/ECONNREFUSED) or a
  // broker that is shutting down (e.g. restarting for an adapter update) admits nothing, so starting
  // the broker and sending the request once more is safe.
  async request(method: string, params: unknown = {}) {
    try { return await brokerRequest(this.config, method, params); }
    catch (error) {
      const code = error instanceof MdError ? error.code : (error as NodeJS.ErrnoException).code;
      if (!['BROKER_CLOSING', 'ECONNREFUSED', 'ENOENT'].includes(code ?? '')) throw error;
      if (code === 'BROKER_CLOSING') await new Promise(resolve => setTimeout(resolve, 300));
      await this.ensure();
      return brokerRequest(this.config, method, params);
    }
  }
}
