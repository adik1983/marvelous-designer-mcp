import { MdError } from './config.js';

// Decode after framing: a socket chunk can end in the middle of a UTF-8 character.
export class JsonLineReader {
  private chunks: Buffer[] = [];
  private bytes = 0;
  private complete = false;
  constructor(private limit: number, private side: 'request' | 'response') {}

  push(chunk: Buffer): string | undefined {
    if (this.complete) return undefined;
    const newline = chunk.indexOf(10);
    const frame = newline < 0 ? chunk : chunk.subarray(0, newline);
    this.bytes += frame.length;
    if (this.bytes > this.limit) throw new MdError(this.side === 'request' ? 'REQUEST_TOO_LARGE' : 'RESULT_TOO_LARGE', `Broker ${this.side} exceeds ${this.limit} bytes`);
    this.chunks.push(frame);
    if (newline < 0) return undefined;
    this.complete = true;
    try { return new TextDecoder('utf-8', { fatal: true }).decode(Buffer.concat(this.chunks, this.bytes)); }
    catch { throw new MdError('IPC_INVALID_UTF8', `Broker ${this.side} is not valid UTF-8`); }
    finally { this.chunks = []; }
  }
}
