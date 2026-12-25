// POST /api/objects/match: signed-in only, bounded input, the match runs on the
// caller's own client (RLS) with the caller's programs, and nothing is cached.
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { NextRequest } from 'next/server';
import { MAX_CATALOG_ROWS, MAX_MATCH_RADIUS_ARCSEC } from '@/lib/catalog-match';

vi.mock('server-only', () => ({}));

const rpc = vi.fn<(name: string, args: Record<string, unknown>) => Promise<{ data: unknown; error: unknown }>>();
let signedIn = true;
vi.mock('@/lib/auth/identity', () => ({
  getRequestPrincipal: async () => signedIn
    ? { user: { id: 'user-1' }, supabase: { rpc }, access: { accessibleSlugs: ['pa', 'pb'] } }
    : null,
}));

import { POST } from './route';

const BODY = { ra: [150.1, 150.2], dec: [2.2, 2.3], radius: 0.5, list: 7 };
const MATCH = { row: 0, object_name: 'J1', ra: 150.1, dec: 2.2, separation: 0.1, tagged: false };

const post = (body: unknown) => POST(new NextRequest('http://localhost/api/objects/match', {
  method: 'POST',
  body: typeof body === 'string' ? body : JSON.stringify(body),
}));

beforeEach(() => {
  signedIn = true;
  rpc.mockReset();
  rpc.mockResolvedValue({ data: [MATCH], error: null });
});

describe('POST /api/objects/match', () => {
  it('matches as the caller, in the caller scope', async () => {
    const res = await post(BODY);
    expect(res.status).toBe(200);
    expect(res.headers.get('cache-control')).toBe('private, no-store');
    expect(await res.json()).toEqual({ matches: [MATCH] });
    expect(rpc).toHaveBeenCalledWith('match_objects_to_positions', {
      p_ra: BODY.ra, p_dec: BODY.dec, p_radius_arcsec: 0.5, p_program_slugs: ['pa', 'pb'], p_list_id: 7,
    });
  });

  it('401 when signed out', async () => {
    signedIn = false;
    expect((await post(BODY)).status).toBe(401);
    expect(rpc).not.toHaveBeenCalled();
  });

  it('400 on anything but a bounded list of positions', async () => {
    const many = Array.from({ length: MAX_CATALOG_ROWS + 1 }, () => 1);
    for (const body of [
      'not json',
      { ...BODY, ra: [], dec: [] },
      { ...BODY, ra: [150.1] },
      { ...BODY, ra: [150.1, null] },
      { ...BODY, ra: [150.1, 361] },
      { ...BODY, dec: [2.2, -91] },
      { ...BODY, dec: '2.2' },
      { ...BODY, ra: many, dec: many },
      { ...BODY, radius: 0 },
      { ...BODY, radius: MAX_MATCH_RADIUS_ARCSEC + 1 },
      { ...BODY, radius: '0.5' },
      { ...BODY, list: 'seven' },
    ]) {
      expect((await post(body)).status).toBe(400);
    }
    expect(rpc).not.toHaveBeenCalled();
  });

  it('500 without the database message when the match fails', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    rpc.mockResolvedValue({ data: null, error: { message: 'canceling statement' } });
    const res = await post(BODY);
    expect(res.status).toBe(500);
    expect(JSON.stringify(await res.json())).not.toContain('canceling');
  });
});
