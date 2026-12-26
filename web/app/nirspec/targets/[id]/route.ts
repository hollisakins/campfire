import { NextRequest } from 'next/server';
import type { SupabaseClient } from '@supabase/supabase-js';
import { getRequestIdentity } from '@/lib/auth/identity';
import { getAccessContext } from '@/lib/auth/access-context';
import { newestRelease } from '@/lib/server/newest-release';
import { objectOfTarget } from '@/lib/server/page-in';
import { previewProgramSlugs } from '@/lib/server/public-programs';
import { LIVE_SOURCE, objectHref } from '@/lib/sources/source';
import type { Database } from '@/lib/supabase/database.types';
import { createServiceClient } from '@/lib/supabase/service';

/**
 * GET /nirspec/targets/[id] → 307 to the parent object's page.
 *
 * Target URLs are the pre-unified-object-page address (design-unified-
 * object-page.md) and survive in bookmarks, comments and the CLI. This used
 * to be a page whose `redirect()` streamed behind `loading.tsx`, so the
 * browser received a 36 kB skeleton document plus a `meta refresh` and paid
 * a second navigation; it also looked the row up twice (`generateMetadata`
 * + page). One lookup and a real HTTP redirect instead (#497). An object's
 * name is its position, so the lookup reads what the visitor may.
 * Social crawlers follow redirects, so the object page's OpenGraph metadata
 * still serves shared target links.
 *
 * 307 rather than 308: a target's parent object can change across
 * re-deployments (objects are re-matched), and browsers cache permanent
 * redirects with no invalidation path.
 */
export async function GET(
  request: NextRequest,
  { params }: { params: Promise<{ id: string }> }
) {
  const { id } = await params;
  const targetId = decodeURIComponent(id);

  const { user, supabase } = await getRequestIdentity();
  let objectId = user ? await objectOf(supabase, targetId) : await previewObjectOf(targetId);
  let source = LIVE_SOURCE;
  if (user && !objectId && !(await getAccessContext(user.id)).canReadLive) {
    // an account that reads releases: the object of the newest one
    const release = await newestRelease();
    objectId = release && await objectOfTarget(release, targetId);
    source = release ?? source;
  }
  if (!objectId) {
    // Signed out, every other name leads to the sign-in page, whether or not it exists.
    return user ? notFoundResponse() : redirectTo(`/login?redirect=${encodeURIComponent(request.nextUrl.pathname + request.nextUrl.search)}`);
  }

  // Object detail page has no tabs or per-grating sub-tabs; drop those params
  // and forward only filter/sort so bookmarked nav state still resolves.
  const forwarded = new URLSearchParams();
  request.nextUrl.searchParams.forEach((value, key) => {
    if (value && key !== 'grating' && key !== 'tab') forwarded.set(key, value);
  });
  const qs = forwarded.toString();

  return redirectTo(objectHref(source, objectId, qs));
}

/** The published target's parent object among the rows `db` may read, or in `programs` only. */
async function objectOf(db: SupabaseClient<Database>, targetId: string, programs?: string[]): Promise<string | null> {
  let query = db
    .from('targets')
    .select('objects!inner(object_name)')
    .eq('target_name', targetId)
    .eq('has_published_spectrum', true);
  if (programs) query = query.in('program_slug', programs);
  const { data, error } = await query.maybeSingle();
  if (error) throw error;
  // targets.object_id is the FK (integer); objects.object_name is the human-readable name
  const joined = data?.objects as { object_name: string } | { object_name: string }[] | null | undefined;
  return (Array.isArray(joined) ? joined[0]?.object_name : joined?.object_name) ?? null;
}

/** For a signed-out visitor, a link-preview crawler included: what a preview may show anybody. */
async function previewObjectOf(targetId: string): Promise<string | null> {
  const programs = await previewProgramSlugs();
  return programs.length ? objectOf(createServiceClient(), targetId, programs) : null;
}

function redirectTo(location: string): Response {
  // Relative Location is valid (RFC 9110 §10.2.2) and sidesteps the
  // proxy-rewritten origin a Vercel function sees on request.url.
  return new Response(null, { status: 307, headers: { Location: location, 'Cache-Control': 'private, no-store' } });
}

function notFoundResponse(): Response {
  const html = `<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow"><title>404 - CAMPFIRE</title>
<style>body{font-family:system-ui,sans-serif;margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;text-align:center;background:#0f1115;color:#e6e6e6}main{padding:2rem}h1{font-size:1.5rem;margin:0}</style>
</head><body><main><h1>404</h1><p>This page could not be found.</p></main></body></html>`;
  return new Response(html, {
    status: 404,
    headers: { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'private, no-store' },
  });
}
