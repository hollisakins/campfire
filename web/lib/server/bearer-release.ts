import 'server-only';

import { NextResponse, type NextRequest } from 'next/server';
import type { ApiPrincipal } from '@/lib/api-auth';
import { parseDrTag } from '@/lib/dr/tag';
import { createServiceClient } from '@/lib/supabase/service';
import { fetchRelease, type DrReleaseRow } from '@/lib/server/dr-exports';
import { releaseReadable } from '@/lib/dr-releases';

/** The release parameter of the bearer file routes. */
const DR_PARAM = 'dr';

/**
 * The `dr=<tag>` parameter of a bearer `/api/v1` file request
 * (`storage/presign`, `storage/download`): the files of a release, from its
 * own file list, instead of the live ones. Every other bearer route serves
 * the live catalog only and refuses the parameter (`rejectReleaseParam`).
 *
 * The routes run as the service role, so the gate is here: readers see a
 * published or retired release; admins any release past its freeze (not
 * `draft`, `freezing` or `failed`); link accounts never (and never reach
 * these routes with a credential anyway). An unknown or invisible tag is a
 * 404 that reads the same as a missing release. No parameter = live files.
 *
 * Independent of `NEXT_PUBLIC_DR_PAGES`: that flag holds the web entry
 * points; API consumers are gated by release visibility only.
 */
export type BearerRelease =
  | { tag: string | null; response?: undefined }
  | { tag?: undefined; response: NextResponse };

const UNBROWSABLE_STATES = new Set(['draft', 'freezing', 'failed']);

/** Readers: published or retired. Admins: every release past its freeze. */
export function bearerReleaseVisible(release: Pick<DrReleaseRow, 'state'>, isAdmin: boolean): boolean {
  if (releaseReadable(release.state)) return true;
  return isAdmin && !UNBROWSABLE_STATES.has(release.state);
}

export async function assertBearerReleaseAccess(
  request: NextRequest,
  principal: Pick<ApiPrincipal, 'access'>,
): Promise<BearerRelease> {
  const values = request.nextUrl.searchParams.getAll(DR_PARAM);
  if (values.length === 0) return { tag: null };
  const noStore = { 'Cache-Control': 'private, no-store' };
  const notFound = () => ({ response: NextResponse.json({ error: 'not_found' }, { status: 404, headers: noStore }) });
  if (values.length !== 1) return notFound();
  const tag = parseDrTag(values[0]);
  if (!tag) return notFound();
  if (principal.access.isLinkAccount) return notFound();
  const release = await fetchRelease(createServiceClient(), tag);
  if (!release || !bearerReleaseVisible(release, principal.access.isAdmin)) return notFound();
  return { tag };
}

/**
 * Routes that are live-only by contract (the catalog and metadata routes,
 * the sync streams, the release file listing, cutouts, shutters, deploy)
 * refuse a `dr` parameter instead of ignoring it, so a client never mistakes
 * their live answer for a release's. Returns the 400 to send, or null.
 */
export function rejectReleaseParam(searchParams: URLSearchParams): NextResponse | null {
  if (!searchParams.has(DR_PARAM)) return null;
  return NextResponse.json(
    { error: 'dr not supported', details: 'This endpoint does not take a data release. Read a release from its own files (GET /api/v1/dr/<tag>/files), or query it with POST /api/v1/sql.' },
    { status: 400, headers: { 'Cache-Control': 'private, no-store' } },
  );
}
