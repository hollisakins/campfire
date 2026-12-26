import { NextRequest, NextResponse } from 'next/server';
import { rejectReleaseParam } from '@/lib/server/bearer-release';
import { authenticateApiRequest, refuseNonInternal } from '@/lib/api-auth';
import { createServiceClient } from '@/lib/supabase/service';

/**
 * POST /api/v1/lists/members   (bearer; `cf.tag_objects` / `cf.untag_objects`)
 *
 * Add objects to, or remove them from, one of the caller's own tags. The
 * route runs as the service role, so `list_members_edit` is the gate: it
 * checks that they may comment, ownership and the caller's program scope on the
 * explicit user (the API is narrower than the portal on purpose: a
 * public_edit tag or an editor share is not editable here). The slug travels
 * in the body because a slug may hold a slash (`username/name`). Live-only:
 * a `dr` parameter is a 400.
 *
 * Body:     { list: "<slug>", action: "add" | "remove", object_names: ["..."] }  (≤ 1000)
 *           `object_ids` is the old name of `object_names` and is accepted
 *           (it always held object names).
 * Response: { list: { slug, name }, action, changed: [...], unchanged: [...],
 *             conflict: [...], not_found: [...] }
 *           The four arrays partition the distinct names sent. `not_found`
 *           covers unknown names and names outside the caller's access alike.
 *           `conflict` (add only) are names NOT tagged because another object
 *           at the same position already holds the tag.
 * Errors:   { error, code } with code one of bad_request (400),
 *           cannot_comment | not_owner (403), list_not_found (404).
 */
const MAX_OBJECT_NAMES = 1000;
const MAX_NAME_LENGTH = 200;

const REFUSALS: Record<string, { status: number; error: string }> = {
  bad_action: { status: 400, error: 'action must be "add" or "remove"' },
  cannot_comment: { status: 403, error: 'This account cannot edit tags' },
  not_owner: { status: 403, error: 'Only tags you own can be edited through the API' },
  list_not_found: { status: 404, error: 'Tag not found' },
};

/** The jsonb list_members_edit returns: a refusal `{ error }` or the partition. */
interface ListMembersEditResult {
  error?: unknown;
  list?: { slug?: string; name?: string | null };
  changed?: string[];
  unchanged?: string[];
  conflict?: string[];
  not_found?: string[];
}

export async function POST(request: NextRequest) {
  const dr400 = rejectReleaseParam(request.nextUrl.searchParams);
  if (dr400) return dr400;
  const refused = await refuseNonInternal(request);
  if (refused) return refused;
  const principal = await authenticateApiRequest(request);
  if (!principal) {
    return NextResponse.json({ error: 'Invalid or missing authentication' }, { status: 401 });
  }
  const noStore = { 'Cache-Control': 'private, no-store' };
  const bad = (error: string) =>
    NextResponse.json({ error, code: 'bad_request' }, { status: 400, headers: noStore });

  let body: { list?: unknown; action?: unknown; object_names?: unknown; object_ids?: unknown } | null = null;
  try {
    body = await request.json();
  } catch {
    return bad('Body must be JSON');
  }
  const list = typeof body?.list === 'string' ? body.list.trim() : '';
  if (!list) return bad('Body must include "list", a tag slug');
  const action = body?.action;
  if (action !== 'add' && action !== 'remove') return bad(REFUSALS.bad_action.error);
  const raw = body?.object_names ?? body?.object_ids;
  if (!Array.isArray(raw) || raw.length === 0) return bad('Body must include a non-empty "object_names" array');
  if (raw.length > MAX_OBJECT_NAMES) return bad(`Too many object_names (max ${MAX_OBJECT_NAMES} per request)`);
  if (!raw.every((name) => typeof name === 'string' && name.length > 0 && name.length <= MAX_NAME_LENGTH)) {
    return bad('object_names must be non-empty strings');
  }

  try {
    const supabase = createServiceClient();
    const { data: rawData, error } = await supabase.rpc('list_members_edit', {
      p_user_id: principal.userId,
      p_list_slug: list,
      p_action: action,
      p_object_names: raw,
      p_program_slugs: principal.access.accessibleSlugs,
      p_include_unpublished: principal.access.isAdmin,
    });
    if (error) {
      console.error('list_members_edit failed:', error);
      return NextResponse.json({ error: 'Failed to edit tag members', details: error.message }, { status: 500, headers: noStore });
    }
    const data = rawData as unknown as ListMembersEditResult | null;
    const code = typeof data?.error === 'string' ? data.error : null;
    if (code) {
      const refusal = REFUSALS[code] ?? { status: 400, error: code };
      return NextResponse.json(
        { error: refusal.error, code: refusal.status === 400 ? 'bad_request' : code },
        { status: refusal.status, headers: noStore },
      );
    }
    return NextResponse.json(
      {
        list: { slug: data?.list?.slug ?? list, name: data?.list?.name ?? null },
        action,
        changed: data?.changed ?? [],
        unchanged: data?.unchanged ?? [],
        conflict: data?.conflict ?? [],
        not_found: data?.not_found ?? [],
      },
      { headers: noStore },
    );
  } catch (error) {
    console.error('Error in POST /api/v1/lists/members:', error);
    return NextResponse.json({ error: 'Internal server error' }, { status: 500 });
  }
}
