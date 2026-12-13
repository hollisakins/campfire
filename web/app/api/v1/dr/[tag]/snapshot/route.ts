import { NextRequest, NextResponse } from 'next/server';
import { authenticateApiRequest } from '@/lib/api-auth';
import { parseDrTag } from '@/lib/dr/tag';
import { callerClient } from '@/lib/server/caller-client';
import { rejectReleaseParam } from '@/lib/server/bearer-release';

/**
 * GET /api/v1/dr/<tag>/snapshot   (bearer; `campfire pull spec --dr`)
 *
 * The release's snapshot as this account reads it (`snapshot_summary`, run as
 * the caller, so the snapshot's row rules decide): the programs, observations
 * and counts the snapshot browser shows them. A snapshot needs an account:
 * no credential is a 401. 404 when the release has no sealed snapshot or is
 * not published. The rows are paged by `/api/v1/dr/<tag>/snapshot/<table>`.
 */
export async function GET(request: NextRequest, context: { params: Promise<{ tag: string }> }) {
  const dr400 = rejectReleaseParam(request.nextUrl.searchParams);
  if (dr400) return dr400;
  const noStore = { 'Cache-Control': 'private, no-store' };
  const principal = await authenticateApiRequest(request);
  if (!principal) {
    return NextResponse.json({ error: 'Invalid or missing authentication' }, { status: 401, headers: noStore });
  }
  const notFound = () => NextResponse.json(
    { error: 'No proprietary data found for this release', code: 'not_found' }, { status: 404, headers: noStore });
  const tag = parseDrTag((await context.params).tag);
  if (!tag) return notFound();
  try {
    const supabase = await callerClient(principal.userId);
    const { data, error } = await supabase.rpc('snapshot_summary', { p_tag: tag });
    if (error) throw new Error(error.message);
    if (data == null) return notFound();
    return NextResponse.json({ tag, ...(data as Record<string, unknown>) }, { headers: noStore });
  } catch (error) {
    console.error(`Error in GET /api/v1/dr/${tag}/snapshot:`, error);
    return NextResponse.json({ error: 'Internal server error' }, { status: 500, headers: noStore });
  }
}
