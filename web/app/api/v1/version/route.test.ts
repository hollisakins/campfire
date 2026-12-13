// @vitest-environment node
// GET /api/v1/version — client versions, the enforced floor and the catalog model.
import { beforeEach, describe, expect, it, vi } from 'vitest';

const rpc = vi.fn<(fn: string) => Promise<{ data: unknown; error: unknown }>>();
let createFails = false;
vi.mock('@/lib/supabase/service', () => ({
  createServiceClient: () => {
    if (createFails) throw new Error('SUPABASE_SERVICE_ROLE_KEY is not configured');
    return { rpc: (fn: string) => rpc(fn) };
  },
}));

import { GET } from './route';
import { ENFORCED_CLIENT_FLOOR, compareRelease, parseRelease } from '@/lib/api-client-floor';

beforeEach(() => {
  rpc.mockReset();
  createFails = false;
});

describe('GET /api/v1/version', () => {
  it('reports the versions, the enforced floor and the catalog model', async () => {
    rpc.mockResolvedValue({ data: [{ major: 0, minor: 0 }], error: null });
    const res = await GET();
    expect(res.status).toBe(200);
    expect(rpc).toHaveBeenCalledWith('catalog_model_version');
    expect(res.headers.get('Cache-Control')).toBe('public, max-age=300, stale-while-revalidate=60');
    const body = await res.json();
    expect(body).toEqual({
      latest: expect.any(String),
      minimum: expect.any(String),
      enforced_minimum: ENFORCED_CLIENT_FLOOR,
      catalog_model: { major: 0, minor: 0 },
    });
  });

  it('enforces the 2.0.0 floor once 2.0.0 or later ships', async () => {
    // A 1.x client reads the renamed keys as names and corrupts its mirror:
    // the release that ships 2.0.0 must raise ENFORCED_CLIENT_FLOOR with it
    // (scripts/release-pr.sh --client X.Y.Z --enforce-floor).
    rpc.mockResolvedValue({ data: null, error: null });
    const { latest } = await (await GET()).json();
    const renamedKeys = [2, 0, 0] as const;
    const shipped = compareRelease(parseRelease(latest)!, renamedKeys) >= 0;
    const enforced = compareRelease(parseRelease(ENFORCED_CLIENT_FLOOR)!, renamedKeys) >= 0;
    expect(shipped && !enforced, `latest ${latest} with ENFORCED_CLIENT_FLOOR ${ENFORCED_CLIENT_FLOOR}`).toBe(false);
  });

  it('omits the catalog model when the database call fails', async () => {
    rpc.mockResolvedValue({ data: null, error: { message: 'function does not exist' } });
    const res = await GET();
    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body).not.toHaveProperty('catalog_model');
    expect(body.enforced_minimum).toBe(ENFORCED_CLIENT_FLOOR);
  });

  it('omits the catalog model when the client cannot be created', async () => {
    createFails = true;
    const res = await GET();
    expect(res.status).toBe(200);
    expect(await res.json()).not.toHaveProperty('catalog_model');
  });
});
