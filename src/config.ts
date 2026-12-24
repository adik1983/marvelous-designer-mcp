import { fileURLToPath } from 'node:url';
import { homedir } from 'node:os';
import path from 'node:path';
import { existsSync, readFileSync } from 'node:fs';

export interface Config {
  workspace: string; runtimeDir: string; socketPath: string; helperPath: string;
  pythonPath: string; host: { major: number; minor: number; patch: number };
  timeoutMs: number; allowedRoots: string[];
  // Commands this MD build cannot execute (their essential bindings are constant no-ops), with
  // the reason and alternative from config/host.json. Not advertised as tools; refused by the broker.
  unavailableCommands?: Record<string, string>;
  // Actions/properties of available commands that rely only on no-op bindings (config/host.json).
  unavailableOptions?: Record<string, UnavailableOption>;
  // 'direct' (default): the broker runs build/md-helper as its child, so macOS attributes
  // Accessibility to whichever client (Claude/Codex/Terminal) started the shared broker.
  // 'app' (MD_HELPER_MODE=app): build/MDHelper.app is launched through LaunchServices and
  // holds its own Accessibility grant. The app is ad-hoc signed, so macOS ties the grant to
  // the exact build (cdhash): re-grant after every `sh native/build.sh`.
  helperMode?: 'direct' | 'app'; helperAppPath?: string;
  // Auto-start bridge/persistent_bridge.py when no bridge runs: md-helper presses the plug-in
  // entry on the closed menu (no menu opens, MD is not activated). Default ON since 2026-10-07
  // (user request: no click per MD session). persistent_autostart=false / MD_PERSISTENT_AUTOSTART=0
  // turns it off; the earlier Python Editor variant (default off since 2026-10-06) is gone.
  persistentAutostart?: boolean;
  // Per-command Accessibility dispatch (menu/editor clicks) when no bridge runs. Default OFF
  // since 2026-10-07: it opened MD's menus behind the user's back and, combined with the old
  // pump loop, left the menu bar captured. MD_HELPER_DISPATCH=1 opts in.
  helperDispatch?: boolean;
  // Blender binary for md_target_import_check (MD_BLENDER_PATH overrides).
  blenderPath?: string;
}

export function isWithin(candidate: string, root: string): boolean {
  const relative = path.relative(root, candidate);
  return relative === '' || (!relative.startsWith(`..${path.sep}`) && relative !== '..' && !path.isAbsolute(relative));
}

// Single source of truth shared with bridge/dispatcher.py: bump config/host.json after a live
// re-verification on a new MD build.
export function loadHost(workspace: string): Config['host'] {
  const { major, minor, patch } = JSON.parse(readFileSync(path.join(workspace, 'config/host.json'), 'utf8'));
  return { major, minor, patch };
}
export type UnavailableOption = { actions?: string[]; properties?: string[]; reason: string };
export function loadUnavailableOptions(workspace: string): Record<string, UnavailableOption> {
  const { unavailable_options: options } = JSON.parse(readFileSync(path.join(workspace, 'config/host.json'), 'utf8'));
  return options && typeof options === 'object' && !Array.isArray(options) ? options : {};
}
// The unavailable action or property a command uses, if any.
export function unavailableOption(options: Record<string, UnavailableOption> | undefined, command: { kind: string; [key: string]: unknown }) {
  const option = options?.[command.kind];
  if (!option) return undefined;
  if (typeof command.action === 'string' && option.actions?.includes(command.action)) return { what: `action ${command.action}`, reason: option.reason };
  const property = option.properties?.find(key => command[key] !== undefined);
  return property ? { what: `property ${property}`, reason: option.reason } : undefined;
}
export function loadUnavailableCommands(workspace: string): Record<string, string> {
  const { unavailable_commands: unavailable } = JSON.parse(readFileSync(path.join(workspace, 'config/host.json'), 'utf8'));
  return unavailable && typeof unavailable === 'object' && !Array.isArray(unavailable) ? unavailable : {};
}

// Machine-local broker settings (config/local.json, not versioned). The shared broker inherits
// the environment of whichever client started it first, so settings that change its behaviour
// live in this file to be identical for Claude and Codex. Environment variables still override.
export type LocalSettings = { helper_dispatch?: boolean; persistent_autostart?: boolean; helper_mode?: 'direct' | 'app'; blender_path?: string };
export function loadLocalSettings(workspace: string): LocalSettings {
  try {
    const raw = JSON.parse(readFileSync(path.join(workspace, 'config/local.json'), 'utf8'));
    return raw && typeof raw === 'object' && !Array.isArray(raw) ? raw as LocalSettings : {};
  } catch { return {}; }
}
const flag = (value: string | undefined, fallback: boolean | undefined, byDefault = false) => value === '1' ? true : value === '0' ? false : typeof fallback === 'boolean' ? fallback : byDefault;

export function loadConfig(): Config {
  const workspace = fileURLToPath(new URL('../', import.meta.url));
  const local = loadLocalSettings(workspace);
  const runtimeDir = path.resolve(process.env.MD_RUNTIME_DIR ?? path.join(workspace, 'runtime'));
  if (!isWithin(runtimeDir, workspace)) throw new Error('MD_RUNTIME_DIR must remain inside this workspace');
  const bundledPython = path.join(homedir(), '.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3');
  return {
    workspace, runtimeDir, socketPath: path.join(runtimeDir, 'broker.sock'),
    helperPath: path.join(workspace, 'build/md-helper'),
    pythonPath: existsSync(bundledPython) ? bundledPython : 'python3',
    host: loadHost(workspace), timeoutMs: 45000, allowedRoots: [workspace], unavailableCommands: loadUnavailableCommands(workspace), unavailableOptions: loadUnavailableOptions(workspace),
    helperMode: (process.env.MD_HELPER_MODE ?? local.helper_mode) === 'app' ? 'app' : 'direct',
    helperAppPath: path.join(workspace, 'build/MDHelper.app'),
    persistentAutostart: flag(process.env.MD_PERSISTENT_AUTOSTART, local.persistent_autostart, true),
    helperDispatch: flag(process.env.MD_HELPER_DISPATCH, local.helper_dispatch),
    blenderPath: process.env.MD_BLENDER_PATH ?? local.blender_path ?? '/Applications/Blender.app/Contents/MacOS/Blender',
  };
}

export class MdError extends Error {
  constructor(public code: string, message: string, public predispatch = false, public details?: Record<string, unknown>) { super(message); this.name = 'MdError'; }
}

export function errorData(error: unknown): { code: string; message: string; details?: Record<string, unknown> } {
  return {
    code: error instanceof MdError ? error.code : 'INTERNAL_ERROR', message: error instanceof Error ? error.message : String(error),
    ...(error instanceof MdError && error.details ? { details: error.details } : {}),
  };
}
