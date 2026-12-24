// PATCH /api/spectra/[id]/mark: what is refused before the database is asked,
// what is written (only the mark, with the hash it is for) and what comes back.
// The access rules themselves are the database's (check_do_not_use.sql).
import { NextRequest } from 'next/server';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const HASH = `sha256:${'a'.repeat(64)}`;
const state = vi.hoisted(() => ({
  user: true,
  spectrum: null as Record<string, unknown> | null,
  updateError: null as { code: string; message: string } | null,
  updates: [] as Record<string, unknown>[],
}));

vi.mock('@/lib/auth/identity', () => {
  const from = (table: string) => {
    let written: Record<string, unknown> | null = null;
    const chain = {
      select: () => chain,
      eq: () => chain,
      update: (v: Record<string, unknown>) => { written = v; state.updates.push(v); return chain; },
      maybeSingle: async () => ({ data: table === 'objects' ? { needs_review: false } : state.spectrum, error: null }),
      single: async () => (state.updateError
        ? { data: null, error: state.updateError }
        : { data: { target_name: 't1', do_not_use: written?.do_not_use, do_not_use_note: written?.do_not_use_note ?? null, do_not_use_by: 'A', do_not_use_at: '2026-01-01T00:00:00Z' }, error: null }),
    };
    return chain;
  };
  return { getRequestIdentity: async () => ({ user: state.user ? { id: 'u1' } : null, supabase: { from } }) };
});

import { PATCH } from './route';

const patch = (body: unknown, id = '7') => PATCH(
  new NextRequest(`http://x/api/spectra/${id}/mark`, { method: 'PATCH', body: JSON.stringify(body) }),
  { params: Promise.resolve({ id }) },
);

beforeEach(() => {
  state.user = true;
  state.spectrum = { science_hash: HASH };
  state.updateError = null;
  state.updates = [];
});

describe('PATCH /api/spectra/[id]/mark', () => {
  it('sets the mark for the current content and returns it with the review state', async () => {
    const res = await patch({ do_not_use: true, note: 'Overlap' });
    expect(res.status).toBe(200);
    expect(state.updates).toEqual([{ do_not_use: true, do_not_use_note: 'Overlap', do_not_use_hash: HASH }]);
    expect(await res.json()).toEqual({
      mark: { do_not_use: true, do_not_use_note: 'Overlap', do_not_use_by: 'A', do_not_use_at: '2026-01-01T00:00:00Z', do_not_use_changed: false },
      needs_review: false,
    });
  });

  it('removes it', async () => {
    expect((await patch({ do_not_use: false })).status).toBe(200);
    expect(state.updates).toEqual([{ do_not_use: false }]);
  });

  it('refuses a body that is not a mark, before writing', async () => {
    for (const bad of [{}, null, { do_not_use: 1 }, { do_not_use: true, note: 5 }, { do_not_use: true, note: 'x'.repeat(1001) }]) {
      expect((await patch(bad)).status).toBe(400);
    }
    expect((await patch({ do_not_use: true }, 'x')).status).toBe(400);
    expect(state.updates).toEqual([]);
  });

  it('needs an account, a spectrum it can see, and inspection access', async () => {
    state.user = false;
    expect((await patch({ do_not_use: true })).status).toBe(401);
    state.user = true;
    state.spectrum = null;
    expect((await patch({ do_not_use: true })).status).toBe(404);
    expect(state.updates).toEqual([]);
    state.spectrum = { science_hash: null };
    // the policy lets the user see the row but not change it, or the trigger refuses
    for (const code of ['PGRST116', '42501']) {
      state.updateError = { code, message: 'no' };
      expect((await patch({ do_not_use: true })).status).toBe(403);
    }
  });
});
