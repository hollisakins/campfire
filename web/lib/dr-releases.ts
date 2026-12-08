/**
 * Display helpers for the data-release pages (P6a): state labels, the
 * component summary, and the citation block. Pure; no directive, so the pages,
 * the tests and later client components share them. The reads live in
 * `lib/server/dr-releases.ts`.
 */
import {
  imagingInstrumentLabel, parseImagingComponent, sortImagingInstruments, type ImagingInstrument,
} from '@/lib/imaging-instruments';

/** The columns that name a release: its key and its scope / field / version. */
export interface ReleaseName {
  tag: string;
  scope?: 'nirspec' | 'imaging' | string | null;
  field?: string | null;
  version_label?: string | null;
}

/** The prefix of every DOI the Zenodo sandbox mints: a rehearsal DOI. It is not registered and does not resolve. */
export const REHEARSAL_DOI_PREFIX = '10.5072/';

/**
 * A release's DOIs as a page shows them. `doi` is this version's, the one
 * cited; `conceptDoi` stands for every version of its collection. A rehearsal
 * DOI (a sandbox deposit) is shown as one and never linked, cited or put in
 * structured data as a real DOI: `citable` is null for it.
 */
export function releaseDois(r: { doi?: string | null; concept_doi?: string | null; doi_rehearsal?: boolean | null }): {
  doi: string | null;
  conceptDoi: string | null;
  rehearsal: boolean;
  citable: string | null;
} {
  const doi = r.doi ?? null;
  const rehearsal = doi !== null && (r.doi_rehearsal === true || doi.startsWith(REHEARSAL_DOI_PREFIX));
  const concept = r.concept_doi ?? null;
  return {
    doi,
    conceptDoi: concept !== null && !rehearsal && !concept.startsWith(REHEARSAL_DOI_PREFIX) ? concept : null,
    rehearsal,
    citable: rehearsal ? null : doi,
  };
}

export interface ReleaseCitationInput extends ReleaseName {
  doi: string | null;
  /** True for a sandbox deposit's DOI (`dr_releases.doi_rehearsal`). */
  doi_rehearsal?: boolean | null;
  published_at: string | null;
  frozen_at: string | null;
  /** Who the release is cited as, in order (`dr_releases.authors`). */
  authors?: unknown;
}

/** The names a release is cited as, in order; empty for a release without
 * the list (one that predates it) or with a malformed one. */
export function releaseAuthors(authors: unknown): string[] {
  if (!Array.isArray(authors)) return [];
  return authors
    .map((a) => (a && typeof a === 'object' && typeof (a as { name?: unknown }).name === 'string' ? (a as { name: string }).name.trim() : ''))
    .filter((n) => n.length > 0);
}

/**
 * How a release is named to people. A release has one scope (the NIRSpec
 * catalog, or the imaging of one field, every instrument of it) and is named
 * by it and its version, never by a bare version: "COSMOS imaging release
 * v1.3" and "NIRSpec release v1.0" in headings, "COSMOS-v1.3" and "NIRSpec-v1.0" in lists. The tag is
 * the key (urls, the CLI) and is shown only for a release that
 * predates the labels. Mirrors `campfire.dr.release_label`.
 */
export function releaseLabel(r: ReleaseName, form: 'heading' | 'list' = 'heading'): string {
  if (!r.version_label) return r.tag;
  if (r.scope === 'imaging' && r.field) {
    const name = r.field.toUpperCase();
    return form === 'list' ? `${name}-${r.version_label}` : `${name} imaging release ${r.version_label}`;
  }
  if (r.scope === 'nirspec') {
    return form === 'list' ? `NIRSpec-${r.version_label}` : `NIRSpec release ${r.version_label}`;
  }
  return r.tag;
}

// The trailing product token of a CAMPFIRE filename: the version goes in
// front of it, so files of one release still sort and glob by product.
const PRODUCT_TOKEN = /_(sci|err|wht|srcmask|exp|i2d|thumb|quicklook|manifest|spec|spec_1d|zfit|lines)(\.[A-Za-z0-9.]+)$/;

/**
 * The name a release's file downloads under: its stored name with the
 * release's version in it. Storage keys carry no version (one copy per
 * content); the name is set when the download is authorized, so every file of
 * a release shares one version and a single glob loads a consistent set.
 *
 *   mosaic_nircam_f444w_cosmos_30mas_A1_sci.fits.gz -> ..._A1_v1.3_sci.fits.gz
 *   expmap_cosmos_f444w.fits                        -> expmap_cosmos_f444w_v1.3.fits
 *
 * A release without a version label keeps the stored name.
 */
