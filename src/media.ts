import { open, mkdir } from 'node:fs/promises';
import path from 'node:path';
import { constants } from 'node:fs';
import { type CallToolResult } from '@modelcontextprotocol/server';
import { type Config, MdError, errorData } from './config.js';
import { confineArtifactPath } from './bridge.js';

const PNG = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]);
const JPEG = Buffer.from([0xff, 0xd8, 0xff]);
export const INLINE_IMAGE_LIMITS = { count: 6, bytes: 5 * 1024 * 1024, totalBytes: 7 * 1024 * 1024 };

export async function captureImageResult(config: Config, input: { path: string }, capture: (input: { path: string }) => Promise<unknown>): Promise<CallToolResult> {
  const expected = await confineArtifactPath(input.path, config);
  // The Swift helper writes but does not create folders; the confined parent lies under artifacts/.
  await mkdir(path.dirname(expected), { recursive: true });
  const metadata = await capture({ path: expected }) as Record<string, unknown>;
  if (metadata.status !== 'captured' || metadata.path !== expected) throw new MdError('CAPTURE_RESULT_MISMATCH', 'Helper did not confirm the requested confined PNG path');
  const image = await readImage(expected, 6 * 1024 * 1024);
  if (image.mimeType !== 'image/png') throw new MdError('CAPTURE_RESULT_INVALID', 'Capture output does not have a PNG signature');
  return {
    content: [{ type: 'text', text: JSON.stringify(metadata, null, 2) }, { type: 'image', mimeType: 'image/png', data: image.data.toString('base64') }],
    structuredContent: metadata,
  };
}

// Reads a regular, non-symlinked PNG/JPEG file of bounded size.
async function readImage(file: string, limit: number) {
  let handle;
  try { handle = await open(file, constants.O_RDONLY | constants.O_NOFOLLOW); }
  catch (error) {
    const code = (error as NodeJS.ErrnoException).code;
    throw new MdError(code === 'ENOENT' ? 'IMAGE_MISSING' : 'CAPTURE_RESULT_INVALID', code === 'ENOENT' ? 'Image file does not exist' : 'Image is not a regular readable file');
  }
  try {
    const info = await handle.stat();
    if (!info.isFile()) throw new MdError('CAPTURE_RESULT_INVALID', 'Image is not a regular file');
    // Keep the encoded response below common clients' 10 MiB stdio buffer.
    if (info.size > limit) throw new MdError('CAPTURE_TOO_LARGE', `Image is ${info.size} bytes; inline limit is ${limit} bytes (the saved artifact remains available)`);
    const data = await handle.readFile();
    const mimeType = data.subarray(0, 8).equals(PNG) ? 'image/png' : data.subarray(0, 3).equals(JPEG) ? 'image/jpeg' : undefined;
    if (!mimeType) throw new MdError('CAPTURE_RESULT_INVALID', 'Image is neither PNG nor JPEG');
    return { data, mimeType };
  } finally { await handle.close(); }
}

// Collects results[*].result.images[*].path from a job snapshot.
export function imagePaths(value: unknown): string[] {
  const paths: string[] = [];
  const results = value && typeof value === 'object' ? (value as { results?: unknown }).results : undefined;
  if (!Array.isArray(results)) return paths;
  for (const step of results) {
    const images = step && typeof step === 'object' ? ((step as { result?: { images?: unknown } }).result)?.images : undefined;
    if (!Array.isArray(images)) continue;
    for (const image of images) {
      const file = image && typeof image === 'object' ? (image as { path?: unknown }).path : undefined;
      if (typeof file === 'string' && !paths.includes(file)) paths.push(file);
    }
  }
  return paths;
}

export type InlineImages = { images: { type: 'image'; mimeType: string; data: string }[]; attached: string[]; skipped: { path: string; reason: string }[] };

// Never throws: an image that cannot be attached is skipped with a reason.
export function inlineImages(config: Config, value: unknown, limits = INLINE_IMAGE_LIMITS): Promise<InlineImages> {
  return inlineImageFiles(config, imagePaths(value), limits);
}
export async function inlineImageFiles(config: Config, paths: string[], limits = INLINE_IMAGE_LIMITS): Promise<InlineImages> {
  const output: InlineImages = { images: [], attached: [], skipped: [] };
  let total = 0;
  for (const candidate of paths) {
    if (output.images.length >= limits.count) { output.skipped.push({ path: candidate, reason: `inline limit of ${limits.count} images reached` }); continue; }
    try {
      const file = await confineArtifactPath(candidate, config);
      const image = await readImage(file, limits.bytes);
      if (total + image.data.length > limits.totalBytes) { output.skipped.push({ path: candidate, reason: `total inline budget of ${limits.totalBytes} bytes reached` }); continue; }
      total += image.data.length;
      output.images.push({ type: 'image', mimeType: image.mimeType, data: image.data.toString('base64') });
      output.attached.push(file);
    } catch (error) {
      const { code, message } = errorData(error);
      output.skipped.push({ path: candidate, reason: `${code}: ${message}` });
    }
  }
  return output;
}
