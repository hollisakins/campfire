"""The align phase and the reference-catalog build (``orchestrate``): process
never aligns, align fits each filter's visits to the catalog the config names
and ties them, the tie rewrites only the visits that moved, and
``refcat build`` is separate and writes nothing to the exposures."""

from __future__ import annotations

import os
from types import SimpleNamespace

import numpy as np
import pytest
from astropy.io import fits
from astropy.table import Table

from campfire_pipeline.imaging.align import run as align_run
from campfire_pipeline.nircam import flags, orchestrate
from campfire_pipeline.nircam.align import tie as tie_mod
from campfire_pipeline.nircam.field import Field
from campfire_pipeline.nircam.refcat import reference

FILTERS = ['f115w', 'f277w', 'f444w']
_APPLY_TIE_WORKER = align_run._apply_tie_worker     # ``tie_env`` replaces it


def _field(tmp_path, tiles=None):
    f = Field(name='fld', filters=list(FILTERS), files=['jw01727*'],
              tangent_point=(150.0, 2.0), tiles=tiles or {})
    f.setup_workspace(campfire_root=str(tmp_path))
    return f


def _config(**align):
    return {'nircam': {'align': {'enabled': True, 'absolute': 'abs.ecsv',
                                 **align}}}


def _touch(field, name):
    path = os.path.join(field.refcat_dir, name)
    os.makedirs(field.refcat_dir, exist_ok=True)
    open(path, 'w').close()
    return path


# --- which catalog -----------------------------------------------------------

def test_align_uses_the_reference_catalog_when_named_else_the_absolute(tmp_path):
    f = _field(tmp_path)
    d = f.refcat_dir
    absolute = _touch(f, 'abs.ecsv')
    resolve = orchestrate._resolve_align_refcat
    assert resolve({'absolute': 'abs.ecsv'}, d) == absolute
    assert resolve({'refcat': 'abs.ecsv'}, d) == absolute        # the older key
    # a reference catalog lying in the directory is not picked up on its own
    built = _touch(f, 'fld_reference.ecsv')
    assert resolve({'absolute': 'abs.ecsv'}, d) == absolute
    assert resolve({'absolute': 'abs.ecsv',
                    'reference': 'fld_reference.ecsv'}, d) == built
    assert orchestrate.align_catalogs(
        {'absolute': 'abs.ecsv', 'reference': 'fld_reference.ecsv'}, d) == \
        (absolute, built)


def test_a_named_catalog_that_is_missing_is_an_error_not_a_fallback(tmp_path):
    f = _field(tmp_path)
    _touch(f, 'abs.ecsv')
    with pytest.raises(FileNotFoundError, match='reference catalog'):
        orchestrate._resolve_align_refcat(
            {'absolute': 'abs.ecsv', 'reference': 'gone.ecsv'}, f.refcat_dir)
    with pytest.raises(FileNotFoundError, match='absolute catalog'):
        orchestrate._resolve_align_refcat({'absolute': 'gone.ecsv'}, f.refcat_dir)
    with pytest.raises(ValueError, match='names no catalog'):
        orchestrate._resolve_align_refcat({}, f.refcat_dir)
    # the layout of the earlier design, where `reference` was a settings table
    with pytest.raises(ValueError, match='older layout'):
        orchestrate._resolve_align_refcat(
            {'absolute': 'abs.ecsv', 'reference': {'enabled': True}}, f.refcat_dir)


# --- phases --------------------------------------------------------------------

def test_process_never_aligns(tmp_path, monkeypatch):
    f = _field(tmp_path)
    steps = [n for n, _ in orchestrate.PROCESS_STEPS]
    assert 'jhat' not in steps and 'align' not in steps and 'wcs_shift' in steps

    order = []
    monkeypatch.setattr(orchestrate, 'PROCESS_STEPS', [('bkg', 'CFP_BKG')])
    monkeypatch.setitem(orchestrate._RUNNERS, 'bkg',
                        lambda field, config, filt, *a, **k: order.append(filt))
    monkeypatch.setattr(orchestrate, 'run_align',
                        lambda *a, **k: order.append('align'))
    monkeypatch.setattr(orchestrate, '_scan_status', lambda *a, **k: None)
    import campfire_pipeline.nircam.prefetch as prefetch
    monkeypatch.setattr(prefetch, 'prefetch_process_references',
                        lambda *a, **k: None)
    orchestrate.run_process(f, _config())
    assert order == FILTERS


