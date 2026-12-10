import type { Metadata } from 'next';
import Link from 'next/link';
import { notFound } from 'next/navigation';
import { ArrowLeft } from 'lucide-react';
import MarkdownServer from '@/components/docs/MarkdownServer';
import { SignInLink } from '@/components/auth/SignInLink';
import { releaseLabel } from '@/lib/dr-releases';
import { getReadableRelease, getReleaseDoc, listReleaseDocs } from '@/lib/server/dr-releases';
import { formatUpdateDate } from '@/lib/updates/format';
import { releasePagesViewer } from '../../../gate';

export const dynamic = 'force-dynamic';

const TAG_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$/;
const SLUG_RE = /^[a-z0-9][a-z0-9-]{0,63}$/;

type Params = { params: Promise<{ tag: string; slug: string }> };

export async function generateMetadata({ params }: Params): Promise<Metadata> {
  const { tag, slug } = await params;
  return { title: `${decodeURIComponent(slug)} — ${decodeURIComponent(tag)} — CAMPFIRE data release` };
}

/**
 * One documentation page of a release: its own copy (`dr_docs`), as it was
 * written for that release. The site's /docs describe the current reduction
 * and move on; a release's docs stay with it. Readable wherever the release
 * is (RLS decides both).
 */
export default async function ReleaseDocPage({ params }: Params) {
  const viewer = await releasePagesViewer();
  const p = await params;
  const tag = decodeURIComponent(p.tag);
  const slug = decodeURIComponent(p.slug);
  if (!TAG_RE.test(tag) || !SLUG_RE.test(slug)) notFound();

  if (!viewer) {
    return (
      <div className="container mx-auto px-4 py-12">
        <div className="max-w-3xl mx-auto rounded-card border border-border bg-card p-5 text-text-secondary">
          <SignInLink className="text-primary hover:underline">Sign in</SignInLink> to see this data release.
        </div>
      </div>
    );
  }

  const release = await getReadableRelease(viewer, tag);
  // a withdrawn release's page is its notice; its docs are not shown, to admins either
  if (!release || release.state === 'withdrawn') notFound();
  const [doc, docs] = await Promise.all([
    getReleaseDoc(viewer.supabase, tag, slug),
    listReleaseDocs(viewer.supabase, tag),
  ]);
  if (!doc) notFound();
  const home = `/releases/${encodeURIComponent(tag)}`;

  return (
    <div className="container mx-auto px-4 py-12">
      <div className="max-w-3xl mx-auto">
        <Link href={home} className="mb-6 inline-flex items-center gap-1 text-sm text-text-secondary hover:text-text-primary">
          <ArrowLeft className="h-4 w-4" /> {releaseLabel(release)}
        </Link>
        {docs.length > 1 && (
          <nav className="mb-6 flex flex-wrap gap-x-4 gap-y-1 border-b border-border pb-3 text-sm">
            {docs.map((d) => (
              <Link
                key={d.slug}
                href={`${home}/docs/${d.slug}`}
                className={d.slug === slug ? 'font-semibold text-primary' : 'text-text-secondary hover:text-text-primary'}
              >
                {d.title}
              </Link>
            ))}
          </nav>
        )}
        <article>
          <MarkdownServer content={doc.markdown} />
        </article>
        {doc.updated_at && (
          <p className="mt-8 text-sm text-text-tertiary">As of {formatUpdateDate(doc.updated_at)}</p>
        )}
      </div>
    </div>
  );
}
