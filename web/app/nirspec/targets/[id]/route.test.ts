// GET /nirspec/targets/<name>: an object's name is its position, so the
// redirect to it goes to a visitor who may read the target, or by what a link
// preview may show, and signed out no answer tells a hidden name from a wrong one.
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { NextRequest } from 'next/server';

vi.mock('server-only', () => ({}));

const OBJECT: Record<string, string> = { open_1: 'J1', closed_1: 'J2' };
const PROGRAM: Record<string, string> = { open_1: 'open', closed_1: 'closed' };
// The rows a client may read: by the database's policies, or every one of them.
const client = (reads: () => string[]) => ({
  from: () => {
    let name = '';
    let programs = reads();
    const q = {
      select: () => q,
      eq: (column: string, value: string) => { if (column === 'target_name') name = value; return q; },
      in: (_: string, only: string[]) => { programs = programs.filter((p) => only.includes(p)); return q; },
      maybeSingle: async () => ({ data: programs.includes(PROGRAM[name]) ? { objects: { object_name: OBJECT[name] } } : null, error: null }),
    };
    return q;
  },
});
let mine: string[] | null;
let preview: string[];
vi.mock('@/lib/auth/identity', () => ({ getRequestIdentity: async () => ({ user: mine && { id: 'u' }, supabase: client(() => mine ?? []) }) }));
vi.mock('@/lib/supabase/service', () => ({ createServiceClient: () => client(() => ['open', 'closed']) }));
vi.mock('@/lib/server/public-programs', () => ({ previewProgramSlugs: async () => preview }));

let live: boolean;
vi.mock('@/lib/auth/access-context', () => ({ getAccessContext: async () => ({ canReadLive: live }) }));
vi.mock('@/lib/server/newest-release', () => ({ newestRelease: async () => releaseSource('nirspec-v1') }));
vi.mock('@/lib/server/page-in', () => ({ objectOfTarget: async (_: unknown, name: string) => (name === 'open_1' ? 'J9' : null) }));

import { releaseSource } from '@/lib/sources/source';
import { GET } from './route';

const get = async (name: string, query = '') => {
  const res = await GET(new NextRequest(`http://localhost/nirspec/targets/${name}${query}`), { params: Promise.resolve({ id: name }) });
  return [res.status, res.headers.get('location'), await res.text()] as const;
};

beforeEach(() => { mine = null; preview = ['open']; live = true; });

describe('GET /nirspec/targets/[id]', () => {
  it('signed out, leads to an object only for what a preview may show, and to the sign-in page for any other name', async () => {
    expect((await get('open_1', '?grating=prism&sort=z')).slice(0, 2)).toEqual([307, '/nirspec/objects/J1?sort=z']);
    expect((await get('closed_1', '?a=1')).slice(0, 2)).toEqual([307, `/login?redirect=${encodeURIComponent('/nirspec/targets/closed_1?a=1')}`]);
    expect((await get('nothing')).slice(0, 2)).toEqual([307, `/login?redirect=${encodeURIComponent('/nirspec/targets/nothing')}`]);
    preview = [];
    expect((await get('open_1'))[1]).toMatch(/^\/login/);
  });

  it('signed in, reads as the viewer', async () => {
    mine = ['open'];
    expect((await get('open_1'))[1]).toBe('/nirspec/objects/J1');
    // hidden or wrong, the address of an object that is not there: the site's own 404
    expect((await get('closed_1')).slice(0, 2)).toEqual([307, '/nirspec/objects/closed_1']);
    expect((await get('nothing')).slice(0, 2)).toEqual([307, '/nirspec/objects/nothing']);
    mine = ['open', 'closed'];
    expect((await get('closed_1'))[1]).toBe('/nirspec/objects/J2');
  });

  it('leads an account that does not read live to the object in the newest release', async () => {
    mine = [];
    live = false;
    expect((await get('open_1', '?sort=z'))[1]).toBe('/releases/nirspec-v1/browse/objects/J9?sort=z');
    expect((await get('closed_1'))[1]).toBe('/nirspec/objects/closed_1');
  });
});