@pytest.fixture
def stages(monkeypatch):
    """Record what run_align does per filter; ``solved`` is how many pools the
    stand-in for stage 1 reports as solved."""
    log, solved = [], {}

    def fake_align(field, config, filt, n, overwrite, status, tiles=None,
                   refcat_path=None):
        log.append(('fit', filt, os.path.basename(refcat_path), tiles))
        return solved.get(filt, 0)

    def fake_tie(field, align_cfg, filt, refcat_path, n, force=False,
                 version=None):
        log.append(('tie', filt, os.path.basename(refcat_path), force))

    monkeypatch.setattr(align_run, '_run_align', fake_align)
    monkeypatch.setattr(align_run, '_tie_filter', fake_tie)
    monkeypatch.setattr(align_run, '_scan_status', lambda *a, **k: None)
    return SimpleNamespace(log=log, solved=solved)


def test_align_fits_then_ties_one_filter_at_a_time(tmp_path, stages):
    f = _field(tmp_path)
    _touch(f, 'abs.ecsv')
    stages.solved['f277w'] = 3
    orchestrate.run_align(f, _config())
    assert stages.log == [
        ('fit', 'f115w', 'abs.ecsv', None), ('tie', 'f115w', 'abs.ecsv', False),
        # a visit was (re)fitted to the catalog: the tie is redone regardless
        ('fit', 'f277w', 'abs.ecsv', None), ('tie', 'f277w', 'abs.ecsv', True),
        ('fit', 'f444w', 'abs.ecsv', None), ('tie', 'f444w', 'abs.ecsv', False),
    ]
    # every filter is handled the same way, whatever the build's filter list
    del stages.log[:]
    _touch(f, 'ref.ecsv')
    orchestrate.run_align(f, _config(reference='ref.ecsv',
                                     build={'filters': ['f444w']}),
                          filters=['f115w', 'f444w'], overwrite=True)
    assert stages.log == [
        ('fit', 'f115w', 'ref.ecsv', None), ('tie', 'f115w', 'ref.ecsv', True),
        ('fit', 'f444w', 'ref.ecsv', None), ('tie', 'f444w', 'ref.ecsv', True),
    ]


def test_tie_visits_false_stops_after_the_per_visit_fit(tmp_path, stages):
    f = _field(tmp_path)
    _touch(f, 'abs.ecsv')
    orchestrate.run_align(f, _config(tie_visits=False))
    assert [s[0] for s in stages.log] == ['fit'] * 3


def test_the_jwst_engines_are_an_error(tmp_path):
    orchestrate._require_campfire_engine({}, 'outlier')
    orchestrate._require_campfire_engine({'implementation': 'campfire'}, 'resample')
    with pytest.raises(ValueError, match='retired'):
        orchestrate._require_campfire_engine({'implementation': 'jwst'}, 'outlier')


# --- the tie of one filter ---------------------------------------------------------

def _exposure(visit, n):
    return dict(name=f'{visit}_02101_{n:05d}_nrcalong', visit=visit,
                exposure=f'{visit}_02101_{n:05d}', module='a', filt='f444w',
                mjd=60000.0, ra=np.full(1, 150.0), dec=np.full(1, 2.0),
                mag=np.zeros(1), snr=np.full(1, 100.0), tie_map=None)


def _units(shifts):
    t = Table(dict(
        unit=[f'{v}:f444w' for v in shifts], visit=list(shifts),
        ra_center=np.full(len(shifts), 150.0), dec_center=np.full(len(shifts), 2.0),
        dx_mas=list(shifts.values()), dy_mas=np.zeros(len(shifts)),
        xx=np.zeros(len(shifts)), xy=np.zeros(len(shifts)),
        yx=np.zeros(len(shifts)), yy=np.zeros(len(shifts)),
        max_shift_mas=np.abs(list(shifts.values()))))
    t.meta.update(ra0=150.0, dec0=2.0)
    return t


