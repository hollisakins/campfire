// POST /api/v1/lists/members — tag / untag objects on one of the caller's own
// tags (`cf.tag_objects` / `cf.untag_objects`). Pins: bearer auth first, the
// live-only contract (a `dr` parameter is a 400), the body contract (slug,
// add | remove, 1..1000 string ids), the RPC call on the explicit user under
// the caller's scope, the refusal codes the client phrases, and no caching.
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { NextRequest } from 'next/server';

vi.mock('server-only', () => ({}));

let admin = false;
const authenticate = vi.fn(async (req: NextRequest) => {
  const bearer = (req.headers.get('authorization') ?? '').replace(/^Bearer /, '');
  if (bearer !== 'sk_test') return null;
  return {
    userId: 'user-1',
    method: 'api_key',
    access: { isAdmin: admin, isLinkAccount: false, linkScope: null, accessibleSlugs: ['pa', 'pb'] },
  };
});
vi.mock('@/lib/api-auth', () => ({ authenticateApiRequest: (req: NextRequest) => authenticate(req), refuseNonInternal: async () => null }));

const rpc = vi.fn<(name: string, args: Record<string, unknown>) => Promise<{ data: unknown; error: unknown }>>();
vi.mock('@/lib/supabase/service', () => ({ createServiceClient: () => ({ rpc }) }));

import { POST } from './route';

const OK = {
  list: { id: 7, slug: 'me/lrds', name: 'My LRDs' },
  action: 'add',
  changed: ['obj-1'],
  unchanged: ['obj-2'],
  conflict: ['obj-4'],
  not_found: ['obj-3'],
};

function request(body: unknown, query: Record<string, string> = {}, token: string | null = 'sk_test') {
  const url = new URL('http://localhost/api/v1/lists/members');
  for (const [k, v] of Object.entries(query)) url.searchParams.set(k, v);
  return new NextRequest(url, {
    method: 'POST',
    headers: { 'content-type': 'application/json', ...(token ? { authorization: `Bearer ${token}` } : {}) },
    body: typeof body === 'string' ? body : JSON.stringify(body),
  });
}

const BODY = { list: 'me/lrds', action: 'add', object_names: ['obj-1', 'obj-2', 'obj-3'] };

beforeEach(() => {
  authenticate.mockClear();
  rpc.mockReset();
  rpc.mockResolvedValue({ data: OK, error: null });
  admin = false;
});

describe('POST /api/v1/lists/members', () => {
  it('401 without a bearer credential, before reading the body', async () => {
    const res = await POST(request(BODY, {}, null));
    expect(res.status).toBe(401);
    expect(rpc).not.toHaveBeenCalled();
  });

  it('400 on a dr parameter: a release is read-only', async () => {
    const res = await POST(request(BODY, { dr: 'DR2026.1' }));
    expect(res.status).toBe(400);
    expect(rpc).not.toHaveBeenCalled();
  });

  it('400 on a malformed body', async () => {
    const bodies: unknown[] = [
      'not json',
      { ...BODY, list: '' },
      { ...BODY, list: 7 },
      { ...BODY, action: 'toggle' },
      { ...BODY, object_names: [] },
      { ...BODY, object_names: 'obj-1' },
      { ...BODY, object_names: ['obj-1', 5] },
      { ...BODY, object_names: ['obj-1', ''] },
      { ...BODY, object_names: Array.from({ length: 1001 }, (_, i) => `obj-${i}`) },
    ];
    for (const body of bodies) {
      const res = await POST(request(body));
      expect(res.status).toBe(400);
      expect((await res.json()).code).toBe('bad_request');
    }
    expect(rpc).not.toHaveBeenCalled();
  });

  it('calls list_members_edit as the caller, under the caller scope', async () => {
    const res = await POST(request(BODY));
    expect(res.status).toBe(200);
    expect(res.headers.get('cache-control')).toBe('private, no-store');
    expect(rpc).toHaveBeenCalledWith('list_members_edit', {
      p_user_id: 'user-1',
      p_list_slug: 'me/lrds',
      p_action: 'add',
      p_object_names: ['obj-1', 'obj-2', 'obj-3'],
      p_program_slugs: ['pa', 'pb'],
      p_include_unpublished: false,
    });
    expect(await res.json()).toEqual({
      list: { slug: 'me/lrds', name: 'My LRDs' },
      action: 'add',
      changed: ['obj-1'],
      unchanged: ['obj-2'],
      conflict: ['obj-4'],
      not_found: ['obj-3'],
    });
  });

  it('accepts the old body key object_ids (names) as object_names', async () => {
    const res = await POST(request({ list: 'me/lrds', action: 'add', object_ids: ['obj-1', '123'] }));
    expect(res.status).toBe(200);
    expect(rpc.mock.calls[0][1]).toMatchObject({ p_object_names: ['obj-1', '123'] });
  });

  it('an admin reaches unpublished objects; remove passes through', async () => {
    admin = true;
    await POST(request({ ...BODY, action: 'remove' }));
    expect(rpc.mock.calls[0][1]).toMatchObject({ p_action: 'remove', p_include_unpublished: true });
  });

  it('maps the refusals to a status and a code', async () => {
    const cases: [string, number, string][] = [
      ['not_owner', 403, 'not_owner'],
      ['cannot_comment', 403, 'cannot_comment'],
      ['list_not_found', 404, 'list_not_found'],
      ['bad_action', 400, 'bad_request'],
    ];
    for (const [error, status, code] of cases) {
      rpc.mockResolvedValueOnce({ data: { error }, error: null });
      const res = await POST(request(BODY));
      expect(res.status).toBe(status);
      expect((await res.json()).code).toBe(code);
      expect(res.headers.get('cache-control')).toBe('private, no-store');
    }
  });

  it('500 when the RPC fails', async () => {
    rpc.mockResolvedValueOnce({ data: null, error: { message: 'boom' } });
    expect((await POST(request(BODY))).status).toBe(500);
  });
});
