// Object lists ("tags" in the portal): the reads shared by the list actions
// (lib/actions/lists.ts) and the GET routes (perf T2-C, #506), and the create /
// edit / delete shared by those actions and /api/v1/lists. Plain server module:
// the object page reads list membership on every mount, and as a server action
// that read queued behind the page's other actions.
import 'server-only';

import type { SupabaseClient } from '@supabase/supabase-js';
import type { Database } from "@/lib/supabase/database.types";
import { mayComment } from '@/lib/auth/may-comment';
import { createServiceClient } from '@/lib/supabase/service';
import type { ListShareRole, ObjectList, ObjectListWithMembership } from '@/lib/types';

/**
 * Fetch the current user's share roles (issue #450), keyed by list id.
 * Used to attach `shared_role` to lists returned by the read paths.
 */
export async function fetchMyShareRoles(
  supabase: SupabaseClient<Database>,
  userId: string | undefined,
): Promise<Map<number, ListShareRole>> {
  if (!userId) return new Map();
  const { data } = await supabase
    .from('object_list_shares')
    .select('list_id, role')
    .eq('user_id', userId);
  return new Map((data ?? []).map((s: { list_id: number; role: string }) => [s.list_id, s.role as ListShareRole]));
}

/**
 * Every list the viewer can see, each flagged with whether `objectId` (the
 * objects.id primary key) is a member and with the viewer's share role.
 * RLS on object_lists / object_list_members scopes the rows.
 */
export async function listsWithMembership(
  supabase: SupabaseClient<Database>,
  userId: string | undefined,
  objectId: number,
): Promise<{ lists: ObjectListWithMembership[]; error?: string }> {
  const [listsResult, membersResult, shareRoles] = await Promise.all([
    supabase
      .from('object_lists')
      .select('*')
      .order('is_system', { ascending: false })
      .order('name'),
    supabase
      .from('object_list_members')
      .select('list_id')
      .eq('object_id', objectId),
    fetchMyShareRoles(supabase, userId),
  ]);

  if (listsResult.error) return { lists: [], error: listsResult.error.message };
  if (membersResult.error) return { lists: [], error: membersResult.error.message };

  const memberListIds = new Set((membersResult.data ?? []).map((m: { list_id: number }) => m.list_id));

  const lists: ObjectListWithMembership[] = ((listsResult.data ?? []) as ObjectListWithMembership[]).map((list: ObjectListWithMembership) => ({
    ...list,
    is_member: memberListIds.has(list.id),
    shared_role: shareRoles.get(list.id) ?? null,
  }));

  return { lists };
}

// ---------------------------------------------------------------------------
// Create, edit, delete
//
// `supabase` is always a client acting as the user (the cookie session, or
// `callerClient` for a bearer route), so the policies on object_lists are what
// decides (supabase/tests/check_list_delete.sql). The checks here give the
// refusals a message and a code.
// ---------------------------------------------------------------------------

export type ListVisibility = ObjectList['visibility'];
export const LIST_VISIBILITIES: readonly ListVisibility[] = ['private', 'public_read', 'public_edit'];

/** Why a write was refused; `/api/v1/lists` maps each to a status. */
export type ListRefusalCode =
  | 'bad_request'
  | 'cannot_comment'
  | 'group_account'
  | 'slug_taken'
  | 'list_not_found'
  | 'not_owner'
  | 'not_empty'
  | 'failed';

export interface ListRefusal {
  error: string;
  code: ListRefusalCode;
  /** With `not_empty`: how many objects the list holds. */
  members?: number;
}

const refuse = (code: ListRefusalCode, error: string): ListRefusal => ({ code, error });

/** Postgres unique_violation, here on object_lists.slug. */
const UNIQUE_VIOLATION = '23505';
const MAX_SLUG_LENGTH = 60;
const MAX_SLUG_SUFFIX = 20;

/**
 * What is wrong with a user-chosen slug (shortname), or null. Allowed:
 * lowercase alphanumeric, hyphens, and a single forward slash.
 */
