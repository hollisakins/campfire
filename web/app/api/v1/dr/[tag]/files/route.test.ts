// GET /api/v1/dr/<tag>/files -- a release is the same for everyone: every
// caller gets the same files (the public file of each table and the field
// file lists), whatever programs they hold. No auth is 401 (the link account
// is refused by authenticateApiRequest, so it never gets a principal here),
// and a bare request too, unless the database serves a release's data
// signed out (release_data_signed_out) where the release pages are public.
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { NextRequest } from 'next/server';

vi.mock('server-only', () => ({}));

type Principal = { userId: string; access: { isAdmin: boolean; accessibleSlugs: string[] } } | null;
let principal: Principal = null;
vi.mock('@/lib/api-auth', () => ({ authenticateApiRequest: async () => principal }));
vi.mock('@/lib/storage', () => ({
  getS3ClientForBackend: () => ({ tag: 'osn' }),
  getBucketNameForBackend: () => 'campfire-jwst',
}));
vi.mock('@aws-sdk/s3-request-presigner', () => ({
  getSignedUrl: async (_c: unknown, cmd: { input: { Key: string } }) => `https://signed/${cmd.input.Key}`,
}));
// the database's switch (release_data_signed_out), read by lib/server/release-data
let signedOutOpen = false;
vi.mock('@/lib/supabase/service', () => ({
  createServiceClient: () => ({
    marker: 'service',
    rpc: async (fn: string) => (fn === 'release_data_signed_out'
      ? { data: signedOutOpen, error: null }
      : { data: null, error: { message: `unexpected rpc ${fn}` } }),
  }),
}));

let release: Record<string, unknown> | null = null;
let ledger: Record<string, unknown>[] = [];
const rosterCalls: unknown[][] = [];
vi.mock('@/lib/server/dr-exports', async () => {
  const actual = await vi.importActual<typeof import('@/lib/server/dr-exports')>('@/lib/server/dr-exports');
  return {
    ...actual,
    fetchRelease: async () => release,
    fetchLedger: async () => ledger,
    fetchProgramRoster: async (...args: unknown[]) => {
      rosterCalls.push(args.slice(1));
      return { pub: { is_public: true, spectra: 1, cfpipe_versions: [], crds_contexts: [] } };
    },
  };
});

import { GET } from './route';
import { resetReleaseDataMemo } from '@/lib/server/release-data';

function get(tag = 'DR-t') {
  return GET(new NextRequest(`http://x/api/v1/dr/${tag}/files`, { headers: { authorization: 'Bearer t' } }), {
    params: Promise.resolve({ tag }),
  });
}

const entry = (stream: string, partition: string, state = 'ready') => ({
  tag: 'DR-t', stream, partition, state, storage_key: `dr/DR-t/exports/${stream}/${partition.replace(/[^A-Za-z0-9._-]/g, '_')}.jsonl.gz`,
  sha256: 'sha256:x', size_bytes: 10, rows: 1, built_at: null, error: null,
});

beforeEach(() => {
  signedOutOpen = false;
  resetReleaseDataMemo();
  release = {
    tag: 'DR-t', state: 'published', components: ['nirspec', 'nircam/f'], dr_format_version: 1,
    counts: { spectra: 2 }, frozen_at: 't', published_at: 't', withdrawn_at: null, doi: null, notes: null, known_issues: null,
  };
  ledger = [
    entry('objects', 'public'), entry('spectra', 'public'),
    entry('manifest', 'public'), entry('manifest', 'nircam/f'),
    // a ledger from before releases were public: a program's own files
    entry('objects', 'priv'), entry('spectra', 'priv'),
    entry('line_fits', 'public', 'pending'),
  ];
});

