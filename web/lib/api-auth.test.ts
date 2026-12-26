// refuseNonInternal: the 403 the Python client recognizes by its code, and one
// credential check per request however often a route asks.
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { NextRequest } from 'next/server';

vi.mock('server-only', () => ({}));
const rpc = vi.fn(async (name: string) =>
  name === 'validate_api_key' ? { data: [{ is_valid: true, user_id: 'u' }], error: null } : { data: null, error: null });
vi.mock('@/lib/supabase/service', () => ({ createServiceClient: () => ({ rpc }) }));
let access: Record<string, unknown>;
vi.mock('@/lib/auth/access-context', () => ({ getAccessContext: async () => access, linkMayDownload: () => false }));

import { authenticateApiRequest, refuseNonInternal } from './api-auth';

const request = (token?: string) =>
  new NextRequest('http://localhost/api/v1/spectra', { headers: token ? { authorization: `Bearer ${token}` } : {} });

beforeEach(() => {
  rpc.mockClear();
  access = { isLinkAccount: false, canReadLive: false };
});

describe('refuseNonInternal', () => {
  it('403 with its code for an account that may not read the live catalog', async () => {
    const res = await refuseNonInternal(request('sk_x'));
    expect(res?.status).toBe(403);
    expect(await res?.json()).toMatchObject({ code: 'releases_only' });
  });
  it('passes an account that may, and a request the route answers with its own 401', async () => {
    expect(await refuseNonInternal(request())).toBeNull();
    access = { isLinkAccount: true, canReadLive: true };   // a link account is no bearer principal
    expect(await refuseNonInternal(request('sk_x'))).toBeNull();
    access = { isLinkAccount: false, canReadLive: true };
    expect(await refuseNonInternal(request('sk_x'))).toBeNull();
  });
  it('validates the key once per request', async () => {
    access.canReadLive = true;
    const req = request('sk_x');
    await refuseNonInternal(req);
    expect((await authenticateApiRequest(req))?.userId).toBe('u');
    expect(rpc.mock.calls.filter(([name]) => name === 'validate_api_key')).toHaveLength(1);
    await authenticateApiRequest(request('sk_x'));
    expect(rpc.mock.calls.filter(([name]) => name === 'validate_api_key')).toHaveLength(2);
  });
});