export function versionedFilename(basename: string, version: string | null | undefined): string {
  if (!version) return basename;
  const v = version.replace(/[^\w.+-]/g, '_');
  if (PRODUCT_TOKEN.test(basename)) return basename.replace(PRODUCT_TOKEN, `_${v}_$1$2`);
  const dot = basename.indexOf('.');
  return dot > 0 ? `${basename.slice(0, dot)}_${v}${basename.slice(dot)}` : `${basename}_${v}`;
}

/** What a release is called in a citation, after "CAMPFIRE" (mirrors `campfire.cite.cite_name`). */
export function releaseCiteName(r: ReleaseName): string {
  if (r.version_label && r.scope === 'nirspec') return `NIRSpec release ${r.version_label}`;
  if (r.version_label && r.scope === 'imaging' && r.field) return `${r.field.toUpperCase()} imaging release ${r.version_label}`;
  return `Data Release ${r.tag}`;
}

/** The scope of a release for grouping: its column, or its components for a row that predates it. */
export function releaseScope(r: ReleaseName & { components?: unknown }): 'nirspec' | 'imaging' {
  if (r.scope === 'imaging' || r.scope === 'nirspec') return r.scope;
  const list = Array.isArray(r.components) ? r.components : [];
  return list.includes('nirspec') || list.length === 0 ? 'nirspec' : 'imaging';
}

/**
 * The states a reader sees: a published release, and a retired field release,
 * which stays on record (notes, file list, previews, manifests) after its
 * mosaics and exposure maps are deleted. Mirrors `dr_visible_tags()`.
 */
export const READABLE_RELEASE_STATES = ['published', 'retired'] as const;

export function releaseReadable(state: string | null | undefined): boolean {
  return state === 'published' || state === 'retired';
}

/** One dated erratum of a release (`dr_errata`), newest first where listed. */
export interface ReleaseErratum {
  dated: string;
  body: string;
}

/** Errata as a page lists them: well-formed entries, newest first. */
export function releaseErrata(rows: unknown): ReleaseErratum[] {
  if (!Array.isArray(rows)) return [];
  return rows
    .filter((e): e is ReleaseErratum => !!e && typeof e === 'object'
      && typeof (e as ReleaseErratum).dated === 'string' && typeof (e as ReleaseErratum).body === 'string'
      && (e as ReleaseErratum).body.trim().length > 0)
    .map((e) => ({ dated: e.dated, body: e.body }))
    .sort((a, b) => (a.dated < b.dated ? 1 : a.dated > b.dated ? -1 : 0));
}

/**
 * What a withdrawn release's page shows (`dr_release_notice`): its name,
 * dates, DOIs and authors, why it was withdrawn, what is affected, its
 * replacement (only a readable one). Nothing else: the release's row and its
 * errata stay unreadable.
 */
export interface ReleaseNotice extends ReleaseName {
  published_at: string | null;
  withdrawn_at: string | null;
  doi: string | null;
  concept_doi: string | null;
  doi_rehearsal: boolean | null;
  authors: unknown;
  withdrawn_reason: string | null;
  withdrawn_affects: string | null;
  replaced_by: string | null;
}

/** The notice as the RPC answered it, or null (not a withdrawn release). */
export function parseReleaseNotice(value: unknown): ReleaseNotice | null {
  if (!value || typeof value !== 'object') return null;
  const v = value as Record<string, unknown>;
  if (typeof v.tag !== 'string' || !v.tag) return null;
  const str = (x: unknown) => (typeof x === 'string' && x.trim() ? x : null);
  return {
    tag: v.tag,
    scope: str(v.scope),
    field: str(v.field),
    version_label: str(v.version_label),
    published_at: str(v.published_at),
    withdrawn_at: str(v.withdrawn_at),
    doi: str(v.doi),
    concept_doi: str(v.concept_doi),
    doi_rehearsal: v.doi_rehearsal === true,
    authors: v.authors ?? null,
    withdrawn_reason: str(v.withdrawn_reason),
    withdrawn_affects: str(v.withdrawn_affects),
    replaced_by: str(v.replaced_by),
  };
}

/** What the successor rule reads of a release. */
export interface SuccessorRelease extends ReleaseName {
  state: string;
  published_at: string | null;
  components?: unknown;
  replaced_by?: string | null;
}

