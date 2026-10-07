// Garment analysis and drafting on top of MD commands: md_fit_map (fit.capture -> qa/fit_map.py) and md_pattern_block
// (optional avatar measurement -> garments.blocks plan -> optional recipe). The Python tools run offline on files
// under artifacts/; MD is touched only through broker commands.
import { execFile } from 'node:child_process';
import { mkdir, readFile, realpath, rm, stat } from 'node:fs/promises';
import path from 'node:path';
import { randomUUID } from 'node:crypto';
import { type Config, MdError } from './config.js';
import { atomicJSON, confineArtifactPath } from './bridge.js';

export type Apply = (params: Record<string, unknown>) => Promise<unknown>;
type Snapshot = { operation_id?: string; status?: string; results?: Array<{ status?: string; result?: Record<string, unknown> }> };
type ArtifactFile = { path: string; bytes?: number; sha256?: string };

export const GARMENTS = ['tshirt', 'fitted_bodice', 'pencil_skirt', 'a_line_skirt', 'trousers'] as const;

// A command result, or undefined when the broker job did not succeed (the snapshot is then returned as the tool result).
async function command(apply: Apply, body: Record<string, unknown>, timeoutMs?: number) {
  const snapshot = await apply({ ...(timeoutMs ? { timeout_ms: timeoutMs } : {}), commands: [body] }) as Snapshot;
  const step = snapshot.results?.[0];
  return { snapshot, result: snapshot.status === 'succeeded' && step?.status === 'succeeded' ? step.result ?? {} : undefined };
}

async function prefixUnderArtifacts(config: Config, prefix: string) {
  const resolved = await confineArtifactPath(path.resolve(config.workspace, prefix), config);
  await mkdir(path.dirname(resolved), { recursive: true });
  return resolved;
}

async function scratch<T>(config: Config, work: (dir: string) => Promise<T>) {
  const dir = path.join(config.runtimeDir, 'garment', randomUUID());
  await mkdir(dir, { recursive: true, mode: 0o700 });
  try { return await work(dir); } finally { await rm(dir, { recursive: true, force: true }).catch(() => {}); }
}

// Runs a repository Python tool (cwd = workspace, so `-m garments.blocks` resolves) and returns its exit code and output.
function python(config: Config, args: string[], timeoutMs: number) {
  return new Promise<{ code: number; stdout: string; stderr: string }>((resolve, reject) => {
    execFile(config.pythonPath, args, { cwd: config.workspace, timeout: timeoutMs, maxBuffer: 16 * 1024 * 1024 }, (error, stdout, stderr) => {
      if (!error) { resolve({ code: 0, stdout, stderr }); return; }
      const code = (error as NodeJS.ErrnoException & { code?: unknown }).code;
      if (typeof code === 'number') { resolve({ code, stdout, stderr }); return; }
      reject(new MdError('PYTHON_TOOL_FAILED', `${path.basename(args[0] === '-m' ? args[1] : args[0])}: ${error.killed ? `timed out after ${timeoutMs} ms` : error.message}`));
    });
  });
}
function json(text: string, tool: string, stderr = '') {
  try { return JSON.parse(text) as Record<string, unknown>; }
  catch { throw new MdError('PYTHON_TOOL_PROTOCOL', `${tool} printed no JSON object${stderr.trim() ? `: ${stderr.trim().slice(-1500)}` : ''}`); }
}

