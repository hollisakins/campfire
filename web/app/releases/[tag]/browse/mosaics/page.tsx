import { notFound } from 'next/navigation';
import { NircamFieldPageContent } from '@/app/imaging/[field]/NircamFieldPageContent';
import { getFitsglDatasets } from '@/lib/actions/map';
import { releaseReadable, releaseScope } from '@/lib/dr-releases';
import { getReadableRelease } from '@/lib/server/dr-releases';
import { loadReleaseField } from '@/lib/server/sources/imaging';
import { releaseDataViewer } from '../../../gate';

export const dynamic = 'force-dynamic';

/**
 * An imaging release's browser: the field page, showing this release. Its
 * data is loaded here from the release's own rows (lib/server/sources/imaging)
 * as the viewer (signed out only while a release's data is served signed
 * out: `releaseDataViewer`).
 */
export default async function ReleaseMosaicsPage({ params }: { params: Promise<{ tag: string }> }) {
  const tag = decodeURIComponent((await params).tag);
  const viewer = await releaseDataViewer();
  if (!viewer) return null; // the layout shows the prompt
  const release = await getReadableRelease(viewer, tag);
  if (!release || !releaseReadable(release.state) || releaseScope(release) !== 'imaging') notFound();
  const payload = await loadReleaseField(viewer.supabase, release);
  if (!payload) notFound();
  const onMap = (await getFitsglDatasets(payload.field)).some((d) => d.kind === 'field');
  return <NircamFieldPageContent field={payload.field} release={payload} onMap={onMap} />;
}
