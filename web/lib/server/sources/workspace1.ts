import 'server-only';

import { distanceReferenceOf, normalizeFilters, selectionNodes } from '@/lib/catalog-query/legacy';
import { treeOf, type TreeNode } from '@/lib/catalog-query/tree';
import { deriveSibling } from '@/lib/layout';
import type { PaginatedSpectraResult } from '@/lib/actions/spectra';
import { measurementSort } from '@/lib/actions/spectra-types';
import { cdnFrontBase } from '@/lib/server/cdn-front';
import { archivedMember, canonicalOrNull, releaseFrontUrls, type ReleaseMember } from '@/lib/server/dr-files';
import type { SpectrumSidecarUrls } from '@/lib/spectrum-sidecars';
import type { ObjectHeader, ObjectMemberTarget, ObjectPhotometry, PhotometryBand, Spectrum, SpectrumTarget } from '@/lib/types';
import {
  MAX_PAGE_SIZE, bestLines, containsPattern, filterOptionsOf, listError, measurementColumns, measurementsWanted, num, rowsIn,
  separationDeg, str, strings,
  type CatalogAdapter, type ListArgs, type ObjectPayload, type SidecarKind,
} from './adapter';
import { QueryRejection, type Row, type SchemaReader } from './reader';
import { lineFitsOf, nearest } from './spectroscopy1';

/**
 * The adapter for a release's snapshot (data model `workspace/1`): the live
 * catalog's tables as they were at the freeze, every program included, read
 * as the signed-in viewer. The snapshot's row rules decide which targets and
 * spectra come back, so an object's counts, programs and gratings are
 * recomputed here from the member rows the viewer can read, as the live
 * object page does (the stored aggregates cover every program). Files are
 * the release's archived copies, named by the snapshot's manifest.
 */

const OBJECT_SORT = new Set(['object_name', 'field', 'ra', 'dec', 'redshift', 'redshift_quality', 'max_snr', 'max_exposure_time', 'photo_z']);
const SPECTRUM_SORT = new Set(['spectrum_name', 'target_name', 'program_slug', 'observation', 'signal_to_noise', 'exposure_time', 'grating', 'redshift_auto']);

const SIBLINGS: [SidecarKind, string][] = [
  ['spectrum', 'spectrum_json'], ['spectrum_1d', 'spectrum_1d_json'], ['zfit', 'zfit'], ['lines', 'nirspec_lines_json'],
];

function spectrumOf(s: Row): Spectrum {
  return {
    spectrum_key_tmp: Number(s.spectrum_id),
    spectrum_name: str(s.spectrum_name) ?? '',
    target_name: str(s.target_name) ?? '',
    grating: str(s.grating) ?? '',
    filter: str(s.filter),
    fits_path: str(s.fits_path) ?? '',
    cfpipe_version: str(s.cfpipe_version),
    science_hash: str(s.science_hash),
    signal_to_noise: num(s.signal_to_noise),
    exposure_time: num(s.exposure_time),
    created_at: str(s.created_at) ?? '',
    redshift_auto: num(s.redshift_auto),
    chi2_min: num(s.chi2_min),
    confidence: num(s.confidence),
    dq_flags: Number(s.dq_flags ?? 0),
    thumbnail_svg_fnu: str(s.thumbnail_svg_fnu),
    thumbnail_svg_flambda: str(s.thumbnail_svg_flambda),
  };
}

function max(values: (number | null)[]): number | null {
  const v = values.filter((x): x is number => x !== null);
  return v.length ? Math.max(...v) : null;
}

/** What the viewer can read of an object's members. */
function scoped(targets: Row[], spectra: Row[]) {
  return {
    n_targets: targets.length,
    n_spectra: spectra.length,
    programs: [...new Set(targets.map((t) => String(t.program_slug)))].sort(),
    gratings: [...new Set(spectra.map((s) => String(s.grating)))].sort(),
    max_snr: max(spectra.map((s) => num(s.signal_to_noise))),
    max_exposure_time: max(spectra.map((s) => num(s.exposure_time))),
  };
}