@pytest.fixture
def tie_env(tmp_path, monkeypatch):
    f = _field(tmp_path)
    refcat = _touch(f, 'abs.ecsv')
    with open(refcat, 'w') as fh:
        fh.write('catalog v1')
    env = SimpleNamespace(field=f, refcat=refcat, ties=0, applied=[],
                          shifts={'jw01727001001': 4.0, 'jw01727002001': 0.04},
                          exposures=None)
    d = f.filter_dir('f444w')
    os.makedirs(d, exist_ok=True)
    env.paths = {}
    for visit in env.shifts:
        for n in (1, 2):
            e = _exposure(visit, n)
            path = os.path.join(d, e['name'] + '.fits')
            open(path, 'w').close()
            env.paths[path] = e

    def read(paths, snr_min, n_processes, untie=False):
        assert untie            # the align phase ties from pre-tie positions
        return [(p, env.paths[p]) for p in paths if p in env.paths]

    def fake_tie_field(exposures, refcat, field_name='', config=None):
        env.ties += 1
        env.exposures = [e['name'] for e in exposures]
        return SimpleNamespace(units=_units(env.shifts), stats={'n_units': 2})

    def apply(path, wcs_map, refcat_hash, version=None):
        env.applied.append((os.path.basename(path), wcs_map['dx'], refcat_hash))

    monkeypatch.setattr(align_run, '_read_tie_exposures', read)
    monkeypatch.setattr(tie_mod, 'tie_field', fake_tie_field)
    monkeypatch.setattr(align_run, '_apply_tie_worker', apply)
    import campfire_pipeline.nircam.refcat.io as refio
    monkeypatch.setattr(refio, 'read_refcat', lambda path: Table())
    return env


def _tie(env, **kw):
    return orchestrate._tie_filter(env.field, {}, 'f444w', env.refcat, 1, **kw)


def test_a_visit_already_carrying_its_map_is_left_alone(tie_env):
    from campfire_pipeline.nircam.align import tiemap
    # both exposures of the 4 mas visit already carry that map; one exposure of
    # the other visit carries a map 1 mas away from the new one
    for path, e in tie_env.paths.items():
        m = tiemap.unit_maps(_units(tie_env.shifts))[tie_mod.unit_key_of(e)]
        if e['visit'] == 'jw01727001001':
            e['tie_map'] = dict(m)
        elif e['name'].endswith('00002_nrcalong'):
            e['tie_map'] = dict(m, dx=m['dx'] + 1.0)
    units = _tie(tie_env)
    # the whole of the second visit is rewritten, so its exposures stay together
    assert sorted(n for n, _, _ in tie_env.applied) == [
        'jw01727002001_02101_00001_nrcalong.fits',
        'jw01727002001_02101_00002_nrcalong.fits']
    assert list(units['applied']) == [False, True]
    assert units['change_mas'][0] == 0.0
    assert units['change_mas'][1] == pytest.approx(1.0, abs=1e-6)


def test_the_tie_rewrites_only_the_visits_that_moved(tie_env):
    units = _tie(tie_env)
    rc = orchestrate._refcat_hash(tie_env.refcat)
    # 4 mas: both exposures of the visit rewritten; 0.04 mas: left as they are
    assert sorted(tie_env.applied) == [
        ('jw01727001001_02101_00001_nrcalong.fits', 4.0, rc),
        ('jw01727001001_02101_00002_nrcalong.fits', 4.0, rc)]
    assert list(units['applied']) == [True, False]
    state = Table.read(orchestrate.tie_state_path(tie_env.field, 'f444w'),
                       format='ascii.ecsv')
    assert state.meta['n_exposures'] == 4 and state.meta['refcat_rc'] == rc