describe('principals', () => {
  it('401 without a principal (link accounts land here too)', async () => {
    principal = null;
    expect((await get()).status).toBe(401);
  });

  it('no credential: 401 while a release\'s data needs an account, the release pages public or not', async () => {
    const bare = () =>
      GET(new NextRequest('http://x/api/v1/dr/DR-t/files'), { params: Promise.resolve({ tag: 'DR-t' }) });
    principal = null;
    for (const mode of ['all', 'public']) {
      vi.stubEnv('NEXT_PUBLIC_DR_PAGES', mode);
      expect((await bare()).status).toBe(401);
    }
    vi.unstubAllEnvs();
  });

  it('no credential, the switch open: answered as a reader only where the release pages are public', async () => {
    const bare = () =>
      GET(new NextRequest('http://x/api/v1/dr/DR-t/files'), { params: Promise.resolve({ tag: 'DR-t' }) });
    principal = null;
    signedOutOpen = true;
    vi.stubEnv('NEXT_PUBLIC_DR_PAGES', 'all');
    expect((await bare()).status).toBe(401);
    vi.stubEnv('NEXT_PUBLIC_DR_PAGES', 'public');
    // an admin principal the route must never consult for a bare request
    principal = { userId: 'a', access: { isAdmin: true, accessibleSlugs: [] } };
    const res = await bare();
    expect(res.status).toBe(200);
    expect((await res.json()).files.map((p: { stream: string; scope: string }) => `${p.stream}/${p.scope}`)).toEqual(
      ['objects/public', 'spectra/public', 'manifest/public', 'manifest/nircam/f'],
    );
    release = { ...release!, state: 'frozen', published_at: null };
    expect((await bare()).status).toBe(404);
    // a credential that is sent must still be valid
    principal = null;
    expect((await get()).status).toBe(401);
    vi.unstubAllEnvs();
  });

  it('every caller gets the public and field-level files, and no program file', async () => {
    const want = ['objects/public', 'spectra/public', 'manifest/public', 'manifest/nircam/f'];
    for (const slugs of [[], ['pub'], ['pub', 'priv']]) {
      principal = { userId: 'u', access: { isAdmin: false, accessibleSlugs: slugs } };
      const res = await get();
      expect(res.status).toBe(200);
      const body = await res.json();
      expect(body.tag).toBe('DR-t');
      expect(body.format_version).toBe(1);
      expect(body.complete).toBe(false); // one ledger row still pending
      expect(body.files.map((p: { stream: string; scope: string }) => `${p.stream}/${p.scope}`)).toEqual(want);
      expect(body.files.some((p: Record<string, unknown>) => 'covered_by_public' in p)).toBe(false);
      const field = body.files.find((p: { scope: string }) => p.scope === 'nircam/f');
      expect(field.url).toBe('https://signed/dr/DR-t/exports/manifest/nircam_f.jsonl.gz');
      expect(field.sha256).toBe('sha256:x');
    }
  });

  it('a component-shaped name is open only as a file list the release froze (Codex on #600)', async () => {
    ledger.push(entry('spectra', 'nircam/f'), entry('objects', 'nircam/f'), entry('manifest', 'nircam/g'));
    principal = { userId: 'u', access: { isAdmin: false, accessibleSlugs: ['pub'] } };
    const names = (await (await get()).json()).files.map(
      (p: { stream: string; scope: string }) => `${p.stream}/${p.scope}`,
    );
    expect(names).not.toContain('spectra/nircam/f');
    expect(names).not.toContain('objects/nircam/f');
    expect(names).not.toContain('manifest/nircam/g');
    expect(names).toContain('manifest/nircam/f');
  });

  it('a release carries no photometry: a photometry component\'s file list is not offered', async () => {
    release = { ...release!, components: ['nirspec', 'nircam/f', 'photometry/f/CAT v1'] };
    ledger.push(entry('manifest', 'photometry/f/CAT v1'));
    principal = { userId: 'u', access: { isAdmin: false, accessibleSlugs: ['pub'] } };
    const names = (await (await get()).json()).files.map(
      (p: { stream: string; scope: string }) => `${p.stream}/${p.scope}`,
    );
    expect(names).not.toContain('manifest/photometry/f/CAT v1');
  });

  it('an unpublished release is 404 to readers and visible to admins', async () => {
    release = { ...release!, state: 'frozen', published_at: null };
    principal = { userId: 'g', access: { isAdmin: false, accessibleSlugs: ['pub', 'priv'] } };
    expect((await get()).status).toBe(404);
    principal = { userId: 'a', access: { isAdmin: true, accessibleSlugs: ['pub', 'priv'] } };
    const res = await get();
    expect(res.status).toBe(200);
    expect((await res.json()).state).toBe('frozen');
  });

  it('unknown tag and bad tag', async () => {
    principal = { userId: 'a', access: { isAdmin: true, accessibleSlugs: [] } };
    release = null;
    expect((await get()).status).toBe(404);
    expect((await get('no spaces')).status).toBe(400);
  });
});

