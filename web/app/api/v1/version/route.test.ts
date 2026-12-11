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
      enforced_minimum: '0.5.0',
      catalog_model: { major: 0, minor: 0 },
    });
  });

  it('omits the catalog model when the database call fails', async () => {
    rpc.mockResolvedValue({ data: null, error: { message: 'function does not exist' } });
    const res = await GET();
    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body).not.toHaveProperty('catalog_model');
    expect(body.enforced_minimum).toBe('0.5.0');
  });

  it('omits the catalog model when the client cannot be created', async () => {
    createFails = true;
    const res = await GET();
    expect(res.status).toBe(200);
    expect(await res.json()).not.toHaveProperty('catalog_model');
  });
});
