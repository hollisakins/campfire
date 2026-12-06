import 'server-only';

import { distanceReferenceOf, normalizeFilters, selectionNodes } from '@/lib/catalog-query/legacy';
import { treeOf, type TreeNode } from '@/lib/catalog-query/tree';
import type { PaginatedSpectraResult } from '@/lib/actions/spectra';
import { measurementSort } from '@/lib/actions/spectra-types';
import type { ObjectLineFit, ObjectLineRecord } from '@/app/api/objects/lines/route';
import type { NearbyObject } from '@/app/api/objects/near/route';
import type { SpectrumSidecarUrls } from '@/lib/spectrum-sidecars';
import type { ObjectHeader, ObjectMemberTarget, ObjectPhotometry, PhotometryBand, Spectrum, SpectrumTarget } from '@/lib/types';
import {
  MAX_PAGE_SIZE, bestLines, containsPattern, filterOptionsOf, listError, magnitudeOf, measurementColumns, measurementsWanted, num, rowsIn,
  separationDeg, str, strings,
  type CatalogAdapter, type ListArgs, type ObjectPayload, type SidecarKind,
} from './adapter';
import { QueryRejection, type Row, type SchemaReader } from './reader';
import { cdnFrontBase } from '@/lib/server/cdn-front';
import { publicFrontUrls } from '@/lib/server/dr-files';
import { publicPoolKey } from './bulk';
import { UnsupportedFilter, releaseTree } from './spectroscopy1-tree';

/**
 * The adapter for data model `spectroscopy/1` (python/campfire/dr_tables.json):
 * objects, spectra, line_fits, lines, photometry (one row per match, a
 * `<band>_flux` column per band) and files. A release has no targets table;
 * a target here is the spectra that share a `target_name`. A spectrum's
 * identity on the page (`fits_path`) is the path of its FITS within the
 * release, and every file is served from its public address in `files.url`.
 */

const OBJECT_SORT: Record<string, string> = {
  object_id: 'object_name', field: 'field', ra: 'ra', dec: 'dec', redshift: 'redshift',
  redshift_quality: 'redshift_quality', n_targets: 'n_targets', n_spectra: 'n_spectra',
  max_snr: 'max_snr', max_exposure_time: 'max_exposure_time', photo_z: 'photo_z',
};
const SPECTRUM_SORT: Record<string, string> = {
  spectrum_id: 'spectrum_name', target_id: 'target_name', field: 'field', observation: 'observation',
  program_slug: 'program_slug', redshift_auto: 'redshift_auto', signal_to_noise: 'signal_to_noise',
  exposure_time: 'exposure_time', grating: 'grating',
};

const FILE_KIND: Record<string, SidecarKind | 'fits'> = {
  nirspec_spec: 'fits', spectrum_json: 'spectrum', spectrum_1d_json: 'spectrum_1d', zfit: 'zfit', nirspec_lines_json: 'lines',
};

interface SpectrumFiles {
  fits?: Row; spectrum?: Row; spectrum_1d?: Row; zfit?: Row; lines?: Row;
}

function filesBySpectrum(files: Row[]): Map<string, SpectrumFiles> {
  const out = new Map<string, SpectrumFiles>();
  for (const f of files) {
    const name = str(f.spectrum_name);
    const kind = FILE_KIND[str(f.product_type) ?? ''];
    if (!name || !kind) continue;
    const entry = out.get(name) ?? {};
    entry[kind] = f;
    out.set(name, entry);
  }
  return out;
}

/** The page's identity for a spectrum: the path of its FITS within the release. */
function fitsPathOf(s: Row, files: SpectrumFiles | undefined): string {
  return str(files?.fits?.path) ?? `nirspec/${str(s.observation) ?? ''}/${str(s.spectrum_name) ?? ''}_spec.fits`;
}

/**
 * Where the browser reads each spectrum's JSON files: the delivery front
 * (CORS-readable), minted from the public key behind each file's address.
 * With the front off every read goes through the source's own routes.
 */