describe('bundle', () => {
  const recorded = {
    storage_key: 'dr/DR-t/bundle/0123456789abcdef/campfire-DR-t.tar.gz',
    sha256: 'sha256:0123456789abcdef' + '0'.repeat(48), size_bytes: 1234, tables: {},
  };
  const bare = () => GET(new NextRequest('http://x/api/v1/dr/DR-t/files'), { params: Promise.resolve({ tag: 'DR-t' }) });

  it('is answered presigned, with its full sha256, to whoever the route answers', async () => {
    release = { ...release!, bundle: recorded };
    const want = {
      url: 'https://signed/dr/DR-t/bundle/0123456789abcdef/campfire-DR-t.tar.gz',
      sha256: recorded.sha256, size_bytes: 1234,
    };
    principal = { userId: 'u', access: { isAdmin: false, accessibleSlugs: [] } };
    expect((await (await get()).json()).bundle).toEqual(want);
    // signed out only where the release pages are public and the switch is open, as the files
    principal = null;
    vi.stubEnv('NEXT_PUBLIC_DR_PAGES', 'public');
    expect((await bare()).status).toBe(401);
    signedOutOpen = true;
    resetReleaseDataMemo();
    vi.stubEnv('NEXT_PUBLIC_DR_PAGES', 'all');
    expect((await bare()).status).toBe(401);
    vi.stubEnv('NEXT_PUBLIC_DR_PAGES', 'public');
    expect((await (await bare()).json()).bundle).toEqual(want);
    // an unpublished release: to admins only, as its files
    release = { ...release!, state: 'exported', published_at: null };
    expect((await bare()).status).toBe(404);
    principal = { userId: 'g', access: { isAdmin: false, accessibleSlugs: ['pub'] } };
    expect((await get()).status).toBe(404);
    principal = { userId: 'a', access: { isAdmin: true, accessibleSlugs: [] } };
    expect((await (await get()).json()).bundle).toEqual(want);
    vi.unstubAllEnvs();
  });

  it('is null when not built, or recorded under another release\'s prefix', async () => {
    principal = { userId: 'u', access: { isAdmin: false, accessibleSlugs: [] } };
    release = { ...release!, bundle: null };
    expect((await (await get()).json()).bundle).toBeNull();
    release = { ...release!, bundle: { ...recorded, storage_key: 'dr/OTHER/bundle/0123456789abcdef/campfire-OTHER.tar.gz' } };
    expect((await (await get()).json()).bundle).toBeNull();
  });
});

describe('program roster', () => {
  it('is the release\'s own (no caller scope) and returned with the record', async () => {
    rosterCalls.length = 0;
    principal = { userId: 'g', access: { isAdmin: false, accessibleSlugs: ['pub', 'priv'] } };
    const res = await get();
    expect(res.status).toBe(200);
    expect(rosterCalls).toEqual([['DR-t']]);
    const body = await res.json();
    expect(body.programs).toEqual({ pub: { is_public: true, spectra: 1, cfpipe_versions: [], crds_contexts: [] } });
  });
});
