import { describe, it, expect, vi, beforeEach } from 'vitest';

/**
 * addObjectToList on a taken position. Members are unique on
 * (list_id, ra, dec): the action inserts, and on a unique violation re-links a
 * coordinate-only row or reports who holds the position. It must never send a
 * write that could move another object's row (an upsert on the position did).
 * The database half (the re-link is audited) is supabase/tests/check_list_member_relink.sql.
 */

vi.mock('server-only', () => ({}));
vi.mock('@/lib/supabase/server', () => ({}));
vi.mock('@/lib/server/lists', () => ({ fetchMyShareRoles: async () => new Map() }));
vi.mock('@/lib/auth/access-context', () => ({ getAccessContext: async () => ({ canComment: true }) }));

const USER = 'user-1';
const LIST = 7;
const POS = { ra: 150.123456789012, dec: 2.2000000000000006 };

type Row = { id: number; list_id: number; object_id: number | null; ra: number; dec: number };
type Call = { op: string; filters: [string, string, unknown][]; values?: unknown };

/** The slice of PostgREST the action uses, over an in-memory members table. */
function fakeSupabase(members: Row[]) {
  const calls: Call[] = [];
  const from = (table: string) => {
    if (table === 'object_lists') {
      const q = { select: () => q, eq: () => q, single: async () => ({ data: { created_by: USER, visibility: 'private' } }) };
      return q;
    }
    if (table !== 'object_list_members') throw new Error(`unexpected table ${table}`);
    const call: Call = { op: '', filters: [] };
    calls.push(call);
    const matches = (r: Row) => call.filters.every(([kind, col, v]) =>
      kind === 'is' ? r[col as keyof Row] === null : r[col as keyof Row] === v);
    const run = () => {
      if (call.op === 'update') {
        const hit = members.filter(matches);
        hit.forEach((r) => Object.assign(r, call.values));
        return { data: hit.map((r) => ({ id: r.id })), error: null };
      }
      return { data: members.filter(matches).map((r) => ({ id: r.id })), error: null };
    };
    const q = {
      insert: async (row: Omit<Row, 'id'>) => {
        call.op = 'insert';
        call.values = row;
        if (members.some((r) => r.list_id === row.list_id && r.ra === row.ra && r.dec === row.dec)) {
          return { error: { code: '23505', message: 'duplicate key value violates unique constraint' } };
        }
        members.push({ id: members.length + 1, ...row });
        return { error: null };
      },
      update: (values: unknown) => { call.op = 'update'; call.values = values; return q; },
      select: () => { call.op ||= 'select'; return q; },
      eq: (col: string, v: unknown) => { call.filters.push(['eq', col, v]); return q; },
      is: (col: string, v: unknown) => { call.filters.push(['is', col, v]); return q; },
      limit: () => q,
      upsert: () => { throw new Error('addObjectToList must not upsert on the position'); },
      then: (resolve: (v: unknown) => unknown) => Promise.resolve(run()).then(resolve),
    };
    return q;
  };
  return { client: { from }, calls };
}

async function add(members: Row[], objectId: number) {
  const { client, calls } = fakeSupabase(members);
  vi.doMock('@/lib/auth/identity', () => ({
    getRequestIdentity: async () => ({ user: { id: USER }, supabase: client }),
  }));
  const { addObjectToList } = await import('@/lib/actions/lists');
  const result = await addObjectToList(LIST, objectId, POS.ra, POS.dec);
  return { result, calls };
}

beforeEach(() => { vi.resetModules(); });

