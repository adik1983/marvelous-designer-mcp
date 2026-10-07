import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { Ajv, type ValidateFunction } from 'ajv';
import type { Config } from './config.js';
import { MdError } from './config.js';

export type Command = { kind: string; [key: string]: unknown };
export type CommandSpec = {
  kind: string; description: string; mutating: boolean; input_schema: Record<string, unknown>;
  api_symbols?: string[]; verification: string; host_verified: boolean;
};

export class Catalog {
  readonly byKind = new Map<string, CommandSpec>();
  private validators = new Map<string, ValidateFunction>();
  // Compiled on first use: every MCP server process loads the catalog, but only the broker
  // validates, and compiling all ~100 schemas up front cost ~110 ms of each server start.
  private ajv = new Ajv({ allErrors: true, strict: true });
  private constructor(public commands: CommandSpec[]) {
    for (const command of commands) this.byKind.set(command.kind, command);
  }
  private validator(kind: string) {
    let validator = this.validators.get(kind);
    const spec = this.byKind.get(kind);
    if (!validator && spec) { validator = this.ajv.compile(spec.input_schema); this.validators.set(kind, validator); }
    return validator;
  }
  static async load(config: Config) {
    const raw = JSON.parse(await readFile(path.join(config.workspace, 'bridge/commands.json'), 'utf8'));
    if (raw.schema_version !== '1' || !Array.isArray(raw.commands)) throw new Error('Unsupported command catalog');
    return new Catalog(raw.commands);
  }
  // Compiles every command schema (strict Ajv). Tests call it: with lazy compilation a schema error would otherwise
  // surface only on the first use of that command.
  compileAll() { for (const kind of this.byKind.keys()) this.validator(kind); return this.byKind.size; }
  validate(value: unknown): Command {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw new MdError('INVALID_COMMAND', 'command must be an object');
    const command = value as Command;
    const validator = typeof command.kind === 'string' ? this.validator(command.kind) : undefined;
    if (!validator) throw new MdError('UNSUPPORTED_COMMAND', `Unknown command kind: ${command.kind}`);
    if (!validator(command)) throw new MdError('INVALID_COMMAND', JSON.stringify(validator.errors));
    if (Buffer.byteLength(JSON.stringify(command)) > 131072) throw new MdError('REQUEST_TOO_LARGE', 'Command exceeds 128 KiB');
    return command;
  }
}