def test_the_tie_is_redone_only_when_what_it_depends_on_changed(tie_env):
    _tie(tie_env)
    assert tie_env.ties == 1
    assert _tie(tie_env) is None and tie_env.ties == 1          # nothing changed
    _tie(tie_env, force=True)                                   # a visit re-fitted
    assert tie_env.ties == 2

    # a reviewer exclusion changes the set of exposures: the tie is redone,
    # without the excluded exposure
    gone = 'jw01727002001_02101_00002_nrcalong'
    tie_env.field.excluded_exposures = {'f444w': [gone]}
    _tie(tie_env)
    assert tie_env.ties == 3 and gone not in tie_env.exposures
    assert len(tie_env.exposures) == 3

    # a different catalog
    with open(tie_env.refcat, 'w') as fh:
        fh.write('catalog v2')
    _tie(tie_env)
    assert tie_env.ties == 4
    # a setting of the tie
    orchestrate._tie_filter(tie_env.field, {'tie': {'sig_catalog': 5.0}},
                            'f444w', tie_env.refcat, 1)
    assert tie_env.ties == 5


def test_an_interrupted_tie_leaves_no_record(tie_env, monkeypatch):
    # a full disk is not about one exposure: it stops the run
    from campfire_pipeline.imaging.align import apply as apply_mod

    def boom(*a, **k):
        raise OSError(28, 'No space left on device')
    monkeypatch.setattr(align_run, '_apply_tie_worker', _APPLY_TIE_WORKER)
    monkeypatch.setattr(apply_mod, 'apply_tie_map', boom)
    with pytest.raises(OSError):
        _tie(tie_env)
    assert not os.path.exists(orchestrate.tie_state_path(tie_env.field, 'f444w'))


def test_an_exposure_its_map_cannot_be_applied_to_does_not_stop_the_tie(
        tie_env, monkeypatch, capsys):
    # #735: one exposure with an unusable WCS aborted the whole align run.
    from campfire_pipeline.imaging.align import apply as apply_mod
    tie_env.shifts['jw01727002001'] = 5.0           # both visits move
    bad = 'jw01727001001_02101_00001_nrcalong.fits'
    applied, restored = [], []

    def apply_tie_map(path, wcs_map, refcat_hash):
        if os.path.basename(path) == bad:
            raise ValueError('singular WCS')
        applied.append(os.path.basename(path))

    monkeypatch.setattr(align_run, '_apply_tie_worker', _APPLY_TIE_WORKER)
    monkeypatch.setattr(apply_mod, 'apply_tie_map', apply_tie_map)
    monkeypatch.setattr(apply_mod, 'restore_prealign', lambda path, version:
                        restored.append((os.path.basename(path), version)))
    units = _tie(tie_env, version='1.2.3')
    assert len(applied) == 3 and bad not in applied     # the others went on
    assert restored == [(bad, '1.2.3')]
    assert list(units['applied']) == [True, True]
    out = capsys.readouterr().out
    assert 'singular WCS' in out
    # listed with the visit it belongs to, as the per-visit fit's rejects are
    warning = out[out.index('FAILED alignment'):]
    assert '(1 of 2 detector(s))' in warning and bad in warning

    # not a finished tie: the next run makes it again with nothing else changed
    monkeypatch.setattr(apply_mod, 'apply_tie_map', lambda *a: None)
    assert _tie(tie_env) is not None and tie_env.ties == 2
    assert _tie(tie_env) is None and tie_env.ties == 2


# --- the reference catalog build -----------------------------------------------

def test_reference_tiles_are_the_default_grids(tmp_path):
    tile = {'crval': [150.0, 2.0], 'rotation': 0.0,
            '30mas': {'crpix': [50, 50], 'naxis': [100, 100]}}
    f = _field(tmp_path, tiles={'A1': dict(tile), 'A2': dict(tile),
                                'wide': dict(tile)})
    # a field built without a fields file has no grids: every tile
    assert orchestrate._reference_tiles(f) == ['A1', 'A2', 'wide']
    f.grids = {'cw': {'tiles': ['A1', 'A2']}, 'wide': {'tiles': ['wide']}}
    f.default_grid = 'cw'
    assert orchestrate._reference_tiles(f) == ['A1', 'A2']


