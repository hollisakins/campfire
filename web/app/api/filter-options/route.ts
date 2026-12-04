import { getRequestPrincipal } from '@/lib/auth/identity';
import { requestDrTag } from '@/lib/dr/server';
import type { Program } from '@/lib/types';

export interface FilterOptionsResult {
  programs: Program[];
  fields: string[];
  observations: string[];
  /** Photometry bands the band filter can offer, in wavelength order. Band
   *  names come from the per-field catalog config, so unlike the emission-line
   *  catalog this list is data and has to be fetched. */
  photometry_bands: string[];
  error?: string;
}

const NO_STORE = { 'Cache-Control': 'private, no-store' };
const EMPTY: FilterOptionsResult = { programs: [], fields: [], observations: [], photometry_bands: [] };

/**
 * GET /api/filter-options
 *
 * The programs, fields and observations the viewer may filter on (list page,
 * map). Programs are the viewer's accessible set — public + granted for an
 * ordinary user, every program for an admin, only the scoped program for a
 * share link (lib/auth/access-context.ts) — each carrying its JWST PIDs for
 * sorting; fields and observations come from the mv_filter_options matview.
 *
 * A GET route rather than a server action (perf T2-C, #506): the list page
 * fires this on mount next to its table fetch, and actions serialize.
 *
 * Failures after authentication ride in the body with a 200, as the action
 * did: a matview failure still returns the computed `programs` so the
 * program filter degrades instead of disappearing, and fetchJson() would
 * throw on a non-2xx and drop that partial payload. Only anonymous is 401.
 */
export async function GET() {
  const principal = await getRequestPrincipal();
  if (!principal) return Response.json({ error: 'Unauthorized' }, { status: 401 });
  const { supabase, access } = principal;

  try {
    const drTag = await requestDrTag();
    // Live: retired programs (renamed or removed) have no data left to filter
    // on. A release keeps them: its frozen rows still carry the old slug.
    let programsQuery = supabase.from('programs').select('*');
    if (!drTag) programsQuery = programsQuery.is('retired_at', null);
    const { data: allPrograms, error: programsError } = await programsQuery;
    if (programsError) {
      console.error('Error fetching programs:', programsError);
      return Response.json({ ...EMPTY, error: programsError.message } satisfies FilterOptionsResult, { headers: NO_STORE });
    }

    // Filter to the accessible set. The old form (is_public OR explicit
    // grant) was wrong for link accounts, whose scoped program is neither.
    let accessible = new Set(access.accessibleSlugs);
    // Under a release, only the programs it holds spectra of: `programs`
    // itself has no frozen counterpart (P6c-2).
    if (drTag) {
      const { data: held, error: heldError } = await supabase.rpc('cat_program_slugs');
      if (heldError) {
        console.error('Error fetching release programs:', heldError);
        return Response.json({ ...EMPTY, error: heldError.message } satisfies FilterOptionsResult, { headers: NO_STORE });
      }
      const inRelease = new Set<string>((held as string[] | null) ?? []);
      accessible = new Set([...accessible].filter((s) => inRelease.has(s)));
    }
    const accessiblePrograms = (allPrograms || []).filter((p) => accessible.has(p.slug));
    if (accessiblePrograms.length === 0) {
      return Response.json(EMPTY, { headers: NO_STORE });
    }

    // JWST PIDs (for program sorting) and the field/observation lists in
    // parallel — independent reads, one wall-clock hop.
    //
    // `select('*')`, not a column list, and deliberately: the migration and the
    // Vercel deploy land independently on merge, so this build can run for a
    // few minutes against a database whose mv_filter_options has no
    // photometry_bands column yet. PostgREST rejects the WHOLE query for one
    // unknown column, which would drop the fields and observations pickers —
    // neither of which has anything to do with this feature — into the
    // error fallback below. With '*' the column is simply absent from the row
    // and `|| []` hides the band picker until the matview catches up. Adding a
    // new column here is the same trade, so leave the star alone.
    const [{ data: obsData }, { data: filterData, error: filterError }] = await Promise.all([
      supabase.from('observations').select('program_slug, jwst_program_id'),
      // cat_filter_options: the live matview, or the release's frozen copy
      // while a release is being browsed (P6b-2 / P6c-1).
      supabase.from('cat_filter_options').select('*').single(),
    ]);

    const pidsBySlug: Record<string, number[]> = {};
    for (const obs of obsData || []) {
      if (!obs.jwst_program_id) continue;
      if (!pidsBySlug[obs.program_slug]) pidsBySlug[obs.program_slug] = [];
      if (!pidsBySlug[obs.program_slug].includes(obs.jwst_program_id)) {
        pidsBySlug[obs.program_slug].push(obs.jwst_program_id);
      }
    }
    const programs: Program[] = accessiblePrograms.map((p) => ({
      ...p,
      jwst_pids: pidsBySlug[p.slug]?.sort((a, b) => a - b) || [],
    }));

    if (filterError) {
      console.error('Error fetching filter options:', filterError);
      return Response.json(
        { programs, fields: [], observations: [], photometry_bands: [], error: filterError.message } satisfies FilterOptionsResult,
        { headers: NO_STORE },
      );
    }

    const body: FilterOptionsResult = {
      programs,
      fields: filterData?.fields || [],
      observations: filterData?.observations || [],
      photometry_bands: filterData?.photometry_bands || [],
    };
    return Response.json(body, { headers: NO_STORE });
  } catch (err) {
    console.error('Unexpected error fetching filter options:', err);
    return Response.json({ ...EMPTY, error: 'An unexpected error occurred' } satisfies FilterOptionsResult, { headers: NO_STORE });
  }
}
