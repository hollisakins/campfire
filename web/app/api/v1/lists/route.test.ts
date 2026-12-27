// /api/v1/lists: create, edit and delete the caller's own tags (`cf.create_tag`,
// `cf.edit_tag`, `cf.delete_tag`). Runs the route through lib/server/lists.ts
// (the code the portal's actions share) over in-memory tables. Pins: bearer
// auth first, live-only, the writes made as the caller, the body contract, the
// slug rules, and the refusal codes the client phrases. The database half (what
// the policies allow, deleting a list with members) is
// supabase/tests/check_list_delete.sql.
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { NextRequest } from 'next/server';

vi.mock('server-only', () => ({}));

vi.mock('@/lib/api-auth', () => ({
  refuseNonInternal: async () => null,
  authenticateApiRequest: async (req: NextRequest) =>
    req.headers.get('authorization') === 'Bearer sk_test' ? { userId: 'me', method: 'api_key', access: {} } : null,
}));

type Row = Record<string, unknown>;
let tables: Record<'object_lists' | 'object_list_members' | 'user_profiles', Row[]>;
let hidden: Row[];  // lists the caller cannot see (another user's private ones)
const actedAs = vi.fn<(userId: string) => void>();

/** The slice of PostgREST lib/server/lists.ts uses. */
function fakeClient() {
  return {
    from(table: keyof typeof tables) {
      const filters: ((r: Row) => boolean)[] = [];
      let write: { op: 'insert' | 'update' | 'delete'; values?: Row } | null = null;
      let head = false;
      const run = () => {
        const taken = (slug: unknown, id?: unknown) =>
          [...tables.object_lists, ...hidden].some((r) => r.slug === slug && r.id !== id);
        const duplicate = { data: null, count: null, error: { code: '23505', message: 'duplicate key' } };
        if (write?.op === 'insert') {
          if (taken(write.values!.slug)) return duplicate;
          const row = { id: 100, created_at: 't0', updated_at: 't0', ...write.values };
          tables[table].push(row);
          return { data: [row], count: null, error: null };
        }
        const hit = tables[table].filter((r) => filters.every((f) => f(r)));
        if (write?.op === 'update') {
          const sent = Object.fromEntries(Object.entries(write.values!).filter(([, v]) => v !== undefined));
          if (sent.slug && hit.some((r) => taken(sent.slug, r.id))) return duplicate;
          hit.forEach((r) => Object.assign(r, sent));
        }
        if (write?.op === 'delete') tables[table] = tables[table].filter((r) => !hit.includes(r));
        return { data: head ? null : hit, count: hit.length, error: null };
      };
      const one = async () => {
        const { data, error } = run();
        return { data: data?.[0] ?? null, error };
      };
      const q = {
        select: (_columns?: string, opts?: { head?: boolean }) => { head = !!opts?.head; return q; },
        insert: (values: Row) => { write = { op: 'insert', values }; return q; },
        update: (values: Row) => { write = { op: 'update', values }; return q; },
        delete: () => { write = { op: 'delete' }; return q; },
        eq: (col: string, v: unknown) => { filters.push((r) => r[col] === v); return q; },
        neq: (col: string, v: unknown) => { filters.push((r) => r[col] !== v); return q; },
        single: one,
        maybeSingle: one,
        then: (resolve: (v: unknown) => unknown) => Promise.resolve(run()).then(resolve),
      };
      return q;
    },
  };
}
vi.mock('@/lib/server/caller-client', () => ({
  callerClient: async (userId: string) => { actedAs(userId); return fakeClient(); },
}));
vi.mock('@/lib/supabase/service', () => ({ createServiceClient: () => fakeClient() }));

import { DELETE, PATCH, POST } from './route';

const HANDLERS = { POST, PATCH, DELETE };

async function call(
  method: keyof typeof HANDLERS, body?: unknown, query: Record<string, string> = {}, token: string | null = 'sk_test',
) {
  const url = new URL('http://localhost/api/v1/lists');
  for (const [k, v] of Object.entries(query)) url.searchParams.set(k, v);
  const res = await HANDLERS[method](new NextRequest(url, {
    method,
    headers: token ? { authorization: `Bearer ${token}` } : {},
    ...(body === undefined ? {} : { body: typeof body === 'string' ? body : JSON.stringify(body) }),
  }));
  return { status: res.status, body: await res.json(), cache: res.headers.get('cache-control') };
}