describe('addObjectToList', () => {
  it('inserts at a free position', async () => {
    const members: Row[] = [];
    const { result, calls } = await add(members, 11);
    expect(result).toEqual({});
    expect(members).toEqual([{ id: 1, list_id: LIST, object_id: 11, ...POS }]);
    expect(calls.map((c) => c.op)).toEqual(['insert']);
  });

  it('re-links a coordinate-only member at the position', async () => {
    const members: Row[] = [{ id: 1, list_id: LIST, object_id: null, ...POS }];
    const { result, calls } = await add(members, 11);
    expect(result).toEqual({});
    expect(members).toEqual([{ id: 1, list_id: LIST, object_id: 11, ...POS }]);
    // The write itself carries `object_id IS NULL`: a linked row cannot match it.
    const update = calls.find((c) => c.op === 'update')!;
    expect(update.values).toEqual({ object_id: 11 });
    expect(update.filters).toEqual([
      ['eq', 'list_id', LIST], ['eq', 'ra', POS.ra], ['eq', 'dec', POS.dec], ['is', 'object_id', null],
    ]);
  });

  it('is a no-op when the object already holds the position', async () => {
    const members: Row[] = [{ id: 1, list_id: LIST, object_id: 11, ...POS }];
    const { result } = await add(members, 11);
    expect(result).toEqual({});
    expect(members).toEqual([{ id: 1, list_id: LIST, object_id: 11, ...POS }]);
  });

  it('reports a conflict and leaves the tag when another object holds the position', async () => {
    const members: Row[] = [{ id: 1, list_id: LIST, object_id: 22, ...POS }];
    const { result } = await add(members, 11);
    expect(result).toEqual({ error: 'Another object at this position already has this tag', conflict: true });
    expect(members).toEqual([{ id: 1, list_id: LIST, object_id: 22, ...POS }]);
  });

  it('passes any other insert error through', async () => {
    const { client } = fakeSupabase([]);
    const from = (table: string) => table === 'object_list_members'
      ? { insert: async () => ({ error: { code: '42501', message: 'row-level security' } }) }
      : client.from(table);
    vi.doMock('@/lib/auth/identity', () => ({
      getRequestIdentity: async () => ({ user: { id: USER }, supabase: { from } }),
    }));
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const { addObjectToList } = await import('@/lib/actions/lists');
    expect(await addObjectToList(LIST, 11, POS.ra, POS.dec)).toEqual({ error: 'row-level security' });
  });
});

describe('addObjectsToOwnList', () => {
  /** Runs the action with list_members_edit answering `data`. */
  async function addNames(names: string[], data: unknown, user: { id: string } | null = { id: USER }) {
    const rpc = vi.fn(async () => ({ data, error: null }));
    vi.doMock('@/lib/auth/identity', () => ({ getRequestIdentity: async () => ({ user }) }));
    vi.doMock('@/lib/auth/access-context', () => ({ getAccessContext: async () => ({ accessibleSlugs: ['pa'] }) }));
    vi.doMock('@/lib/supabase/service', () => ({ createServiceClient: () => ({ rpc }) }));
    const { addObjectsToOwnList } = await import('@/lib/actions/lists');
    return { result: await addObjectsToOwnList('me/lrds', names), rpc };
  }

  it('adds as the signed-in user, in their programs, and reports what was refused', async () => {
    const { result, rpc } = await addNames(['J1', 'J2', 'J3', 'J4'], {
      changed: ['J1'], unchanged: ['J2'], conflict: ['J3'], not_found: ['J4'],
    });
    expect(result).toEqual({ added: 1, refused: ['J3', 'J4'] });
    expect(rpc).toHaveBeenCalledWith('list_members_edit', {
      p_user_id: USER, p_list_slug: 'me/lrds', p_action: 'add',
      p_object_names: ['J1', 'J2', 'J3', 'J4'], p_program_slugs: ['pa'],
    });
  });

  it('is an error when the database refuses the list', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const { result } = await addNames(['J1'], { error: 'not_owner' });
    expect(result).toMatchObject({ added: 0, error: expect.any(String) });
  });

  it('writes nothing signed out, or for no names or too many', async () => {
    for (const [names, user] of [[['J1'], null], [[], { id: USER }], [Array(1001).fill('J'), { id: USER }]] as const) {
      vi.resetModules();
      const { result, rpc } = await addNames([...names], {}, user);
      expect(result.error).toBeTruthy();
      expect(rpc).not.toHaveBeenCalled();
    }
  });
});
