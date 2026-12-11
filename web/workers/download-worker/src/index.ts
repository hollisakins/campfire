/**
 * Cloudflare Worker for CAMPFIRE product delivery.
 *
 * Two endpoints, both credential-free:
 *   - `/o/<key>` — the content-addressed delivery front for immutable products
 *     (spectrum sidecars, NIRCam PNG/FITS, …): token-gated, Cache API-backed,
 *     Range-aware. See object.ts (perf T2-D1, #507).
 *   - `/proxy` — the per-file CORS proxy for the bulk FITS-ZIP download, below.
 *   - `/public/<sha256>/<relpath>` — a file of a data release's public pool, the
 *     stable address a release's file list and `download.sh` name. No token: a
 *     redirect to the portal's signed-out file route, which hands out a
 *     short-lived link to the object. Only `public/` keys of that exact shape;
 *     nothing else in the bucket is reachable this way.
 * plus `/health`, the probe the external uptime monitor reads.
 *
 * `/proxy` is a credential-free, per-file CORS proxy. Vercel authorizes a download (RLS),
 * presigns each file against whichever backend homes it (dual-read: R2 or OSN),
 * signs the presigned URL with the shared secret, and hands the browser ready
 * `/proxy?url=…&sig=…` links. This Worker verifies the signature, checks the
 * target host against an allowlist, then streams the object back with CORS
 * headers so the browser can read the bytes and zip them client-side.
 *
 * It holds NO object-store credentials and NO R2 binding — that's what keeps it
 * on the free Workers plan (1 subrequest, ~0 CPU per request) and lets it serve
 * OSN, which the old R2-binding proxy could not.
 */

import { verifyUrlSignature } from './auth';
import { handleObject } from './object';
import { isAllowedFetchUrl } from './guards';

export { isAllowedFetchUrl };

export interface Env {
  JWT_SECRET: string; // shared HMAC secret with the Next.js server action
  ALLOWED_ORIGINS: string; // comma-separated browser origins allowed to read responses
  ALLOWED_FETCH_HOSTS: string; // comma-separated object-store hosts the proxy may fetch
  PUBLIC_FILE_ORIGIN?: string; // the portal that resolves public-pool files (default: campfire-jwst.org)
  // `<this Worker's hostname>=<portal origin>` pairs, comma-separated: the
  // portal a request that came in on an alias hostname is sent to
  PUBLIC_FILE_ORIGIN_ALIASES?: string;
}

/** `/public/<64 hex>/<relpath>`: a key of the archive's public pool, safe path segments only. */
const PUBLIC_KEY = /^\/public\/[0-9a-f]{64}(\/[A-Za-z0-9][A-Za-z0-9._-]*)+$/;

/** The public pool: redirect a well-formed key to the portal's signed-out file route. */
export function handlePublic(request: Request, url: URL, env: Env): Response {
  if (request.method !== 'GET' && request.method !== 'HEAD') {
    return new Response('Method not allowed', { status: 405, headers: { Allow: 'GET, HEAD' } });
  }
  if (!PUBLIC_KEY.test(url.pathname)) return new Response('Not found', { status: 404 });
  // A visitor who reached the Worker on an alias hostname is on a network
  // that may block the primary domain: send them to the portal's alias.
  const alias = (env.PUBLIC_FILE_ORIGIN_ALIASES || '').split(',')
    .map((pair) => pair.split('=').map((x) => x.trim()))
    .find(([host]) => host && host.toLowerCase() === url.hostname.toLowerCase())?.[1];
  const origin = (alias || env.PUBLIC_FILE_ORIGIN || 'https://campfire-jwst.org').replace(/\/+$/, '');
  return new Response(null, {
    status: 302,
    headers: { Location: `${origin}/api/dr/file${url.pathname}`, 'Cache-Control': 'public, max-age=300' },
  });
}