export type FitMapInput = {
  path_prefix: string; include_avatar: boolean; overwrite: boolean; hotspot_threshold_pct: number; hotspots: number;
  tight_mm: number; loose_mm: number; profile?: Record<string, number>; timeout_ms?: number;
};
export async function fitMap(config: Config, apply: Apply, input: FitMapInput) {
  const prefix = await prefixUnderArtifacts(config, input.path_prefix);
  const capture = await command(apply, { kind: 'fit.capture', path_prefix: prefix, include_garment: true, include_avatar: input.include_avatar, overwrite: input.overwrite }, input.timeout_ms);
  if (!capture.result) return capture.snapshot;
  const files = capture.result.files as { garment: ArtifactFile; avatar?: ArtifactFile };
  return scratch(config, async dir => {
    const patterns = path.join(dir, 'patterns.json'); await atomicJSON(patterns, capture.result!.patterns);
    const args = [path.join(config.workspace, 'qa/fit_map.py'), '--garment', files.garment.path, '--patterns', patterns, '--out-prefix', prefix,
      '--hotspot-threshold', String(input.hotspot_threshold_pct), '--hotspots', String(input.hotspots), '--tight-mm', String(input.tight_mm), '--loose-mm', String(input.loose_mm)];
    if (files.avatar) args.push('--avatar', files.avatar.path);
    if (input.profile) { const profile = path.join(dir, 'profile.json'); await atomicJSON(profile, input.profile); args.push('--profile', profile); }
    const run = await python(config, args, 60000);
    // fit_map.py: 0 = report, gates passed; 1 = report, a gate failed; 2 = input error (JSON with error).
    const report = json(run.stdout, 'fit_map.py', run.stderr);
    if (run.code !== 0 && run.code !== 1) throw new MdError('FIT_MAP_FAILED', String(report.error ?? run.stderr.slice(0, 1500)));
    const reportPath = `${prefix}-fit.json`;
    await atomicJSON(reportPath, report);
    return {
      status: report.passed ? 'succeeded' : 'failed', passed: report.passed,
      capture: { operation_id: capture.snapshot.operation_id, files, ...(capture.result!.avatar_skipped ? { avatar_skipped: capture.result!.avatar_skipped } : {}) },
      report_path: reportPath, report,
    };
  });
}
export const fitMapImages = (value: unknown) => Object.values(((value as { report?: { images?: Record<string, string> } })?.report?.images) ?? {});

