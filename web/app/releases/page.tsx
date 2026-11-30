import type { Metadata } from 'next';
import Link from 'next/link';
import { Archive } from 'lucide-react';
import type { RequestPrincipal } from '@/lib/auth/identity';
import { SignInLink } from '@/components/auth/SignInLink';
import { formatBytes, releaseLabel, releaseScope, releaseSummary } from '@/lib/dr-releases';
import type { DrReleaseRow } from '@/lib/server/dr-exports';
import { listReleases } from '@/lib/server/dr-releases';
import { formatUpdateDate } from '@/lib/updates/format';
import { releasePagesPrincipal } from './gate';

export const dynamic = 'force-dynamic';

export const metadata: Metadata = {
  title: 'Data releases — CAMPFIRE',
  description: 'Stable, citable snapshots of CAMPFIRE data.',
};

export default async function ReleasesPage() {
  const principal = await releasePagesPrincipal();

  return (
    <div className="container mx-auto px-4 py-12">
      <div className="max-w-3xl mx-auto">
        <div className="flex items-center gap-2 mb-2">
          <Archive className="w-7 h-7 text-primary" />
          <h1 className="text-3xl font-bold text-text-primary">Data releases</h1>
        </div>
        <p className="text-text-secondary mb-8">Stable, citable snapshots of CAMPFIRE data.</p>

        {principal ? <ReleaseList principal={principal} /> : <SignInPrompt />}
      </div>
    </div>
  );
}

function SignInPrompt() {
  return (
    <div className="rounded-card border border-border bg-card p-5 text-text-secondary">
      <SignInLink className="text-primary hover:underline">Sign in</SignInLink> to see the data
      releases.
    </div>
  );
}

async function ReleaseList({ principal }: { principal: RequestPrincipal }) {
  // Published only, for admins too: the admin view is /admin/releases.
  const releases = await listReleases(principal.supabase, { publishedOnly: true });

  if (releases.length === 0) {
    return (
      <div className="rounded-card border border-border bg-card p-5 text-text-secondary">
        No data releases yet.
      </div>
    );
  }

  // A release has one scope: the spectroscopic catalog, or one NIRCam field.
  const nirspec = releases.filter((r) => releaseScope(r) === 'nirspec');
  const nircam = releases
    .filter((r) => releaseScope(r) === 'nircam')
    .sort((a, b) => (a.field ?? '').localeCompare(b.field ?? ''));

  return (
    <div className="space-y-8">
      {nirspec.length > 0 && <ReleaseGroup title="NIRSpec" releases={nirspec} />}
      {nircam.length > 0 && <ReleaseGroup title="NIRCam" releases={nircam} />}
    </div>
  );
}

function ReleaseGroup({ title, releases }: { title: string; releases: DrReleaseRow[] }) {
  return (
    <section>
      <h2 className="mb-3 text-sm font-semibold uppercase tracking-wide text-text-tertiary">{title}</h2>
      <ReleaseCards releases={releases} />
    </section>
  );
}

function ReleaseCards({ releases }: { releases: DrReleaseRow[] }) {
  return (
    <ul className="space-y-4">
      {releases.map((r) => {
        const s = releaseSummary(r.components, r.counts);
        const parts: string[] = [];
        if (s.nirspec) {
          parts.push(`NIRSpec · ${s.nirspec.spectra?.toLocaleString() ?? '—'} spectra`);
        }
        if (s.nircam) {
          const n = s.nircam.fields.length;
          parts.push(`NIRCam · ${n} ${n === 1 ? 'field' : 'fields'}`);
        }
        if (s.photometry) parts.push('Photometry');
        const bytes = (s.nirspec?.bytes ?? 0) + (s.nircam?.bytes ?? 0);
        return (
          <li key={r.tag}>
            <Link
              href={`/releases/${encodeURIComponent(r.tag)}`}
              className="block rounded-card border border-border bg-card p-5 transition-colors hover:bg-card-hover"
            >
              <div className="flex flex-wrap items-baseline gap-3">
                <h3 className="text-lg font-semibold text-text-primary">{releaseLabel(r, 'list')}</h3>
                {r.state === 'retired' && (
                  <span className="rounded-full border border-border px-2 py-0.5 text-xs font-medium text-text-tertiary">
                    Retired
                  </span>
                )}
                {r.published_at && (
                  <span className="ml-auto text-sm text-text-tertiary">{formatUpdateDate(r.published_at)}</span>
                )}
              </div>
              <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-sm text-text-secondary">
                {parts.map((p) => <span key={p}>{p}</span>)}
                {bytes > 0 && <span>{formatBytes(bytes)}</span>}
                {r.doi && <span className="font-mono">doi:{r.doi}</span>}
              </div>
              {r.notes && <p className="mt-2 text-sm text-text-tertiary line-clamp-2">{r.notes}</p>}
            </Link>
          </li>
        );
      })}
    </ul>
  );
}