const list = (id: number, slug: string, extra: Row = {}): Row => ({
  id, slug, name: `Tag ${id}`, description: 'old', visibility: 'private', is_system: false, color: '#aabbcc', icon: null,
  created_by: 'me', created_at: 't0', updated_at: 't0', ...extra,
});

beforeEach(() => {
  actedAs.mockClear();
  vi.spyOn(console, 'error').mockImplementation(() => {});
  tables = {
    object_lists: [
      list(1, 'me/lrds'),
      list(2, 'me/empty'),
      list(3, 'them/open', { created_by: 'them', visibility: 'public_edit' }),
      list(4, 'lrd', { created_by: 'me', is_system: true, visibility: 'public_edit' }),
    ],
    object_list_members: [{ id: 1, list_id: 1 }, { id: 2, list_id: 1 }, { id: 3, list_id: 3 }],
    user_profiles: [{ user_id: 'me', username: 'me.too', is_internal: true, is_group_account: false }],
  };
  hidden = [list(9, 'them/secret', { created_by: 'them' })];
});

const slugs = () => tables.object_lists.map((r) => r.slug);

describe('every method', () => {
  const requests: [keyof typeof HANDLERS, unknown, Record<string, string>][] = [
    ['POST', { name: 'New' }, {}],
    ['PATCH', { list: 'me/lrds', name: 'New' }, {}],
    ['DELETE', undefined, { list: 'me/empty' }],
  ];

  it('401 without a bearer credential, 400 on a dr parameter', async () => {
    const before = structuredClone(tables);
    for (const [method, body, query] of requests) {
      expect((await call(method, body, query, null)).status).toBe(401);
      expect((await call(method, body, { ...query, dr: 'DR2026.1' })).status).toBe(400);
    }
    expect(actedAs).not.toHaveBeenCalled();
    expect(tables).toEqual(before);
  });

  it('writes as the caller and is never cached', async () => {
    for (const [method, body, query] of requests) {
      const res = await call(method, body, query);
      expect(res.status).toBeLessThan(300);
      expect(res.cache).toBe('private, no-store');
    }
    expect(actedAs.mock.calls).toEqual([['me'], ['me'], ['me']]);
  });
});

describe('POST', () => {
  it('creates a private tag under the username by default', async () => {
    const res = await call('POST', { name: '  Broad Lines, z > 6 ' });
    expect(res.status).toBe(201);
    expect(res.body).toEqual({
      list: {
        id: 100, slug: 'me-too/broad-lines-z-6', name: 'Broad Lines, z > 6', description: null,
        visibility: 'private', is_system: false, created_by: 'me', created_at: 't0', updated_at: 't0',
      },
    });
  });

  it('takes the slug, description and visibility given', async () => {
    const res = await call('POST', { name: 'New', slug: 'me/new', description: ' why ', visibility: 'public_read' });
    expect(res.body.list).toMatchObject({ slug: 'me/new', description: 'why', visibility: 'public_read' });
  });

  it('numbers a default slug that is taken, and keeps it within the limit', async () => {
    tables.object_lists.push(list(5, 'me-too/twice'), list(6, 'me-too/twice-2'));
    expect((await call('POST', { name: 'Twice' })).body.list.slug).toBe('me-too/twice-3');
    const long = (await call('POST', { name: 'x'.repeat(100) })).body.list.slug;
    expect(long.length).toBeLessThanOrEqual(57);
  });

  it('409 on a slug that is taken, also by a tag the caller cannot see', async () => {
    for (const slug of ['me/lrds', 'them/secret']) {
      const res = await call('POST', { name: 'New', slug });
      expect([res.status, res.body.code]).toEqual([409, 'slug_taken']);
      expect(res.body.error).toContain(slug);
    }
  });

  it('403 for an account that may not create tags', async () => {
    tables.user_profiles[0].is_group_account = true;
    expect(await call('POST', { name: 'New' })).toMatchObject({ status: 403, body: { code: 'group_account' } });
    Object.assign(tables.user_profiles[0], { is_group_account: false, is_internal: false });
    expect(await call('POST', { name: 'New' })).toMatchObject({ status: 403, body: { code: 'cannot_comment' } });
  });

  it('400 on a malformed body, a bad name or a bad slug', async () => {
    const bodies: unknown[] = [
      'not json', '[]', 'null', {}, { name: 7 }, { name: ' a ' }, { name: 'x'.repeat(101) }, { name: '***' },
      { name: 'New', visibility: 'everyone' }, { name: 'New', color: '#ffffff' }, { name: 'New', is_system: true },
      ...['A/b', 'a/b/c', 'a b', '/a', 'a-', 'x', 'x'.repeat(61)].map((slug) => ({ name: 'New', slug })),
    ];
    for (const body of bodies) {
      const res = await call('POST', body);
      expect([JSON.stringify(body), res.status, res.body.code]).toEqual([JSON.stringify(body), 400, 'bad_request']);
    }
    expect(tables.object_lists).toHaveLength(4);
  });
});