/**
 * The release that supersedes *release*: its explicit replacement
 * (`replaced_by`) when the viewer can read it, else the next release of the
 * same collection (same scope; same field for imaging) that is readable and
 * was published later (at the same instant: the later tag). *readable* is what the viewer can read (published and
 * retired releases); null when there is none.
 */
export function releaseSuccessor<T extends SuccessorRelease>(release: SuccessorRelease, readable: T[]): T | null {
  const candidates = readable.filter((r) => r.tag !== release.tag && releaseReadable(r.state));
  if (release.replaced_by) {
    const explicit = candidates.find((r) => r.tag === release.replaced_by);
    if (explicit) return explicit;
  }
  const at = release.published_at ? Date.parse(release.published_at) : NaN;
  if (!Number.isFinite(at)) return null;
  const scope = releaseScope(release);
  const later = candidates
    .filter((r) => releaseScope(r) === scope && (scope !== 'imaging' || (r.field ?? null) === (release.field ?? null)))
    .map((r) => ({ r, t: r.published_at ? Date.parse(r.published_at) : NaN }))
    // later; two published in the same instant are ordered by their tag, as dr_retire_facts counts them
    .filter((x) => Number.isFinite(x.t) && (x.t > at || (x.t === at && x.r.tag > release.tag)))
    .sort((a, b) => a.t - b.t || (a.r.tag < b.r.tag ? -1 : a.r.tag > b.r.tag ? 1 : 0));
  return later[0]?.r ?? null;
}

/** The release lifecycle (dr_releases.state) as a label and tone (admin pages). */
export function releaseStateBadge(state: string): { label: string; tone: 'published' | 'pending' | 'withdrawn' | 'failed' } {
  switch (state) {
    case 'published':
      return { label: 'Published', tone: 'published' };
    case 'withdrawn':
      return { label: 'Withdrawn', tone: 'withdrawn' };
    case 'retired':
      return { label: 'Retired', tone: 'withdrawn' };
    case 'failed':
      return { label: 'Failed', tone: 'failed' };
    default:
      // draft / freezing / frozen / exporting / exported / copying / ready
      return { label: `${state.charAt(0).toUpperCase()}${state.slice(1)}`, tone: 'pending' };
  }
}

/** The admin's next CLI step for a release in this state (null when none). */
export function releaseNextStep(state: string, tag: string): string | null {
  switch (state) {
    case 'frozen':
    case 'exported':
      return `campfire dr archive --tag ${tag}`;
    case 'copying':
      return `campfire dr archive --tag ${tag} --status`;
    case 'ready':
      return `campfire dr publish ${tag}`;
    case 'failed':
      return `campfire dr purge ${tag}`;
    default:
      return null;
  }
}

export interface ReleaseComponent {
  /** 'imaging' is one instrument of one field (`instrument` says which). */
  kind: 'nirspec' | 'imaging' | 'photometry' | 'other';
  label: string;
  raw: string;
  instrument?: ImagingInstrument;
}

/** `dr_releases.components` (["nirspec", "<instrument>/<field>", "photometry/<field>/<catalog>"]) for display. */
export function parseReleaseComponents(components: unknown): ReleaseComponent[] {
  const list = Array.isArray(components) ? components.filter((c): c is string => typeof c === 'string') : [];
  return list.map((raw) => {
    if (raw === 'nirspec') return { kind: 'nirspec', label: 'NIRSpec', raw };
    const imaging = parseImagingComponent(raw);
    if (imaging) {
      return { kind: 'imaging', label: `${imagingInstrumentLabel(imaging.instrument)} · ${imaging.field}`, raw, instrument: imaging.instrument };
    }
    if (raw.startsWith('photometry/')) {
      const [, field, ...catalog] = raw.split('/');
      return { kind: 'photometry', label: `Photometry · ${field} · ${catalog.join('/')}`, raw };
    }
    return { kind: 'other', label: raw, raw };
  });
}

/** A count from `dr_releases.counts`, or null when the freeze did not record it. */
export function releaseCount(counts: Record<string, unknown> | null | undefined, key: string): number | null {
  const v = counts?.[key];
  return typeof v === 'number' && Number.isFinite(v) ? v : null;
}

interface ComponentFacts {
  files: number | null;
  /** `<instrument>_mosaic` members only (P6b-3 adds expmaps, renders and plots to the component's files). */
  mosaics: number | null;
  bytes: number | null;
  area_arcmin2: number | null;
}