function and(...nodes: (TreeNode | null)[]): TreeNode | null {
  const kept = nodes.filter((n): n is TreeNode => n !== null);
  return kept.length === 0 ? null : kept.length === 1 ? kept[0] : { and: kept };
}

export function workspace1(reader: SchemaReader): CatalogAdapter {
  /** The readable targets and spectra of some objects, by the object's key. */
  async function membersOf(objectIds: number[]): Promise<Map<number, { targets: Row[]; spectra: Row[] }>> {
    const out = new Map<number, { targets: Row[]; spectra: Row[] }>(objectIds.map((id) => [id, { targets: [], spectra: [] }]));
    if (objectIds.length === 0) return out;
    const targets = await rowsIn(reader, 'targets', 'object_id', objectIds);
    const spectra = await rowsIn(reader, 'spectra', 'target_name', targets.map((t) => String(t.target_name)));
    const objectOfTarget = new Map(targets.map((t) => [String(t.target_name), Number(t.object_id)]));
    for (const t of targets) out.get(Number(t.object_id))?.targets.push(t);
    for (const s of spectra) out.get(objectOfTarget.get(String(s.target_name)) ?? -1)?.spectra.push(s);
    return out;
  }

  /** The table, tree and sort a list request reads, or the sentence that refuses it. */
  function plan(args: Pick<ListArgs, 'filters' | 'viewMode' | 'sortColumn'>):
    { tree: TreeNode | null; sort: string; filters: ReturnType<typeof normalizeFilters>; root: 'objects' | 'spectra' } | { error: string } {
    const root: 'objects' | 'spectra' = args.viewMode === 'spectra' ? 'spectra' : 'objects';
    const filters = normalizeFilters(args.filters, root);
    const objectsView = root === 'objects';
    const search = filters.search.trim();
    if (search && filters.search_scope !== 'target_name') return { error: 'A snapshot has no comments to search.' };
    // the tree the live catalog selects with (see `selectionNodes`)
    let tree = treeOf(selectionNodes(filters, root)) as TreeNode | null;
    if (search) {
      const v = containsPattern(search);
      tree = and(tree, objectsView
        ? { or: [{ col: 'object_name', op: 'ilike', v }, { exists: 'targets', where: [{ col: 'target_name', op: 'ilike', v }] }] }
        : { or: [{ col: 'spectrum_name', op: 'ilike', v }, { col: 'target_name', op: 'ilike', v }] });
    }
    const sortable = objectsView ? OBJECT_SORT : SPECTRUM_SORT;
    // a measurement column sorts by the row's related lines or photometry (those the viewer can read)
    const wanted = measurementSort(args.sortColumn)
      ?? (args.sortColumn === 'line_snr' && filters.line ? { kind: 'line_snr' as const, key: filters.line }
        : (args.sortColumn === 'band_mag' || args.sortColumn === 'band_snr') && filters.band ? { kind: args.sortColumn, key: filters.band } : null);
    let sort: string = sortable.has(args.sortColumn) ? args.sortColumn : objectsView ? 'object_name' : 'spectrum_name';
    if (wanted && /^[A-Za-z0-9_.+-]{1,60}$/.test(wanted.key)) {
      if (wanted.kind === 'line_snr') sort = `max:lines.snr:line=${wanted.key}`;
      else if (wanted.kind === 'band_mag') sort = `min:photometry.mag:band=${wanted.key}`;
      else sort = `max:photometry.snr:band=${wanted.key}`;
    }
    return { tree, sort, filters, root };
  }

  async function list(args: ListArgs): Promise<PaginatedSpectraResult> {
    const { page, sortDirection, includeCount } = args;
    const pageSize = Math.min(Math.max(1, args.pageSize), MAX_PAGE_SIZE);
    const planned = plan(args);
    if ('error' in planned) return listError(args, planned.error);
    const { tree, sort, filters, root } = planned;
    const objectsView = root === 'objects';
    let rows: Row[];
    let total: number | null;
    try {
      ({ rows, total } = await reader.query(objectsView ? 'objects' : 'spectra', {
        tree, sort, direction: sortDirection, limit: pageSize, offset: (Math.max(1, page) - 1) * pageSize, count: includeCount,
      }));
    } catch (err) {
      if (err instanceof QueryRejection) return listError(args, err.message);
      throw err;
    }

    const reference = distanceReferenceOf(filters, root);
    let spectra: SpectrumTarget[];
    if (objectsView) {
      const members = await membersOf(rows.map((o) => Number(o.object_id)));
      spectra = rows.map((o) => {
        const m = members.get(Number(o.object_id)) ?? { targets: [], spectra: [] };
        const agg = scoped(m.targets, m.spectra);
        return {
          target_key_tmp: Number(o.object_id),
          target_name: str(o.object_name) ?? '',
          field: str(o.field) ?? '',
          ra: Number(o.ra),
          dec: Number(o.dec),
          redshift: num(o.redshift),
          redshift_quality: Number(o.redshift_quality ?? 0),
          redshift_inspected: num(o.redshift_inspected),
          redshift_auto: num(o.redshift_auto),
          distance: reference ? separationDeg(reference.ra, reference.dec, Number(o.ra), Number(o.dec)) : null,
          max_snr: agg.max_snr ?? undefined,
          max_exposure_time: agg.max_exposure_time ?? undefined,
          created_at: str(o.created_at) ?? '',
          updated_at: str(o.updated_at) ?? '',
          spectra: [],
          n_targets: agg.n_targets,
          n_spectra: agg.n_spectra,
          programs: agg.programs,
          gratings: agg.gratings,
          num_gratings: agg.gratings.length,
          photo_z: num(o.photo_z),
          has_photometry: o.has_photometry === true,
          member_targets: m.targets.map((t) => ({
            target_name: String(t.target_name), program_slug: String(t.program_slug),
            observation: String(t.observation),
          })),
          lists: [],
          last_inspected_at: str(o.last_inspected_at),
          last_inspected_by: str(o.last_inspected_by),
          needs_review: false,
          program_slug: agg.programs[0] ?? '',
          observation: '',
        };
      });
    } else {
      const targets = await rowsIn(reader, 'targets', 'target_name', rows.map((s) => String(s.target_name)));
      const [objects, programs] = await Promise.all([
        rowsIn(reader, 'objects', 'object_id', targets.map((t) => Number(t.object_id)).filter(Number.isFinite)),
        reader.all('programs', null),
      ]);
      const targetByName = new Map(targets.map((t) => [String(t.target_name), t]));
      const objectById = new Map(objects.map((o) => [Number(o.object_id), o]));
      const programName = new Map(programs.map((p) => [String(p.program_slug), str(p.program_name)]));
      spectra = rows.map((s) => {
        const t = targetByName.get(String(s.target_name));
        const o = t ? objectById.get(Number(t.object_id)) : undefined;
        const slug = str(s.program_slug) ?? '';
        return {
          target_key_tmp: Number(s.spectrum_id),
          target_name: str(s.target_name) ?? '',
          parent_object_name: str(o?.object_name) ?? undefined,
          program_slug: slug,
          program_name: programName.get(slug) ?? undefined,
          field: str(t?.field) ?? '',
          observation: str(s.observation) ?? '',
          ra: Number(t?.ra),
          dec: Number(t?.dec),
          redshift: num(o?.redshift),
          redshift_auto: num(s.redshift_auto),
          redshift_inspected: num(o?.redshift_inspected),
          redshift_quality: Number(o?.redshift_quality ?? 0),
          last_inspected_at: str(o?.last_inspected_at),
          last_inspected_by: str(o?.last_inspected_by),
          created_at: str(s.created_at) ?? '',
          updated_at: str(s.updated_at) ?? '',
          distance: reference && t ? separationDeg(reference.ra, reference.dec, Number(t.ra), Number(t.dec)) : null,
          spectra: [spectrumOf(s)],
          max_snr: num(s.signal_to_noise) ?? undefined,
          max_exposure_time: num(s.exposure_time) ?? undefined,
          num_gratings: 1,
        };
      });
    }

    // the Line S/N and Mag columns, from the lines and photometry the viewer can read
    const wanted = measurementsWanted(filters);
    if (wanted.lines.length || wanted.bands.length) {
      const key = (l: Row) => (objectsView ? Number(l.object_id) : Number(l.spectrum_id));
      const rowKeys = rows.map((r) => Number(objectsView ? r.object_id : r.spectrum_id));
      const targets = objectsView ? [] : await rowsIn(reader, 'targets', 'target_name', rows.map((s) => String(s.target_name)));
      const objectOfTarget = new Map(targets.map((t) => [String(t.target_name), Number(t.object_id)]));
      const objectIds = objectsView ? rowKeys : rows.map((s) => objectOfTarget.get(String(s.target_name)) ?? -1);
      const [lineRows, matches] = await Promise.all([
        wanted.lines.length
          ? rowsIn(reader, 'lines', objectsView ? 'object_id' : 'spectrum_id', rowKeys, [{ col: 'line', op: 'in', v: wanted.lines }])
          : Promise.resolve([] as Row[]),
        wanted.bands.length ? rowsIn(reader, 'catalog_matches', 'object_id', objectIds.filter((id) => id >= 0)) : Promise.resolve([] as Row[]),
      ]);
      const linesByRow = new Map<number, Row[]>();
      for (const l of lineRows) linesByRow.set(key(l), [...(linesByRow.get(key(l)) ?? []), l]);
      // the most recent match of each object, then its bands
      const matchOfObject = new Map<number, number>();
      for (const m of [...matches].sort((a, b) => Number(a.match_id) - Number(b.match_id))) matchOfObject.set(Number(m.object_id), Number(m.match_id));
      const bandRows = matchOfObject.size
        ? await rowsIn(reader, 'photometry', 'match_id', [...matchOfObject.values()], [{ col: 'band', op: 'in', v: wanted.bands }])
        : [];
      const bandsByMatch = new Map<number, Map<string, { mag: number | null; snr: number | null }>>();
      for (const b of bandRows) {
        const m = bandsByMatch.get(Number(b.match_id)) ?? new Map();
        m.set(String(b.band), { mag: num(b.mag), snr: num(b.snr) });
        bandsByMatch.set(Number(b.match_id), m);
      }
      spectra = spectra.map((row, i) => ({
        ...row,
        ...measurementColumns(filters, bestLines(linesByRow.get(rowKeys[i]) ?? []), bandsByMatch.get(matchOfObject.get(objectIds[i]) ?? -1) ?? new Map()),
      }));
    }

    const known = total !== null;
    return {
      spectra,
      total: known ? total! : -1,
      page,
      pageSize,
      totalPages: known ? Math.ceil(total! / pageSize) : -1,
      isComplete: known && total! <= pageSize,
      isAuthenticated: true,
    };
  }

  /** The archived copies of some live keys the viewer may read, by input key. */
  async function archived(keys: string[]): Promise<Map<string, ReleaseMember | null>> {
    const canonicalOf = new Map(keys.map((k) => [k, canonicalOrNull(k)]));
    const canonical = [...new Set([...canonicalOf.values()].filter((k): k is string => k !== null))];
    const rows = canonical.length ? await rowsIn(reader, 'manifest', 'storage_key', canonical) : [];
    const members = new Map<string, ReleaseMember>();
    for (const row of rows) {
      const m = archivedMember(row as Parameters<typeof archivedMember>[0]);
      if (m) members.set(m.storageKey, m);
    }
    return new Map(keys.map((k) => [k, members.get(canonicalOf.get(k) ?? '') ?? null]));
  }

  function siblingKeys(fitsPath: string): Map<SidecarKind, string> {
    const out = new Map<SidecarKind, string>();
    for (const [kind, product] of SIBLINGS) {
      try {
        out.set(kind, deriveSibling(fitsPath, product as Parameters<typeof deriveSibling>[1]));
      } catch {
        /* the layout does not know this path: no sidecars */
      }
    }
    return out;
  }

  async function sidecarsOf(fitsPaths: string[]): Promise<{ urls: Map<string, SpectrumSidecarUrls>; fits: Map<string, ReleaseMember | null> }> {
    const front = cdnFrontBase() !== null;
    const keysByPath = new Map(fitsPaths.map((p) => [p, siblingKeys(p)]));
    const all = [...fitsPaths, ...[...keysByPath.values()].flatMap((m) => [...m.values()])];
    const members = await archived(all);
    const frontUrls = await releaseFrontUrls(members);
    const urls = new Map<string, SpectrumSidecarUrls>();
    for (const [path, keys] of keysByPath) {
      const has = (kind: SidecarKind) => members.get(keys.get(kind) ?? '') != null;
      const url = (kind: SidecarKind) => (has(kind) ? frontUrls.get(keys.get(kind) ?? '') ?? null : null);
      urls.set(path, {
        front,
        spectrum: url('spectrum'), spectrum_1d: url('spectrum_1d'), zfit: url('zfit'), lines: url('lines'),
        has_spectrum: has('spectrum'), has_1d: has('spectrum_1d'), has_zfit: has('zfit'), has_lines: has('lines'),
      });
    }
    return { urls, fits: new Map(fitsPaths.map((p) => [p, members.get(p) ?? null])) };
  }

  async function object(name: string): Promise<ObjectPayload | null> {
    const { rows } = await reader.query('objects', { tree: { col: 'object_name', op: 'eq', v: name }, limit: 1 });
    const o = rows[0];
    if (!o) return null;
    const id = Number(o.object_id);
    const [members, programs, matches] = await Promise.all([
      membersOf([id]),
      reader.all('programs', null),
      o.has_photometry === true
        ? reader.query('catalog_matches', { tree: { col: 'object_id', op: 'eq', v: id }, sort: 'match_id', direction: 'desc', limit: 1 })
        : Promise.resolve({ rows: [] as Row[], total: null }),
    ]);
    const { targets, spectra } = members.get(id) ?? { targets: [], spectra: [] };
    // the object row is readable when any member program is; without a readable member there is nothing to show
    if (targets.length === 0) return null;
    const programName = new Map(programs.map((p) => [String(p.program_slug), str(p.program_name)]));
    const memberTargets: ObjectMemberTarget[] = targets.map((t) => ({
      target_key_tmp: Number(t.target_id),
      target_name: String(t.target_name),
      program_slug: String(t.program_slug),
      program_name: programName.get(String(t.program_slug)) ?? String(t.program_slug),
      observation: str(t.observation) ?? '',
      ra: Number(t.ra),
      dec: Number(t.dec),
      max_snr: num(t.max_snr),
      max_exposure_time: num(t.max_exposure_time),
      spectra: spectra.filter((s) => s.target_name === t.target_name).map(spectrumOf),
    })).sort((a, b) => (b.max_snr || 0) - (a.max_snr || 0));

    const header: ObjectHeader = {
      object_key_tmp: id,
      object_name: str(o.object_name) ?? name,
      field: str(o.field) ?? '',
      ra: Number(o.ra),
      dec: Number(o.dec),
      ...scoped(targets, spectra),
      redshift: num(o.redshift),
      redshift_quality: Number(o.redshift_quality ?? 0),
      redshift_inspected: num(o.redshift_inspected),
      redshift_auto: num(o.redshift_auto),
      inspected_used_auto: o.inspected_used_auto === true,
      last_inspected_at: str(o.last_inspected_at),
      last_inspected_by: str(o.last_inspected_by),
      last_data_change_at: null,
      needs_review: false,
      version: Number(o.version ?? 1),
      is_active: true,
      photo_z: num(o.photo_z),
      photo_z_err_lo: num(o.photo_z_err_lo),
      photo_z_err_hi: num(o.photo_z_err_hi),
      has_photometry: o.has_photometry === true,
      created_at: str(o.created_at) ?? '',
      member_targets: memberTargets,
    };

    const paths = spectra.map((s) => String(s.fits_path));
    const [{ urls, fits }, photometry] = await Promise.all([sidecarsOf(paths), photometryOf(matches.rows[0])]);
    const sidecars: Record<string, SpectrumSidecarUrls> = {};
    for (const [path, u] of urls) sidecars[path] = u;
    return {
      object: header,
      photometry,
      sidecars,
      plottable: paths.filter((p) => urls.get(p)?.has_spectrum || urls.get(p)?.has_1d),
      downloadable: paths.filter((p) => fits.get(p) != null),
      downloads: {},
    };
  }

  async function photometryOf(match: Row | undefined): Promise<ObjectPhotometry | null> {
    if (!match) return null;
    const rows = await reader.all('photometry', { col: 'match_id', op: 'eq', v: Number(match.match_id) });
    const bands: Record<string, PhotometryBand> = {};
    for (const b of rows) {
      const entry: PhotometryBand = { flux: Number(b.flux), flux_err: Number(b.flux_err) };
      if (b.wav != null) {
        entry.wav = Number(b.wav);
        if (b.wav_min != null) entry.wav_min = Number(b.wav_min);
        if (b.wav_max != null) entry.wav_max = Number(b.wav_max);
      }
      bands[String(b.band)] = entry;
    }
    return {
      catalog_name: str(match.catalog_name) ?? '',
      catalog_id: str(match.catalog_id) ?? '',
      match_distance_arcsec: Number(match.match_distance_arcsec ?? 0),
      photometry: { flux_unit: 'uJy', bands },
      photo_z: num(match.photo_z),
      photo_z_err_lo: num(match.photo_z_err_lo),
      photo_z_err_hi: num(match.photo_z_err_hi),
      has_pz: match.has_pz === true,
    };
  }

  /** Only a spectrum the viewer can read has files here (the row rules decide). */
  async function readable(fitsPath: string): Promise<boolean> {
    const name = fitsPath.slice(fitsPath.lastIndexOf('/') + 1).replace(/_spec\.fits$/, '');
    const { rows } = await reader.query('spectra', { tree: { col: 'spectrum_name', op: 'eq', v: name }, limit: 5 });
    return rows.some((s) => s.fits_path === fitsPath);
  }

  return {
    list,
    object,
    async filterOptions() {
      return filterOptionsOf(await reader.summary());
    },
    async sidecars(fitsPath) {
      if (!(await readable(fitsPath))) return null;
      return (await sidecarsOf([fitsPath])).urls.get(fitsPath) ?? null;
    },
    async sidecarKey(fitsPath, kind) {
      if (!(await readable(fitsPath))) return null;
      const keys = siblingKeys(fitsPath);
      const wanted = kind === 'spectrum_1d' ? [keys.get('spectrum_1d'), keys.get('spectrum')] : [keys.get(kind)];
      const members = await archived(wanted.filter((k): k is string => !!k));
      for (const k of wanted) {
        const m = k ? members.get(k) : null;
        if (m) return m.archiveKey;
      }
      return null;
    },
    async fits(fitsPath) {
      if (!(await readable(fitsPath))) return null;
      const m = (await archived([fitsPath])).get(fitsPath);
      return m ? { key: m.archiveKey } : null;
    },
    async lines(spectrumIds) {
      if (spectrumIds.length === 0) return { fits: [] };
      const [fits, lines, spectra] = await Promise.all([
        rowsIn(reader, 'line_fits', 'spectrum_id', spectrumIds),
        rowsIn(reader, 'lines', 'spectrum_id', spectrumIds),
        rowsIn(reader, 'spectra', 'spectrum_id', spectrumIds),
      ]);
      // line_fits carries no target column: a fit's target is its spectrum's
      const targetOf = new Map(spectra.map((s) => [Number(s.spectrum_id), s.target_name]));
      return { fits: lineFitsOf(fits.map((f) => ({ ...f, target_name: targetOf.get(Number(f.spectrum_id)) ?? null })), lines, 'target_name') };
    },
    async listFits(args, limit) {
      const planned = plan(args);
      if ('error' in planned) return { error: planned.error };
      let spectra: Row[];
      try {
        if (planned.root === 'spectra') {
          spectra = (await reader.query('spectra', { tree: planned.tree, sort: planned.sort, direction: args.sortDirection, limit: Math.min(limit + 1, 1000) })).rows;
        } else {
          const objects = (await reader.query('objects', { tree: planned.tree, sort: planned.sort, direction: args.sortDirection, limit: Math.min(limit + 1, 1000) })).rows;
          spectra = [...(await membersOf(objects.map((o) => Number(o.object_id)))).values()].flatMap((m) => m.spectra);
        }
      } catch (err) {
        if (err instanceof QueryRejection) return { error: err.message };
        throw err;
      }
      if (spectra.length > limit) return { files: [], total: spectra.length };
      const paths = spectra.map((s) => String(s.fits_path));
      const members = await archived(paths);
      const files = paths.flatMap((p) => {
        const m = members.get(p);
        return m ? [{ path: p, key: m.archiveKey }] : [];
      });
      return { files, total: spectra.length };
    },
    // The snapshot holds no P(z): its pages read the live file, as they draw the live overlay.
    async pz() {
      return null;
    },
    async adjacent(name, args) {
      const planned = plan({ ...args, viewMode: 'objects' });
      if ('error' in planned) return { prev: null, next: null, currentIndex: 0, total: 0 };
      const n = await reader.neighbors('objects', { tree: planned.tree, sort: planned.sort, direction: args.sortDirection, nameCol: 'object_name', name });
      return n ? { prev: n.prev, next: n.next, currentIndex: n.index, total: n.total } : { prev: null, next: null, currentIndex: 0, total: 0 };
    },
    // The shutters frozen with the release (the snapshot's own table, under
    // the live table's read rule): a box around the position, then the
    // distance. The table keeps the live column names, so there is no cone.
    async shutters(field, ra, dec, radiusArcsec) {
      const r = radiusArcsec / 3600;
      const dRa = r / Math.max(Math.cos((dec * Math.PI) / 180), 1e-6);
      let rows: Row[];
      try {
        rows = await reader.all('shutters', { and: [
          { col: 'field', op: 'eq', v: field },
          { col: 'dec', op: 'gte', v: dec - r }, { col: 'dec', op: 'lte', v: dec + r },
          { col: 'ra', op: 'gte', v: ra - dRa }, { col: 'ra', op: 'lte', v: ra + dRa },
        ] }, 2000);
      } catch (err) {
        // a snapshot from before the shutters table has no overlay
        if (err instanceof QueryRejection) return [];
        throw err;
      }
      const cosDec = Math.cos((dec * Math.PI) / 180);
      return rows
        .filter((s) => Math.hypot((Number(s.ra) - ra) * cosDec, Number(s.dec) - dec) <= r)
        .map((s) => ({
          shutter_id: Number(s.shutter_id),
          target_name: str(s.target_name) ?? '',
          source_id: Number(s.source_id),
          ra: Number(s.ra),
          dec: Number(s.dec),
          position_angle: Number(s.position_angle),
          shutter_idx: Number(s.shutter_idx),
          dither_id: Number(s.dither_id),
          shutter_state: (str(s.shutter_state) ?? 'open') as 'source' | 'open' | 'stuck_closed',
          observation: str(s.observation) ?? '',
          aperture_name: str(s.aperture_name) ?? undefined,
          aperture_width_arcsec: num(s.aperture_width_arcsec) ?? undefined,
          aperture_height_arcsec: num(s.aperture_height_arcsec) ?? undefined,
        }));
    },
    async near(ra, dec, radiusArcsec, limit, exclude) {
      const rows = await reader.all('objects', { cone: { ra, dec, radius: radiusArcsec / 3600 } }, 2000);
      const close = nearest(rows.map((o) => ({
        object_key_tmp: Number(o.object_id), object_name: str(o.object_name) ?? '', field: str(o.field) ?? '',
        ra: Number(o.ra), dec: Number(o.dec), redshift: num(o.redshift), redshift_quality: Number(o.redshift_quality ?? 0),
        gratings: strings(o.gratings), n_spectra: Number(o.n_spectra ?? 0), distance: 0,
      })), ra, dec, limit, exclude);
      const members = await membersOf(close.map((o) => o.object_key_tmp));
      return close.map((o) => {
        const m = members.get(o.object_key_tmp) ?? { targets: [], spectra: [] };
        const agg = scoped(m.targets, m.spectra);
        return { ...o, gratings: agg.gratings, n_spectra: agg.n_spectra };
      });
    },
  };
}
