import { notFound } from 'next/navigation';
import { openCatalog } from '@/lib/server/sources';
import { releaseDataViewer } from '../../../gate';

/** Programs and observations belong to a spectroscopy release: an imaging one has no such pages. */
export default async function ReleaseMetadataLayout({ children, params }: {
  children: React.ReactNode;
  params: Promise<{ tag: string }>;
}) {
  if (!(await releaseDataViewer())) return null; // the browse layout shows the prompt
  if (!(await openCatalog('release', decodeURIComponent((await params).tag))).ok) notFound();
  return children;
}
