import 'server-only';

import { distanceReferenceOf, normalizeFilters, selectionNodes } from '@/lib/catalog-query/legacy';
import { treeOf, type TreeNode } from '@/lib/catalog-query/tree';
import type { PaginatedSpectraResult } from '@/lib/actions/spectra';
import type { Shutter } from '@/lib/actions/map';
import type { ObjectLineFit, ObjectLineRecord } from '@/app/api/objects/lines/route';
import type { NearbyObject } from '@/app/api/objects/near/route';
import type { SpectrumSidecarUrls } from '@/lib/spectrum-sidecars';
import type { ObjectHeader, ObjectMemberTarget, Spectrum, SpectrumTarget } from '@/lib/types';
import {
  MAX_PAGE_SIZE, NO_PHOTOMETRY, NO_PHOTOMETRY_HEADER, asksForPhotometry, bestLines, containsPattern, filterOptionsOf, lineSort, listError,
  measurementColumns, measurementsWanted, num, rowsIn, separationDeg, str, strings,
  type CatalogAdapter, type ListArgs, type ObjectPayload, type SidecarKind,
} from './adapter';
import { QueryRejection, type Row, type SchemaReader } from './reader';
import { cdnFrontBase } from '@/lib/server/cdn-front';
import { apertureShape, shutterState } from '@/lib/utils/shutter-overlay';
import { publicFrontUrls } from '@/lib/server/dr-files';
import { publicPoolKey } from './bulk';
import { UnsupportedFilter, releaseTree } from './spectroscopy1-tree';

/**
 * The adapter for data model `spectroscopy/1` (the release tables of
 * model/model.json): objects, spectra, line_fits, lines and files. A release
 * carries no photometry. It has no targets table; a target here is the
 * spectra that share a `target_name`. A spectrum's identity on the page
 * (`fits_path`) is the path of its FITS within the release, and every file
 * is served from its public address in `files.url`.
 */

const OBJECT_SORT: Record<string, string> = {
  object_name: 'object_name', field: 'field', ra: 'ra', dec: 'dec', redshift: 'redshift',
  redshift_quality: 'redshift_quality', n_targets: 'n_targets', n_spectra: 'n_spectra',
  max_snr: 'max_snr', max_exposure_time: 'max_exposure_time',
};
const SPECTRUM_SORT: Record<string, string> = {
  spectrum_name: 'spectrum_name', target_name: 'target_name', field: 'field', observation: 'observation',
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
    spectrum_id: Number(s.spectrum_id),
    spectrum_name: str(s.spectrum_name) ?? '',
    target_name: str(s.target_name) ?? '',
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
    do_not_use: s.do_not_use === true,
    wave_min: num(s.wave_min),
    wave_max: num(s.wave_max),
    gap_min: num(s.gap_min),
    gap_max: num(s.gap_max),
    extraction: str(s.extraction),
    has_stuck_shutter: s.has_stuck_shutter === true,
    has_bkg_override: s.has_bkg_override === true,
  };
}

function shutterOf(s: Row): Shutter {
  return {
    shutter_id: Number(s.shutter_id),
    target_name: str(s.target_name) ?? '',
    source_id: Number(s.source_id),
    ra: Number(s.ra),
    dec: Number(s.dec),
    position_angle: Number(s.position_angle),
    shutter_idx: Number(s.shutter_idx),
    dither_id: Number(s.dither_id),
    shutter_state: shutterState(s.shutter_state),
    observation: str(s.observation) ?? '',
    aperture_name: str(s.aperture_name) ?? undefined,
    aperture_width_arcsec: num(s.aperture_width_arcsec) ?? undefined,
    aperture_height_arcsec: num(s.aperture_height_arcsec) ?? undefined,
    shape: apertureShape(s.shape),
  };
}

function and(...nodes: (TreeNode | null)[]): TreeNode | null {
  const kept = nodes.filter((n): n is TreeNode => n !== null);
  return kept.length === 0 ? null : kept.length === 1 ? kept[0] : { and: kept };
}

