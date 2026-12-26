// @vitest-environment node
// Each source against a fixture: the release adapter against the checked-in
// golden release of its data model (the files a real release holds), the
// snapshot adapter against a small catalog with one program the viewer
// cannot read.
import path from 'node:path';
import { describe, expect, it, vi } from 'vitest';

vi.mock('server-only', () => ({}));
// the delivery front is off unless a test turns it on
const frontState = vi.hoisted(() => ({ base: null as string | null }));
vi.mock('@/lib/server/cdn-front', () => ({ cdnFrontBase: () => frontState.base }));
vi.mock('@/lib/server/dr-files', async () => {
  const canonical = (k: string) => (k.startsWith('data/') ? k : `data/products/${k.replace(/^spectra\//, 'nirspec/')}`);
  return {
    canonicalOrNull: canonical,
    archivedMember: (row: Record<string, string | null>) =>
      row.archive_key ? { storageKey: row.storage_key, archiveKey: row.archive_key, contentHash: row.content_hash, productType: row.product_type, component: 'nirspec', programSlug: row.program_slug, sizeBytes: 1 } : null,
    releaseFrontUrls: async (m: Map<string, unknown>) => new Map([...m.keys()].map((k) => [k, null])),
    publicFrontUrls: async (keys: string[]) => new Map(keys.map((k) => [k, `https://front.test/o/${k}`])),
  };
});
vi.mock('@/lib/layout', () => ({
  archivePool: (key: string) => (key.startsWith('public/') ? 'public' : key.startsWith('archive/') ? 'archive' : null),
  PUBLIC_ROOT: 'public',
  deriveSibling: (fitsPath: string, product: string) => {
    const suffix = { spectrum_json: '_spec.json', spectrum_1d_json: '_spec_1d.json', zfit: '_zfit.json', nirspec_lines_json: '_lines.json' }[product];
    return fitsPath.replace(/_spec\.fits$/, suffix ?? '');
  },
}));

import { DEFAULT_FILTERS } from '@/lib/actions/filter-params';
import { fakeReader, goldenTables, type Joins } from './fake-reader';
import { filterOptionsOf, observationsOf, overviewOf, programsOf } from './adapter';
import { spectroscopy1 } from './spectroscopy1';
import { workspace1 } from './workspace1';
import { QueryRejection, type Row } from './reader';

const GOLDEN = path.resolve(__dirname, '../../../../python/tests/data/golden/spectroscopy');

const list = { filters: DEFAULT_FILTERS, page: 1, pageSize: 50, sortColumn: 'object_name' as const, sortDirection: 'asc' as const, includeCount: true };

