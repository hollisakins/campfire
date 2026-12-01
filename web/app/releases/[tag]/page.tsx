import type { Metadata } from 'next';
import Link from 'next/link';
import { notFound } from 'next/navigation';
import { ArrowLeft, ArrowRight, Archive, Download } from 'lucide-react';
import { SignInLink } from '@/components/auth/SignInLink';
import { CopyBlock } from '@/components/releases/CopyBlock';
import { ReleasePageDoc } from '@/components/releases/ReleasePageDoc';
import {
  formatArea, formatBytes, releaseBundle, releaseCitation, releaseLabel, releaseTables, releaseReadable, releaseSummary,
  supplementLabel,
} from '@/lib/dr-releases';
import { loadReleaseDetail, type ReleaseDetail } from '@/lib/server/dr-releases';
import { formatUpdateDate } from '@/lib/updates/format';
import { releasePagesPrincipal } from '../gate';

export const dynamic = 'force-dynamic';

const TAG_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$/;
const SITE_URL = process.env.NEXT_PUBLIC_APP_URL || 'https://campfire-jwst.org';

type Params = { params: Promise<{ tag: string }> };

export async function generateMetadata({ params }: Params): Promise<Metadata> {
  const { tag } = await params;
  return { title: `${decodeURIComponent(tag)} — CAMPFIRE data release` };
}

export default async function ReleasePage({ params }: Params) {
  const principal = await releasePagesPrincipal();
  const tag = decodeURIComponent((await params).tag);
  if (!TAG_RE.test(tag)) notFound();

  if (!principal) {
    return (
      <Shell>
        <div className="rounded-card border border-border bg-card p-5 text-text-secondary">
          <SignInLink className="text-primary hover:underline">Sign in</SignInLink> to see this
          data release.
        </div>
      </Shell>
    );
  }

  // RLS shows an unpublished tag to admins only (they review it here before
  // publishing); everyone else gets the 404.
  const detail = await loadReleaseDetail(principal, tag);
  if (!detail) notFound();
  return (
    <Shell>
      <ReleaseBody detail={detail} />
    </Shell>
  );
}

function Shell({ children }: { children: React.ReactNode }) {
  return (
    <div className="container mx-auto px-4 py-12">
      <div className="max-w-3xl mx-auto">
        <Link href="/releases" className="mb-6 inline-flex items-center gap-1 text-sm text-text-secondary hover:text-text-primary">
          <ArrowLeft className="h-4 w-4" /> Data releases
        </Link>
        {children}
      </div>
    </div>
  );
}

function Section({ title, children, aside }: { title: string; children: React.ReactNode; aside?: React.ReactNode }) {
  return (
    <section className="rounded-card border border-border bg-card p-5">
      <div className="mb-3 flex items-baseline justify-between gap-3">
        <h2 className="text-sm font-semibold uppercase tracking-wide text-text-tertiary">{title}</h2>
        {aside}
      </div>
      {children}
    </section>
  );
}

function Stat({ value, label }: { value: string; label: string }) {
  return (
    <div>
      <div className="text-2xl font-bold tabular-nums text-text-primary">{value}</div>
      <div className="text-xs font-medium uppercase tracking-wide text-text-secondary">{label}</div>
    </div>
  );
}

/** The release's numbers. A release has one scope, so this is one strip whose
 * stats belong to that scope. */
function SummaryStrip({ stats }: { stats: { value: string; label: string }[] }) {
  return (
    <div className="grid grid-cols-2 gap-4 rounded-card border border-border bg-card p-5 sm:grid-cols-4">
      {stats.map((s) => <Stat key={s.label} {...s} />)}
    </div>
  );
}

const STREAM_LABEL: Record<string, string> = {
  objects: 'Objects', spectra: 'Spectra', line_fits: 'Line fits', photometry: 'Photometry', manifest: 'File list',
};

/** What each table is called in file names (`lib/dr-ecsv.ts` tableName). */
const TABLE_FILE: Record<string, string> = { manifest: 'files' };

/**
 * The release's tables, one line each, downloaded as ECSV. A NIRSpec release
 * keeps a file per table for its public programs and one per proprietary
 * program, an access mechanism the reader should not have to deal with: each
 * table downloads as one file, merged from the files the viewer may read
 * (/api/dr/table). The single files stay reachable underneath.
 */
