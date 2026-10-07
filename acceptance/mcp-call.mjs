import { Client } from '@modelcontextprotocol/client';
import { StdioClientTransport } from '@modelcontextprotocol/client/stdio';
import { readFile, writeFile, mkdir } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

// Real stdio client. It runs the actual helper and MD, not test doubles.
const root = fileURLToPath(new URL('../', import.meta.url));
const name = process.argv[2] ?? 'md_system_info';
const raw = process.argv[3] && !process.argv[3].startsWith('--') ? process.argv[3] : undefined;
// Arguments: inline JSON ('{...}') or a path to a JSON file.
const args = raw === undefined ? {} : JSON.parse(raw.trimStart().startsWith('{') ? raw : await readFile(raw, 'utf8'));
const transport = new StdioClientTransport({ command: process.execPath, args: [path.join(root, 'dist/server.js')], cwd: root });
const client = new Client({ name: 'marvelous-live-acceptance', version: '0.1.0' }, process.argv.includes('--modern') ? { versionNegotiation: { mode: { pin: '2026-07-28' } } } : undefined);
try {
  await client.connect(transport);
  const catalog = await client.listTools();
  const result = await client.callTool({ name, arguments: args }, { timeout: 150000 });
  const data = result.structuredContent ?? JSON.parse(result.content.find(item => item.type === 'text').text);
  await mkdir(path.join(root, 'runtime/acceptance'), { recursive: true });
  await writeFile(path.join(root, 'runtime/acceptance/last.json'), JSON.stringify(data, null, 2));
  if (args.operation_id) await writeFile(path.join(root, 'runtime/acceptance', args.operation_id + '.json'), JSON.stringify(data, null, 2));
  const summary = { ...data, results: data.results?.map((step, i) => ({
    command: data.command_kinds?.[i], status: step.status, error: step.error,
    verification: step.verification, result: step.result?.artifact ? step.result : step.result?.artifacts ? step.result : {
      index: step.result?.index, pattern_count: step.result?.pattern_count,
      fabric_count: step.result?.fabric_count, sewing_count: step.result?.sewing_count,
      current_document_path: step.result?.current_document_path,
    },
  })) };
  console.log(JSON.stringify({ tool: name, tool_count: catalog.tools.length, protocol_era: client.getProtocolEra(), protocol_version: client.getNegotiatedProtocolVersion(), is_error: result.isError ?? false, data: summary }, null, 2));
  if (result.isError || ['failed','partial','unknown'].includes(data.status)) process.exitCode = 1;
} finally { await client.close(); }
