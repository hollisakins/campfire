// POST /api/v1/storage/presign?dr=<tag> -- a release's archived copies are
// authorized by reading the release's file list AS THE CALLER, so
// select_dr_manifest decides: the programs public at the release's freeze,
// membership today. The route never authorizes a release file by the
// caller's live program set. Here the caller's client applies that rule to a
// fake manifest; the rule itself is guarded in supabase/tests.
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { NextRequest } from 'next/server';

vi.mock('server-only', () => ({}));

type Who = { userId: string; isAdmin: boolean; members: string[]; live: string[] };
let who: Who;
vi.mock('@/lib/api-auth', () => ({
  authenticateApiRequest: async (req: NextRequest) =>
    req.headers.get('authorization') ? { userId: who.userId, method: 'api_key', access: { isAdmin: who.isAdmin, isLinkAccount: false, accessibleSlugs: who.live } } : null,
}));
vi.mock('@/lib/api-helpers', () => ({
  getAccessiblePrograms: async () => who.live,
  isAdminUser: async () => who.isAdmin,
}));
vi.mock('@/lib/server/bearer-release', () => ({
  assertBearerReleaseAccess: async (req: NextRequest) => ({ tag: req.nextUrl.searchParams.get('dr') }),
}));
vi.mock('@/lib/r2', () => ({ generateDownloadUrls: async (keys: string[]) => keys.map((k) => `https://signed/${k}`) }));
vi.mock('@/lib/server/cdn-front', () => ({ frontUrlsForResolved: async () => new Map() }));
vi.mock('@/lib/supabase/service', () => ({
  createServiceClient: () => ({
    from: (table: string) => { throw new Error(`the service role read ${table} for a release file`); },
    rpc: () => { throw new Error('the service role authorized a release file'); },
  }),
}));

// the release, frozen while `ember` was proprietary and `pub` public
const FROZEN_PUBLIC = ['pub'];
type Row = Record<string, unknown>;
const KEY_EMBER = 'data/products/nirspec/ember_p1/ember_p1_prism_clear_1_spec.fits';
const KEY_PUB = 'data/products/nirspec/pub_p1/pub_p1_prism_clear_2_spec.fits';
const manifest: Row[] = [
  { tag: 'DR-t', storage_key: KEY_EMBER, program_slug: 'ember', product_type: 'nirspec_spec', component: 'nirspec',
    archive_key: 'archive/e/x', content_hash: 'sha256:e', stamped_hash: null, size_bytes: 1, backend: 'osn', bucket: 'data', byte_state: 'copied' },
  { tag: 'DR-t', storage_key: KEY_PUB, program_slug: 'pub', product_type: 'nirspec_spec', component: 'nirspec',
    archive_key: 'archive/p/x', content_hash: 'sha256:p', stamped_hash: null, size_bytes: 1, backend: 'osn', bucket: 'data', byte_state: 'copied' },
];
const asked: string[] = [];
vi.mock('@/lib/server/caller-client', () => ({
  callerClient: async (userId: string) => {
    asked.push(userId);
    // select_dr_manifest as this account reads it
    const readable = (r: Row) => r.program_slug == null || who.isAdmin
      || FROZEN_PUBLIC.includes(String(r.program_slug)) || who.members.includes(String(r.program_slug));
    return {
      from: () => {
        let rows = manifest.filter(readable);
        const chain: Record<string, unknown> = {};
        Object.assign(chain, {
          select: () => chain,
          eq: (c: string, v: unknown) => { rows = rows.filter((r) => r[c] === v); return chain; },
          in: (c: string, vs: unknown[]) => { rows = rows.filter((r) => vs.includes(r[c])); return chain; },
          then: (res: (v: unknown) => unknown) => Promise.resolve({ data: rows, error: null }).then(res),
        });
        return chain;
      },
    };
  },
}));

import { POST } from './route';

function presign(keys: string[]) {
  return POST(new NextRequest('http://x/api/v1/storage/presign?dr=DR-t', {
    method: 'POST', headers: { authorization: 'Bearer sk', 'content-type': 'application/json' }, body: JSON.stringify({ keys }),
  }));
}

beforeEach(() => { asked.length = 0; });

describe('POST /api/v1/storage/presign?dr=', () => {
  it('a program proprietary at the freeze and public since: its members only', async () => {
    // the live archive now shows ember to everyone
    who = { userId: 'viewer', isAdmin: false, members: [], live: ['pub', 'ember'] };
    expect(Object.keys((await (await presign([KEY_EMBER, KEY_PUB])).json()).urls)).toEqual([KEY_PUB]);
    expect(asked).toEqual(['viewer']);
    who = { userId: 'member', isAdmin: false, members: ['ember'], live: ['pub', 'ember'] };
    expect(Object.keys((await (await presign([KEY_EMBER, KEY_PUB])).json()).urls).sort()).toEqual([KEY_EMBER, KEY_PUB].sort());
    who = { userId: 'admin', isAdmin: true, members: [], live: [] };
    expect(Object.keys((await (await presign([KEY_EMBER])).json()).urls)).toEqual([KEY_EMBER]);
  });

  it('a program public at the freeze and proprietary since: still every account\'s under that tag', async () => {
    who = { userId: 'viewer', isAdmin: false, members: [], live: [] };      // the live archive closed pub
    expect(Object.keys((await (await presign([KEY_PUB])).json()).urls)).toEqual([KEY_PUB]);
  });
});
