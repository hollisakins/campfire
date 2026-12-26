import type { Metadata } from 'next';
import Link from 'next/link';
import { notFound } from 'next/navigation';
import { ArrowLeft, ArrowRight, Archive, Download, LogIn } from 'lucide-react';
import { SignInLink } from '@/components/auth/SignInLink';
import { CopyBlock } from '@/components/releases/CopyBlock';
import { ReleasePageDoc } from '@/components/releases/ReleasePageDoc';
import {
  formatArea, formatBytes, releaseAuthors, releaseBundle, releaseCitation, releaseDois, releaseLabel,
  releaseTables, releaseReadable, releaseSuccessor, releaseSummary,
  type ReleaseErratum, type ReleaseName, type ReleaseNotice,
} from '@/lib/dr-releases';
import { drPagesMode } from '@/lib/dr-pages';
import {
  getReadableRelease, getReleaseNotice, listReleases, loadReleaseDetail, releaseViewer, type ReleaseDetail,
} from '@/lib/server/dr-releases';
import { releaseDataSignedOut } from '@/lib/server/release-data';
import { formatUpdateDate } from '@/lib/updates/format';
import { releasePagesViewer } from '../gate';

export const dynamic = 'force-dynamic';

const TAG_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$/;
const SITE_URL = process.env.NEXT_PUBLIC_APP_URL || 'https://campfire-jwst.org';
const LICENSE_URL = 'https://creativecommons.org/licenses/by/4.0/';

type Params = { params: Promise<{ tag: string }> };

export async function generateMetadata({ params }: Params): Promise<Metadata> {
  const tag = decodeURIComponent((await params).tag);
  const fallback = { title: `${tag} — CAMPFIRE data release` };
  // Once the pages are public, a published release is what a search engine
  // should find (the rest of the portal is not indexed).
  if (drPagesMode() !== 'public' || !TAG_RE.test(tag)) return fallback;
  const release = await getReadableRelease(await releaseViewer(null), tag).catch(() => null);
  if (!release || release.state !== 'published') return fallback;
  const url = `${SITE_URL.replace(/\/$/, '')}/releases/${encodeURIComponent(tag)}`;
  return {
    title: `CAMPFIRE ${releaseLabel(release)}`,
    description: release.notes ?? `CAMPFIRE ${releaseLabel(release)}: JWST data release.`,
    alternates: { canonical: url },
    robots: { index: true, follow: true },
  };
}

/** schema.org Dataset for a published release (search engines and dataset indexes read it).
 * The bundle is named as its download only while a release's data is served signed out. */
function datasetJsonLd(r: ReleaseDetail['release'], bundle: boolean): string {
  const url = `${SITE_URL.replace(/\/$/, '')}/releases/${encodeURIComponent(r.tag)}`;
  const dois = releaseDois(r);
  return JSON.stringify({
    '@context': 'https://schema.org',
    '@type': 'Dataset',
    name: `CAMPFIRE ${releaseLabel(r)}`,
    description: r.notes ?? `CAMPFIRE ${releaseLabel(r)}: JWST data release.`,
    url,
    // a rehearsal DOI is not registered: it is never given out as an identifier
    identifier: dois.citable ? `https://doi.org/${dois.citable}` : url,
    ...(dois.conceptDoi ? { isPartOf: `https://doi.org/${dois.conceptDoi}` } : {}),
    version: r.version_label ?? r.tag,
    datePublished: r.published_at ?? undefined,
    license: LICENSE_URL,
    isAccessibleForFree: true,
    creator: releaseAuthors(r.authors).map((name) => ({ '@type': 'Person', name })),
    distribution: bundle
      ? [{ '@type': 'DataDownload', encodingFormat: 'application/gzip', contentUrl: `${SITE_URL.replace(/\/$/, '')}/api/dr/bundle?tag=${encodeURIComponent(r.tag)}` }]
      : undefined,
  }).replace(/</g, '\\u003c');
}