/** counts.by_component[name] (the freeze records files and bytes per component). */
function componentFacts(counts: Record<string, unknown> | null | undefined, name: string): ComponentFacts {
  const by = counts?.by_component;
  const entry = by && typeof by === 'object' ? (by as Record<string, unknown>)[name] : undefined;
  const rec = entry && typeof entry === 'object' ? (entry as Record<string, unknown>) : {};
  const files = releaseCount(rec, 'files');
  return {
    files,
    mosaics: releaseCount(rec, 'mosaics') ?? files,
    bytes: releaseCount(rec, 'bytes'),
    area_arcmin2: releaseCount(rec, 'area_arcmin2'),
  };
}

/** The total, or null unless every field has the value: a partial sum would read as the release's total. */
function sumComplete(values: (number | null)[]): number | null {
  if (values.length === 0 || values.some((v) => v == null)) return null;
  return values.reduce<number>((a, b) => a + (b as number), 0);
}

/** One imaging instrument's part of a release: its fields, and their totals. */
export interface ReleaseImagingSummary {
  instrument: ImagingInstrument;
  label: string;
  fields: { field: string; mosaics: number | null; bytes: number | null; area_arcmin2: number | null }[];
  mosaics: number | null;
  bytes: number | null;
  area_arcmin2: number | null;
}

export interface ReleaseSummary {
  nirspec: { spectra: number | null; objects: number | null; programs: number | null; fields: number | null; bytes: number | null } | null;
  /** One entry per imaging instrument the release holds, in display order. */
  imaging: ReleaseImagingSummary[];
  photometry: { catalogs: { field: string; catalog: string }[]; rows: number | null } | null;
}

/**
 * What a release contains, per instrument, from `components` and `counts`:
 * the numbers the pages show as cards. A component the freeze did not record
 * sizes for (pre-P6a releases) shows null bytes.
 */
export function releaseSummary(components: unknown, counts: Record<string, unknown> | null | undefined): ReleaseSummary {
  const parsed = parseReleaseComponents(components);
  // A release is published and cited as its public data. Everything on the
  // row describes the programs public at the freeze: the row is read by
  // everyone, so the freeze keeps what it held over every program elsewhere,
  // for admins (dr_release_totals). `public` holds the same numbers under
  // the names the pages use; the top-level ones are the fallback for a
  // release frozen before `public`.
  const pub = counts && typeof counts.public === 'object' && counts.public !== null
    ? (counts.public as Record<string, unknown>)
    : null;
  const nirspec = parsed.some((c) => c.kind === 'nirspec')
    ? {
        spectra: pub ? releaseCount(pub, 'spectra') : releaseCount(counts, 'spectra'),
        objects: pub ? releaseCount(pub, 'objects') : releaseCount(counts, 'objects'),
        programs: pub ? releaseCount(pub, 'programs') : releaseCount(counts, 'nirspec_programs'),
        fields: releaseCount(counts, 'nirspec_fields'),
        bytes: pub ? releaseCount(pub, 'bytes') : componentFacts(counts, 'nirspec').bytes,
      }
    : null;
  const imaging: ReleaseImagingSummary[] = [];
  for (const instrument of sortImagingInstruments(parsed.flatMap((c) => (c.instrument ? [c.instrument] : [])))) {
    const fields = parsed
      .filter((c) => c.kind === 'imaging' && c.instrument === instrument)
      .map((c) => {
        const facts = componentFacts(counts, c.raw);
        return { field: c.raw.slice(instrument.length + 1), mosaics: facts.mosaics, bytes: facts.bytes, area_arcmin2: facts.area_arcmin2 };
      })
      .sort((x, y) => x.field.localeCompare(y.field));
    imaging.push({
      instrument,
      label: imagingInstrumentLabel(instrument),
      fields,
      mosaics: sumComplete(fields.map((f) => f.mosaics)),
      bytes: sumComplete(fields.map((f) => f.bytes)),
      area_arcmin2: sumComplete(fields.map((f) => f.area_arcmin2)),
    });
  }
  const catalogs = parsed
    .filter((c) => c.kind === 'photometry')
    .map((c) => {
      const [, field, ...catalog] = c.raw.split('/');
      return { field, catalog: catalog.join('/') };
    });
  const photometry = catalogs.length > 0 ? { catalogs, rows: releaseCount(counts, 'photometry') } : null;
  return { nirspec, imaging, photometry };
}

/** One instrument's part of the comparison with the field's previous release. */
export interface ReleaseChange {
  instrument: ImagingInstrument;
  label: string;
  changed: boolean;
}

