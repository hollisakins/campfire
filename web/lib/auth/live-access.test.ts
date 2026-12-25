import { expect, it, vi } from 'vitest';
import { createClient } from '@supabase/supabase-js';
import { readLiveAccess } from './live-access';

const db = (fetch: typeof globalThis.fetch) => createClient('http://db.invalid', 'key', { global: { fetch }, auth: { persistSession: false } });
const answers = (body: string, status = 200) => db(async () => new Response(body, { status, headers: { 'Content-Type': 'application/json' } }));

it("is the database's answer, and null when it gives none", async () => {
  expect(await readLiveAccess(answers('true'))).toBe(true);
  expect(await readLiveAccess(answers('false'))).toBe(false);
  expect(await readLiveAccess(answers('{"message":"down"}', 503))).toBeNull();
});

it('does not wait for a database that hangs', async () => {
  const hangs = vi.fn((_: unknown, init?: RequestInit) => new Promise<Response>((_resolve, reject) => {
    const signal = init!.signal!;
    if (signal.aborted) reject(signal.reason);
    signal.addEventListener('abort', () => reject(signal.reason));
  }));
  expect(await readLiveAccess(db(hangs as typeof fetch), 1)).toBeNull();
  expect(hangs).toHaveBeenCalled();
});
