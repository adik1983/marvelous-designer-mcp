// Sequential live MCP flow (real MD via the broker): node acceptance/run-flow.mjs <steps.json> [prefix]
// Steps may use ${WORKSPACE} and ${RUN} (= prefix, keeps each run's artifacts apart); mutating steps get fresh document/observation guards from md_state_get
// and may use ${UUID:n} for the current native uuid of pattern n.
// steps: [{ "tool": "md_x", "args": {...}, "mutating": true, "id": "label" }]
import { Client } from '@modelcontextprotocol/client';
import { StdioClientTransport } from '@modelcontextprotocol/client/stdio';
import { readFile, writeFile, mkdir } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const prefix = process.argv[3] ?? `flow-${Date.now()}`;
const steps = JSON.parse((await readFile(process.argv[2], 'utf8')).replaceAll('${WORKSPACE}', root).replaceAll('${RUN}', prefix));
const client = new Client({ name: 'claude-live-flow', version: '1.0.0' });
await client.connect(new StdioClientTransport({ command: process.execPath, args: [path.join(root, 'dist/server.js')], cwd: root, stderr: 'pipe' }));
const out = path.join(root, 'runtime/acceptance', prefix); await mkdir(out, { recursive: true });
// A tool that requires document_id needs fresh guards; derive it from the schema, not the recipe.
const guarded = new Set((await client.listTools()).tools.filter(tool => (tool.inputSchema?.required ?? []).includes('document_id')).map(tool => tool.name));
const parse = r => { const t = r.content.filter(c => c.type === 'text').map(c => c.text)[0] ?? '{}'; try { return JSON.parse(t); } catch { return { raw: t }; } };
try {
  for (const [n, step] of steps.entries()) {
    const args = { ...(step.args ?? {}) };
    if (step.mutating || guarded.has(step.tool)) {
      const state = parse(await client.callTool({ name: 'md_state_get', arguments: {} }, { timeout: 120000 }));
      const s = state.results?.[0]?.result ?? {};
      args.document_id = s.document_id; args.expected_observation = s.observation_id;
      // ${UUID:n}: the current native uuid of pattern n (MD rewrites uuids after deletions).
      for (const [key, value] of Object.entries(args)) {
        const match = typeof value === 'string' && value.match(/^\$\{UUID:(\d+)\}$/);
        if (match) args[key] = (s.patterns ?? [])[Number(match[1])]?.native_uuid ?? value;
      }
    }
    if (step.tool !== 'md_quality_check') args.operation_id ??= `${prefix}-${String(n).padStart(2, '0')}-${(step.id ?? step.tool).replace(/[^A-Za-z0-9-]/g, '-')}`.slice(0, 96);
    const t0 = Date.now();
    const result = await client.callTool({ name: step.tool, arguments: args }, { timeout: 300000 });
    const data = parse(result);
    await writeFile(path.join(out, `${String(n).padStart(2, '0')}-${step.id ?? step.tool}.json`), JSON.stringify(data, null, 2));
    const r0 = data.results?.[0];
    const brief = r0?.result ? Object.fromEntries(Object.entries(r0.result).filter(([k, v]) => typeof v !== 'object' || v === null || JSON.stringify(v).length < 400).slice(0, 14)) : (data.error ?? data);
    console.log(JSON.stringify({ n, id: step.id ?? step.tool, s: ((Date.now() - t0) / 1000).toFixed(2), status: data.status ?? (result.isError ? 'error' : 'ok'), images: result.content.filter(c => c.type === 'image').length, error: r0?.error ?? data.error, verification: r0?.verification?.level, result: brief }));
    if (result.isError && !step.continue_on_error) { console.log('STOP at step', n); break; }
  }
} finally { await client.close(); }
