// The inspection queue holds the uninspected objects, unless the filters say
// which inspected ones to go through: by quality, or by "needs review" (which
// only inspected or marked objects have, so the default would empty the queue).
import { beforeEach, describe, expect, it, vi } from 'vitest';

const calls: Record<string, unknown>[] = [];
vi.mock('server-only', () => ({}));
vi.mock('@/lib/server/objects', () => ({}));
vi.mock('@/lib/auth/identity', () => ({ getRequestIdentity: async () => ({ user: { id: 'u1' }, supabase: {} }) }));
vi.mock('@/lib/auth/access-context', () => ({ getAccessContext: async () => ({ accessibleSlugs: ['pub'] }) }));
vi.mock('@/lib/server/catalog-query', () => ({ resolveSelection: async () => ({ params: {}, ids: null }) }));
vi.mock('@/lib/supabase/paginate', () => ({
  paginateRpc: async (_c: unknown, _name: string, params: Record<string, unknown>) => { calls.push(params); return { data: [], error: null }; },
}));

import { getInspectionQueueIds } from './spectra';

beforeEach(() => { calls.length = 0; });

describe('getInspectionQueueIds', () => {
  it.each([
    ['no filter', {}, [0]],
    ['a filter on something else', { fields: ['cosmos'] }, [0]],
    ['a quality filter', { redshift_quality: [2, 3] }, null],
    ['the needs-review filter', { needs_review: true }, null],
  ])('%s', async (_name, filters, quality) => {
    expect(await getInspectionQueueIds(filters)).toEqual({ ids: [] });
    expect(calls.map((c) => c.p_redshift_quality)).toEqual([quality]);
  });
});