export function spectroscopy1(reader: SchemaReader): CatalogAdapter {
  /** Every row a tree selects: the first page counts them, the rest are read a few at a time. */
  async function every(table: string, tree: TreeNode | null): Promise<Row[]> {
    const PAGE = 1000;
    const first = await reader.query(table, { tree, limit: PAGE, count: true });
    const offsets: number[] = [];
    for (let o = PAGE; o < (first.total ?? 0); o += PAGE) offsets.push(o);
    const pages: Row[][] = [first.rows];
    for (let i = 0; i < offsets.length; i += 6) {
      const got = await Promise.all(offsets.slice(i, i + 6).map((offset) => reader.query(table, { tree, limit: PAGE, offset })));
      pages.push(...got.map((r) => r.rows));
    }
    return pages.flat();
  }

  /** The table, tree and sort a list request reads, or the sentence that refuses it. */
  function plan(args: Pick<ListArgs, 'filters' | 'viewMode' | 'sortColumn'>):
    { table: 'objects' | 'spectra'; tree: TreeNode | null; sort: string; filters: ReturnType<typeof normalizeFilters>; root: 'objects' | 'spectra' } | { error: string } {
    const root: 'objects' | 'spectra' = args.viewMode === 'spectra' ? 'spectra' : 'objects';
    const filters = normalizeFilters(args.filters, root);
    const objectsView = root === 'objects';
    let tree: TreeNode | null;
    try {
      if (filters.search.trim() && filters.search_scope !== 'target_name') throw new UnsupportedFilter('Comments cannot be searched in a release.');
      // the tree the live catalog selects with (the line pill bounds the
      // row's aggregate, see `aggregateForm`), in the release's terms
      const live = treeOf(selectionNodes(filters, root)) as TreeNode | null;
      if (asksForPhotometry(live)) throw new UnsupportedFilter(NO_PHOTOMETRY);
      tree = releaseTree(live, root);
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
    // a line column sorts by the row's related lines; a band or Photo-z sort
    // (the release has none) falls back to the default, as an unknown one does
    const sort = lineSort(args.sortColumn, filters.line)
      ?? (objectsView ? OBJECT_SORT : SPECTRUM_SORT)[args.sortColumn]
      ?? (objectsView ? 'object_name' : 'spectrum_name');
    return { table: root, tree, sort, filters, root };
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
      spectra = rows.map((o) => ({
        target_id: Number(o.object_id),
        target_name: str(o.object_name) ?? '',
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
        lists: [],
        last_inspected_at: str(o.last_inspected_at),
        last_inspected_by: str(o.last_inspected_by),
        needs_review: false,
        program_slug: strings(o.programs)[0] ?? '',
        observation: '',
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
          target_id: Number(s.spectrum_id),
          target_name: str(s.target_name) ?? '',
          parent_object_name: str(s.object_name) ?? undefined,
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

    // the Line S/N columns of the page's rows, from the release's own lines
    const wanted = measurementsWanted(filters);
    if (wanted.lines.length) {
      const objectIds = objectsView ? rows.map((o) => Number(o.object_id)) : rows.map((s) => Number(s.object_id));
      const members = objectsView ? await rowsIn(reader, 'spectra', 'object_id', objectIds) : rows;
      const spectrumObject = new Map(members.map((m) => [Number(m.spectrum_id), Number(m.object_id)]));
      const lineRows = await rowsIn(reader, 'lines', 'spectrum_id', [...spectrumObject.keys()], [{ col: 'line', op: 'in', v: wanted.lines }]);
      const groupKey = (l: Row) => (objectsView ? spectrumObject.get(Number(l.spectrum_id)) : Number(l.spectrum_id));
      const linesByRow = new Map<number, Row[]>();
      for (const l of lineRows) {
        const k = groupKey(l);
        if (k !== undefined) linesByRow.set(k, [...(linesByRow.get(k) ?? []), l]);
      }
      spectra = spectra.map((row, i) => ({
        ...row,
        ...measurementColumns(filters, bestLines(linesByRow.get(objectsView ? objectIds[i] : Number(rows[i].spectrum_id)) ?? [])),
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
    const [spectra, summary] = await Promise.all([
      reader.all('spectra', { col: 'object_id', op: 'eq', v: Number(o.object_id) }),
      reader.summary(),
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
        target_id: Math.min(...members.map((s) => Number(s.spectrum_id))),
        target_name: target,
        program_slug: slug,
        program_name: programName.get(slug) ?? slug,
        observation: str(members[0].observation) ?? '',
        ra: Number(o.ra),
        dec: Number(o.dec),
        max_snr: max(members.map((s) => num(s.signal_to_noise))),
        max_exposure_time: max(members.map((s) => num(s.exposure_time))),
        spectra: members.map((s) => spectrumOf(s, byName.get(String(s.spectrum_name)))),
      };
    }).sort((a, b) => (b.max_snr || 0) - (a.max_snr || 0));

    const header: ObjectHeader = {
      object_id: Number(o.object_id),
      object_name: str(o.object_name) ?? name,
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
      needs_review: false,
      version: 1,
      is_active: true,
      ...NO_PHOTOMETRY_HEADER,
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
    return { object: header, sidecars, plottable, downloadable, downloads };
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
          spectra = (await reader.query('spectra', { tree: planned.tree, sort: planned.sort, direction: args.sortDirection, limit: Math.min(limit + 1, 1000) })).rows;
        } else {
          // the spectra of the listed objects: counted before any file is looked up
          const objects = (await reader.query('objects', { tree: planned.tree, sort: planned.sort, direction: args.sortDirection, limit: Math.min(limit + 1, 1000) })).rows;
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
    async spectrumFileNames(objectIds) {
      const out = new Map<number, string[]>();
      for (const s of await rowsIn(reader, 'spectra', 'object_id', objectIds)) {
        const id = Number(s.object_id);
        out.set(id, [...(out.get(id) ?? []), `${str(s.spectrum_name) ?? ''}_spec.fits`]);
      }
      for (const names of out.values()) names.sort();
      return out;
    },
    async adjacent(name, args) {
      const planned = plan({ ...args, viewMode: 'objects' });
      if ('error' in planned) return { prev: null, next: null, currentIndex: 0, total: 0 };
      const n = await reader.neighbors('objects', { tree: planned.tree, sort: planned.sort, direction: args.sortDirection, nameCol: 'object_name', name });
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
      return rows.map(shutterOf);
    },
    async near(ra, dec, radiusArcsec, limit, exclude) {
      const rows = await reader.all('objects', { cone: { ra, dec, radius: radiusArcsec / 3600 } }, 2000);
      return nearest(rows.map((o) => ({
        object_id: Number(o.object_id), object_name: str(o.object_name) ?? '', field: str(o.field) ?? '',
        ra: Number(o.ra), dec: Number(o.dec), redshift: num(o.redshift), redshift_quality: Number(o.redshift_quality ?? 0),
        gratings: strings(o.gratings), n_spectra: Number(o.n_spectra ?? 0), distance: 0,
      })), ra, dec, limit, exclude);
    },
    map: {
      async markers(field) {
        const inField: TreeNode = { col: 'field', op: 'eq', v: field };
        const [objects, spectra] = await Promise.all([every('objects', inField), every('spectra', inField)]);
        const targets = new Map<number, Set<string>>();
        for (const s of spectra) {
          const id = Number(s.object_id);
          (targets.get(id) ?? targets.set(id, new Set()).get(id)!).add(str(s.target_name) ?? '');
        }
        return objects.map((o) => ({
          object_name: str(o.object_name) ?? '', field, ra: Number(o.ra), dec: Number(o.dec),
          redshift: num(o.redshift), redshift_quality: Number(o.redshift_quality ?? 0),
          n_targets: Number(o.n_targets ?? 0), n_spectra: Number(o.n_spectra ?? 0), programs: strings(o.programs),
          member_target_names: [...(targets.get(Number(o.object_id)) ?? [])],
        }));
      },
      async names(filters) {
        const planned = plan({ filters, viewMode: 'objects', sortColumn: 'object_name' });
        if ('error' in planned) return { objectIds: [], error: planned.error };
        try {
          return { objectIds: (await every('objects', planned.tree)).map((o) => str(o.object_name) ?? '') };
        } catch (err) {
          if (err instanceof QueryRejection) return { objectIds: [], error: err.message };
          throw err;
        }
      },
      async shutters(field, box) {
        const tree: TreeNode[] = [{ col: 'field', op: 'eq', v: field }];
        if (box) {
          tree.push({ col: 'ra', op: 'gte', v: box.raMin }, { col: 'ra', op: 'lte', v: box.raMax },
            { col: 'dec', op: 'gte', v: box.decMin }, { col: 'dec', op: 'lte', v: box.decMax });
        }
        try {
          return (await every('shutters', { and: tree })).map(shutterOf);
        } catch (err) {
          // a release from before the shutters table has no overlay
          if (err instanceof QueryRejection) return [];
          throw err;
        }
      },
    },
  };
}

/** Closest first, without `exclude`, at most `limit`. */
export function nearest(objects: NearbyObject[], ra: number, dec: number, limit: number, exclude: string | null): NearbyObject[] {
  return objects
    .filter((o) => o.object_name !== exclude)
    .map((o) => ({ ...o, distance: separationDeg(ra, dec, o.ra, o.dec) }))
    .sort((a, b) => a.distance - b.distance)
    .slice(0, limit);
}

/** line_fits + lines rows as the object page's fits (`targetCol` names the column holding the target's name). */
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
    target_name: str(f[targetCol]) ?? '',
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
