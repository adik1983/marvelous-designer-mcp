import { execFile } from 'node:child_process';
import { mkdir, readFile, unlink } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import path from 'node:path';
import { randomUUID } from 'node:crypto';
import { type Config, MdError } from './config.js';

export const TARGET_FORMATS = ['.obj', '.fbx', '.usd', '.usda', '.usdc', '.abc'];

// Imports a garment export into a fresh background Blender (qa/blender_import_probe.py) and returns
// what a DCC/engine pipeline sees: meshes, metric size, Z-up orientation, UVs, materials, textures.
// 110 s keeps the whole tool call below Codex's 130 s tool timeout.
export async function targetImportCheck(config: Config, file: string, timeoutMs = 110000): Promise<unknown> {
  if (!TARGET_FORMATS.includes(path.extname(file).toLowerCase())) throw new MdError('INVALID_PATH', `Target import check supports ${TARGET_FORMATS.join(', ')}`);
  const blender = config.blenderPath ?? '';
  if (!blender || !existsSync(blender)) throw new MdError('TARGET_APP_UNAVAILABLE', `Blender not found at ${blender || '(unset)'}; set MD_BLENDER_PATH`);
  await mkdir(config.runtimeDir, { recursive: true, mode: 0o700 });
  const report = path.join(config.runtimeDir, `target-import-${randomUUID()}.json`);
  try {
    await new Promise<void>((resolve, reject) => {
      execFile(blender, ['--background', '--factory-startup', '--python', path.join(config.workspace, 'qa/blender_import_probe.py'), '--', file, report],
        { timeout: timeoutMs, maxBuffer: 8 * 1024 * 1024 }, (error, _stdout, stderr) => {
          if (error) reject(new MdError('TARGET_IMPORT_FAILED', `Blender import probe failed: ${(stderr || error.message).slice(-2000)}`));
          else resolve();
        });
    });
    try { return JSON.parse(await readFile(report, 'utf8')); }
    catch { throw new MdError('TARGET_IMPORT_FAILED', 'Blender import probe wrote no readable report'); }
  } finally { await unlink(report).catch(() => {}); }
}
