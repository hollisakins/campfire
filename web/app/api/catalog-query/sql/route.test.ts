// GET /api/catalog-query/sql -- the "Copy as SQL" text of a tree. A tree from
// before the column renames compiles as today's, as on the sibling routes.
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { NextRequest } from 'next/server';

vi.mock('server-only', () => ({}));
vi.mock('@/lib/auth/access-context', () => ({ getAccessContext: async () => null }));

const sent: unknown[] = [];
let principal: unknown = null;
const client = {
  rpc: async (fn: string, args: { p_tree: unknown; p_root: string }) => {
    expect(fn).toBe('catalog_tree_sql');
    sent.push(args.p_tree);
    return { data: 'true', error: null };
  },
};
vi.mock('@/lib/auth/identity', () => ({ getRequestPrincipal: async () => principal }));

import { GET } from './route';

const get = (q: unknown, root = 'objects') =>
  GET(new NextRequest(`https://x/api/catalog-query/sql?root=${root}&q=${encodeURIComponent(JSON.stringify(q))}`));

beforeEach(() => {
  sent.length = 0;
  principal = { supabase: client };
});

describe('GET /api/catalog-query/sql', () => {
  it('compiles a pre-rename tree under the new column names', async () => {
    const res = await get({ and: [{ col: 'object_id', op: 'eq', v: 'J141855.81+524529.1' },
      { exists: 'spectra', where: [{ col: 'spectrum_id', op: 'eq', v: 'ceers2_prism_clear_80041' }] }] });
    expect(res.status).toBe(200);
    expect(sent).toEqual([{ and: [{ col: 'object_name', op: 'eq', v: 'J141855.81+524529.1' },
      { exists: 'spectra', where: [{ col: 'spectrum_name', op: 'eq', v: 'ceers2_prism_clear_80041' }] }] }]);
  });

  it('sends a current tree as it is', async () => {
    const tree = { col: 'object_id', op: 'eq', v: 48 };
    expect((await get(tree)).status).toBe(200);
    expect(sent).toEqual([tree]);
  });
});
