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
