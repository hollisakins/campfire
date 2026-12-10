// @vitest-environment node
import { NextRequest } from 'next/server';
import { describe, expect, it, vi } from 'vitest';

const req = (url: string, headers: Record<string, string> = {}, method = 'GET') =>
  new NextRequest(new URL(url, 'http://localhost:3000'), { headers, method });

const createServerClient = vi.fn();
vi.mock('@supabase/ssr', () => ({ createServerClient: (...a: unknown[]) => createServerClient(...a) }));

describe('middleware: a `dr` parameter means nothing', () => {
  it('passes the request through: no redirect, no 404, no refusal of a write', async () => {
    const { middleware } = await import('./middleware');
    for (const [url, method] of [
      ['/nirspec?dr=DR-seed&page=2', 'GET'], ['/map?dr=DR-seed', 'GET'], ['/nirspec?dr=../x&dr=y', 'GET'],
      ['/api/objects/J1/inspect?dr=DR-seed', 'POST'],
    ] as const) {
      const res = await middleware(req(url, {}, method));
      expect(res.status, url).toBe(200);
      expect(res.headers.get('location'), url).toBeNull();
      expect(res.headers.get('x-middleware-rewrite'), url).toBeNull();
    }
  });
});

describe('middleware: the enforced client floor', () => {
  const old = { 'user-agent': 'campfire-python/0.4.0' };

  it('refuses an old Python client on a v1 route', async () => {
    const { middleware } = await import('./middleware');
    for (const path of ['/api/v1/objects', '/api/v1/sync/spectra?after=1', '/api/v1/auth/whoami']) {
      const res = await middleware(req(path, old));
      expect(res.status, path).toBe(426);
      expect(res.headers.get('X-Campfire-Minimum-Client'), path).toBe('0.5.0');
    }
  });

  it('answers an old client on /api/v1/version, the auth routes and non-v1 paths', async () => {
    const { middleware } = await import('./middleware');
    for (const [path, method] of [
      ['/api/v1/version', 'GET'], ['/api/v1/auth/device', 'POST'], ['/api/v1/auth/device/token', 'POST'],
      ['/api/v1/auth/refresh', 'POST'], ['/nirspec', 'GET'], ['/api/objects/adjacent', 'GET'],
    ] as const) {
      expect((await middleware(req(path, old, method))).status, path).toBe(200);
    }
  });

  it('serves a current client, a browser and a request with no agent', async () => {
    const { middleware } = await import('./middleware');
    const agents: Record<string, string>[] = [
      { 'user-agent': 'campfire-python/1.0.0' }, { 'user-agent': 'Mozilla/5.0' }, {},
    ];
    for (const headers of agents) {
      expect((await middleware(req('/api/v1/objects', headers))).status).toBe(200);
    }
  });
});

describe('middleware: the probe routes never refresh a session', () => {
  it('skips GoTrue for /api/health and /api/status, even with an auth cookie', async () => {
    const { middleware } = await import('./middleware');
    for (const path of ['/api/health', '/api/status']) {
      const res = await middleware(req(path, { cookie: 'sb-api-auth-token=x' }));
      expect(res.status, path).toBe(200);
    }
    expect(createServerClient).not.toHaveBeenCalled();
  });
});
