// /api/dr/table: one table of a release as a single file, merged from the
// per-program files the viewer may read.
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { NextRequest } from 'next/server';
import { gunzipSync, gzipSync } from 'node:zlib';

vi.mock('server-only', () => ({}));
vi.mock('@/lib/dr-pages', () => ({ drPagesMode: () => 'all', drPagesAccess: (_m: string, v: { signedIn: boolean }) => (v.signedIn ? 'show' : 'not-found') }));

let signedIn = true;
vi.mock('@/lib/auth/identity', () => ({
  getRequestPrincipal: async () => (signedIn
    ? { user: { id: 'u1' }, supabase: {}, access: { isAdmin: false, isLinkAccount: false, accessibleSlugs: ['glass', 'jades'] } }
    : null),
}));
vi.mock('@/lib/supabase/service', () => ({ createServiceClient: () => ({}) }));
vi.mock('@/lib/server/dr-releases', () => ({ getRelease: async () => ({ tag: 'nirspec-v1.0', components: ['nirspec'] }) }));

type Row = { stream: string; partition: string; storage_key: string | null; state: string; size_bytes: number };
let ledger: Row[] = [];
vi.mock('@/lib/server/dr-exports', async (orig) => ({
  ...(await orig<typeof import('@/lib/server/dr-exports')>()),
  fetchLedger: async () => ledger,
}));

const objects: Record<string, string> = {};
const read: string[] = [];
vi.mock('@/lib/storage', () => ({
  getBucketNameForBackend: () => 'data',
  getS3ClientForBackend: () => ({
    send: async (cmd: { input: { Key: string } }) => {
      read.push(cmd.input.Key);
      return { Body: { transformToByteArray: async () => new Uint8Array(gzipSync(Buffer.from(objects[cmd.input.Key], 'utf-8'))) } };
    },
  }),
}));
vi.mock('@aws-sdk/client-s3', () => ({ GetObjectCommand: class { input: unknown; constructor(input: unknown) { this.input = input; } } }));

import { GET } from './route';

const file = (stream: string, partition: string, lines: object[], size = 100): Row => {
  const key = `dr/nirspec-v1.0/exports/${stream}/${partition}.jsonl.gz`;
  objects[key] = lines.map((l) => JSON.stringify(l)).join('\n') + '\n';
  return { stream, partition, storage_key: key, state: 'ready', size_bytes: size };
};
const get = (stream: string) => GET(new NextRequest(`http://x/api/dr/table?tag=nirspec-v1.0&stream=${stream}`));
const rowsOf = async (res: Response) =>
  gunzipSync(Buffer.from(await res.arrayBuffer())).toString('utf-8').trimEnd().split('\n').map((l) => JSON.parse(l));

beforeEach(() => {
  signedIn = true;
  read.length = 0;
  ledger = [
    file('objects', 'glass', [{ id: 7, programs: ['glass'], n_spectra: 1, reviewed_spectrum_ids: null }]),
    file('objects', 'jades', [{ id: 7, programs: ['jades'], n_spectra: 1, reviewed_spectrum_ids: null }, { id: 8, programs: ['jades'] }]),
    file('objects', 'secret', [{ id: 9, programs: ['secret'] }]),
    file('spectra', 'glass', [{ spectrum_id: 's1', object_db_id: 7, target_id: 't1' }]),
    file('spectra', 'jades', [{ spectrum_id: 's2', object_db_id: 7, target_id: 't2' }]),
    file('spectra', 'secret', [{ spectrum_id: 's9', object_db_id: 9 }]),
  ];
});

describe('GET /api/dr/table', () => {
  it('merges the files of the programs the viewer may read into one download', async () => {
    const res = await get('objects');
    expect(res.status).toBe(200);
    expect(res.headers.get('content-disposition')).toBe('attachment; filename="nirspec-v1.0_objects.jsonl.gz"');
    expect(res.headers.get('cache-control')).toContain('private');
    const rows = await rowsOf(res);
    expect(rows.map((r) => r.id)).toEqual([7, 8]);                     // one row per object; nothing of `secret`
    expect(rows[0].programs).toEqual(['glass', 'jades']);
    expect(rows[0].n_spectra).toBe(2);                                 // over the spectra held
    expect(read.some((k) => k.includes('secret'))).toBe(false);        // never even fetched
  });
  it('concatenates a table whose rows belong to one program each', async () => {
    const rows = await rowsOf(await get('spectra'));
    expect(rows.map((r) => r.spectrum_id)).toEqual(['s1', 's2']);
  });
  it('is a 404 for an unknown table, a table with no readable file, or no session', async () => {
    expect((await get('nope')).status).toBe(404);
    expect((await get('line_fits')).status).toBe(404);
    signedIn = false;
    expect((await get('objects')).status).toBe(404);
  });
  it('refuses to merge a table past the size limit', async () => {
    ledger = [file('spectra', 'glass', [{ spectrum_id: 's1' }], 300 * 1024 * 1024)];
    expect((await get('spectra')).status).toBe(413);
  });
});