def test_build_settings_and_per_row_position_errors():
    assert reference.settings({'build': {'filters': 'F444W'}})['filters'] == ['f444w']
    assert reference.settings({})['filters'] == ['f277w', 'f356w', 'f444w']
    nan = np.nan
    absolute = Table(dict(
        RA=[150.0, 150.1, 150.2], DEC=[2.0, 2.0, 2.0], mag=[20.0, 20.0, 15.0],
        mag_err=[0.1, 0.1, 0.01], ref_epoch=[nan, nan, 2016.0],
        pmra=[nan, nan, 5.0], pmdec=[nan, nan, -3.0]))
    extracted = Table(dict(RA=[150.0 + 1e-5, 150.05], DEC=[2.0, 2.0],
                           mag=[21.0, 22.0], mag_err=[0.1, 0.1]))
    merged, info = reference.merge_with_absolute(
        extracted, absolute, sig_extracted=5.0, sig_absolute=60.0)
    by = {s: np.asarray(merged['pos_err'])[np.asarray(merged['source']) == s]
          for s in ('star', 'mosaic', 'absolute')}
    assert np.all(by['mosaic'] == 5.0) and len(by['mosaic']) == 2
    assert np.all(by['absolute'] == 60.0) and len(by['absolute']) == 1
    assert np.all(~np.isfinite(by['star']))          # the tie uses their PM errors
    assert info['pos_err_mas'] == {'mosaic': 5.0, 'absolute': 60.0}


def _write(path, value=1.0):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    hdul = fits.HDUList([fits.PrimaryHDU(),
                         fits.ImageHDU(np.full((4, 4), value, np.float32),
                                       name='SCI'),
                         fits.ImageHDU(np.zeros((4, 4), np.uint32), name='DQ')])
    hdul[0].header['CFP_ALGN'] = 'dof=general res=0.01 n=30 rc=abc'
    hdul.writeto(path, overwrite=True)


def test_scratch_view_keeps_its_flags_apart_and_never_writes_an_exposure(tmp_path):
    f = _field(tmp_path)
    names = ['jw01727001001_02101_00001_nrcalong.fits',
             'jw01727001001_02101_00002_nrcalong.fits']
    canon = [os.path.join(f.filter_dir('f444w'), n) for n in names]
    for p in canon:
        _write(p)
    before = [(os.stat(p).st_mtime_ns, open(p, 'rb').read()) for p in canon]

    scratch = str(tmp_path / 'scratch')
    view = f.scratch_view(scratch, ['f444w'])
    assert f.scratch_dir is None and f.filter_dir('f444w') != view.filter_dir('f444w')
    links = view.get_exposure_files('f444w')
    assert [os.path.basename(p) for p in links] == names
    assert all(os.path.islink(p) for p in links)
    assert view.bad_pixel_dir != f.bad_pixel_dir and view.refcat_dir == f.refcat_dir

    # The view's combine: flag files in the scratch tree, carrying the build's
    # WCS correction; the field's own work directory is not touched.
    m = dict(ra0=150.0, dec0=2.0, rac=150.0, decc=2.0, dx=1.0, dy=2.0,
             xx=0.0, xy=0.0, yx=0.0, yy=0.0)
    admitted = view.prepare_flags('f444w', exclude_not_aligned=True,
                                  wcs_maps={n: m for n in names})
    assert admitted == links
    work = view.filter_dir('f444w', work=True)
    assert work.startswith(scratch) and len(os.listdir(work)) == 2
    assert flags.read_map(work, links[0]) == m
    flags.write_plane(work, links[0], 'OUT', np.ones((4, 4), np.uint32), 'x')
    own = f.filter_dir('f444w', work=True)
    assert not os.path.isdir(own) or not os.listdir(own)
    assert [(os.stat(p).st_mtime_ns, open(p, 'rb').read()) for p in canon] == before
    assert all(os.path.islink(p) for p in view.get_exposure_files('f444w'))

    # An exposure excluded since the last call loses its link and its flags.
    f.excluded_exposures = {'f444w': [names[1].removesuffix('.fits')]}
    view = f.scratch_view(scratch, ['f444w'])
    assert [os.path.basename(p) for p in view.get_exposure_files('f444w')] == names[:1]
    view.prepare_flags('f444w', wcs_maps={n: m for n in names})
    assert len(os.listdir(work)) == 1
    assert flags.has_step(work, links[0], 'CFP_OUT')       # kept: nothing changed