describe('a spectroscopy/1 release (the golden release)', () => {
  const tables = goldenTables(GOLDEN);
  const joins: Joins = {
    'objects.spectra': (o, t) => t.spectra.filter((s) => s.object_id === o.object_id),
  };
  const make = () => spectroscopy1(fakeReader('release', tables, joins, { programs: [{ slug: 'ceers', program_name: 'CEERS' }] }));

  it('lists every object, with the release name as the id the page links by', async () => {
    const r = await make().list({ ...list, viewMode: 'objects' });
    expect(r.error).toBeUndefined();
    expect(r.total).toBe(tables.objects.length);
    expect(r.spectra.map((o) => o.target_name).sort()).toEqual(tables.objects.map((o) => o.object_name).sort());
    const first = r.spectra[0];
    const row = tables.objects.find((o) => o.object_name === first.target_name) as Row;
    expect(first.target_id).toBe(row.object_id);
    expect(first.programs).toEqual(row.programs);
    expect(first.n_spectra).toBe(row.n_spectra);
  });

  it('lists spectra one per row, positioned by their object, named by their FITS in the release', async () => {
    const r = await make().list({ ...list, viewMode: 'spectra', sortColumn: 'spectrum_name' });
    expect(r.total).toBe(tables.spectra.length);
    for (const row of r.spectra) {
      const s = tables.spectra.find((x) => x.spectrum_id === row.target_id) as Row;
      const o = tables.objects.find((x) => x.object_id === s.object_id) as Row;
      expect(row.parent_object_name).toBe(o.object_name);
      expect(row.ra).toBe(o.ra);
      expect(row.spectra).toHaveLength(1);
      expect(row.spectra[0].fits_path).toBe(`nirspec/${s.observation}/${s.spectrum_name}_spec.fits`);
      expect(tables.files.some((f) => f.path === row.spectra[0].fits_path)).toBe(true);
    }
  });

  it('pages and searches by name', async () => {
    const a = make();
    const page2 = await a.list({ ...list, viewMode: 'objects', page: 2, pageSize: 3 });
    expect(page2.spectra).toHaveLength(Math.min(3, Math.max(0, tables.objects.length - 3)));
    expect(page2.totalPages).toBe(Math.ceil(tables.objects.length / 3));
    const name = String(tables.objects[0].object_name);
    const found = await a.list({ ...list, viewMode: 'objects', filters: { ...DEFAULT_FILTERS, search: name.slice(0, 12) } });
    expect(found.spectra.map((o) => o.target_name)).toContain(name);
  });

  it('answers a filter the release cannot evaluate with a sentence, not rows', async () => {
    const r = await make().list({ ...list, viewMode: 'objects', filters: { ...DEFAULT_FILTERS, list_ids: [1] } });
    expect(r.spectra).toEqual([]);
    expect(r.error).toMatch(/lists/);
    const comments = await make().list({ ...list, viewMode: 'objects', filters: { ...DEFAULT_FILTERS, search: 'x', search_scope: 'all_comments' } });
    expect(comments.error).toBe('Comments cannot be searched in a release.');
  });

  it('builds the object page from the release alone: members, files, and no photometry', async () => {
    const o = tables.objects.find((x) => Number(x.n_spectra) > 0) ?? tables.objects[0];
    const payload = await make().object(String(o.object_name));
    expect(payload).not.toBeNull();
    const { object, sidecars, plottable, downloadable, downloads } = payload!;
    expect('photometry' in payload!).toBe(false);
    expect(object).toMatchObject({ has_photometry: false, photo_z: null, photo_z_err_lo: null, photo_z_err_hi: null });
    const members = tables.spectra.filter((s) => s.object_id === o.object_id);
    expect(object.object_name).toBe(o.object_name);
    expect(object.n_spectra).toBe(members.length);
    expect(object.member_targets.flatMap((m) => m.spectra).map((s) => s.spectrum_id).sort()).toEqual(members.map((s) => s.spectrum_id).sort());
    expect(new Set(object.member_targets.map((m) => m.target_name))).toEqual(new Set(members.map((s) => s.target_name)));
    for (const s of object.member_targets.flatMap((m) => m.spectra)) {
      const u = sidecars[s.fits_path];
      // the front is off: nothing is addressed, every read goes through the source's routes
      expect(u.front).toBe(false);
      expect([u.spectrum, u.spectrum_1d, u.zfit, u.lines]).toEqual([null, null, null, null]);
      expect(u.has_spectrum).toBe(tables.files.some((f) => f.spectrum_name === s.spectrum_name && f.product_type === 'spectrum_json'));
    }
    expect(plottable.length).toBeGreaterThan(0);
    expect(downloadable).toEqual(Object.keys(downloads));
    expect(await make().object('no-such-object')).toBeNull();
  });


  it("addresses a spectrum's JSON files on the delivery front, by the public key behind each file", async () => {
    frontState.base = 'https://front.test';
    try {
      const o = tables.objects.find((x) => Number(x.n_spectra) > 0) ?? tables.objects[0];
      const { object, sidecars } = (await make().object(String(o.object_name)))!;
      const urls = object.member_targets.flatMap((m) => m.spectra).flatMap((s) => {
        const u = sidecars[s.fits_path];
        expect(u.front).toBe(true);
        return [u.spectrum, u.spectrum_1d, u.zfit, u.lines].filter((x): x is string => x !== null);
      });
      expect(urls.length).toBeGreaterThan(0);
      // never the public address itself (a redirect the page cannot follow), always its key on the front
      for (const url of urls) {
        expect(url.startsWith('https://front.test/o/public/')).toBe(true);
        const key = url.slice('https://front.test/o/'.length);
        expect(tables.files.some((f) => String(f.url).endsWith(`/${key}`))).toBe(true);
      }
    } finally {
      frontState.base = null;
    }
  });
  it('serves a sidecar only from the public pool', async () => {
    const fits = tables.files.find((f) => f.product_type === 'nirspec_spec') as Row;
    const key = await make().sidecarKey(String(fits.path), 'spectrum');
    expect(key).toMatch(/^public\/[0-9a-f]{64}\//);
    expect(await make().sidecarKey('nirspec/x/none_spec.fits', 'spectrum')).toBeNull();
    expect(await make().fits(String(fits.path))).toEqual({ url: fits.url });
  });

  it('reads the line fits of a spectrum', async () => {
    const fit = tables.line_fits[0];
    const { fits } = await make().lines([Number(fit.spectrum_id)]);
    expect(fits).toHaveLength(1);
    expect(fits[0].target_name).toBe(fit.target_name);
    expect(Object.keys(fits[0].lines).sort()).toEqual(
      tables.lines.filter((l) => l.spectrum_id === fit.spectrum_id).map((l) => String(l.line)).sort(),
    );
  });
});

describe('a snapshot (workspace/1), read by an account without one of its programs', () => {
  // Object 1 has a public target and a proprietary one. The row rules have
  // already removed the proprietary target and spectrum for this viewer, and
  // the database has scoped the object row's aggregates to what the viewer
  // reads (the snapshot's objects_scoped view): the adapter shows them as
  // they come.
  const tables = {
    objects: [{ object_id: 1, object_name: 'J1', field: 'uds', ra: 34.4, dec: -5.2, redshift: 3.1, redshift_quality: 3, n_targets: 1, n_spectra: 1, programs: ['open'], gratings: ['PRISM'], max_snr: 12, max_exposure_time: 1000, version: 2, search_text: 'J1 open_1 open open_p1' }],
    targets: [{ target_id: 10, target_name: 'open_1', object_id: 1, program_slug: 'open', observation: 'open_p1', field: 'uds', ra: 34.4, dec: -5.2, max_snr: 12, max_exposure_time: 1000 }],
    spectra: [{ spectrum_id: 100, spectrum_name: 'open_p1_prism_clear_1', target_name: 'open_1', grating: 'PRISM', filter: 'CLEAR', fits_path: 'spectra/open_p1/open_p1_prism_clear_1_spec.fits', signal_to_noise: 12, exposure_time: 1000, program_slug: 'open', observation: 'open_p1', do_not_use: true, do_not_use_note: 'Overlap', wave_min: 0.6, wave_max: 5.3, extraction: 'optimal', exposures: [{ name: 'e1_nrs1', exptime: 500, bkg: [2], bkg_override: true, stuck: [1] }], has_stuck_shutter: true, has_bkg_override: true }],
    programs: [{ program_slug: 'open', program_name: 'Open Survey' }],
    manifest: [
      { storage_key: 'data/products/nirspec/open_p1/open_p1_prism_clear_1_spec.fits', product_type: 'nirspec_spec', program_slug: 'open', archive_key: 'archive/aa/spec.fits', content_hash: 'aa', byte_state: 'stamped' },
      { storage_key: 'data/products/nirspec/open_p1/open_p1_prism_clear_1_spec.json', product_type: 'spectrum_json', program_slug: 'open', archive_key: 'archive/bb/spec.json', content_hash: 'bb', byte_state: 'copied' },
      { storage_key: 'data/products/nirspec/open_p1/open_p1_prism_clear_1_zfit.json', product_type: 'zfit', program_slug: 'open', archive_key: null, content_hash: 'cc', byte_state: 'pending' },
    ],
    line_fits: [], lines: [],
  };
  const make = () => workspace1(fakeReader('snapshot', tables));

  it('shows an object\'s counts, programs and gratings as the database scoped them, recomputing nothing', async () => {
    const r = await make().list({ ...list, viewMode: 'objects' });
    expect(r.spectra[0]).toMatchObject({ target_name: 'J1', n_targets: 1, n_spectra: 1, programs: ['open'], gratings: ['PRISM'], max_snr: 12 });
    const payload = await make().object('J1');
    expect(payload!.object).toMatchObject({ n_targets: 1, n_spectra: 1, programs: ['open'], gratings: ['PRISM'], max_snr: 12, redshift: 3.1 });
    expect(payload!.object.member_targets.map((m) => m.program_name)).toEqual(['Open Survey']);
    // the mark and the reduction details as the snapshot froze them
    expect(payload!.object.member_targets[0].spectra[0]).toMatchObject({
      do_not_use: true, do_not_use_note: 'Overlap', wave_min: 0.6, wave_max: 5.3, gap_min: null, extraction: 'optimal',
      exposures: [{ name: 'e1_nrs1', bkg: [2], bkg_override: true, stuck: [1] }],
    });
    // the row is the authority: a value the members would not give is shown as it is
    const odd = workspace1(fakeReader('snapshot', { ...tables, objects: [{ ...tables.objects[0], n_spectra: 7, gratings: ['G140M'] }] }));
    expect((await odd.list({ ...list, viewMode: 'objects' })).spectra[0]).toMatchObject({ n_spectra: 7, gratings: ['G140M'] });
  });

  it('sorts by the counts, S/N and exposure as the live browser does', async () => {
    const asked: (string | null | undefined)[] = [];
    const reader = fakeReader('snapshot', tables);
    const query = reader.query.bind(reader);
    reader.query = (table, opts) => { asked.push(opts?.sort); return query(table, opts); };
    for (const sortColumn of ['max_snr', 'max_exposure_time', 'n_spectra', 'n_targets'] as const) {
      asked.length = 0;
      await workspace1(reader).list({ ...list, viewMode: 'objects', sortColumn });
      expect(asked[0]).toBe(sortColumn);
    }
  });

  it('searches an object by the viewer\'s search text, as the live list does', async () => {
    const trees: unknown[] = [];
    const reader = fakeReader('snapshot', tables);
    const query = reader.query.bind(reader);
    reader.query = (table, opts) => { trees.push(opts?.tree); return query(table, opts); };
    const found = await workspace1(reader).list({ ...list, viewMode: 'objects', filters: { ...DEFAULT_FILTERS, search: 'open_p1' } });
    expect(trees[0]).toMatchObject({ col: 'search_text', op: 'ilike' });
    expect(found.spectra.map((s) => s.target_name)).toEqual(['J1']);
    const none = await workspace1(fakeReader('snapshot', tables)).list({ ...list, viewMode: 'objects', filters: { ...DEFAULT_FILTERS, search: 'secret' } });
    expect(none.spectra).toEqual([]);
  });

  it('names files by the archived copy, and only a copy that exists', async () => {
    const fitsPath = 'spectra/open_p1/open_p1_prism_clear_1_spec.fits';
    const payload = await make().object('J1');
    expect(payload!.sidecars[fitsPath]).toMatchObject({ has_spectrum: true, has_1d: false, has_zfit: false, has_lines: false });
    expect(payload!.plottable).toEqual([fitsPath]);
    expect(payload!.downloadable).toEqual([fitsPath]);
    expect(await make().sidecarKey(fitsPath, 'spectrum_1d')).toBe('archive/bb/spec.json');
    expect(await make().sidecarKey(fitsPath, 'zfit')).toBeNull();
    expect(await make().fits(fitsPath)).toEqual({ key: 'archive/aa/spec.fits' });
    // a spectrum the row rules hide has no files, whatever the manifest says
    expect(await make().fits('spectra/secret_p1/secret_p1_prism_clear_9_spec.fits')).toBeNull();
    expect(await make().sidecars('spectra/secret_p1/secret_p1_prism_clear_9_spec.fits')).toBeNull();
  });

  it('an object with no readable member is not shown', async () => {
    const hidden = workspace1(fakeReader('snapshot', { ...tables, targets: [], spectra: [] }));
    expect(await hidden.object('J1')).toBeNull();
  });
});

describe('the program and observation pages, from a source summary', () => {
  const summary = {
    programs: [{ slug: 'glass', program_name: 'GLASS', pi_name: 'T. Treu', cycle: 1, jwst_program_ids: [1324], target_count: 5, gratings: ['G140H'], fields: ['a2744'], observations: ['glass'], n_observations: 1, last_reduced_at: null },
               { slug: 'bare', target_count: 2, gratings: [], fields: ['uds'], observations: ['bare_p1'], n_observations: 1 }],
    observations: [{ observation: 'glass', program_slug: 'glass', field: 'a2744', gratings: ['G140H'], target_count: 5, spectrum_count: 15, total_size_bytes: 100, cfpipe_version: 'v0.3', n_pointings: 2 },
                   { observation: 'bare_p1', program_slug: 'bare', field: 'uds', gratings: [], target_count: 2, spectrum_count: 2, total_size_bytes: 10 }],
    fields: ['uds', 'a2744'], gratings: ['G140H'],
    totals: { n_programs: 2, n_observations: 2, n_targets: 7, n_spectra: 17, total_size_bytes: 110, latest_cfpipe_version: 'v0.3' },
  };

  it('names a program from the release when it carries the name, else by its slug', () => {
    const programs = programsOf(summary);
    expect(programs[0]).toMatchObject({ program_slug: 'glass', program_name: 'GLASS', pi_name: 'T. Treu', jwst_pids: [1324], is_public: true });
    expect(programs[1]).toMatchObject({ program_slug: 'bare', program_name: null, pi_name: null, jwst_pids: [] });
    expect(filterOptionsOf(summary).programs.map((p) => p.program_name)).toEqual(['GLASS', 'bare']);
    expect(filterOptionsOf(summary).fields).toEqual(['a2744', 'uds']);
    // a release has no photometry: the band menu is empty
    expect(filterOptionsOf(summary).photometry_bands).toEqual([]);
  });

  it('counts observations and pointings', () => {
    expect(observationsOf(summary).map((o) => [o.observation, o.program_name, o.pointing_count])).toEqual([['glass', 'GLASS', 2], ['bare_p1', null, 0]]);
    expect(overviewOf(summary)).toMatchObject({ n_programs: 2, n_observations: 2, n_pointings: 2, n_spectra: 17, latest_deployed_at: null });
  });

  it("a release's pointing rows become the pointings the pages draw; a snapshot's are passed as they are", () => {
    const outline = Array.from({ length: 32 }, (_, i) => String(i));      // a release schema holds a list as text
    const row = {
      pointing_id: 1, msa_metadata_id: 7, msa_metadata_file: 'jw_msa.fits', visit_ids: ['03073010001'], jwst_program_id: 3073,
      jwst_observation_ids: ['010'], ra: 3.58, dec: -30.37, position_angle: 251.8, gratings: ['PRISM'], filters: ['CLEAR'],
      n_exposures: 9, n_dithers: 3, exposure_time: 13130.4, date_obs_start: '2023-10-24T05:02:44', date_obs_end: '2023-10-24T09:31:12',
      footprint: outline,
    };
    const live = { msametid: 9, msametfl: 'x', ra_center: 1, dec_center: 2, pa_aper: 3, gratings: [], filters: [], jwst_program: 1,
                   jwst_obs_ids: [], n_exposures: 1, n_dithers: 1, exptime_total: 1, date_obs_start: '', date_obs_end: '', footprint: [] };
    const withRows = { ...summary, observations: [
      { ...summary.observations[0], pointings: [row, { pointing_id: 2, msa_metadata_id: 8, footprint: null }] },
      { ...summary.observations[1], pointings: [live] },
    ] };
    const [glass, bare] = observationsOf(withRows);
    expect(glass.pointing_count).toBe(2);
    expect(glass.pointings![0]).toEqual({
      msametid: 7, msametfl: 'jw_msa.fits', visit_ids: ['03073010001'], ra_center: 3.58, dec_center: -30.37, pa_aper: 251.8,
      gratings: ['PRISM'], filters: ['CLEAR'], jwst_program: 3073, jwst_obs_ids: ['010'], n_exposures: 9, n_dithers: 3,
      exptime_total: 13130.4, date_obs_start: '2023-10-24T05:02:44', date_obs_end: '2023-10-24T09:31:12',
      footprint: [0, 1, 2, 3].map((q) => [0, 1, 2, 3].map((c) => [q * 8 + c * 2, q * 8 + c * 2 + 1])),
    });
    expect(glass.pointings![1]).toMatchObject({ msametid: 8, footprint: [] });
    expect('visit_ids' in glass.pointings![1]).toBe(false);
    expect(bare.pointings).toEqual([live]);
    expect(overviewOf(withRows).n_pointings).toBe(3);
  });
});

describe('the filtered list as CSV', () => {
  it('writes every page of the list the adapter gives, quoted where needed', async () => {
    const { exportList, listCsv } = await import('./export');
    const tables = goldenTables(GOLDEN);
    const adapter = spectroscopy1(fakeReader('release', tables, { 'objects.spectra': (o, t) => t.spectra.filter((s) => s.object_id === o.object_id) }));
    const out = await exportList(adapter, { filters: DEFAULT_FILTERS, sortColumn: 'object_name', sortDirection: 'asc', viewMode: 'objects' });
    if ('error' in out) throw new Error(out.error);
    const lines = out.csv.trim().split('\n');
    expect(lines[0]).toBe('object_name,field,ra,dec,redshift,redshift_quality,redshift_auto,n_targets,n_spectra,programs,gratings,max_snr,max_exposure_time,spectrum_files');
    expect(lines).toHaveLength(tables.objects.length + 1);
    expect(out.rows).toBe(tables.objects.length);
    // the files of each object's spectra (#449)
    for (const o of tables.objects) {
      const names = tables.spectra.filter((s) => s.object_id === o.object_id).map((s) => `${s.spectrum_name}_spec.fits`).sort();
      expect(lines.find((l) => l.startsWith(`${o.object_name},`))!.split(',').at(-1)).toBe(names.join(';'));
    }
    expect(lines.slice(1).map((l) => l.split(',')[0]).sort()).toEqual(tables.objects.map((o) => String(o.object_name)).sort());
    const spectra = await exportList(adapter, { filters: DEFAULT_FILTERS, sortColumn: 'spectrum_name', sortDirection: 'asc', viewMode: 'spectra' });
    if ('error' in spectra) throw new Error(spectra.error);
    expect(spectra.csv.split('\n')[0].startsWith('spectrum_name,target_name,object_name,program,')).toBe(true);
    expect(spectra.rows).toBe(tables.spectra.length);
    // a filter the source cannot evaluate is an error, not an empty file
    expect(await exportList(adapter, { filters: { ...DEFAULT_FILTERS, list_ids: [1] }, sortColumn: 'object_name', sortDirection: 'asc', viewMode: 'objects' }))
      .toEqual({ error: expect.stringMatching(/lists/) });
    expect(listCsv([{ target_name: 'a,"b"', programs: ['x', 'y'], spectra: [] } as never], 'objects').split('\n')[1]).toBe('"a,""b""",,,,,,,,,x y,,,,');
  });
});

describe('the slit overlay of a release', () => {
  it('is the release\'s own shutters near the position, in the live overlay\'s shape', async () => {
    const tables = goldenTables(GOLDEN);
    const target = tables.shutters[0];
    const adapter = spectroscopy1(fakeReader('release', tables));
    const near = await adapter.shutters(String(target.field), Number(target.ra), Number(target.dec), 5);
    const want = tables.shutters.filter((s) => s.target_name === target.target_name);
    expect(near.map((s) => s.shutter_id).sort()).toEqual(want.map((s) => Number(s.shutter_id)).sort());
    expect(near[0]).toMatchObject({ target_name: target.target_name, observation: target.observation, ra: expect.any(Number), shutter_state: expect.stringMatching(/source|open/) });
    // another field at the same position has none
    expect(await adapter.shutters('no-such-field', Number(target.ra), Number(target.dec), 5)).toEqual([]);
  });

  it('is empty for a release from before the shutters table', async () => {
    const { shutters: _none, ...older } = goldenTables(GOLDEN);
    void _none;
    const reader = fakeReader('release', older);
    const query = reader.query;
    // the database refuses a table the release does not have
    reader.all = async (table, tree, max) => {
      if (!(table in older)) throw new QueryRejection(`no table ${table}`);
      return (await query(table, { tree, limit: max })).rows as never;
    };
    expect(await spectroscopy1(reader).shutters('a2744', 3.5, -30.3, 5)).toEqual([]);
  });
});

describe('the map overlays of a release', () => {
  const tables = goldenTables(GOLDEN);
  const field = String(tables.objects[0].field);
  const inField = (t: string) => tables[t].filter((r) => r.field === field);

  it('are the objects of the field, each with the targets of its spectra', async () => {
    const markers = await spectroscopy1(fakeReader('release', tables)).map!.markers(field);
    expect(markers.map((m) => m.object_name).sort()).toEqual(inField('objects').map((o) => o.object_name).sort());
    const o = inField('objects')[0];
    const targets = new Set(tables.spectra.filter((s) => s.object_id === o.object_id).map((s) => s.target_name));
    const marker = markers.find((m) => m.object_name === o.object_name)!;
    expect(marker).toMatchObject({ field, ra: Number(o.ra), dec: Number(o.dec), n_spectra: Number(o.n_spectra) });
    expect(new Set(marker.member_target_names)).toEqual(targets);
  });

  it('read every page of a large field', async () => {
    const many = Array.from({ length: 2300 }, (_, i) => ({ ...inField('objects')[0], object_id: i + 1, object_name: `J${i}` }));
    const markers = await spectroscopy1(fakeReader('release', { ...tables, objects: many, spectra: [] })).map!.markers(field);
    expect(new Set(markers.map((m) => m.object_name)).size).toBe(2300);
  });

  it('are the shutters in a box, or of the whole field', async () => {
    const map = spectroscopy1(fakeReader('release', tables)).map!;
    const all = inField('shutters');
    expect(await map.shutters(field, null)).toHaveLength(all.length);
    const [ra, dec] = [Number(all[0].ra), Number(all[0].dec)];
    const near = await map.shutters(field, { raMin: ra - 1e-6, raMax: ra + 1e-6, decMin: dec - 1e-6, decMax: dec + 1e-6 });
    expect(near.map((s) => s.shutter_id)).toContain(Number(all[0].shutter_id));
    expect(near.length).toBeLessThan(all.length);
  });

  it('name the objects a filter selects, and say why one is refused', async () => {
    const map = spectroscopy1(fakeReader('release', tables)).map!;
    const { objectIds } = await map.names({ ...DEFAULT_FILTERS, fields: [field] });
    expect(objectIds.sort()).toEqual(inField('objects').map((o) => o.object_name).sort());
    expect(await map.names({ ...DEFAULT_FILTERS, list_ids: [1] })).toEqual({ objectIds: [], error: expect.stringMatching(/lists/) });
  });

  it('have no shutters for a release from before that table', async () => {
    const reader = fakeReader('release', tables);
    reader.query = async () => { throw new QueryRejection('no table shutters'); };
    expect(await spectroscopy1(reader).map!.shutters(field, null)).toEqual([]);
  });

  it('are not drawn from a snapshot', () => {
    expect(workspace1(fakeReader('snapshot', {})).map).toBeUndefined();
  });
});

describe('the slit overlay of a snapshot', () => {
  // the snapshot's own table keeps the live column names (ra / dec)
  const shutter = (id: number, ra: number, dec: number, field = 'a2744') => ({
    shutter_id: id, field, observation: 'obs', target_name: `t${id}`, source_id: id, ra, dec, position_angle: 35,
    shutter_idx: 0, dither_id: 0, shutter_state: 'open', aperture_name: 'MSA', aperture_width_arcsec: 0.2, aperture_height_arcsec: 0.46,
  });
  const arcsec = 1 / 3600;
  const tables = { shutters: [
    shutter(1, 3.5, -30.3), shutter(2, 3.5 + 2 * arcsec, -30.3), shutter(3, 3.5 + 4.9 * arcsec, -30.3 + 4.9 * arcsec),
    shutter(4, 3.5 + 20 * arcsec, -30.3), shutter(5, 3.5, -30.3, 'egs'),
  ] };

  it('is the shutters frozen with the release near the position: a box, then the distance', async () => {
    const near = await workspace1(fakeReader('snapshot', tables)).shutters('a2744', 3.5, -30.3, 5);
    // 3 is inside the box and outside the radius; 4 is outside the box; 5 is another field's
    expect(near.map((s) => s.shutter_id).sort()).toEqual([1, 2]);
    expect(near[0]).toMatchObject({ target_name: 't1', ra: 3.5, dec: -30.3, shutter_state: 'open', aperture_name: 'MSA' });
  });

  it('is empty for a snapshot from before the shutters table', async () => {
    const reader = fakeReader('snapshot', {});
    reader.all = async () => { throw new QueryRejection('no table shutters'); };
    expect(await workspace1(reader).shutters('a2744', 3.5, -30.3, 5)).toEqual([]);
  });
});

describe('previous and next in the filtered list', () => {
  it('walks the list in its sort order, on either source', async () => {
    const tables = goldenTables(GOLDEN);
    const names = tables.objects.map((o) => String(o.object_name)).sort();
    const adapter = spectroscopy1(fakeReader('release', tables, { 'objects.spectra': (o, t) => t.spectra.filter((s) => s.object_id === o.object_id) }));
    const mid = await adapter.adjacent(names[1], { filters: DEFAULT_FILTERS, sortColumn: 'object_name', sortDirection: 'asc' });
    expect(mid).toEqual({ prev: names[0], next: names[2] ?? null, currentIndex: 2, total: names.length });
    const first = await adapter.adjacent(names[0], { filters: DEFAULT_FILTERS, sortColumn: 'object_name', sortDirection: 'desc' });
    expect(first).toMatchObject({ next: null, currentIndex: names.length });
    // an object the filters leave out has no place in the list
    expect(await adapter.adjacent('no-such-object', { filters: DEFAULT_FILTERS, sortColumn: 'object_name', sortDirection: 'asc' }))
      .toEqual({ prev: null, next: null, currentIndex: 0, total: 0 });
  });
});

describe('the measurement columns and the bulk files of a release list', () => {
  const tables = goldenTables(GOLDEN);
  const joins: Joins = {
    'objects.spectra': (o, t) => t.spectra.filter((s) => s.object_id === o.object_id),
    'objects.lines': (o, t) => t.lines.filter((l) => t.spectra.some((s) => s.spectrum_id === l.spectrum_id && s.object_id === o.object_id)),
    'lines.line_fits': (l, t) => t.line_fits.filter((f) => f.spectrum_id === l.spectrum_id),
  };
  const make = () => spectroscopy1(fakeReader('release', tables, joins));

  it('shows a line\'s S/N (the best member spectrum\'s), and no band column', async () => {
    const line = tables.lines.find((l) => typeof l.snr === 'number') as Row;
    const spectrum = tables.spectra.find((s) => s.spectrum_id === line.spectrum_id) as Row;
    const r = await make().list({ ...list, viewMode: 'objects', filters: { ...DEFAULT_FILTERS, show_lines: [String(line.line)], show_bands: ['f444w'] } });
    const row = r.spectra.find((o) => o.target_id === spectrum.object_id)!;
    const best = Math.max(...tables.lines
      .filter((l) => l.line === line.line && tables.spectra.some((s) => s.spectrum_id === l.spectrum_id && s.object_id === spectrum.object_id))
      .map((l) => Number(l.snr)));
    expect(row.line_columns?.[String(line.line)].snr).toBe(best);
    // a shown band (an address from the live catalog) adds nothing: a release has no photometry
    expect(r.spectra.every((o) => o.band_columns == null && o.band_mag == null)).toBe(true);
    // nothing asked for, nothing computed
    const plain = await make().list({ ...list, viewMode: 'objects' });
    expect(plain.spectra[0].line_columns ?? null).toBeNull();
  });

  it('lists the FITS of the filtered objects, and counts before it lists', async () => {
    const all = await make().listFits({ filters: DEFAULT_FILTERS, viewMode: 'objects', sortColumn: 'object_name', sortDirection: 'asc' }, 500);
    if ('error' in all) throw new Error(all.error);
    expect(all.total).toBe(tables.spectra.length);
    expect(all.files.map((f) => f.path).sort()).toEqual(tables.files.filter((f) => f.product_type === 'nirspec_spec').map((f) => String(f.path)).sort());
    expect(all.files.every((f) => 'url' in f && /\/public\/[0-9a-f]{64}\//.test(f.url))).toBe(true);
    const tooMany = await make().listFits({ filters: DEFAULT_FILTERS, viewMode: 'spectra', sortColumn: 'spectrum_name', sortDirection: 'asc' }, 2);
    expect(tooMany).toEqual({ files: [], total: 3 });
  });
});

describe('sorting by a measurement', () => {
  it('a release sorts by its lines; a band sort (no photometry) is the default sort', async () => {
    const reader = fakeReader('release', goldenTables(GOLDEN));
    const a = spectroscopy1(reader);
    const sorts = async (sortColumn: string, sortDirection: 'asc' | 'desc') => {
      reader.calls.length = 0;
      await a.list({ ...list, viewMode: 'objects', sortColumn: sortColumn as never, sortDirection });
      const c = reader.calls.find((x) => x.table === 'objects')!;
      return [c.options.sort, c.options.direction];
    };
    expect(await sorts('line_snr:Halpha', 'desc')).toEqual(['max:lines.snr:line=Halpha', 'desc']);
    expect(await sorts('band_mag:f444w', 'asc')).toEqual(['object_name', 'asc']);
    expect(await sorts('band_snr:F444W', 'desc')).toEqual(['object_name', 'desc']);
    expect(await sorts('photo_z', 'asc')).toEqual(['object_name', 'asc']);
    // a key that is not a plain name never reaches the query
    expect(await sorts("line_snr:x'; drop", 'asc')).toEqual(['object_name', 'asc']);
  });

  it('a snapshot sorts by its lines; a band or Photo-z sort is the default sort', async () => {
    const reader = fakeReader('snapshot', { objects: [], targets: [], spectra: [], programs: [] });
    const a = workspace1(reader);
    await a.list({ ...list, viewMode: 'objects', sortColumn: 'band_mag:f444w' as never, sortDirection: 'asc' });
    expect(reader.calls[0].options).toMatchObject({ sort: 'object_name', direction: 'asc' });
    reader.calls.length = 0;
    await a.list({ ...list, viewMode: 'objects', sortColumn: 'photo_z' as never, sortDirection: 'desc' });
    expect(reader.calls[0].options).toMatchObject({ sort: 'object_name', direction: 'desc' });
    reader.calls.length = 0;
    await a.list({ ...list, viewMode: 'spectra', sortColumn: 'line_snr:Halpha' as never, sortDirection: 'desc' });
    expect(reader.calls[0].options).toMatchObject({ sort: 'max:lines.snr:line=Halpha', direction: 'desc' });
  });
});

describe('a release and its proprietary data carry no photometry', () => {
  const PHOTOMETRY_TABLE = /^(catalog_matches|photometry)/;
  const PHOTOMETRY_WORD = /photo_z|has_photometry|photometry|catalog_matches/;
  // the golden release without any photometry table: a read of one would throw
  const release = Object.fromEntries(Object.entries(goldenTables(GOLDEN)).filter(([t]) => !PHOTOMETRY_TABLE.test(t)));
  const snapshot = {
    objects: [{ object_id: 1, object_name: 'J1', field: 'uds', ra: 34.4, dec: -5.2, n_targets: 1, n_spectra: 1, programs: ['open'], gratings: ['PRISM'] }],
    targets: [{ target_id: 10, target_name: 'open_1', object_id: 1, program_slug: 'open', observation: 'open_p1', field: 'uds', ra: 34.4, dec: -5.2 }],
    spectra: [{ spectrum_id: 100, spectrum_name: 'open_p1_prism_clear_1', target_name: 'open_1', grating: 'PRISM', fits_path: 'spectra/open_p1/open_p1_prism_clear_1_spec.fits', program_slug: 'open', observation: 'open_p1' }],
    programs: [{ program_slug: 'open', program_name: 'Open Survey' }], manifest: [], line_fits: [], lines: [],
  };
  const joins: Joins = { 'objects.spectra': (o, t) => t.spectra.filter((s) => s.object_id === o.object_id) };
  // what a live address may still carry: shown bands, a band sort
  const asked = { ...list, filters: { ...DEFAULT_FILTERS, show_bands: ['f444w'] }, sortColumn: 'band_mag:f444w' as never };

  for (const [name, make, objectName] of [
    ['release', () => fakeReader('release', release, joins), String(release.objects[0].object_name)],
    ['snapshot', () => fakeReader('snapshot', snapshot), 'J1'],
  ] as const) {
    it(`${name}: the list, filter options and object page read no photometry table or column`, async () => {
      const reader = make();
      const adapter = name === 'release' ? spectroscopy1(reader) : workspace1(reader);
      for (const viewMode of ['objects', 'spectra'] as const) {
        const r = await adapter.list({ ...asked, viewMode });
        expect(r.error).toBeUndefined();
        expect(r.spectra.length).toBeGreaterThan(0);
        for (const row of r.spectra) {
          expect(row.photo_z).toBeUndefined();
          expect(row.has_photometry).toBeUndefined();
          expect(row.band_columns ?? null).toBeNull();
        }
      }
      const payload = await adapter.object(objectName);
      expect(payload?.object).toMatchObject({ has_photometry: false, photo_z: null });
      expect(await adapter.filterOptions()).toMatchObject({ photometry_bands: [] });
      expect(reader.calls.length).toBeGreaterThan(0);
      for (const c of reader.calls) {
        expect(c.table).not.toMatch(PHOTOMETRY_TABLE);
        expect(JSON.stringify(c.options)).not.toMatch(PHOTOMETRY_WORD);
      }
      expect('pz' in adapter).toBe(false);
    });

    it(`${name}: a photometry filter is refused with a sentence, never sent`, async () => {
      const reader = make();
      const adapter = name === 'release' ? spectroscopy1(reader) : workspace1(reader);
      for (const filters of [
        { ...DEFAULT_FILTERS, band: 'f444w', band_mag_max: 27 },
        { ...DEFAULT_FILTERS, has_photometry: true },
        { ...DEFAULT_FILTERS, conditions: [{ col: 'photo_z', op: 'gte', v: 2 }] },
        { ...DEFAULT_FILTERS, conditions: [{ exists: 'catalog_matches' }] },
      ]) {
        const r = await adapter.list({ ...list, viewMode: 'objects', filters: filters as never });
        expect(r.error).toBe('A release has no photometry.');
        expect(r.spectra).toEqual([]);
      }
      expect(reader.calls).toEqual([]);
    });
  }
});