export function slugProblem(slug: string): string | null {
  if (slug.length < 2) return 'Shortname must be at least 2 characters';
  if (slug.length > MAX_SLUG_LENGTH) return `Shortname must be ${MAX_SLUG_LENGTH} characters or fewer`;
  if (!/^[a-z0-9]+(?:[-/][a-z0-9]+)*$/.test(slug)) {
    return 'Shortname can only contain lowercase letters, numbers, hyphens, and one slash';
  }
  if ((slug.match(/\//g) || []).length > 1) return 'Shortname can contain at most one slash';
  return null;
}

function nameProblem(name: string): string | null {
  if (name.length < 2) return 'Tag name must be at least 2 characters';
  if (name.length > 100) return 'Tag name must be 100 characters or fewer';
  return null;
}

function colorProblem(color: string | null | undefined): string | null {
  return color && !/^#[0-9a-f]{6}$/i.test(color) ? 'Invalid color format' : null;
}

/** `{username}/{name}` in slug characters; null for a name that has none. */
function defaultSlug(username: string, name: string): string | null {
  const part = (s: string) => s.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
  const fragment = part(name);
  if (!fragment) return null;
  const room = MAX_SLUG_LENGTH - `-${MAX_SLUG_SUFFIX}`.length;
  return `${part(username)}/${fragment}`.slice(0, room).replace(/-$/, '');
}

/**
 * Whether no list the user can see has this slug. Somebody else's private list
 * is invisible here; the insert or update then hits the unique constraint.
 */
export async function slugIsFree(
  supabase: SupabaseClient<Database>,
  slug: string,
  excludeListId?: number,
): Promise<boolean> {
  let query = supabase.from('object_lists').select('id').eq('slug', slug);
  if (excludeListId) query = query.neq('id', excludeListId);
  const { data } = await query;
  return !data || data.length === 0;
}

const slugTaken = (slug: string) => refuse('slug_taken', `Shortname "${slug}" is already taken`);

export interface NewList {
  name: string;
  /** Default: `{username}/{name}`, with a number appended if it is taken. */
  slug?: string;
  description?: string | null;
  visibility?: ListVisibility;
  icon?: string | null;
  color?: string | null;
}

/** Create a list owned by the user. */
export async function createOwnList(
  supabase: SupabaseClient<Database>,
  userId: string,
  input: NewList,
): Promise<{ list: ObjectList } | ListRefusal> {
  const name = input.name.trim();
  const problem = nameProblem(name) ?? colorProblem(input.color) ?? (input.slug ? slugProblem(input.slug) : null);
  if (problem) return refuse('bad_request', problem);

  const { data: profile } = await supabase
    .from('user_profiles')
    .select('is_internal, is_admin, is_group_account, is_link_account, username')
    .eq('user_id', userId)
    .single();
  if (profile?.is_group_account) return refuse('group_account', 'Group accounts cannot create tags');
  if (!profile || !mayComment(profile)) return refuse('cannot_comment', 'You do not have permission to create tags');

  let slug = input.slug ?? '';
  if (slug) {
    if (!(await slugIsFree(supabase, slug))) return slugTaken(slug);
  } else {
    const base = defaultSlug(profile.username, name);
    if (!base) return refuse('bad_request', 'This name gives no shortname. Please set one.');
    slug = base;
    // Capped to avoid unbounded DB round-trips
    for (let suffix = 2; !(await slugIsFree(supabase, slug)); suffix++) {
      if (suffix > MAX_SLUG_SUFFIX) {
        return refuse('slug_taken', 'Could not auto-generate a unique shortname. Please set one manually.');
      }
      slug = `${base}-${suffix}`;
    }
  }

  const { data, error } = await supabase
    .from('object_lists')
    .insert({
      name,
      slug,
      description: input.description?.trim() || null,
      visibility: input.visibility ?? 'private',
      is_system: false,
      icon: input.icon ?? null,
      color: input.color ?? null,
      created_by: userId,
    })
    .select()
    .single();
  if (error) return error.code === UNIQUE_VIOLATION ? slugTaken(slug) : refuse('failed', error.message);
  return { list: data as ObjectList };
}

/** A list, by id (the portal) or by slug (the API). */
export type ListRef = { id: number } | { slug: string };

/** The user's own list, or why it is not theirs to change. */
async function ownList(
  supabase: SupabaseClient<Database>,
  userId: string,
  ref: ListRef,
): Promise<{ list: ObjectList } | ListRefusal> {
  const query = supabase.from('object_lists').select('*');
  const { data, error } = await ('id' in ref ? query.eq('id', ref.id) : query.eq('slug', ref.slug)).maybeSingle();
  if (error) return refuse('failed', error.message);
  if (!data) return refuse('list_not_found', 'Tag not found');
  if (data.is_system) return refuse('not_owner', 'System tags cannot be changed');
  if (data.created_by !== userId) return refuse('not_owner', 'Only the owner of a tag can change it');
  return { list: data as ObjectList };
}

export interface ListUpdates {
  name?: string;
  slug?: string;
  /** Empty or null clears it. */
  description?: string | null;
  visibility?: ListVisibility;
  icon?: string | null;
  color?: string | null;
}

/** Edit one of the user's own lists; an absent field is left as it is. */
export async function updateOwnList(
  supabase: SupabaseClient<Database>,
  userId: string,
  ref: ListRef,
  updates: ListUpdates,
): Promise<{ list: ObjectList } | ListRefusal> {
  const own = await ownList(supabase, userId, ref);
  if ('error' in own) return own;

  const name = updates.name?.trim();
  const problem = (name !== undefined ? nameProblem(name) : null)
    ?? colorProblem(updates.color)
    ?? (updates.slug ? slugProblem(updates.slug) : null);
  if (problem) return refuse('bad_request', problem);
  if (updates.slug && !(await slugIsFree(supabase, updates.slug, own.list.id))) return slugTaken(updates.slug);

  // Each column by name: the caller's object may come straight from a browser.
  // An undefined one is dropped from the request, which leaves it as it is.
  const { data, error } = await supabase
    .from('object_lists')
    .update({
      name,
      slug: updates.slug || undefined,
      description: updates.description === undefined ? undefined : updates.description?.trim() || null,
      visibility: updates.visibility,
      icon: updates.icon,
      color: updates.color,
      updated_at: new Date().toISOString(),
    })
    .eq('id', own.list.id)
    .select()
    .single();
  if (error) {
    return error.code === UNIQUE_VIOLATION && updates.slug
      ? slugTaken(updates.slug)
      : refuse('failed', error.message);
  }
  return { list: data as ObjectList };
}

/**
 * Delete one of the user's own lists, with its memberships, shares and edit
 * history. Without `force`, a list that still holds objects is refused
 * (`not_empty`). Returns the list and how many objects were on it.
 */
export async function deleteOwnList(
  supabase: SupabaseClient<Database>,
  userId: string,
  ref: ListRef,
  { force = false }: { force?: boolean } = {},
): Promise<{ list: ObjectList; members: number } | ListRefusal> {
  const own = await ownList(supabase, userId, ref);
  if ('error' in own) return own;

  // Counted as the service role, once the list is known to be the user's:
  // the user's own session does not see members whose object is outside their
  // programs, and those would be deleted without a word.
  const { count, error: countError } = await createServiceClient()
    .from('object_list_members')
    .select('id', { count: 'exact', head: true })
    .eq('list_id', own.list.id);
  if (countError) return refuse('failed', countError.message);
  const members = count ?? 0;
  if (members > 0 && !force) {
    return { ...refuse('not_empty', `This tag still holds ${members} object${members === 1 ? '' : 's'}`), members };
  }

  const { error } = await supabase.from('object_lists').delete().eq('id', own.list.id);
  if (error) return refuse('failed', error.message);
  return { list: own.list, members };
}
