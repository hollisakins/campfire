import { NextRequest, NextResponse } from 'next/server';
import { getRequestIdentity } from '@/lib/auth/identity';
import { USERNAME_REGEX } from '@/lib/utils/username';

const USERNAME_TAKEN = 'That username is already taken. Please choose a different one.';

/**
 * GET /api/profile
 *
 * Fetch the current user's profile and program access.
 */
export async function GET() {
  const { user, supabase } = await getRequestIdentity();

  if (!user) {
    return NextResponse.json({ error: 'Authentication required' }, { status: 401 });
  }

  try {
    // Six independent reads, one round trip's worth of wall time instead of
    // six serial Vercel→Supabase hops (#497).
    const [
      { data: profile, error: profileError },
      { data: accessData },
      { data: allPrograms },
      { data: redemptions },
      { data: statsData },
      { data: recentComments, count: totalComments },
    ] = await Promise.all([
      // User profile
      supabase
        .from('user_profiles')
        .select('*')
        .eq('user_id', user.id)
        .single(),
      // Explicit program access
      supabase
        .from('user_program_access')
        .select('program_slug, granted_at')
        .eq('user_id', user.id),
      // All programs
      supabase
        .from('programs')
        .select('*')
        .order('program_name'),
      // Code redemptions
      supabase
        .from('code_redemptions')
        .select(`
          id,
          redeemed_at,
          access_codes (code, description)
        `)
        .eq('user_id', user.id)
        .order('redeemed_at', { ascending: false }),
      // User stats via batched RPC
      supabase.rpc('get_user_profile_stats', { p_user_id: user.id }),
      // Recent comments with target/object info (for comment history)
      supabase
        .from('comments')
        .select(`
          id,
          content,
          created_at,
          edited_at,
          targets (
            target_id,
            target_name
          ),
          objects (
            object_id,
            object_name
          )
        `, { count: 'exact' })
        .eq('user_id', user.id)
        .eq('is_deleted', false)
        .order('created_at', { ascending: false })
        .limit(5),
    ]);

    if (profileError) {
      console.error('Error fetching profile:', profileError);
      return NextResponse.json({ error: 'Failed to fetch profile' }, { status: 500 });
    }

    const explicitAccessSlugs = (accessData || []).map(a => a.program_slug);

    // Annotate programs with access info
    const programsWithAccess = (allPrograms || []).map(program => ({
      ...program,
      has_access: program.is_public || explicitAccessSlugs.includes(program.program_slug),
      access_type: program.is_public
        ? 'public'
        : explicitAccessSlugs.includes(program.program_slug)
          ? 'granted'
          : 'none',
    }));

    const userStats = statsData as { targets_inspected: number; comments_posted: number; last_activity: string | null } | null;

    // Transform comments to match CommentHistoryItem interface
    // Supabase types infer FKs as array, but runtime returns single object for many-to-one
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const commentHistoryItems = (recentComments || []).map((comment: any) => {
      const target = Array.isArray(comment.targets) ? comment.targets[0] : comment.targets;
      const obj = Array.isArray(comment.objects) ? comment.objects[0] : comment.objects;
      return {
        id: comment.id,
        content: comment.content,
        created_at: comment.created_at,
        edited_at: comment.edited_at,
        target_db_id: target?.target_id ?? null,
        target_display_id: target?.target_name ?? null,
        object_db_id: obj?.object_id ?? null,
        object_display_id: obj?.object_name ?? null,
      };
    });

    return NextResponse.json({
      profile,
      email: user.email,
      programs: programsWithAccess,
      redemptions: redemptions || [],
      stats: {
        targets_inspected: userStats?.targets_inspected || 0,
        comments_posted: userStats?.comments_posted || 0,
        last_activity: userStats?.last_activity || null,
      },
      recent_comments: {
        items: commentHistoryItems,
        total_count: totalComments || 0,
      },
    });
  } catch (error) {
    console.error('Error:', error);
    return NextResponse.json({ error: 'Failed to fetch profile' }, { status: 500 });
  }
}

/**
 * PATCH /api/profile
 *
 * Update the current user's profile.
 */
export async function PATCH(request: NextRequest) {
  const { user, supabase } = await getRequestIdentity();

  if (!user) {
    return NextResponse.json({ error: 'Authentication required' }, { status: 401 });
  }

  // A shared login's profile is not one person's to edit (for a share link the
  // database refuses it too: self_update_profile).
  const { data: profile } = await supabase
    .from('user_profiles')
    .select('is_group_account, is_link_account')
    .eq('user_id', user.id)
    .single();

  if (profile?.is_group_account || profile?.is_link_account) {
    return NextResponse.json(
      { error: 'Shared accounts cannot edit their profile' },
      { status: 403 }
    );
  }

  try {
    const body = await request.json();
    const { full_name, username, preferences } = body;

    const updates: Record<string, unknown> = {};
    if (typeof full_name === 'string' && full_name.trim()) {
      updates.full_name = full_name.trim();
    }

    if (username !== undefined) {
      if (typeof username !== 'string' || !USERNAME_REGEX.test(username)) {
        return NextResponse.json(
          { error: 'Username must be 2–40 characters and contain only lowercase letters, numbers, dots, hyphens, and underscores (starting and ending with a letter or number).' },
          { status: 400 }
        );
      }
      const { data: existing } = await supabase
        .from('user_profiles')
        .select('user_id')
        .eq('username', username)
        .neq('user_id', user.id)
        .maybeSingle();
      if (existing) {
        return NextResponse.json({ error: USERNAME_TAKEN }, { status: 409 });
      }
      updates.username = username;
    }

    // Handle preferences update (merge with existing)
    if (preferences !== undefined) {
      // First get current preferences
      const { data: currentProfile } = await supabase
        .from('user_profiles')
        .select('preferences')
        .eq('user_id', user.id)
        .single();

      const currentPrefs = (currentProfile?.preferences || {}) as { spectrum?: Record<string, unknown>; [key: string]: unknown };

      // Deep merge preferences
      updates.preferences = {
        ...currentPrefs,
        ...preferences,
        spectrum: preferences.spectrum
          ? { ...(currentPrefs.spectrum || {}), ...preferences.spectrum }
          : currentPrefs.spectrum,
      };
    }

    if (Object.keys(updates).length === 0) {
      return NextResponse.json({ error: 'No updates provided' }, { status: 400 });
    }

    const { data: updatedProfile, error } = await supabase
      .from('user_profiles')
      .update(updates)
      .eq('user_id', user.id)
      .select('preferences')
      .single();

    if (error) {
      // The check above does not see the name of a profile this account cannot read.
      if (error.code === '23505') {
        return NextResponse.json({ error: USERNAME_TAKEN }, { status: 409 });
      }
      console.error('Error updating profile:', error);
      return NextResponse.json({ error: 'Failed to update profile' }, { status: 500 });
    }

    return NextResponse.json({ success: true, preferences: updatedProfile?.preferences });
  } catch (error) {
    console.error('Error:', error);
    return NextResponse.json({ error: 'Failed to update profile' }, { status: 500 });
  }
}
