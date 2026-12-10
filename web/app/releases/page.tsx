import type { Metadata } from 'next';
import Link from 'next/link';
import { Archive } from 'lucide-react';
import { SignInLink } from '@/components/auth/SignInLink';
import { formatArea, formatBytes, releaseDois, releaseLabel, releaseScope, releaseSummary } from '@/lib/dr-releases';
import type { DrReleaseRow } from '@/lib/server/dr-exports';
import { listReleaseMembers, releaseDownloadUrls } from '@/lib/server/dr-files';
import { fetchImagingShapes, listReleases, type ImagingShape, type ReleaseViewer } from '@/lib/server/dr-releases';
import { imagingInstrumentLabel, parseImagingComponent, sortImagingInstruments } from '@/lib/imaging-instruments';
import { formatUpdateDate } from '@/lib/updates/format';
import { releasePagesViewer } from './gate';

export const dynamic = 'force-dynamic';

export const metadata: Metadata = {
  title: 'Data releases — CAMPFIRE',
  description: 'Stable, citable snapshots of CAMPFIRE data.',
};

type Scope = 'nirspec' | 'imaging';
const SCOPE_TITLE: Record<Scope, string> = { nirspec: 'NIRSpec releases', imaging: 'Imaging releases' };

/** `/releases` lists every release; `?scope=imaging|nirspec` (the menus)
 * lists one kind. */
