// Run a run-flow recipe file through the server-side md_recipe_start / md_recipe_get tools:
// node acceptance/recipe-run.mjs <steps.json> [prefix]
import { Client } from '@modelcontextprotocol/client';
import { StdioClientTransport } from '@modelcontextprotocol/client/stdio';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const prefix = process.argv[3] ?? `recipe-${Date.now()}`;
const kinds = JSON.parse(await readFile(path.join(root, 'bridge/commands.json'), 'utf8')).commands.map(c => c.kind);
const byTool = new Map(kinds.map(kind => [`md_${kind.replaceAll('.', '_')}`, kind]));
const raw = JSON.parse((await readFile(process.argv[2], 'utf8')).replaceAll('${WORKSPACE}', root).replaceAll('${RUN}', prefix));
// Server-only tools (md_quality_check, md_target_import_check) are not MD commands: skip them here.
const steps = raw.filter(step => byTool.has(step.tool) || (console.log(JSON.stringify({ skipped: step.id ?? step.tool, reason: 'not an MD command tool' })), false)).map((step, n) => {
  const kind = byTool.get(step.tool);
  return { id: (step.id ?? `step-${n}`).replace(/[^A-Za-z0-9-]/g, '-').slice(0, 64), kind, args: step.args ?? {}, ...(step.continue_on_error ? { continue_on_error: true } : {}) };
});
const client = new Client({ name: 'recipe-run', version: '1.0.0' });
await client.connect(new StdioClientTransport({ command: process.execPath, args: [path.join(root, 'dist/server.js')], cwd: root, stderr: 'pipe' }));
// Tool input errors come back as plain text, not JSON: report them instead of crashing.
const parse = r => { const text = r.content.find(c => c.type === 'text')?.text ?? ''; try { return JSON.parse(text); } catch { return { error: { code: 'TOOL_ERROR', message: text.slice(0, 2000) } }; } };
try {
  const t0 = Date.now();
  const started = parse(await client.callTool({ name: 'md_recipe_start', arguments: { name: prefix, steps } }));
  if (!started.recipe_id) { console.log(JSON.stringify(started)); process.exit(1); }
  let status, seen = 0;
  for (;;) {
    status = parse(await client.callTool({ name: 'md_recipe_get', arguments: { recipe_id: started.recipe_id, steps: 'all', offset: seen, limit: 100 } }));
    for (const step of status.steps) if (step.status !== 'running') { console.log(JSON.stringify({ n: step.n, id: step.id, s: step.seconds, status: step.status, level: step.verification?.level, error: step.error?.code ?? step.error?.message })); seen = step.n + 1; }
    if (status.state !== 'running') break;
    await new Promise(r => setTimeout(r, 1000));
  }
  console.log(JSON.stringify({ recipe_id: status.recipe_id, state: status.state, completed: status.completed_steps, total: status.total_steps, seconds: (Date.now() - t0) / 1000, error: status.error }));
} finally { await client.close(); }