export default {
  async fetch(request: Request, env: Env, ctx?: ExecutionContext): Promise<Response> {
    const url = new URL(request.url);

    if (url.pathname === '/health') {
      return handleHealth(request, env);
    }

    // Content-addressed product delivery (perf T2-D1, #507) — see object.ts.
    if (url.pathname.startsWith('/o/')) {
      return handleObject(request, url, env, ctx);
    }

    if (url.pathname.startsWith('/public/')) {
      return handlePublic(request, url, env);
    }

    if (request.method === 'OPTIONS') {
      return handleCORS(request, env);
    }

    if (request.method !== 'GET' || url.pathname !== '/proxy') {
      return new Response('Not found', { status: 404 });
    }

    try {
      // Fail loudly on a misconfigured proxy. Without the shared secret,
      // verifyUrlSignature's HMAC importKey gets a zero-length key and throws a
      // DataError, which would otherwise surface as an opaque 500 on every file.
      if (!env.JWT_SECRET) {
        return corsError('Proxy misconfigured: JWT_SECRET is not set', 503, request, env);
      }

      const target = url.searchParams.get('url');
      const sig = url.searchParams.get('sig');
      if (!target || !sig) {
        return corsError('Missing url or sig parameter', 400, request, env);
      }

      // Only fetch URLs our own server signed — the proxy is not an open relay.
      const valid = await verifyUrlSignature(target, sig, env.JWT_SECRET);
      if (!valid) {
        return corsError('Invalid signature', 403, request, env);
      }

      // Defense-in-depth: even a validly-signed URL must point at an allowlisted
      // object-store host over https (guards SSRF if the secret ever leaks).
      const check = isAllowedFetchUrl(target, env.ALLOWED_FETCH_HOSTS);
      if (!check.ok) {
        return corsError(`Target not allowed: ${check.reason}`, 403, request, env);
      }

      // Never follow redirects: an allowlisted host must not be able to bounce
      // us to an arbitrary host after the allowlist check. The Workers runtime
      // does not implement redirect: 'error' (it throws a TypeError), so request
      // 'manual' and reject any redirect ourselves — same guarantee, edge-safe.
      const upstream = await fetch(target, { redirect: 'manual' });
      if ((upstream.type as string) === 'opaqueredirect' || (upstream.status >= 300 && upstream.status < 400)) {
        return corsError(`Upstream redirect refused (${upstream.status})`, 502, request, env);
      }
      if (!upstream.ok || !upstream.body) {
        return corsError(`Upstream fetch failed (${upstream.status})`, 502, request, env);
      }

      const headers = new Headers();
      headers.set('Content-Type', upstream.headers.get('Content-Type') || 'application/octet-stream');
      const len = upstream.headers.get('Content-Length');
      if (len) headers.set('Content-Length', len);
      // Forward the filename. Vercel presigns downloads with a signed
      // response-content-disposition override, so the object store answers with
      // `attachment; filename="…"`. Without forwarding it, a browser navigating
      // here directly falls back to the URL's last path segment and saves every
      // file as "proxy" (the download attribute is ignored cross-origin).
      const disposition = upstream.headers.get('Content-Disposition');
      if (disposition) headers.set('Content-Disposition', disposition);
      headers.set('Access-Control-Allow-Origin', getAllowedOrigin(request, env));
      headers.set('Access-Control-Allow-Methods', 'GET, OPTIONS');
      headers.set('Vary', 'Origin');
      headers.set('Cache-Control', 'no-store');

      return new Response(upstream.body, { status: 200, headers });
    } catch (error) {
      console.error('Worker error:', error);
      return corsError('Internal server error', 500, request, env);
    }
  },
};

/**
 * Uptime probe for the status page monitor. 200 when the Worker has what both
 * endpoints need to serve (the shared secret and the fetch allowlist), 503
 * naming what is missing otherwise. It never touches an object store: one
 * request, no subrequest.
 */
function handleHealth(request: Request, env: Env): Response {
  if (request.method !== 'GET' && request.method !== 'HEAD') {
    return new Response('Method not allowed', { status: 405, headers: { Allow: 'GET, HEAD' } });
  }
  const missing: string[] = [];
  if (!env.JWT_SECRET) missing.push('JWT_SECRET');
  if (!(env.ALLOWED_FETCH_HOSTS || '').trim()) missing.push('ALLOWED_FETCH_HOSTS');
  const ok = missing.length === 0;
  const body = request.method === 'HEAD' ? null : JSON.stringify(ok ? { ok } : { ok, missing });
  return new Response(body, {
    status: ok ? 200 : 503,
    headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
  });
}

function handleCORS(request: Request, env: Env): Response {
  return new Response(null, {
    status: 204,
    headers: {
      'Access-Control-Allow-Origin': getAllowedOrigin(request, env),
      'Access-Control-Allow-Methods': 'GET, OPTIONS',
      'Access-Control-Max-Age': '86400',
      'Vary': 'Origin',
    },
  });
}

function getAllowedOrigin(request: Request, env: Env): string {
  const origin = request.headers.get('Origin');
  const allowedOrigins = (env.ALLOWED_ORIGINS || '').split(',').map((o) => o.trim()).filter(Boolean);

  if (origin && allowedOrigins.includes(origin)) {
    return origin;
  }

  // Never fall back to '*': a misconfigured (empty) allowlist must DENY, not
  // open the proxy to every origin. 'null' is a valid Origin value no browser matches.
  return allowedOrigins[0] ?? 'null';
}

/** Error response that still carries CORS headers, so the browser can read the
 * status/message instead of collapsing every failure into an opaque network error. */
function corsError(message: string, status: number, request: Request, env: Env): Response {
  return new Response(message, {
    status,
    headers: {
      'Access-Control-Allow-Origin': getAllowedOrigin(request, env),
      'Vary': 'Origin',
    },
  });
}