def test_build_writes_a_catalog_and_nothing_else(tmp_path, monkeypatch):
    """The staging of ``refcat build`` with the heavy parts stood in: the joint
    solution goes to the scratch flag files, the exposures are never written,
    the catalog carries per-row errors, and the scratch tree is removed."""
    tile = {'crval': [150.0, 2.0], 'rotation': 0.0,
            '30mas': {'crpix': [50, 50], 'naxis': [100, 100]}}
    f = _field(tmp_path, tiles={'A1': dict(tile), 'A2': dict(tile)})
    f.fiducial_tiles = ['A1', 'A2']
    refs = ['f277w', 'f444w']
    config = _config(build={'filters': refs, 'sig_extracted': 4.0},
                     tie={'sig_catalog': 50.0})
    nan = np.nan
    absolute = Table(dict(RA=[150.3], DEC=[2.3], mag=[20.0], mag_err=[0.1]))
    os.makedirs(f.refcat_dir, exist_ok=True)
    absolute.write(os.path.join(f.refcat_dir, 'abs.ecsv'), format='ascii.ecsv')

    canon = {}
    for filt in refs:
        for visit in ('jw01727001001', 'jw01727002001'):
            p = os.path.join(f.filter_dir(filt), f'{visit}_02101_00001_nrcalong.fits')
            _write(p)
            canon[p] = dict(_exposure(visit, 1), filt=filt)
    before = {p: open(p, 'rb').read() for p in canon}

    def read(paths, snr_min, n_processes, untie=False):
        assert not untie        # the build starts from the exposures as they are
        return [(p, canon[p]) for p in paths]

    def fake_tie_field(exposures, refcat, field_name='', config=None):
        keys = sorted({tie_mod.unit_key_of(e) for e in exposures})
        t = Table(dict(
            unit=keys, ra_center=np.full(len(keys), 150.0),
            dec_center=np.full(len(keys), 2.0),
            dx_mas=np.arange(len(keys), dtype=float), dy_mas=np.zeros(len(keys)),
            xx=np.zeros(len(keys)), xy=np.zeros(len(keys)),
            yx=np.zeros(len(keys)), yy=np.zeros(len(keys)),
            max_shift_mas=np.zeros(len(keys))))
        t.meta.update(ra0=150.0, dec0=2.0)
        return SimpleNamespace(units=t, stats={'n_units': len(keys)})

    seen = dict(maps={}, resample=[], scratch=None)

    def fake_flags_step(view, config, filt, n, overwrite, status, **k):
        work = view.filter_dir(filt, work=True)
        seen['scratch'] = view.scratch_dir
        for p in view.get_exposure_files(filt, work=True):
            seen['maps'][(filt, os.path.basename(p)[:13])] = flags.read_map(work, p)['dx']
            flags.write_plane(work, p, 'OUT', np.zeros((4, 4), np.uint32), 'x')

    def fake_resample(view, config, filt, n, overwrite, status, version, tiles=None):
        seen['resample'].append((filt, tuple(tiles)))
        for kind in ('sci', 'err'):
            _write(os.path.join(view.filter_dir(filt),
                                f'mosaic_nircam_{filt}_fld_30mas_{tiles[0]}_{kind}.fits'))

    def fake_extract(sci, **k):
        i = 1 if '_A2_' in sci else 0
        return Table(dict(RA=[150.0 + 0.01 * i], DEC=[2.0], mag=[21.0],
                          mag_err=[0.1])), {}

    monkeypatch.setattr(orchestrate, '_read_tie_exposures', read)
    monkeypatch.setattr(tie_mod, 'tie_field', fake_tie_field)
    monkeypatch.setattr(orchestrate, '_run_bad_pixel', lambda *a, **k: None)
    monkeypatch.setattr(orchestrate, '_run_outlier', fake_flags_step)
    monkeypatch.setattr(orchestrate, '_run_resample', fake_resample)
    monkeypatch.setattr(reference, 'stack_mosaics',
                        lambda pairs, sci, err: (os.makedirs(os.path.dirname(sci), exist_ok=True),
                                                 open(sci, 'w').close()))
    import campfire_pipeline.nircam.refcat.extract as extract
    monkeypatch.setattr(extract, 'extract_from_mosaic', fake_extract)
    logged = []
    monkeypatch.setattr(orchestrate, 'log', logged.append)

    out = orchestrate.build_reference_catalog(f, config)

    assert os.path.basename(out) == 'fld_reference.ecsv'
    # one map per visit and filter, from the joint solve, in the scratch flags
    assert seen['maps'] == {('f277w', 'jw01727001001'): 0.0,
                            ('f444w', 'jw01727001001'): 1.0,
                            ('f277w', 'jw01727002001'): 2.0,
                            ('f444w', 'jw01727002001'): 3.0}
    assert seen['resample'] == [('f277w', ('A1',)), ('f444w', ('A1',)),
                                ('f277w', ('A2',)), ('f444w', ('A2',))]
    cat = Table.read(out, format='ascii.ecsv')
    src = np.asarray(cat['source']).astype(str)
    assert sorted(src) == ['absolute', 'mosaic', 'mosaic']
    assert set(np.asarray(cat['pos_err'])[src == 'mosaic']) == {4.0}
    assert set(np.asarray(cat['pos_err'])[src == 'absolute']) == {50.0}
    # nothing written to the exposures, nothing left in the field's own trees
    assert {p: open(p, 'rb').read() for p in canon} == before
    assert 'nircam_work' in seen['scratch'] and not os.path.exists(seen['scratch'])
    for filt in refs:
        assert not [n for n in os.listdir(f.filter_dir(filt)) if n.startswith('mosaic')]
        own = f.filter_dir(filt, work=True)
        assert not os.path.isdir(own) or not os.listdir(own)
    # it says how to use the catalog, and does not edit the config
    assert any('reference = "fld_reference.ecsv"' in line for line in logged)

    # an existing catalog is only replaced on request
    with pytest.raises(FileExistsError):
        orchestrate.build_reference_catalog(f, config)
    orchestrate.build_reference_catalog(f, config, overwrite=True)

    # Tiles left in scratch by an earlier build are reused only while the
    # exposures and settings are the same.
    orchestrate.build_reference_catalog(f, config, overwrite=True, keep_scratch=True)
    n = len(seen['resample'])
    orchestrate.build_reference_catalog(f, config, overwrite=True, keep_scratch=True)
    assert len(seen['resample']) == n                    # same inputs: reused
    first = sorted(canon)[0]
    st = os.stat(first)
    os.utime(first, ns=(st.st_atime_ns, st.st_mtime_ns + 10_000_000_000))
    orchestrate.build_reference_catalog(f, config, overwrite=True, keep_scratch=True)
    assert len(seen['resample']) == n + 4                # an exposure changed: redone
    changed = _config(build={'filters': refs, 'sig_extracted': 5.0},
                      tie={'sig_catalog': 50.0})
    orchestrate.build_reference_catalog(f, changed, overwrite=True, keep_scratch=True)
    assert len(seen['resample']) == n + 8                # a setting changed: redone


def test_build_needs_aligned_reference_filters(tmp_path, monkeypatch):
    f = _field(tmp_path)
    _touch(f, 'abs.ecsv')
    monkeypatch.setattr(orchestrate, '_read_tie_exposures', lambda *a, **k: [])
    with pytest.raises(RuntimeError, match='cfpipe nircam align'):
        orchestrate.build_reference_catalog(f, _config())