function DownloadTables({ tag, files, prebuilt }: {
  tag: string; files: ReleaseDetail['files']; prebuilt: ReturnType<typeof releaseTables>;
}) {
  const t = encodeURIComponent(tag);
  const tableHref = (stream: string, scope?: string) =>
    `/api/dr/table?tag=${t}&stream=${encodeURIComponent(stream)}${scope ? `&scope=${encodeURIComponent(scope)}` : ''}`;
  const groups = new Map<string, ReleaseDetail['files']>();
  for (const f of files) groups.set(f.stream, [...(groups.get(f.stream) ?? []), f]);
  const link = 'inline-flex items-center gap-1 text-primary hover:underline';
  return (
    <ul className="divide-y divide-border text-sm">
      {[...groups.entries()].map(([stream, fs]) => {
        const label = STREAM_LABEL[stream] ?? stream;
        // the size is known only for the table as prebuilt (a merged one is built on request)
        const size = fs.length === 1 ? prebuilt[TABLE_FILE[stream] ?? stream]?.size ?? null : null;
        return (
          <li key={stream} className="py-2">
            <div className="flex flex-wrap items-baseline gap-x-4">
              <span className="font-medium text-text-primary">{label}</span>
              {size != null && <span className="text-text-secondary">{formatBytes(size)}</span>}
              <a href={tableHref(stream)} className={`${link} ml-auto`} aria-label={`Download ${label}`}>
                <Download className="h-4 w-4" /> Download
              </a>
            </div>
            {fs.length > 1 && (
              <details className="mt-1">
                <summary className="cursor-pointer text-xs text-text-tertiary">{fs.length} files</summary>
                <ul className="mt-2 grid gap-x-6 gap-y-1 sm:grid-cols-2">
                  {fs.map((f) => (
                    <li key={f.scope} className="flex items-baseline gap-2">
                      <a href={tableHref(stream, f.scope)} className={`${link} min-w-0`} aria-label={`Download ${label} ${f.scope}`}>
                        <Download className="h-3.5 w-3.5 shrink-0" />
                        <span className="truncate font-mono">{f.scope === 'public' ? 'public programs' : f.scope}</span>
                      </a>
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </li>
        );
      })}
    </ul>
  );
}

const n = (v: number | null) => (v == null ? '—' : v.toLocaleString());
const plural = (v: number | null, one: string, many: string) => (v === 1 ? one : many);

function ReleaseBody({ detail }: { detail: ReleaseDetail }) {
  const { release: r, files, complete, pageAssets, docs, supplements } = detail;
  const s = releaseSummary(r.components, r.counts);
  const cite = releaseCitation(r, SITE_URL);
  const bundle = releaseBundle(r.bundle, r.tag);
  const published = releaseReadable(r.state);
  const retired = r.state === 'retired';
  const dr = `dr=${encodeURIComponent(r.tag)}`;
  // Browsing is what most readers come to a release to do: the same catalog
  // or field page, showing this release.
  const field = r.field ?? s.nircam?.fields[0]?.field ?? null;
  const browse = s.nirspec
    ? { href: `/nirspec?${dr}`, label: 'Browse catalog' }
    : field
      ? { href: `/nircam/${encodeURIComponent(field)}?${dr}`, label: 'Browse field' }
      : null;

  return (
    <div className="space-y-6">
      <header>
        <div className="flex flex-wrap items-center gap-3">
          <Archive className="h-7 w-7 text-primary" />
          <h1 className="text-3xl font-bold text-text-primary">{releaseLabel(r)}</h1>
          {!published && (
            <span className="rounded-full border border-warning/40 bg-warning/10 px-2.5 py-0.5 text-xs font-medium text-warning">
              Preview · not published
            </span>
          )}
          {browse && (
            <Link
              href={browse.href}
              className="ml-auto inline-flex items-center gap-2 rounded-lg bg-primary px-4 py-2 text-sm font-semibold text-white transition-opacity hover:opacity-90"
            >
              {browse.label} <ArrowRight className="h-4 w-4" />
            </Link>
          )}
        </div>
        <div className="mt-2 flex flex-wrap gap-x-4 text-sm text-text-secondary">
          {r.published_at ? (
            <span>Published {formatUpdateDate(r.published_at)}</span>
          ) : r.frozen_at ? (
            <span>Frozen {formatUpdateDate(r.frozen_at)}</span>
          ) : null}
          {r.withdrawn_at && <span>Withdrawn {formatUpdateDate(r.withdrawn_at)}</span>}
          {r.page_updated_at && <span>Text updated {formatUpdateDate(r.page_updated_at)}</span>}
          {r.doi && (
            <a href={`https://doi.org/${r.doi}`} className="font-mono hover:text-primary" target="_blank" rel="noreferrer">
              doi:{r.doi}
            </a>
          )}
        </div>
        {retired && (
          <p className="mt-3 text-sm text-warning">
            Retired{r.retired_at ? ` ${formatUpdateDate(r.retired_at)}` : ''}. Its files are no longer available for
            download.
          </p>
        )}
        {r.notes && <p className="mt-4 text-text-secondary">{r.notes}</p>}
        {r.known_issues && (
          <p className="mt-3 text-sm text-warning">
            <span className="font-semibold">Known issues:</span> {r.known_issues}
          </p>
        )}
      </header>

      {s.nirspec && (
        <SummaryStrip
          stats={[
            { value: n(s.nirspec.spectra), label: 'spectra' },
            { value: n(s.nirspec.objects), label: 'objects' },
            { value: n(s.nirspec.programs), label: plural(s.nirspec.programs, 'program', 'programs') },
            { value: formatBytes(s.nirspec.bytes), label: 'data volume' },
          ]}
        />
      )}
      {s.nircam && (
        <SummaryStrip
          stats={[
            { value: n(detail.nircam?.filters ?? null), label: plural(detail.nircam?.filters ?? null, 'filter', 'filters') },
            { value: n(detail.nircam?.tiles ?? null), label: plural(detail.nircam?.tiles ?? null, 'tile', 'tiles') },
            { value: formatArea(s.nircam.area_arcmin2), label: 'area' },
            { value: formatBytes(s.nircam.bytes), label: 'data volume' },
          ]}
        />
      )}

      {/* The viewer's proprietary programs, frozen with the release and read
          by their members only: not part of the release as published, and
          stated beside it, never as a citation of their own. */}
      {supplements.length > 0 && (
        <p className="text-sm text-text-secondary">
          <span className="text-text-tertiary">Additional proprietary data included:</span>{' '}
          {supplements.map((p, i) => (
            <span key={p.slug}>
              {i > 0 && ' · '}
              <span className="font-medium text-text-primary">{supplementLabel(p, r)}</span>{' '}
              ({p.spectra.toLocaleString()} {p.spectra === 1 ? 'spectrum' : 'spectra'})
            </span>
          ))}
        </p>
      )}

      {/* What the release is, in words and figures: after the numbers, so a
          long page does not push them (or Browse) off the screen. */}
      {r.page_md && (
        <article>
          <ReleasePageDoc tag={r.tag} markdown={r.page_md} assets={new Set(pageAssets.map((a) => a.name))} />
        </article>
      )}

      {docs.length > 0 && (
        <Section title="Documentation">
          <ul className="flex flex-wrap gap-x-6 gap-y-1 text-sm">
            {docs.map((d) => (
              <li key={d.slug}>
                <Link href={`/releases/${encodeURIComponent(r.tag)}/docs/${d.slug}`} className="text-primary hover:underline">
                  {d.title}
                </Link>
              </li>
            ))}
          </ul>
        </Section>
      )}

      <Section title="Download">
        {bundle && (
          <a
            href={`/api/dr/bundle?tag=${encodeURIComponent(r.tag)}`}
            className="mb-4 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border border-border-strong bg-surface-2 px-4 py-3 transition-colors hover:bg-card-hover"
          >
            <Download className="h-5 w-5 text-primary" />
            <span className="font-semibold text-text-primary">Release bundle</span>
            <span className="text-sm text-text-secondary">tables, documentation, citation, download script</span>
            <span className="ml-auto text-sm tabular-nums text-text-tertiary">{formatBytes(bundle.size)}</span>
          </a>
        )}
        {s.nircam && browse && (
          <p className="mb-3 text-sm">
            <Link href={browse.href} className="text-primary hover:underline">Mosaics and exposure maps</Link>
          </p>
        )}
        {!complete ? (
          <p className="text-sm text-text-secondary">Not available yet.</p>
        ) : files.length === 0 ? (
          <p className="text-sm text-text-secondary">No files for your programs.</p>
        ) : (
          <DownloadTables tag={r.tag} files={files} prebuilt={releaseTables(r.bundle, r.tag)} />
        )}
        <details className="mt-4 text-sm">
          <summary className="cursor-pointer text-text-secondary">API</summary>
          <div className="mt-2">
            <CopyBlock label="endpoint" text={`${SITE_URL}/api/v1/dr/${encodeURIComponent(r.tag)}/files`} />
          </div>
        </details>
      </Section>

      <Section title="Cite">
        <div className="space-y-3">
          <CopyBlock label="citation" text={cite.text} />
          <CopyBlock label="BibTeX" text={cite.bibtex} />
        </div>
      </Section>
    </div>
  );
}
