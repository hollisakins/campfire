import { NextRequest, NextResponse } from 'next/server';
import { getRequestIdentity } from '@/lib/auth/identity';
import type { SpectrumMark } from '@/lib/types';

/** `spectra_do_not_use_note_check` in the database. */
const MAX_NOTE = 1000;

export interface MarkResponse {
  mark: SpectrumMark;
  /** The object's review state after the change; null when it could not be read. */
  needs_review: boolean | null;
}

/**
 * PATCH /api/spectra/[id]/mark
 *
 * Sets or clears a spectrum's do-not-use mark (do not use it for
 * measurements), with an optional note.
 *
 * Body:
 *   { do_not_use: boolean, note?: string | null }
 *
 * Saving the mark on a spectrum that already has it confirms it for the
 * current content: a spectrum reprocessed since stops asking for review.
 *
 * Auth: the `update_spectra_mark_by_access` RLS policy allows can_inspect
 * users to update spectra of the programs they can see, and the
 * `enforce_spectra_user_update_scope` trigger restricts them to the mark.
 * Who, when and the content hash of a new mark come from `stamp_do_not_use`.
 */
export async function PATCH(
  request: NextRequest,
  { params }: { params: Promise<{ id: string }> }
) {
  const { id } = await params;
  const spectrumId = parseInt(id, 10);

  if (isNaN(spectrumId)) {
    return NextResponse.json({ error: 'Invalid spectrum ID' }, { status: 400 });
  }

  const { user, supabase } = await getRequestIdentity();

  if (!user) {
    return NextResponse.json({ error: 'Authentication required' }, { status: 401 });
  }

  let body: { do_not_use?: unknown; note?: unknown };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: 'Invalid JSON body' }, { status: 400 });
  }

  const doNotUse = body?.do_not_use;
  const note = body?.note ?? null;
  if (typeof doNotUse !== 'boolean') {
    return NextResponse.json({ error: 'do_not_use must be true or false' }, { status: 400 });
  }
  if (note !== null && (typeof note !== 'string' || note.length > MAX_NOTE)) {
    return NextResponse.json({ error: `note must be text of at most ${MAX_NOTE} characters` }, { status: 400 });
  }

  const { data: current } = await supabase
    .from('spectra')
    .select('science_hash')
    .eq('spectrum_id', spectrumId)
    .maybeSingle();
  if (!current) {
    return NextResponse.json({ error: 'Spectrum not found' }, { status: 404 });
  }

  const { data: updated, error: updateError } = await supabase
    .from('spectra')
    .update(doNotUse
      ? { do_not_use: true, do_not_use_note: note, do_not_use_hash: current.science_hash }
      : { do_not_use: false })
    .eq('spectrum_id', spectrumId)
    .select('target_name, do_not_use, do_not_use_note, do_not_use_by, do_not_use_at')
    .single();

  if (updateError) {
    // Column-scope trigger rejection, or no row the policy lets them change.
    if (updateError.code === '42501' || updateError.code === 'PGRST301' || updateError.code === 'PGRST116') {
      return NextResponse.json({ error: 'Permission denied' }, { status: 403 });
    }
    console.error('Spectrum mark update failed:', updateError);
    return NextResponse.json(
      { error: 'Failed to update spectrum', details: updateError.message },
      { status: 500 }
    );
  }

  const { target_name, ...mark } = updated;
  const { data: object } = await supabase
    .from('objects')
    .select('needs_review, targets!inner(target_name)')
    .eq('targets.target_name', target_name)
    .maybeSingle();

  return NextResponse.json(
    { mark: { ...mark, do_not_use_changed: false }, needs_review: object?.needs_review ?? null } satisfies MarkResponse,
    { headers: { 'Cache-Control': 'no-store' } },
  );
}
