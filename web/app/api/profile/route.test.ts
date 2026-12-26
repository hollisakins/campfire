// PATCH /api/profile: a name taken by a profile this account cannot read is
// only seen by the table's unique constraint.
import { expect, it, vi } from 'vitest';
import { NextRequest } from 'next/server';

vi.mock('@/lib/auth/identity', () => ({
  getRequestIdentity: async () => {
    const read = { eq: () => read, neq: () => read, maybeSingle: async () => ({ data: null }), single: async () => ({ data: { is_group_account: false } }) };
    const written = { eq: () => written, select: () => written, single: async () => ({ data: null, error: { code: '23505', message: 'duplicate key' } }) };
    return { user: { id: 'u' }, supabase: { from: () => ({ select: () => read, update: () => written }) } };
  },
}));

import { PATCH } from './route';

it('answers 409 when the username is taken', async () => {
  const res = await PATCH(new NextRequest('http://localhost/api/profile', { method: 'PATCH', body: JSON.stringify({ username: 'taken' }) }));
  expect(res.status).toBe(409);
  expect((await res.json()).error).toMatch(/already taken/);
});