export default async function ReleasePage({ params }: Params) {
  const viewer = await releasePagesViewer();
  const tag = decodeURIComponent((await params).tag);
  if (!TAG_RE.test(tag)) notFound();

  if (!viewer) {
    return (
      <Shell>
        <div className="rounded-card border border-border bg-card p-5 text-text-secondary">
          <SignInLink className="text-primary hover:underline">Sign in</SignInLink> to see this
          data release.
        </div>
      </Shell>
    );
  }

  // A withdrawn release's page is its notice (why, what is affected, its replacement), the same
  // for every viewer, and it depends on nothing else: asked first, before the release's details
  // (an admin can read the withdrawn row, and a failure loading its files must not hide the
  // notice). A failed read is an error, never a 404.
  const notice = await getReleaseNotice(viewer, tag);
  if (notice) {
    const readable = await listReleases(viewer.supabase, { publishedOnly: true }).catch(() => []);
    const replacement = releaseSuccessor({ ...notice, state: 'withdrawn' }, readable);
    return (
      <Shell>
        <WithdrawnBody notice={notice} replacement={replacement} />
      </Shell>
    );
  }
  // RLS shows an unpublished tag to admins only (they review it here before
  // publishing); everyone else gets the 404.
  const detail = await loadReleaseDetail(viewer, tag);
  if (!detail) notFound();
  // The page is public; the release's data (its browser, tables, bundle and
  // files) needs an account unless the database serves it signed out.
  const signedOut = await releaseDataSignedOut();
  return (
    <Shell>
      <ReleaseBody detail={detail} dataReadable={viewer.signedIn || signedOut} dataSignedOut={signedOut} />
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

/** The tables a release may carry, in the order they are listed (the release tables of `model/model.json`). */
const TABLES: [string, string][] = [
  ['objects', 'Objects'], ['spectra', 'Spectra'], ['line_fits', 'Line fits'], ['lines', 'Emission lines'],
  ['programs', 'Programs'], ['observations', 'Observations'], ['pointings', 'Pointings'], ['shutters', 'Shutters'],
  ['mosaics', 'Mosaics'], ['mosaic_inputs', 'Mosaic inputs'], ['wcs_lookup_tables', 'WCS lookup tables'],
  ['fields', 'Field'], ['files', 'File list'],
];

/** The release's tables, one line each, downloaded as ECSV (/api/dr/table). */
function DownloadTables({ tag, prebuilt }: { tag: string; prebuilt: ReturnType<typeof releaseTables> }) {
  const t = encodeURIComponent(tag);
  return (
    <ul className="divide-y divide-border text-sm">
      {TABLES.filter(([table]) => prebuilt[table]).map(([table, label]) => {
        const size = prebuilt[table]?.size ?? null;
        return (
          <li key={table} className="flex flex-wrap items-baseline gap-x-4 py-2">
            <span className="font-medium text-text-primary">{label}</span>
            {size != null && <span className="text-text-secondary">{formatBytes(size)}</span>}
            <a
              href={`/api/dr/table?tag=${t}&stream=${encodeURIComponent(table)}`}
              className="ml-auto inline-flex items-center gap-1 text-primary hover:underline"
              aria-label={`Download ${label}`}
            >
              <Download className="h-4 w-4" /> Download
            </a>
          </li>
        );
      })}
    </ul>
  );
}

function Errata({ errata }: { errata: ReleaseErratum[] }) {
  return (
    <Section title="Errata">
      <ul className="space-y-2 text-sm">
        {errata.map((e, i) => (
          <li key={`${e.dated}-${i}`} className="flex gap-4">
            <span className="shrink-0 tabular-nums text-text-tertiary">{formatUpdateDate(e.dated)}</span>
            <span className="whitespace-pre-line text-text-primary">{e.body}</span>
          </li>
        ))}
      </ul>
    </Section>
  );
}

function ReleaseLink({ release }: { release: ReleaseName }) {
  return (
    <Link href={`/releases/${encodeURIComponent(release.tag)}`} className="text-primary hover:underline">
      {releaseLabel(release)}
    </Link>
  );
}

function Doi({ release }: { release: Parameters<typeof releaseDois>[0] }) {
  const dois = releaseDois(release);
  return (
    <>
      {dois.citable && (
        <a href={`https://doi.org/${dois.citable}`} className="font-mono hover:text-primary" target="_blank" rel="noreferrer">
          doi:{dois.citable}
        </a>
      )}
      {dois.rehearsal && <span className="font-mono text-warning">doi:{dois.doi} (rehearsal)</span>}
      {dois.conceptDoi && (
        <a href={`https://doi.org/${dois.conceptDoi}`} className="hover:text-primary" target="_blank" rel="noreferrer">
          All versions
        </a>
      )}
    </>
  );
}

function Cite({ text, bibtex }: { text: string; bibtex: string }) {
  return (
    <Section
      title="Cite"
      aside={
        <a href={LICENSE_URL} className="text-xs text-text-secondary hover:text-primary" target="_blank" rel="license noreferrer">
          CC BY 4.0
        </a>
      }
    >
      <div className="space-y-3">
        <CopyBlock label="citation" text={text} />
        <CopyBlock label="BibTeX" text={bibtex} />
      </div>
    </Section>
  );
}

/** A withdrawn release: why, what is affected, its replacement and how it is cited. Nothing else. */
function WithdrawnBody({ notice: r, replacement }: { notice: ReleaseNotice; replacement: ReleaseName | null }) {
  const cite = releaseCitation({ ...r, frozen_at: null }, SITE_URL);
  return (
    <div className="space-y-6">
      <header>
        <div className="flex flex-wrap items-center gap-3">
          <Archive className="h-7 w-7 text-text-tertiary" />
          <h1 className="text-3xl font-bold text-text-primary">{releaseLabel(r)}</h1>
        </div>
        <div className="mt-2 flex flex-wrap gap-x-4 text-sm text-text-secondary">
          {r.withdrawn_at && <span className="font-medium text-warning">Withdrawn {formatUpdateDate(r.withdrawn_at)}</span>}
          {r.published_at && <span>Published {formatUpdateDate(r.published_at)}</span>}
          <Doi release={r} />
        </div>
      </header>
      <section className="rounded-card border border-warning/40 bg-warning/5 p-5">
        <dl className="space-y-3 text-sm">
          {r.withdrawn_reason && (
            <div>
              <dt className="text-xs font-semibold uppercase tracking-wide text-text-tertiary">Reason</dt>
              <dd className="mt-1 whitespace-pre-line text-text-primary">{r.withdrawn_reason}</dd>
            </div>
          )}
          {r.withdrawn_affects && (
            <div>
              <dt className="text-xs font-semibold uppercase tracking-wide text-text-tertiary">Affected</dt>
              <dd className="mt-1 whitespace-pre-line text-text-primary">{r.withdrawn_affects}</dd>
            </div>
          )}
          {replacement && (
            <div>
              <dt className="text-xs font-semibold uppercase tracking-wide text-text-tertiary">Replaced by</dt>
              <dd className="mt-1"><ReleaseLink release={replacement} /></dd>
            </div>
          )}
        </dl>
      </section>
      <Cite text={cite.text} bibtex={cite.bibtex} />
    </div>
  );
}

const n = (v: number | null) => (v == null ? '—' : v.toLocaleString());
const plural = (v: number | null, one: string, many: string) => (v === 1 ? one : many);

function ReleaseBody({ detail, dataReadable, dataSignedOut }: {
  detail: ReleaseDetail;
  /** The viewer reads the release's data (an account, or the data is served signed out). */
  dataReadable: boolean;
  /** The release's data is served signed out (what a search engine may be pointed at). */
  dataSignedOut: boolean;
}) {
  const { release: r, files, complete, pageAssets, docs, errata, successor } = detail;
  const s = releaseSummary(r.components, r.counts);
  // An imaging release is one field's, every instrument of it: its numbers are
  // the field's, summed over the instruments (the area is the widest one's).
  const imaging = s.imaging.length > 0
    ? {
        bytes: s.imaging.every((im) => im.bytes != null) ? s.imaging.reduce((sum, im) => sum + (im.bytes ?? 0), 0) : null,
        area_arcmin2: s.imaging.reduce<number | null>((max, im) => (im.area_arcmin2 != null && (max == null || im.area_arcmin2 > max) ? im.area_arcmin2 : max), null),
      }
    : null;
  const cite = releaseCitation(r, SITE_URL);
  const bundle = releaseBundle(r.bundle, r.tag);
  const published = releaseReadable(r.state);
  const retired = r.state === 'retired';
  // Browsing is what most readers come to a release to do: the release's
  // own browser (the catalog, or the field's mosaics), for everyone who
  // reads the release's data (a signed-out visitor is asked to sign in).
  const browseHref = `/releases/${encodeURIComponent(r.tag)}/browse`;
  // Every data file of the release, fetched with the client (the files need
  // an account; the client reads the bundle first). A retired release has no
  // files left to fetch.
  const fetchAll = bundle && published && !retired
    ? `pip install campfire-jwst\ncampfire login\ncampfire pull ${imaging ? 'im' : 'spec'} --dr ${r.tag} --all`
    : null;
  const browse = !published
    ? null
    : s.nirspec
      // a spectroscopy release is browsed from its own schema: none, no browser
      ? (detail.browsable ? { href: browseHref, label: 'Browse catalog' } : null)
      : imaging
        ? { href: browseHref, label: 'Browse mosaics' }
        : null;

  return (
    <div className="space-y-6">
      {r.state === 'published' && (
        <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: datasetJsonLd(r, !!bundle && dataSignedOut) }} />
      )}
      <header>
        <div className="flex flex-wrap items-center gap-3">
          <Archive className="h-7 w-7 text-primary" />
          <h1 className="text-3xl font-bold text-text-primary">{releaseLabel(r)}</h1>
          {!published && (
            <span className="rounded-full border border-warning/40 bg-warning/10 px-2.5 py-0.5 text-xs font-medium text-warning">
              Preview · not published
            </span>
          )}
          {browse && dataReadable && (
            <Link
              href={browse.href}
              className="ml-auto inline-flex items-center gap-2 rounded-lg bg-primary px-4 py-2 text-sm font-semibold text-white transition-opacity hover:opacity-90"
            >
              {browse.label} <ArrowRight className="h-4 w-4" />
            </Link>
          )}
          {browse && !dataReadable && (
            <SignInLink className="ml-auto inline-flex items-center gap-2 rounded-lg bg-primary px-4 py-2 text-sm font-semibold text-white transition-opacity hover:opacity-90">
              <LogIn className="h-4 w-4" /> Sign in to browse
            </SignInLink>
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
          <Doi release={r} />
        </div>
        {retired && (
          <p className="mt-3 text-sm text-warning">
            Retired{r.retired_at ? ` ${formatUpdateDate(r.retired_at)}` : ''}. Data is no longer available for download.
          </p>
        )}
        {successor && (
          <p className="mt-3 text-sm text-text-secondary">
            Superseded by <ReleaseLink release={successor} />
          </p>
        )}
      </header>

      {errata.length > 0 && <Errata errata={errata} />}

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
      {imaging && (
        <SummaryStrip
          stats={[
            { value: n(detail.imaging?.filters ?? null), label: plural(detail.imaging?.filters ?? null, 'filter', 'filters') },
            { value: n(detail.imaging?.tiles ?? null), label: plural(detail.imaging?.tiles ?? null, 'tile', 'tiles') },
            { value: formatArea(imaging.area_arcmin2), label: 'area' },
            { value: formatBytes(imaging.bytes), label: 'data volume' },
          ]}
        />
      )}

      {/* What the release is, in words and figures, then its documents: before
          the downloads and the citation. */}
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
        {!dataReadable ? (
          <p className="text-sm text-text-secondary">
            <SignInLink className="text-primary hover:underline">Sign in</SignInLink> to download this release.
          </p>
        ) : (
          <>
            {bundle && (
              <a
                href={`/api/dr/bundle?tag=${encodeURIComponent(r.tag)}`}
                className="mb-4 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border border-border-strong bg-surface-2 px-4 py-3 transition-colors hover:bg-card-hover"
              >
                <Download className="h-5 w-5 text-primary" />
                <span className="font-semibold text-text-primary">Release bundle</span>
                <span className="text-sm text-text-secondary">tables, documentation, citation</span>
                <span className="ml-auto text-sm tabular-nums text-text-tertiary">{formatBytes(bundle.size)}</span>
              </a>
            )}
            {!complete ? (
              <p className="text-sm text-text-secondary">Not available yet.</p>
            ) : files.length === 0 ? (
              <p className="text-sm text-text-secondary">No files.</p>
            ) : (
              <>
                <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-text-tertiary">Metadata tables</h3>
                <DownloadTables tag={r.tag} prebuilt={releaseTables(r.bundle, r.tag)} />
              </>
            )}
            {(fetchAll || browse) && (
              <div className="mt-5">
                <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-text-tertiary">
                  {imaging ? 'Images' : 'Spectra'}
                </h3>
                {fetchAll && <CopyBlock label="download commands" text={fetchAll} />}
                {browse && (
                  <Link href={browse.href} className="mt-3 inline-flex items-center gap-1 text-sm text-primary hover:underline">
                    {fetchAll ? 'Or browse on the web' : browse.label} <ArrowRight className="h-4 w-4" />
                  </Link>
                )}
              </div>
            )}
            <details className="mt-4 text-sm">
              <summary className="cursor-pointer text-text-secondary">API</summary>
              <div className="mt-2">
                <CopyBlock label="endpoint" text={`${SITE_URL}/api/v1/dr/${encodeURIComponent(r.tag)}/files`} />
              </div>
            </details>
          </>
        )}
      </Section>

      <Cite text={cite.text} bibtex={cite.bibtex} />

    </div>
  );
}
