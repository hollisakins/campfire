import { NextRequest, NextResponse } from 'next/server';
import { rejectReleaseParam } from '@/lib/server/bearer-release';
import { authenticateApiRequest, refuseNonInternal } from '@/lib/api-auth';
import { callerClient } from '@/lib/server/caller-client';
import {
  createOwnList,
  deleteOwnList,
  updateOwnList,
  LIST_VISIBILITIES,
  type ListRefusal,
  type ListRefusalCode,
  type ListVisibility,
} from '@/lib/server/lists';
import type { ObjectList } from '@/lib/types';

/**
 * /api/v1/lists   (bearer; `cf.create_tag` / `cf.edit_tag` / `cf.delete_tag`)
 *
 * Create, edit and delete the caller's own tags. The writes run as the caller
 * (`callerClient`) through the code the portal uses (lib/server/lists.ts), so
 * the policies on object_lists decide and the rules are the portal's. Which
 * objects a tag holds is /api/v1/lists/members; the list of tags is
 * GET /api/v1/sync/lists. Live-only: a `dr` parameter is a 400.
 *
 * POST    { name, slug?, description?, visibility? }          → 201 { list }
 *         `visibility` defaults to private, `slug` to `{username}/{name}`.
 * PATCH   { list: "<slug>", name?, description?, visibility? } → { list }
 *         An absent field is left alone; an empty or null description clears
 *         it. The slug, color, icon and shares are edited in the portal.
 * DELETE  ?list=<slug>[&force=true]                            → { list, members }
 *         A tag that still holds objects is refused without `force`. In the
 *         query, because a body on a DELETE may be dropped on the way.
 *
 * `list` is { id, slug, name, description, visibility, is_system, created_by,
 * created_at, updated_at }, as in GET /sync/lists without its member_count.
 * Errors: { error, code }, `not_empty` with `members`. See STATUS.
 */
const STATUS: Record<ListRefusalCode, number> = {
  bad_request: 400,
  cannot_comment: 403,
  group_account: 403,
  not_owner: 403,
  list_not_found: 404,
  slug_taken: 409,
  not_empty: 409,
  failed: 500,
};

const NO_STORE = { 'Cache-Control': 'private, no-store' };

function refused(refusal: ListRefusal) {
  const { code, error, members } = refusal;
  if (code === 'failed') {
    console.error('/api/v1/lists failed:', error);
    return NextResponse.json({ error: 'Failed to write the tag', details: error }, { status: 500, headers: NO_STORE });
  }
  return NextResponse.json(
    { error, code, ...(members === undefined ? {} : { members }) },
    { status: STATUS[code], headers: NO_STORE },
  );
}

const bad = (error: string) => refused({ code: 'bad_request', error });

const wire = (l: ObjectList) => ({
  id: l.id,
  slug: l.slug,
  name: l.name,
  description: l.description,
  visibility: l.visibility,
  is_system: l.is_system,
  created_by: l.created_by,
  created_at: l.created_at,
  updated_at: l.updated_at,
});

/** The signed-in caller's id, or the response that refuses the request. */
async function caller(request: NextRequest): Promise<string | NextResponse> {
  const dr400 = rejectReleaseParam(request.nextUrl.searchParams);
  if (dr400) return dr400;
  const refused = await refuseNonInternal(request);
  if (refused) return refused;
  const principal = await authenticateApiRequest(request);
  return principal?.userId ?? NextResponse.json({ error: 'Invalid or missing authentication' }, { status: 401 });
}

interface TagFields {
  name?: string;
  slug?: string;
  list?: string;
  description?: string | null;
  visibility?: ListVisibility;
}

/**
 * The JSON body with only `allowed` fields in it, each of its type, or what is
 * wrong with it. An unknown field is refused, not ignored: a script that sets
 * a color must learn that nothing happened.
 */
async function readFields(request: NextRequest, allowed: (keyof TagFields)[]): Promise<TagFields | string> {
  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return 'Body must be JSON';
  }
  if (typeof body !== 'object' || body === null || Array.isArray(body)) return 'Body must be a JSON object';
  for (const [key, value] of Object.entries(body)) {
    if (!(allowed as string[]).includes(key)) return `Unknown field "${key}" (allowed: ${allowed.join(', ')})`;
    if (typeof value !== 'string' && !(key === 'description' && value === null)) return `"${key}" must be a string`;
    if (key === 'visibility' && !(LIST_VISIBILITIES as readonly string[]).includes(value as string)) {
      return `"visibility" must be one of ${LIST_VISIBILITIES.join(', ')}`;
    }
  }
  return body as TagFields;
}

export async function POST(request: NextRequest) {
  try {
    const userId = await caller(request);
    if (typeof userId !== 'string') return userId;
    const fields = await readFields(request, ['name', 'slug', 'description', 'visibility']);
    if (typeof fields === 'string') return bad(fields);
    if (fields.name === undefined) return bad('Body must include "name"');

    const { name, slug, description, visibility } = fields;
    const result = await createOwnList(await callerClient(userId), userId, { name, slug, description, visibility });
    if ('error' in result) return refused(result);
    return NextResponse.json({ list: wire(result.list) }, { status: 201, headers: NO_STORE });
  } catch (error) {
    console.error('Error in POST /api/v1/lists:', error);
    return NextResponse.json({ error: 'Internal server error' }, { status: 500 });
  }
}

export async function PATCH(request: NextRequest) {
  try {
    const userId = await caller(request);
    if (typeof userId !== 'string') return userId;
    const fields = await readFields(request, ['list', 'name', 'description', 'visibility']);
    if (typeof fields === 'string') return bad(fields);
    const { list, ...updates } = fields;
    if (!list) return bad('Body must include "list", a tag slug');
    if (Object.keys(updates).length === 0) return bad('Nothing to change: give a name, description or visibility');

    const result = await updateOwnList(await callerClient(userId), userId, { slug: list }, updates);
    if ('error' in result) return refused(result);
    return NextResponse.json({ list: wire(result.list) }, { headers: NO_STORE });
  } catch (error) {
    console.error('Error in PATCH /api/v1/lists:', error);
    return NextResponse.json({ error: 'Internal server error' }, { status: 500 });
  }
}

export async function DELETE(request: NextRequest) {
  try {
    const userId = await caller(request);
    if (typeof userId !== 'string') return userId;
    const list = request.nextUrl.searchParams.get('list');
    if (!list) return bad('Give the tag to delete as ?list=<slug>');
    const force = request.nextUrl.searchParams.get('force') === 'true';

    const result = await deleteOwnList(await callerClient(userId), userId, { slug: list }, { force });
    if ('error' in result) return refused(result);
    return NextResponse.json({ list: wire(result.list), members: result.members }, { headers: NO_STORE });
  } catch (error) {
    console.error('Error in DELETE /api/v1/lists:', error);
    return NextResponse.json({ error: 'Internal server error' }, { status: 500 });
  }
}