async function sidecarUrls(byPath: Map<string, SpectrumFiles | undefined>): Promise<Map<string, SpectrumSidecarUrls>> {
  const front = cdnFrontBase() !== null;
  const KINDS = ['spectrum', 'spectrum_1d', 'zfit', 'lines'] as const;
  const keyOf = (f: Row | undefined) => publicKeyOf(str(f?.url));
  const keys = front
    ? [...byPath.values()].flatMap((files) => KINDS.map((k) => keyOf(files?.[k])).filter((k): k is string => k !== null))
    : [];
  const minted = keys.length > 0 ? await publicFrontUrls([...new Set(keys)]) : new Map<string, string | null>();
  const url = (f: Row | undefined) => {
    const key = front ? keyOf(f) : null;
    return key ? minted.get(key) ?? null : null;
  };
  const out = new Map<string, SpectrumSidecarUrls>();
  for (const [path, files] of byPath) {
    out.set(path, {
      front,
      spectrum: url(files?.spectrum), spectrum_1d: url(files?.spectrum_1d), zfit: url(files?.zfit), lines: url(files?.lines),
      has_spectrum: !!files?.spectrum, has_1d: !!files?.spectrum_1d, has_zfit: !!files?.zfit, has_lines: !!files?.lines,
    });
  }
  return out;
}

/** The object-store key behind a public file address (`<host>/public/<sha256>/...`), or null. */
export function publicKeyOf(url: string | null): string | null {
  return url ? publicPoolKey(url) : null;
}

function spectrumOf(s: Row, files: SpectrumFiles | undefined): Spectrum {
  return {
    id: Number(s.spectrum_id),
    spectrum_id: str(s.spectrum_name) ?? '',
    target_id: str(s.target_name) ?? '',
    grating: str(s.grating) ?? '',
    filter: str(s.filter),
    fits_path: fitsPathOf(s, files),
    cfpipe_version: str(s.cfpipe_version),
    science_hash: str(s.science_hash),
    signal_to_noise: num(s.signal_to_noise),
    exposure_time: num(s.exposure_time),
    created_at: str(s.reduced_at) ?? '',
    redshift_auto: num(s.redshift_auto),
    chi2_min: num(s.chi2_min),
    confidence: num(s.confidence),
    dq_flags: Number(s.dq_flags ?? 0),
  };
}

/**
 * A row's template as the plot takes it. The table keeps the flux only: value
 * i is at `first * exp(i / resolution)` (observed microns).
 */
export function templateOf(first: unknown, resolution: unknown, flux: number[] | undefined): { template_wav?: number[]; template_flux_ujy?: number[] } {
  const w0 = Number(first);
  const r = Number(resolution);
  if (!flux || flux.length === 0 || !(w0 > 0) || !(r > 0)) return {};
  return { template_wav: flux.map((_, i) => w0 * Math.exp(i / r)), template_flux_ujy: flux };
}

/** A row's P(z) as the plot takes it: value i is at `first + i * step`. */
export function curveOf(first: unknown, step: unknown, pz: number[] | undefined): { z_grid?: number[]; pz?: number[] } {
  const z0 = Number(first);
  const dz = Number(step);
  if (!pz || pz.length === 0 || first == null || !Number.isFinite(z0) || !(dz > 0)) return {};
  return { z_grid: pz.map((_, i) => z0 + i * dz), pz };
}

function and(...nodes: (TreeNode | null)[]): TreeNode | null {
  const kept = nodes.filter((n): n is TreeNode => n !== null);
  return kept.length === 0 ? null : kept.length === 1 ? kept[0] : { and: kept };
}