/**
 * What changed since the field's previous release, per instrument
 * (`counts.changes`, keyed by component), in display order. Empty for a first
 * release and for one frozen before the comparison was recorded.
 */
export function releaseChanges(counts: Record<string, unknown> | null | undefined): ReleaseChange[] {
  const changes = counts?.changes;
  if (!changes || typeof changes !== 'object') return [];
  const out: ReleaseChange[] = [];
  for (const [component, value] of Object.entries(changes as Record<string, unknown>)) {
    const parsed = parseImagingComponent(component);
    if (!parsed || !value || typeof value !== 'object') continue;
    const changed = (value as { changed?: unknown }).changed;
    if (typeof changed !== 'boolean') continue;
    out.push({ instrument: parsed.instrument, label: imagingInstrumentLabel(parsed.instrument), changed });
  }
  const order = sortImagingInstruments(out.map((c) => c.instrument));
  return out.sort((a, b) => order.indexOf(a.instrument) - order.indexOf(b.instrument));
}

/** The reduction software of one instrument of a field release. */
export interface ReleaseProvenance {
  cfpipe_version: string | null;
  jwst_version: string | null;
  crds_context: string | null;
}

/**
 * The reduction software the freeze recorded for each instrument of a field
 * (`counts.by_component['<instrument>/<field>']`), by instrument token. An
 * instrument the freeze recorded nothing for is absent.
 */
export function releaseProvenanceByInstrument(
  counts: Record<string, unknown> | null | undefined, field: string,
): Record<string, ReleaseProvenance> {
  const by = counts?.by_component;
  const out: Record<string, ReleaseProvenance> = {};
  if (!by || typeof by !== 'object') return out;
  const str = (v: unknown) => (typeof v === 'string' && v ? v : null);
  for (const [component, value] of Object.entries(by as Record<string, unknown>)) {
    const parsed = parseImagingComponent(component);
    if (!parsed || parsed.field !== field || !value || typeof value !== 'object') continue;
    const rec = value as Record<string, unknown>;
    const p = { cfpipe_version: str(rec.cfpipe_version), jwst_version: str(rec.jwst_version), crds_context: str(rec.crds_context) };
    if (p.cfpipe_version || p.jwst_version || p.crds_context) out[parsed.instrument] = p;
  }
  return out;
}

const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];

/** Year and month of publication (else of the freeze), in UTC. */
function releaseDate(r: ReleaseCitationInput): { year: string; month: number | null } {
  const when = r.published_at ?? r.frozen_at;
  const d = when ? new Date(when) : null;
  if (!d || !Number.isFinite(d.getTime())) return { year: 'n.d.', month: null };
  return { year: String(d.getUTCFullYear()), month: d.getUTCMonth() };
}

/** BibTeX key: letters and digits only. */
function bibKey(tag: string): string {
  return `campfire_${tag.replace(/[^A-Za-z0-9]+/g, '_')}`;
}

/**
 * Plain-text and BibTeX citations for a release: its authors (the people
 * whose reductions it holds, as listed on the release), the month and year it
 * was published, its name, and its DOI once it has one (the release's url
 * until then). A release without an author list is cited by its title alone:
 * there is no collective author to name.
 */
export function releaseCitation(r: ReleaseCitationInput, siteUrl: string): { text: string; bibtex: string } {
  const { year, month } = releaseDate(r);
  const url = `${siteUrl.replace(/\/$/, '')}/releases/${encodeURIComponent(r.tag)}`;
  const doi = r.doi ?? null;
  const title = `CAMPFIRE ${releaseCiteName(r)}`;
  const authors = releaseAuthors(r.authors);
  const when = month === null ? year : `${MONTHS[month]} ${year}`;
  // a sandbox DOI is a rehearsal: it is not registered and never reads as a real one
  const rehearsal = releaseDois(r).rehearsal;
  const where = doi ? (rehearsal ? `doi:${doi} (rehearsal DOI, not registered)` : `doi:${doi}`) : url;
  const text = authors.length > 0
    ? `${authors.join(', ')} (${when}). ${title}. ${where}`
    : `${title} (${when}). ${where}`;
  const lines = [
    `@misc{${bibKey(r.tag)},`,
    authors.length > 0 ? `  author       = {${authors.join(' and ')}},` : null,
    `  title        = {{${title}}},`,
    `  year         = {${year}},`,
    month === null ? null : `  month        = ${MONTHS[month].slice(0, 3).toLowerCase()},`,
    doi ? (rehearsal ? `  note         = {rehearsal DOI ${doi}, not registered},` : `  doi          = {${doi}},`) : null,
    `  howpublished = {\\url{${url}}}`,
    `}`,
  ].filter((l): l is string => l !== null);
  return { text, bibtex: lines.join('\n') };
}