export type PatternBlockInput = {
  garment: typeof GARMENTS[number]; measurements?: Record<string, number | null>; measure_avatar: boolean; options?: Record<string, unknown>;
  path_prefix: string; overwrite: boolean; start: boolean; recipe_name?: string; timeout_ms?: number;
};
type Plan = {
  checks: { passed: boolean; [section: string]: unknown }; steps: Array<{ id?: string; kind: string; args?: Record<string, unknown> }>;
  patterns: Array<{ index: number; name: string; area_mm2: number; dimensions: unknown }>; seams: unknown[]; arrangement: unknown[];
  measurements_used: unknown; measurements_derived: unknown; measurements_unrecognized: unknown; measurements_required: unknown;
  ease: unknown; assumptions: unknown; plan_options: Record<string, unknown>;
};
export async function patternBlock(config: Config, apply: Apply, startRecipe: (steps: Plan['steps'], name: string) => Promise<unknown>, input: PatternBlockInput) {
  const prefix = await prefixUnderArtifacts(config, input.path_prefix);
  // Refused before anything is exported.
  const planPath = `${prefix}-plan.json`;
  if (!input.overwrite && await stat(planPath).then(() => true, () => false)) throw new MdError('FILE_EXISTS', `Refusing to overwrite ${planPath}; pass overwrite=true or another path_prefix`);
  return scratch(config, async dir => {
    let measured: Record<string, unknown> = {}; let avatar: Record<string, unknown> | undefined;
    if (input.measure_avatar) {
      const capture = await command(apply, { kind: 'fit.capture', path_prefix: prefix, include_garment: false, include_avatar: true, overwrite: input.overwrite }, input.timeout_ms);
      if (!capture.result) return capture.snapshot;
      const file = (capture.result.files as { avatar?: ArtifactFile }).avatar;
      if (!file) throw new MdError('PRECONDITION_FAILED', 'The scene has no avatar to measure; pass measurements instead');
      const reportPath = `${prefix}-measurements.json`;
      // avatar_measure.py: 0 = complete, 1 = a required measure is null (report still valid), 2 = input error.
      const run = await python(config, [path.join(config.workspace, 'qa/avatar_measure.py'), '--avatar', file.path, '--output', reportPath], 60000);
      const report = json(run.stdout, 'avatar_measure.py', run.stderr);
      if (run.code !== 0 && run.code !== 1) throw new MdError('AVATAR_MEASURE_FAILED', String(report.error ?? run.stderr.slice(0, 1500)));
      measured = Object.fromEntries(Object.entries(report).filter(([, value]) => value === null || (typeof value === 'number' && Number.isFinite(value))));
      avatar = { report_path: reportPath, avatar_obj: file.path, missing_required: report.missing_required, null_reasons: report.null_reasons, confidence: report.confidence };
    }
    const measurements = { ...measured, ...(input.measurements ?? {}) };
    const options: Record<string, unknown> = { ...(input.options ?? {}) };
    // Recovery files of the recipe go next to this run's files (artifacts/<run_name>/), not into one shared folder.
    if (options.run_name === undefined) {
      // A new folder per run: the recipe's recovery files have fixed names and are never overwritten.
      const artifacts = path.join(await realpath(config.workspace), 'artifacts');
      const base = path.relative(artifacts, prefix);
      let run = base;
      for (let n = 2; await stat(path.join(artifacts, run)).then(() => true, () => false); n++) run = `${base}-run${n}`;
      options.run_name = run;
    }
    let arrangement: unknown;
    // In the current scene (scene_setup false) the new patterns start at its pattern count and the arrangement points
    // are those of its avatar; with scene_setup (default) the plan opens an empty project and imports the FV2.1 avatar.
    if (options.scene_setup === false) {
      if (options.base_index === undefined) {
        const state = await command(apply, { kind: 'state.get' }, input.timeout_ms);
        if (!state.result) return state.snapshot;
        options.base_index = state.result.pattern_count;
      }
      const points = await command(apply, { kind: 'arrangement.list' }, input.timeout_ms);
      if (!points.result) return points.snapshot;
      arrangement = points.result;
    }
    const files = { measurements: path.join(dir, 'measurements.json'), options: path.join(dir, 'options.json'), arrangement: path.join(dir, 'arrangement.json') };
    await atomicJSON(files.measurements, measurements); await atomicJSON(files.options, options);
    const args = ['-m', 'garments.blocks', '--garment', input.garment, '--measurements', files.measurements, '--options', files.options, '--output', planPath];
    if (arrangement !== undefined) { await atomicJSON(files.arrangement, arrangement); args.push('--arrangement', files.arrangement); }
    // garments.blocks: 0 = plan, checks passed; 2 = plan, a check failed; 1 = no plan (error JSON on stderr).
    const run = await python(config, args, 60000);
    if (run.code === 1) {
      const error = json(run.stderr.trim().split('\n').at(-1) ?? '', 'garments.blocks', run.stderr);
      throw new MdError(Array.isArray(error.missing) ? 'MEASUREMENTS_MISSING' : 'DRAFT_FAILED', String(error.error), false, Array.isArray(error.missing) ? { missing: error.missing } : undefined);
    }
    if (run.code !== 0 && run.code !== 2) throw new MdError('DRAFT_FAILED', run.stderr.slice(0, 1500) || `garments.blocks exited with ${run.code}`);
    const plan = JSON.parse(await readFile(planPath, 'utf8')) as Plan;
    const passed = plan.checks.passed === true;
    const recipe = input.start && passed ? await startRecipe(plan.steps, input.recipe_name ?? `block-${input.garment}`) : undefined;
    return {
      status: passed ? 'succeeded' : 'failed', passed, garment: input.garment, plan_path: planPath,
      measurements: { source: input.measure_avatar ? (input.measurements ? 'avatar, overridden by given values' : 'avatar') : 'given',
        required: plan.measurements_required, used: plan.measurements_used, derived: plan.measurements_derived, unrecognized: plan.measurements_unrecognized, ...(avatar ? { avatar } : {}) },
      ease: plan.ease, assumptions: plan.assumptions,
      patterns: plan.patterns.map(({ index, name, area_mm2, dimensions }) => ({ index, name, area_mm2, dimensions })),
      seams: plan.seams.length, arrangement: plan.arrangement,
      checks: { passed, sections: Object.fromEntries(Object.entries(plan.checks).filter(([key]) => key !== 'passed').map(([key, value]) => [key, (value as { status?: unknown })?.status ?? value])) },
      plan_options: plan.plan_options, steps: plan.steps.length,
      ...(recipe ? { recipe } : { next: passed ? 'Review the plan, then run it with md_pattern_block start=true or md_recipe_start using the steps in plan_path.' : 'A check failed; the plan is saved but no recipe was started.' }),
    };
  });
}