export default async function ReleasesPage({ searchParams }: { searchParams: Promise<{ scope?: string | string[] }> }) {
  const viewer = await releasePagesViewer();
  const raw = (await searchParams).scope;
  const scope: Scope | null = raw === 'nirspec' || raw === 'imaging' ? raw : null;

  return (
    <div className="container mx-auto px-4 py-12">
      <div className="max-w-3xl mx-auto">
        <div className="flex items-center gap-2 mb-2">
          <Archive className="w-7 h-7 text-primary" />
          <h1 className="text-3xl font-bold text-text-primary">{scope ? SCOPE_TITLE[scope] : 'Data releases'}</h1>
        </div>
        <p className="text-text-secondary mb-8">Stable, citable snapshots of CAMPFIRE data.</p>

        {viewer ? <ReleaseList viewer={viewer} scope={scope} /> : <SignInPrompt />}
        {scope && (
          <p className="mt-8 text-sm">
            <Link href="/releases" className="text-primary hover:underline">All releases</Link>
          </p>
        )}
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

async function ReleaseList({ viewer, scope }: { viewer: ReleaseViewer; scope: Scope | null }) {
  // Published only, for admins too: the admin view is /admin/releases.
  const all = await listReleases(viewer.supabase, { publishedOnly: true });
  const releases = scope ? all.filter((r) => releaseScope(r) === scope) : all;

  if (releases.length === 0) {
    return (
      <div className="rounded-card border border-border bg-card p-5 text-text-secondary">
        No data releases yet.
      </div>
    );
  }

  // A release has one scope: the spectroscopic catalog, or one field's imaging.
  // The page reads scope first, version second: one block per scope, its
  // newest release on top and the earlier ones as lines beneath it.
  const nirspec = releases.filter((r) => releaseScope(r) === 'nirspec');
  const byField = new Map<string, DrReleaseRow[]>();
  for (const r of releases) {
    if (releaseScope(r) !== 'imaging') continue;
    const field = r.field ?? releaseSummary(r.components, r.counts).imaging[0]?.fields[0]?.field ?? r.tag;
    byField.set(field, [...(byField.get(field) ?? []), r]);
  }
  const fields = [...byField.keys()].sort((a, b) => a.localeCompare(b));
  const [shapes, layouts] = await Promise.all([
    fetchImagingShapes(viewer.supabase, fields.map((f) => byField.get(f)![0].tag))
      .catch(() => new Map<string, ImagingShape>()),
    fieldLayoutUrls(viewer.supabase, fields.map((f) => ({ field: f, release: byField.get(f)![0] }))),
  ]);

  return (
    <div className="space-y-10">
      {nirspec.length > 0 && (
        <section>
          {!scope && <GroupTitle>NIRSpec</GroupTitle>}
          <ScopeBlock releases={nirspec} facts={nirspecFacts(nirspec[0])} />
        </section>
      )}
      {fields.length > 0 && (
        <section>
          {!scope && <GroupTitle>Imaging</GroupTitle>}
          <div className="space-y-4">
            {fields.map((f) => {
              const versions = byField.get(f)!;
              return (
                <ScopeBlock
                  key={f}
                  releases={versions}
                  facts={imagingFacts(versions[0], shapes.get(versions[0].tag))}
                  image={layouts.get(f) ?? null}
                />
              );
            })}
          </div>
        </section>
      )}
    </div>
  );
}

/**
 * The layout figure of each field's newest release (its footprint on the
 * sky), presigned from the release's archived copy. Best effort: a release
 * without one, or whose files are gone, simply shows no picture.
 */
async function fieldLayoutUrls(
  supabase: ReleaseViewer['supabase'],
  latest: { field: string; release: DrReleaseRow }[],
): Promise<Map<string, string>> {
  const out = new Map<string, string>();
  await Promise.all(latest.map(async ({ field, release }) => {
    try {
      // the first instrument (in display order) whose component has a layout
      const components = Array.isArray(release.components) ? release.components.filter((c): c is string => typeof c === 'string') : [];
      const instruments = sortImagingInstruments(components.flatMap((c) => parseImagingComponent(c)?.instrument ?? []));
      for (const instrument of instruments) {
        const members = await listReleaseMembers(supabase, release.tag, {
          component: `${instrument}/${field}`, productTypes: [`${instrument}_layout`],
        });
        if (members.length === 0) continue;
        const urls = await releaseDownloadUrls(new Map([[members[0].storageKey, members[0]]]), 3600);
        const url = urls.get(members[0].storageKey);
        if (url) {
          out.set(field, url);
          return;
        }
      }
    } catch {
      /* no picture */
    }
  }));
  return out;
}

function GroupTitle({ children }: { children: React.ReactNode }) {
  return <h2 className="mb-3 text-sm font-semibold uppercase tracking-wide text-text-tertiary">{children}</h2>;
}

const count = (v: number | null | undefined, one: string, many: string) =>
  v == null ? null : `${v.toLocaleString()} ${v === 1 ? one : many}`;

function nirspecFacts(r: DrReleaseRow): string[] {
  const s = releaseSummary(r.components, r.counts).nirspec;
  if (!s) return [];
  return [
    count(s.spectra, 'spectrum', 'spectra'),
    count(s.objects, 'object', 'objects'),
    count(s.programs, 'program', 'programs'),
    s.bytes ? formatBytes(s.bytes) : null,
  ].filter((x): x is string => !!x);
}

function imagingFacts(r: DrReleaseRow, shape: ImagingShape | undefined): string[] {
  const s = releaseSummary(r.components, r.counts).imaging;
  if (s.length === 0) return [];
  const bytes = s.every((im) => im.bytes != null) ? s.reduce((sum, im) => sum + (im.bytes ?? 0), 0) : null;
  const area = s.reduce<number | null>((max, im) => (im.area_arcmin2 != null && (max == null || im.area_arcmin2 > max) ? im.area_arcmin2 : max), null);
  return [
    s.map((im) => imagingInstrumentLabel(im.instrument)).join(' + '),
    count(shape?.filters, 'filter', 'filters'),
    count(shape?.tiles, 'tile', 'tiles'),
    area ? formatArea(area) : null,
    bytes ? formatBytes(bytes) : null,
  ].filter((x): x is string => !!x);
}

/**
 * One scope's releases, newest first (the order `listReleases` returns): the
 * newest as the card, with its numbers and the first line of what it says
 * about itself, and the earlier versions as one line each.
 */
function ScopeBlock({ releases, facts, image }: { releases: DrReleaseRow[]; facts: string[]; image?: string | null }) {
  const [latest, ...earlier] = releases;
  const href = (r: DrReleaseRow) => `/releases/${encodeURIComponent(r.tag)}`;
  return (
    <div className="rounded-card border border-border bg-card">
      <Link href={href(latest)} className="flex gap-5 rounded-t-card p-5 transition-colors hover:bg-card-hover">
        {image && (
          // eslint-disable-next-line @next/next/no-img-element
          <img src={image} alt="" className="hidden h-24 w-24 shrink-0 rounded-lg border border-border object-cover sm:block" loading="lazy" />
        )}
        <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-baseline gap-3">
          <h3 className="text-lg font-semibold text-text-primary">{releaseLabel(latest, 'list')}</h3>
          {latest.state === 'retired'
            ? <RetiredBadge />
            : <span className="rounded-full bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary">Latest</span>}
          {latest.published_at && (
            <span className="ml-auto text-sm text-text-tertiary">{formatUpdateDate(latest.published_at)}</span>
          )}
        </div>
        {facts.length > 0 && (
          <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-sm text-text-secondary">
            {facts.map((f) => <span key={f}>{f}</span>)}
            {latest.doi && (
              <span className="font-mono">
                doi:{latest.doi}{releaseDois(latest).rehearsal ? ' (rehearsal)' : ''}
              </span>
            )}
          </div>
        )}
        {latest.notes && <p className="mt-2 text-sm text-text-tertiary line-clamp-2">{latest.notes}</p>}
        </div>
      </Link>
      {earlier.length > 0 && (
        <ul className="divide-y divide-border border-t border-border text-sm">
          {earlier.map((r) => (
            <li key={r.tag}>
              <Link href={href(r)} className="flex flex-wrap items-baseline gap-3 px-5 py-2 transition-colors hover:bg-card-hover">
                <span className="text-text-primary">{releaseLabel(r, 'list')}</span>
                {r.state === 'retired' && <RetiredBadge />}
                {r.published_at && <span className="ml-auto text-text-tertiary">{formatUpdateDate(r.published_at)}</span>}
              </Link>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function RetiredBadge() {
  return (
    <span className="rounded-full border border-border px-2 py-0.5 text-xs font-medium text-text-tertiary">
      Retired
    </span>
  );
}