/**
 * A release's bundle as recorded on its row (`dr_releases.bundle`), or null
 * when it has none or the record does not name a key under the release's own
 * `dr/<tag>/bundle/` prefix (the only keys this is ever presigned for).
 */
export function releaseBundle(bundle: unknown, tag: string): { storageKey: string; name: string; size: number | null } | null {
  if (!bundle || typeof bundle !== 'object') return null;
  const b = bundle as { storage_key?: unknown; size_bytes?: unknown };
  const key = typeof b.storage_key === 'string' ? b.storage_key : '';
  const m = /^dr\/([^/]+)\/bundle\/[0-9a-f]{16}\/([A-Za-z0-9][A-Za-z0-9._-]{0,127})$/.exec(key);
  if (!m || m[1] !== tag) return null;
  return { storageKey: key, name: m[2], size: typeof b.size_bytes === 'number' ? b.size_bytes : null };
}

/**
 * The release's tables as prebuilt ECSV files, recorded with its bundle:
 * `{<table>: {storageKey, size}}`. Only keys under the release's own bundle
 * prefix count.
 */
export function releaseTables(bundle: unknown, tag: string): Record<string, { storageKey: string; size: number | null }> {
  const tables = bundle && typeof bundle === 'object' ? (bundle as { tables?: unknown }).tables : null;
  const out: Record<string, { storageKey: string; size: number | null }> = {};
  if (!tables || typeof tables !== 'object') return out;
  for (const [name, value] of Object.entries(tables as Record<string, unknown>)) {
    const t = (value ?? {}) as { storage_key?: unknown; size_bytes?: unknown };
    const key = typeof t.storage_key === 'string' ? t.storage_key : '';
    const m = /^dr\/([^/]+)\/bundle\/[0-9a-f]{16}\/[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/.exec(key);
    if (m && m[1] === tag) out[name] = { storageKey: key, size: typeof t.size_bytes === 'number' ? t.size_bytes : null };
  }
  return out;
}

/** Bytes as a short human string (1.2 MB). Powers of 1024, like every other
 * size on the site (the NIRCam pages, the metadata tables): one field must
 * not read 30.5 GB on its page and 33 GB on its release. */
export function formatBytes(n: number | null | undefined): string {
  if (n == null || !Number.isFinite(n)) return '—';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let v = n;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i += 1;
  }
  return `${parseFloat(v.toFixed(1))} ${units[i]}`;
}

/** Sky area as the NIRCam pages show it: deg² when it reads naturally, arcmin² for small fields. */
export function formatArea(arcmin2: number | null | undefined): string {
  if (arcmin2 == null || !Number.isFinite(arcmin2)) return '—';
  const deg2 = arcmin2 / 3600;
  return deg2 >= 0.05 ? `${deg2.toFixed(2)} deg²` : `${Math.round(arcmin2)} arcmin²`;
}

/** One release's file list entry: which content a storage key held. */
export interface ReleaseFileHash {
  tag: string;
  storage_key: string;
  content_hash: string | null;
}

/**
 * For each file of the last release in `ordered`, the version label of the
 * release in which it last changed: the earliest release from which every
 * release up to the last held the same content under that key. `ordered` is
 * the field's releases oldest first; a release is self-contained, so a file
 * absent from one release and back in a later one counts as changed there.
 */
export function changedInVersions(
  ordered: { tag: string; version_label?: string | null }[],
  rows: ReleaseFileHash[],
): Record<string, string> {
  if (ordered.length === 0) return {};
  const byTag = new Map<string, Map<string, string | null>>();
  for (const r of rows) {
    let m = byTag.get(r.tag);
    if (!m) byTag.set(r.tag, (m = new Map()));
    m.set(r.storage_key, r.content_hash);
  }
  const labelOf = (i: number) => ordered[i].version_label || ordered[i].tag;
  const last = byTag.get(ordered[ordered.length - 1].tag) ?? new Map<string, string | null>();
  const out: Record<string, string> = {};
  for (const [key, hash] of last) {
    let i = ordered.length - 1;
    while (i > 0) {
      const prev = byTag.get(ordered[i - 1].tag);
      if (!prev || !prev.has(key) || prev.get(key) !== hash || hash == null) break;
      i -= 1;
    }
    out[key] = labelOf(i);
  }
  return out;
}