describe('PATCH', () => {
  it('changes the fields given and leaves the others', async () => {
    const res = await call('PATCH', { list: 'me/lrds', visibility: 'public_read' });
    expect(res.body.list).toMatchObject({ slug: 'me/lrds', name: 'Tag 1', description: 'old', visibility: 'public_read' });
    expect(res.body.list.updated_at).not.toBe('t0');
    expect(tables.object_lists[0].color).toBe('#aabbcc');
  });

  it('an empty or null description clears it', async () => {
    for (const description of ['', null]) {
      tables.object_lists[0].description = 'old';
      expect((await call('PATCH', { list: 'me/lrds', description })).body.list.description).toBeNull();
    }
  });

  it('400 with nothing to change, a bad name, or a field edited in the portal', async () => {
    for (const body of [{ list: 'me/lrds' }, { name: 'New' }, { list: 'me/lrds', name: '' },
      { list: 'me/lrds', slug: 'me/other' }, { list: 'me/lrds', created_by: 'them' }]) {
      expect(await call('PATCH', body)).toMatchObject({ status: 400, body: { code: 'bad_request' } });
    }
    expect(tables.object_lists[0]).toEqual(list(1, 'me/lrds'));
  });
});

describe('DELETE', () => {
  it('deletes an empty tag', async () => {
    const res = await call('DELETE', undefined, { list: 'me/empty' });
    expect(res).toMatchObject({ status: 200, body: { list: { slug: 'me/empty' }, members: 0 } });
    expect(slugs()).not.toContain('me/empty');
  });

  it('refuses a tag that holds objects unless forced', async () => {
    const unforced: Record<string, string>[] = [{}, { force: 'false' }, { force: '1' }];
    for (const query of unforced) {
      const res = await call('DELETE', undefined, { list: 'me/lrds', ...query });
      expect(res).toMatchObject({ status: 409, body: { code: 'not_empty', members: 2 } });
    }
    expect(slugs()).toContain('me/lrds');
    const res = await call('DELETE', undefined, { list: 'me/lrds', force: 'true' });
    expect(res).toMatchObject({ status: 200, body: { list: { slug: 'me/lrds' }, members: 2 } });
    expect(slugs()).not.toContain('me/lrds');
  });

  it('400 without a slug', async () => {
    expect((await call('DELETE')).status).toBe(400);
  });
});

describe('a tag that is not the caller\'s', () => {
  it('can be neither edited nor deleted', async () => {
    const before = structuredClone(tables.object_lists);
    const cases: [string, number, string][] = [
      ['them/open', 403, 'not_owner'],
      ['lrd', 403, 'not_owner'],            // a system tag, whoever made it
      ['them/secret', 404, 'list_not_found'],
      ['nope', 404, 'list_not_found'],
    ];
    for (const [slug, status, code] of cases) {
      expect(await call('PATCH', { list: slug, name: 'Mine now' })).toMatchObject({ status, body: { code } });
      expect(await call('DELETE', undefined, { list: slug, force: 'true' })).toMatchObject({ status, body: { code } });
    }
    expect(tables.object_lists).toEqual(before);
  });
});