export function spectroscopy1(reader: SchemaReader): CatalogAdapter {
  /** The table, tree and sort a list request reads, or the sentence that refuses it. */
  function plan(args: Pick<ListArgs, 'filters' | 'viewMode' | 'sortColumn'>):
    { table: 'objects' | 'spectra'; tree: TreeNode | null; sort: string; flip: boolean; filters: ReturnType<typeof normalizeFilters>; root: 'objects' | 'spectra' } | { error: string } {
    const root: 'objects' | 'spectra' = args.viewMode === 'spectra' ? 'spectra' : 'objects';
    const filters = normalizeFilters(args.filters, root);
    const objectsView = root === 'objects';
    let tree: TreeNode | null;
    try {
      if (filters.search.trim() && filters.search_scope !== 'target_id') throw new UnsupportedFilter('A release has no comments to search.');
      // the tree the live catalog selects with (the line / band pill bounds the
      // row's aggregate, see `aggregateForm`), in the release's terms
      tree = releaseTree(treeOf(selectionNodes(filters, root)) as TreeNode | null, root);
    } catch (err) {
      if (err instanceof UnsupportedFilter) return { error: err.message };
      throw err;
    }
    const search = filters.search.trim();
    if (search) {
      const v = containsPattern(search);
      const onSpectrum: TreeNode = { or: [{ col: 'target_name', op: 'ilike', v }, { col: 'spectrum_name', op: 'ilike', v }] };
      tree = and(tree, objectsView
        ? { or: [{ col: 'object_name', op: 'ilike', v }, { exists: 'spectra', where: [onSpectrum] }] }
        : { or: [{ col: 'object_name', op: 'ilike', v }, onSpectrum] });
    }
    const sortMap = objectsView ? OBJECT_SORT : SPECTRUM_SORT;
    // a measurement column sorts by the row's related lines or photometry;
    // a magnitude sorts as its flux, reversed (brighter = larger flux)
    const wanted = measurementSort(args.sortColumn)
      ?? (args.sortColumn === 'line_snr' && filters.line ? { kind: 'line_snr' as const, key: filters.line }
        : (args.sortColumn === 'band_mag' || args.sortColumn === 'band_snr') && filters.band ? { kind: args.sortColumn, key: filters.band } : null);
    let sort = sortMap[args.sortColumn] ?? (objectsView ? 'object_name' : 'spectrum_name');
    let flip = false;
    if (wanted && /^[A-Za-z0-9_.+-]{1,60}$/.test(wanted.key)) {
      const band = wanted.key.toLowerCase();
      if (wanted.kind === 'line_snr') sort = `max:lines.snr:line=${wanted.key}`;
      else if (wanted.kind === 'band_mag') { sort = `max:photometry.${band}_flux`; flip = true; }
      else sort = `max:photometry.${band}_flux/${band}_flux_err`;
    }
    return { table: root, tree, sort, flip, filters, root };
  }

  async function list(args: ListArgs): Promise<PaginatedSpectraResult> {
    const { page, sortDirection, includeCount } = args;
    const pageSize = Math.min(Math.max(1, args.pageSize), MAX_PAGE_SIZE);
    const planned = plan(args);
    if ('error' in planned) return listError(args, planned.error);
    const { tree, sort, filters, root } = planned;
    const objectsView = root === 'objects';
    const direction = planned.flip ? (sortDirection === 'asc' ? 'desc' : 'asc') : sortDirection;
    let rows: Row[];
    let total: number | null;
    try {
      ({ rows, total } = await reader.query(objectsView ? 'objects' : 'spectra', {
        tree, sort, direction, limit: pageSize, offset: (Math.max(1, page) - 1) * pageSize, count: includeCount,
      }));
    } catch (err) {
      if (err instanceof QueryRejection) return listError(args, err.message);
      throw err;
    }

    const reference = distanceReferenceOf(filters, root);
    let spectra: SpectrumTarget[];
    if (objectsView) {
      spectra = rows.map((o) => ({
        id: Number(o.object_id),
        target_id: str(o.object_name) ?? '',
        field: str(o.field) ?? '',
        ra: Number(o.ra),
        dec: Number(o.dec),
        redshift: num(o.redshift),
        redshift_quality: Number(o.redshift_quality ?? 0),
        redshift_inspected: num(o.redshift_inspected),
        redshift_auto: num(o.redshift_auto),
        distance: reference ? separationDeg(reference.ra, reference.dec, Number(o.ra), Number(o.dec)) : null,
        max_snr: num(o.max_snr) ?? undefined,
        max_exposure_time: num(o.max_exposure_time) ?? undefined,
        created_at: '',
        updated_at: '',
        spectra: [],
        n_targets: Number(o.n_targets ?? 0),
        n_spectra: Number(o.n_spectra ?? 0),
        programs: strings(o.programs),
        gratings: strings(o.gratings),
        num_gratings: strings(o.gratings).length,
        photo_z: num(o.photo_z),
        has_photometry: o.has_photometry === true,
        lists: [],
        last_inspected_at: str(o.last_inspected_at),
        last_inspected_by: str(o.last_inspected_by),
        needs_review: false,
        program_slug: strings(o.programs)[0] ?? '',
        observation: '',
        dq_flags: 0,
      }));
    } else {
      const [objects, files, summary] = await Promise.all([
        rowsIn(reader, 'objects', 'object_id', rows.map((s) => Number(s.object_id))),
        rowsIn(reader, 'files', 'spectrum_name', rows.map((s) => String(s.spectrum_name)), [{ col: 'product_type', op: 'eq', v: 'nirspec_spec' }]),
        reader.summary(),
      ]);
      const objectById = new Map(objects.map((o) => [Number(o.object_id), o]));
      const byName = filesBySpectrum(files);
      const programName = new Map(summary.programs.map((p) => [p.slug, str(p.program_name)]));
      spectra = rows.map((s) => {
        const o = objectById.get(Number(s.object_id));
        const slug = str(s.program_slug) ?? '';
        return {
          id: Number(s.spectrum_id),
          target_id: str(s.target_name) ?? '',
          parent_object_id: str(s.object_name) ?? undefined,
          program_slug: slug,
          program_name: programName.get(slug) ?? undefined,
          field: str(s.field) ?? '',
          observation: str(s.observation) ?? '',
          ra: Number(o?.ra),
          dec: Number(o?.dec),
          redshift: num(o?.redshift),
          redshift_auto: num(s.redshift_auto),
          redshift_inspected: num(o?.redshift_inspected),
          redshift_quality: Number(o?.redshift_quality ?? 0),
          dq_flags: Number(s.dq_flags ?? 0),
          last_inspected_at: str(o?.last_inspected_at),
          last_inspected_by: str(o?.last_inspected_by),
          created_at: '',
          updated_at: '',
          distance: reference && o ? separationDeg(reference.ra, reference.dec, Number(o.ra), Number(o.dec)) : null,
          spectra: [spectrumOf(s, byName.get(String(s.spectrum_name)))],
          max_snr: num(s.signal_to_noise) ?? undefined,
          max_exposure_time: num(s.exposure_time) ?? undefined,
          num_gratings: 1,
        };
      });
    }

    // the Line S/N and Mag columns of the page's rows, from the release's own lines and photometry
    const wanted = measurementsWanted(filters);
    if (wanted.lines.length || wanted.bands.length) {
      const objectIds = objectsView ? rows.map((o) => Number(o.object_id)) : rows.map((s) => Number(s.object_id));
      const members = objectsView && wanted.lines.length ? await rowsIn(reader, 'spectra', 'object_id', objectIds) : rows;
      const spectrumObject = new Map(members.map((m) => [Number(m.spectrum_id), Number(m.object_id)]));
      const [lineRows, matches] = await Promise.all([
        wanted.lines.length
          ? rowsIn(reader, 'lines', 'spectrum_id', [...spectrumObject.keys()], [{ col: 'line', op: 'in', v: wanted.lines }])
          : Promise.resolve([] as Row[]),
        wanted.bands.length ? rowsIn(reader, 'photometry', 'object_id', objectIds) : Promise.resolve([] as Row[]),
      ]);
      const groupKey = (l: Row) => (objectsView ? spectrumObject.get(Number(l.spectrum_id)) : Number(l.spectrum_id));
      const linesByRow = new Map<number, Row[]>();
      for (const l of lineRows) {
        const k = groupKey(l);
        if (k !== undefined) linesByRow.set(k, [...(linesByRow.get(k) ?? []), l]);
      }
      const bandsByObject = new Map<number, Map<string, { mag: number | null; snr: number | null }>>();
      for (const m of [...matches].sort((a, b) => Number(a.match_id) - Number(b.match_id))) {
        const unit = str(m.flux_unit) ?? 'uJy';
        bandsByObject.set(Number(m.object_id), new Map(wanted.bands.map((b) => {
          const flux = num(m[`${b.toLowerCase()}_flux`]);
          return [b, unit === 'uJy' ? magnitudeOf(flux, num(m[`${b.toLowerCase()}_flux_err`])) : { mag: null, snr: null }];
        })));
      }
      spectra = spectra.map((row, i) => ({
        ...row,
        ...measurementColumns(filters, bestLines(linesByRow.get(objectsView ? objectIds[i] : Number(rows[i].spectrum_id)) ?? []), bandsByObject.get(objectIds[i]) ?? new Map()),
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

  async function spectrumFiles(names: string[]): Promise<Map<string, SpectrumFiles>> {
    return filesBySpectrum(await rowsIn(reader, 'files', 'spectrum_name', names));
  }

  async function object(name: string): Promise<ObjectPayload | null> {
    const { rows } = await reader.query('objects', { tree: { col: 'object_name', op: 'eq', v: name }, limit: 1 });
    const o = rows[0];
    if (!o) return null;
    const [spectra, summary, matches] = await Promise.all([
      reader.all('spectra', { col: 'object_id', op: 'eq', v: Number(o.object_id) }),
      reader.summary(),
      o.has_photometry === true
        ? reader.query('photometry', { tree: { col: 'object_id', op: 'eq', v: Number(o.object_id) }, sort: 'match_id', direction: 'desc', limit: 1 })
        : Promise.resolve({ rows: [] as Row[], total: null }),
    ]);
    const byName = await spectrumFiles(spectra.map((s) => String(s.spectrum_name)));
    const programName = new Map(summary.programs.map((p) => [p.slug, str(p.program_name)]));

    const groups = new Map<string, Row[]>();
    for (const s of spectra) {
      const t = String(s.target_name);
      groups.set(t, [...(groups.get(t) ?? []), s]);
    }
    const max = (values: (number | null)[]) => {
      const v = values.filter((x): x is number => x !== null);
      return v.length ? Math.max(...v) : null;
    };
    const memberTargets: ObjectMemberTarget[] = [...groups.entries()].map(([target, members]) => {
      const slug = str(members[0].program_slug) ?? '';
      return {
        id: Math.min(...members.map((s) => Number(s.spectrum_id))),
        target_id: target,
        program_slug: slug,
        program_name: programName.get(slug) ?? slug,
        observation: str(members[0].observation) ?? '',
        ra: Number(o.ra),
        dec: Number(o.dec),
        redshift_auto: num(members.reduce((best, s) => (Number(s.signal_to_noise ?? -1) > Number(best.signal_to_noise ?? -1) ? s : best)).redshift_auto),
        max_snr: max(members.map((s) => num(s.signal_to_noise))),
        max_exposure_time: max(members.map((s) => num(s.exposure_time))),
        spectra: members.map((s) => spectrumOf(s, byName.get(String(s.spectrum_name)))),
      };
    }).sort((a, b) => (b.max_snr || 0) - (a.max_snr || 0));

    const header: ObjectHeader = {
      id: Number(o.object_id),
      object_id: str(o.object_name) ?? name,
      field: str(o.field) ?? '',
      ra: Number(o.ra),
      dec: Number(o.dec),
      n_targets: memberTargets.length,
      n_spectra: spectra.length,
      programs: strings(o.programs),
      gratings: strings(o.gratings),
      max_snr: num(o.max_snr),
      max_exposure_time: num(o.max_exposure_time),
      redshift: num(o.redshift),
      redshift_quality: Number(o.redshift_quality ?? 0),
      redshift_inspected: num(o.redshift_inspected),
      redshift_auto: num(o.redshift_auto),
      inspected_used_auto: o.inspected_used_auto === true,
      last_inspected_at: str(o.last_inspected_at),
      last_inspected_by: str(o.last_inspected_by),
      last_data_change_at: null,
      staleness_reason: null,
      needs_review: false,
      version: 1,
      is_active: true,
      photo_z: num(o.photo_z),
      photo_z_err_lo: num(o.photo_z_err_lo),
      photo_z_err_hi: num(o.photo_z_err_hi),
      has_photometry: o.has_photometry === true,
      created_at: '',
      member_targets: memberTargets,
    };

    const filesByPath = new Map(spectra.map((s) => {
      const files = byName.get(String(s.spectrum_name));
      return [fitsPathOf(s, files), files] as const;
    }));
    const sidecars: Record<string, SpectrumSidecarUrls> = Object.fromEntries(await sidecarUrls(filesByPath));
    const plottable: string[] = [];
    const downloadable: string[] = [];
    const downloads: Record<string, string> = {};
    for (const s of spectra) {
      const files = byName.get(String(s.spectrum_name));
      const path = fitsPathOf(s, files);
      if (files?.spectrum || files?.spectrum_1d) plottable.push(path);
      const fits = str(files?.fits?.url);
      if (fits) {
        downloadable.push(path);
        downloads[path] = fits;
      }
    }
    // the wavelength of each band, from the release's band table (an older release has none: no SED)
    let bandRows: Row[] = [];
    if (matches.rows[0]) {
      try {
        bandRows = await reader.all('photometry_bands', { col: 'catalog_name', op: 'eq', v: String(matches.rows[0].catalog_name) });
      } catch (err) {
        if (!(err instanceof QueryRejection)) throw err;
      }
    }
    return { object: header, photometry: photometryOf(matches.rows[0], bandRows), sidecars, plottable, downloadable, downloads };
  }

  /** The spectrum a release path names, with its files. */
  async function filesOfPath(fitsPath: string): Promise<SpectrumFiles | null> {
    const { rows } = await reader.query('files', { tree: { col: 'path', op: 'eq', v: fitsPath }, limit: 1 });
    const name = str(rows[0]?.spectrum_name);
    if (!name) return null;
    return (await spectrumFiles([name])).get(name) ?? null;
  }

  return {
    list,
    object,
    async filterOptions() {
      return filterOptionsOf(await reader.summary());
    },
    async sidecars(fitsPath) {
      const files = await filesOfPath(fitsPath);
      return files ? (await sidecarUrls(new Map([[fitsPath, files]]))).get(fitsPath) ?? null : null;
    },
    async sidecarKey(fitsPath, kind) {
      const files = await filesOfPath(fitsPath);
      // the 1-D payload of a spectrum without the sidecar is its full JSON
      const file = kind === 'spectrum_1d' ? files?.spectrum_1d ?? files?.spectrum : files?.[kind];
      return publicKeyOf(str(file?.url));
    },
    async fits(fitsPath) {
      const url = str((await filesOfPath(fitsPath))?.fits?.url);
      return url ? { url } : null;
    },
    async lines(spectrumIds) {
      if (spectrumIds.length === 0) return { fits: [] };
      const [fits, lines] = await Promise.all([
        rowsIn(reader, 'line_fits', 'spectrum_id', spectrumIds),
        rowsIn(reader, 'lines', 'spectrum_id', spectrumIds),
      ]);
      return { fits: lineFitsOf(fits, lines, 'target_name') };
    },
    async listFits(args, limit) {
      const planned = plan(args);
      if ('error' in planned) return { error: planned.error };
      let spectra: Row[];
      try {
        if (planned.root === 'spectra') {
          spectra = (await reader.query('spectra', { tree: planned.tree, sort: planned.sort, direction: planned.flip ? (args.sortDirection === 'asc' ? 'desc' : 'asc') : args.sortDirection, limit: Math.min(limit + 1, 1000) })).rows;
        } else {
          // the spectra of the listed objects: counted before any file is looked up
          const objects = (await reader.query('objects', { tree: planned.tree, sort: planned.sort, direction: planned.flip ? (args.sortDirection === 'asc' ? 'desc' : 'asc') : args.sortDirection, limit: Math.min(limit + 1, 1000) })).rows;
          spectra = await rowsIn(reader, 'spectra', 'object_id', objects.map((o) => Number(o.object_id)));
        }
      } catch (err) {
        if (err instanceof QueryRejection) return { error: err.message };
        throw err;
      }
      if (spectra.length > limit) return { files: [], total: spectra.length };
      const byName = await spectrumFiles(spectra.map((s) => String(s.spectrum_name)));
      const files = spectra.flatMap((s) => {
        const f = byName.get(String(s.spectrum_name));
        const url = str(f?.fits?.url);
        return url ? [{ path: fitsPathOf(s, f), url }] : [];
      });
      return { files, total: spectra.length };
    },
    async pz(name) {
      let rows: Row[];
      try {
        rows = (await reader.query('photometry_pz', { tree: { col: 'object_name', op: 'eq', v: name }, sort: 'match_id', direction: 'desc', limit: 1 })).rows;
      } catch (err) {
        // a release from before the table has no curve
        if (err instanceof QueryRejection) return null;
        throw err;
      }
      const r = rows[0];
      if (!r) return null;
      // the lists hold numbers, written as text
      const numbers = (v: unknown) => (Array.isArray(v) ? v.map(Number).filter(Number.isFinite) : undefined);
      return {
        label: str(r.catalog_name) ?? 'Photometric redshift',
        color: '#f59e0b',
        z_best: Number(r.z_best),
        chi2: Number(r.chi2),
        ...curveOf(r.z_grid_min, r.z_grid_step, numbers(r.pz)),
        ...templateOf(r.template_wav_min, r.template_resolution, numbers(r.template_flux)),
      };
    },
    async adjacent(name, args) {
      const planned = plan({ ...args, viewMode: 'objects' });
      if ('error' in planned) return { prev: null, next: null, currentIndex: 0, total: 0 };
      const n = await reader.neighbors('objects', { tree: planned.tree, sort: planned.sort, direction: planned.flip ? (args.sortDirection === 'asc' ? 'desc' : 'asc') : args.sortDirection, nameCol: 'object_name', name });
      return n ? { prev: n.prev, next: n.next, currentIndex: n.index, total: n.total } : { prev: null, next: null, currentIndex: 0, total: 0 };
    },
    async shutters(field, ra, dec, radiusArcsec) {
      let rows: Row[];
      try {
        rows = await reader.all('shutters', { and: [{ col: 'field', op: 'eq', v: field }, { cone: { ra, dec, radius: radiusArcsec / 3600 } }] }, 2000);
      } catch (err) {
        // a release from before the shutters table has no overlay
        if (err instanceof QueryRejection) return [];
        throw err;
      }
      return rows.map((s) => ({
        id: Number(s.shutter_id),
        object_id: str(s.target_name) ?? '',
        source_id: Number(s.source_id),
        center_ra: Number(s.ra),
        center_dec: Number(s.dec),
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
      return nearest(rows.map((o) => ({
        id: Number(o.object_id), object_id: str(o.object_name) ?? '', field: str(o.field) ?? '',
        ra: Number(o.ra), dec: Number(o.dec), redshift: num(o.redshift), redshift_quality: Number(o.redshift_quality ?? 0),
        gratings: strings(o.gratings), n_spectra: Number(o.n_spectra ?? 0), distance: 0,
      })), ra, dec, limit, exclude);
    },
  };
}

/** Closest first, without `exclude`, at most `limit`. */
export function nearest(objects: NearbyObject[], ra: number, dec: number, limit: number, exclude: string | null): NearbyObject[] {
  return objects
    .filter((o) => o.object_id !== exclude)
    .map((o) => ({ ...o, distance: separationDeg(ra, dec, o.ra, o.dec) }))
    .sort((a, b) => a.distance - b.distance)
    .slice(0, limit);
}

/** line_fits + lines rows as the object page's fits (`targetCol` names the target column of line_fits). */
export function lineFitsOf(fits: Row[], lines: Row[], targetCol: string): ObjectLineFit[] {
  const bySpectrum = new Map<number, Record<string, ObjectLineRecord>>();
  for (const l of lines) {
    const id = Number(l.spectrum_id);
    const record: ObjectLineRecord = {
      label: str(l.label) ?? undefined,
      component: (str(l.component) ?? 'narrow') as ObjectLineRecord['component'],
      wave_rest: num(l.wave_rest), wave_obs: num(l.wave_obs), flux: num(l.flux), flux_err: num(l.flux_err),
      snr: num(l.snr), ew_rest: num(l.ew_rest), ew_rest_err: num(l.ew_rest_err), cont: num(l.cont),
      cont_err: num(l.cont_err), dv: num(l.dv), dv_err: num(l.dv_err), sigma_v: num(l.sigma_v),
      sigma_v_err: num(l.sigma_v_err), flags: Number(l.flags ?? 0), blend_into: str(l.blend_into),
      tied_to: str(l.tied_to), members: Array.isArray(l.members) ? strings(l.members) : undefined,
    };
    const entry = bySpectrum.get(id) ?? {};
    entry[String(l.line)] = record;
    bySpectrum.set(id, entry);
  }
  return fits.map((f) => ({
    spectrum_id: Number(f.spectrum_id),
    target_id: str(f[targetCol]) ?? '',
    grating: str(f.grating) ?? '',
    z_used: Number(f.z_used),
    z_source: (str(f.z_source) ?? 'auto') as ObjectLineFit['z_source'],
    z_quality: Number(f.z_quality ?? 0),
    z_fit: num(f.z_fit),
    dv: num(f.dv),
    sigma_v: num(f.sigma_v),
    kin_source: str(f.kin_source),
    n_lines: Number(f.n_lines ?? 0),
    n_detected: Number(f.n_detected ?? 0),
    n_broad: Number(f.n_broad ?? 0),
    fit_version: str(f.fit_version) ?? '',
    cfpipe_version: str(f.cfpipe_version),
    fitted_at: str(f.fitted_at),
    stale_redshift: f.stale_redshift === true,
    stale_spectrum: f.stale_spectrum === true,
    lines: bySpectrum.get(Number(f.spectrum_id)) ?? {},
  }));
}

/** One wide photometry row as the SED's payload. */
function photometryOf(row: Row | undefined, bandRows: Row[] = []): ObjectPhotometry | null {
  if (!row) return null;
  const where = new Map(bandRows.map((b) => [String(b.band), b]));
  const bands: Record<string, PhotometryBand> = {};
  for (const [col, value] of Object.entries(row)) {
    if (!col.endsWith('_flux') || typeof value !== 'number') continue;
    const err = row[`${col}_err`];
    const band = col.slice(0, -'_flux'.length);
    const entry: PhotometryBand = { flux: value, flux_err: typeof err === 'number' ? err : NaN };
    const w = where.get(band);
    if (w && typeof w.wav === 'number') {
      entry.wav = w.wav;
      if (typeof w.wav_min === 'number') entry.wav_min = w.wav_min;
      if (typeof w.wav_max === 'number') entry.wav_max = w.wav_max;
    }
    bands[band] = entry;
  }
  return {
    catalog_name: str(row.catalog_name) ?? '',
    catalog_id: str(row.catalog_id) ?? '',
    match_distance_arcsec: Number(row.match_distance_arcsec ?? 0),
    photometry: { flux_unit: str(row.flux_unit) ?? 'uJy', bands },
    photo_z: num(row.photo_z),
    photo_z_err_lo: num(row.photo_z_err_lo),
    photo_z_err_hi: num(row.photo_z_err_hi),
    has_pz: row.has_pz === true,
  };
}
