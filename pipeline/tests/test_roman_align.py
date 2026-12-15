"""A Roman field's align phase: each detector fitted on its own to the
catalog's stars at its epoch (``roman/align.py``)."""

import os

import numpy as np
import pytest
from astropy.io import fits
from astropy.table import Table

from campfire_pipeline.config import get_nircam_step_config, load_config
from campfire_pipeline.nircam.align import tiemap
from campfire_pipeline.nircam.align.tie import _deproject, _project
from campfire_pipeline.roman import align, sources

from test_roman_tie import _field, _placeholder_level2_files  # noqa: F401

RA0, DEC0 = 10.0, -45.0
MAS = 3.6e6


def _stars(n, seed=3, half=220.0):
    """*n* stars over a detector's footprint: (ra, dec) in degrees."""
    rng = np.random.default_rng(seed)
    x, y = rng.uniform(-half, half, (2, n)) * 1e3            # mas
    return _deproject(x, y, RA0, DEC0)


def _displace(ra, dec, shift=(0.0, 0.0), matrix=((0, 0), (0, 0)), noise=0.0,
              seed=5):
    """Where a Level 2 WCS that is off by *shift* (mas) and *matrix* (mas per
    arcmin) puts the stars: the inverse of the map the fit should find."""
    m = dict(ra0=RA0, dec0=DEC0, rac=RA0, decc=DEC0, dx=shift[0], dy=shift[1],
             xx=matrix[0][0], xy=matrix[0][1], yx=matrix[1][0], yy=matrix[1][1])
    ra, dec = tiemap.invert_on_sky(ra, dec, m)
    if noise:
        rng = np.random.default_rng(seed)
        x, y = _project(ra, dec, RA0, DEC0)
        ra, dec = _deproject(x + rng.normal(0, noise, len(x)),
                             y + rng.normal(0, noise, len(x)), RA0, DEC0)
    return ra, dec


def _miss(fit, det_ra, det_dec, star_ra, star_dec):
    """How far the fitted map leaves the detections from the stars, mas."""
    ra, dec = tiemap.apply_to_sky(det_ra, det_dec,
                                  {k: fit[k] for k in align.MAP_KEYS})
    return np.hypot((ra - star_ra) * np.cos(np.radians(DEC0)),
                    dec - star_dec) * MAS


def test_a_shift_and_a_matrix_are_recovered():
    ra, dec = _stars(60)
    det = _displace(ra, dec, shift=(7.0, -4.0), matrix=((0.6, -0.9), (0.9, 0.4)))
    fit = align.fit_detector(*det, ra, dec)
    assert fit['method'] == 'general' and fit['n_stars'] == 60
    assert _miss(fit, *det, ra, dec).max() < 0.01
    assert fit['off_x_mas'] == pytest.approx(7.0, abs=1.5)
    assert fit['off_y_mas'] == pytest.approx(-4.0, abs=1.5)
    # with centroid noise, to the noise over the root of the stars
    det = _displace(ra, dec, shift=(7.0, -4.0), noise=3.5)
    fit = align.fit_detector(*det, ra, dec)
    clean = _displace(ra, dec, shift=(7.0, -4.0))
    assert fit['rms_mas'] == pytest.approx(3.5, abs=1.0)
    assert np.median(_miss(fit, *clean, ra, dec)) < 1.5


def test_a_level2_wcs_that_is_wrong_is_found():
    ra, dec = _stars(40)
    det = _displace(ra, dec, shift=(520.0, -310.0), noise=3.0)
    # and many detections that are no star
    rng = np.random.default_rng(1)
    gx, gy = rng.uniform(-220e3, 220e3, (2, 400))
    gra, gdec = _deproject(gx, gy, RA0, DEC0)
    fit = align.fit_detector(np.r_[det[0], gra], np.r_[det[1], gdec], ra, dec)
    assert fit['method'] == 'general'
    assert np.hypot(fit['off_x_mas'], fit['off_y_mas']) == pytest.approx(
        np.hypot(520, 310), abs=3)
    assert np.median(_miss(fit, *_displace(ra, dec, shift=(520.0, -310.0)),
                           ra, dec)) < 2.0
    # beyond the search radius nothing is found, and nothing is made up
    det = _displace(ra, dec, shift=(1500.0, 0.0))
    fit = align.fit_detector(*det, ra, dec)
    assert fit['method'] == 'level2' and fit['dx'] == 0.0


def test_few_stars_give_a_shift_and_fewer_the_level2_wcs():
    ra, dec = _stars(12)
    det = _displace(ra, dec, shift=(5.0, 5.0), matrix=((0.5, 0), (0, 0.5)),
                    noise=1.0)
    fit = align.fit_detector(*det, ra, dec)
    assert fit['method'] == 'shift' and fit['xx'] == 0.0
    assert fit['dx'] == pytest.approx(5.0, abs=1.5)
    fit = align.fit_detector(det[0][:3], det[1][:3], ra, dec)
    assert fit['method'] == 'level2' and '3 star' in fit['note']
    assert {k: fit[k] for k in ('dx', 'dy', 'xx', 'xy', 'yx', 'yy')} == dict.fromkeys(
        ('dx', 'dy', 'xx', 'xy', 'yx', 'yy'), 0.0)
    # a fit that scatters is not used
    det = _displace(ra, dec, noise=40.0)
    fit = align.fit_detector(*det, ra, dec)
    assert fit['method'] == 'level2' and 'scatters' in fit['note']


def test_outlying_stars_are_clipped():
    ra, dec = _stars(60)
    det_ra, det_dec = _displace(ra, dec, shift=(3.0, 0.0), noise=2.0)
    x, y = _project(det_ra, det_dec, RA0, DEC0)
    x[:6] += 45.0                                  # six bad centroids
    det = _deproject(x, y, RA0, DEC0)
    fit = align.fit_detector(*det, ra, dec)
    assert fit['n_stars'] <= 54
    assert fit['dx'] == pytest.approx(3.0, abs=1.0)


# --- the field's table ----------------------------------------------------------

def _catalog(field, ra, dec, pmra=0.0):
    path = os.path.join(field.refcat_dir, 'deep_gaia.ecsv')
    n = len(ra)
    Table(dict(RA=ra, DEC=dec, ref_epoch=np.full(n, 2016.0),
               pmra=np.full(n, pmra), pmdec=np.zeros(n),
               mag=np.full(n, 18.0))).write(path, format='ascii.ecsv',
                                            overwrite=True)
    return path


def _exposure(field, name, ra, dec, sat=None, snr=100.0, mjd=61000.0,
              table=True):
    raw = os.path.join(field.raw_root, '342', 'f087')
    os.makedirs(raw, exist_ok=True)
    open(os.path.join(raw, f'{name}_f087_cal.asdf'), 'w').close()
    path = field.exposure_path(name, 'f087')
    os.makedirs(os.path.dirname(path), exist_ok=True)
    prim = fits.PrimaryHDU()
    prim.header.update(CFINSTR='romanwfi', FILTER='F087', EXPMID=mjd)
    sci = fits.ImageHDU(np.zeros((4, 4), np.float32), name='SCI')
    sci.header.update(CRVAL1=RA0, CRVAL2=DEC0)    # as ingest writes them
    hdus = [prim, sci]
    if table:
        n = len(ra)
        hdus.append(fits.BinTableHDU(Table(dict(
            x=np.zeros(n), y=np.zeros(n), ra=ra, dec=dec,
            snr=np.full(n, snr),
            sat=np.zeros(n, bool) if sat is None else sat)), name='ALGNCAT'))
    fits.HDUList(hdus).writeto(path, overwrite=True)
    return path


@pytest.fixture
def env(tmp_path):
    field = _field(tmp_path)
    ra, dec = _stars(50)
    refcat = _catalog(field, ra, dec)
    cfg = get_nircam_step_config('align', load_config(), field)
    return field, ra, dec, refcat, cfg


def test_the_table_has_a_row_per_exposure_and_is_kept(env, monkeypatch, capsys,
                                                      tmp_path):
    field, ra, dec, refcat, cfg = env
    good = _exposure(field, 'r0034201001001001001_0001_wfi01',
                     *_displace(ra, dec, shift=(6.0, 2.0), noise=2.0))
    far = _exposure(field, 'r0034201001001001001_0001_wfi02',
                    *_displace(ra, dec, shift=(300.0, 0.0), noise=2.0))
    none = _exposure(field, 'r0034201001001001001_0001_wfi03', ra[:2], dec[:2])
    bare = _exposure(field, 'r0034201001001001001_0001_wfi04', ra, dec,
                     table=False)
    table = align.align_filter(field, cfg, 'f087', refcat)
    by = {r['name']: r for r in table}
    assert [by[os.path.basename(p)]['method'] for p in (good, far, none, bare)] \
        == ['general', 'general', 'level2', 'level2']
    assert table.meta['n_level2'] == 2 and table.meta['method'] == 'detector'
    # without detections the map is anchored at the header's position
    assert (by[os.path.basename(bare)]['ra0'],
            by[os.path.basename(bare)]['dec0']) == (RA0, DEC0)
    out = capsys.readouterr().out
    assert 'LEVEL 2 WCS' in out and 'wfi03' in out and 'wfi04' in out
    assert 'more than 20 mas' in out and 'wfi02.fits: 30' in out
    # every exposure is in the combine, the unfitted ones on the identity
    maps = field.tie_maps('f087')
    assert set(maps) == {os.path.basename(p) for p in (good, far, none, bare)}
    assert maps[os.path.basename(none)]['dx'] == 0.0
    assert maps[os.path.basename(far)]['dx'] == pytest.approx(300.0, abs=2)
    assert field.has_alignment(none, fits.getheader(none))
    assert set(align.on_level2(field, 'f087')) == {
        os.path.basename(none), os.path.basename(bare)}

    # again: nothing is fitted; one exposure more: that one alone
    calls = []
    real = align._fit_worker
    monkeypatch.setattr(align, '_fit_worker',
                        lambda *a: calls.append(a[0]) or real(*a))
    again = align.align_filter(field, cfg, 'f087', refcat)
    assert calls == [] and list(again['dx']) == list(table['dx'])
    assert list(again['note']) == list(table['note'])  # '' stays ''
    new = _exposure(field, 'r0034201002001001001_0001_wfi01',
                    *_displace(ra, dec, shift=(-3.0, 1.0)))
    field = _field(tmp_path)                       # a run later
    grown = align.align_filter(field, cfg, 'f087', refcat)
    assert calls == [sources.path_of(field, new, 'f087')] and len(grown) == 5
    # the settings changed: all of them
    calls.clear()
    align.align_filter(field, {**cfg, 'detector': {'min_general': 30}},
                       'f087', refcat)
    assert len(calls) == 5


def test_saturated_and_faint_detections_are_not_fitted(env):
    field, ra, dec, refcat, cfg = env
    det_ra, det_dec = _displace(ra, dec, shift=(4.0, 0.0))
    x, y = _project(det_ra, det_dec, RA0, DEC0)
    x[:15] += 30.0                                 # saturated cores, off
    det = _deproject(x, y, RA0, DEC0)
    sat = np.arange(len(ra)) < 15
    path = _exposure(field, 'r0034201001001001001_0001_wfi01', *det, sat=sat)
    fit = align.fit_exposure(path, refcat, cfg.get('detector'))
    assert fit['n_stars'] == 35 and fit['dx'] == pytest.approx(4.0, abs=0.01)
    faint = _exposure(field, 'r0034201001001001001_0001_wfi02', *det, snr=12.0)
    fit = align.fit_exposure(faint, refcat)
    assert fit['method'] == 'level2'
    # the map that keeps the Level 2 WCS is anchored at the exposure: one
    # anchored elsewhere would move positions on the far side of the sky
    assert abs(fit['ra0'] - RA0) < 0.2 and abs(fit['dec0'] - DEC0) < 0.2
    back = tiemap.apply_to_sky(det[0], det[1], {k: fit[k] for k in align.MAP_KEYS})
    assert np.allclose(back[0], det[0], atol=1e-10)
    assert np.allclose(back[1], det[1], atol=1e-10)
    old = _exposure(field, 'r0034201001001001001_0001_wfi03', *det)
    with fits.open(old, mode='update') as h:
        t = Table(h['ALGNCAT'].data)
        t.remove_column('sat')
        h['ALGNCAT'] = fits.BinTableHDU(t, name='ALGNCAT')
    assert 'core flag' in align.fit_exposure(old, refcat)['note']


def test_stars_are_taken_at_the_exposure_epoch(env):
    field, ra, dec, _, cfg = env
    refcat = _catalog(field, ra, dec, pmra=50.0)             # mas / yr, east
    align._CATALOGS.clear()
    path = _exposure(field, 'r0034201001001001001_0001_wfi01', ra, dec,
                     mjd=61000.0)                             # 2025.9
    fit = align.fit_exposure(path, refcat)
    years = 2000.0 + (61000.0 - 51544.5) / 365.25 - 2016.0
    assert fit['dx'] == pytest.approx(50.0 * years, abs=0.5)
    assert fit['dy'] == pytest.approx(0.0, abs=0.5)


def test_align_runs_per_detector_by_default(env, capsys):
    from campfire_pipeline.roman import orchestrate
    field, ra, dec, refcat, cfg = env
    _exposure(field, 'r0034201001001001001_0001_wfi01',
              *_displace(ra, dec, shift=(6.0, 2.0)))
    orchestrate.run_align(field, load_config(), filters=['f087'])
    table = align.read_table(field, 'f087')
    assert table.meta['method'] == 'detector' and len(table) == 1
    os.remove(refcat)
    with pytest.raises(FileNotFoundError, match='enabled = false'):
        orchestrate.run_align(field, load_config(), filters=['f087'])


def test_align_needs_no_exposure_once_its_detections_are_kept(env, monkeypatch,
                                                              tmp_path):
    """A scratch purge takes the exposures; their detections files stay, and
    the field is aligned from them. An exposure made again with the same
    detections keeps its fit."""
    field, ra, dec, refcat, cfg = env
    names = [f'r0034201001001001001_0001_wfi{n:02d}' for n in (1, 2, 3)]
    dets = [_displace(ra, dec, shift=(5.0 + n, -2.0), noise=1.0, seed=n)
            for n in range(3)]
    paths = [_exposure(field, n, *d) for n, d in zip(names, dets)]
    table = align.align_filter(field, cfg, 'f087', refcat)
    kept = [sources.path_of(field, p, 'f087') for p in paths]
    assert all(os.path.exists(k) for k in kept)

    from campfire_pipeline.roman.cli import stage_counts
    bare = _exposure(field, 'r0034201001001001001_0001_wfi04', ra, dec,
                     table=False)                      # not in the table yet
    field = _field(tmp_path)
    assert stage_counts(field, 'f087') == dict(
        level2=4, processed=3, on_disk=4, aligned={'general': 3},
        not_aligned=1)
    os.remove(bare)
    os.remove(os.path.join(field.raw_root, '342', 'f087',
                           'r0034201001001001001_0001_wfi04_f087_cal.asdf'))
    field = _field(tmp_path)
    for p in paths:
        os.remove(p)                                   # the purge
    assert stage_counts(field, 'f087') == dict(
        level2=3, processed=3, on_disk=0, aligned={'general': 3},
        not_aligned=0)
    calls = []
    real = align._fit_worker
    monkeypatch.setattr(align, '_fit_worker',
                        lambda *a: calls.append(a[0]) or real(*a))
    after = align.align_filter(field, cfg, 'f087', refcat)
    assert calls == [] and list(after['key']) == list(table['key'])
    align.align_filter(field, cfg, 'f087', refcat, force=True)
    assert sorted(calls) == sorted(kept)               # fitted from the files

    # made again, the same: the file is untouched and nothing is fitted
    calls.clear()
    stamp = os.stat(kept[0]).st_mtime_ns
    _exposure(field, names[0], *dets[0])
    assert sources.sync(field, paths[0]) == kept[0]
    assert os.stat(kept[0]).st_mtime_ns == stamp
    align.align_filter(field, cfg, 'f087', refcat)
    assert calls == []
    # made again with other detections: that exposure alone is fitted
    _exposure(field, names[0], *_displace(ra, dec, shift=(9.0, 0.0)))
    sources.sync(field, paths[0])
    moved = align.align_filter(field, cfg, 'f087', refcat)
    assert calls == [kept[0]]
    assert moved['dx'][0] == pytest.approx(9.0, abs=0.01)


def test_a_job_gets_its_maps_without_writing_the_table(env):
    field, ra, dec, refcat, cfg = env
    a = _exposure(field, 'r0034201001001001001_0001_wfi01',
                  *_displace(ra, dec, shift=(6.0, 2.0)))
    b = _exposure(field, 'r0034201001001001001_0001_wfi02', ra[:2], dec[:2])
    c = _exposure(field, 'r0034201001001001001_0001_wfi03',
                  *_displace(ra, dec, shift=(-4.0, 1.0)))
    names = [os.path.basename(p) for p in (a, b)]
    maps, level2 = align.maps_for(field, cfg, 'f087', names, refcat)
    assert set(maps) == set(names) and set(level2) == {names[1]}
    assert maps[names[0]]['dx'] == pytest.approx(6.0, abs=0.01)
    assert align.read_table(field, 'f087') is None     # nothing written
    # the field's align gives the same maps, and the job then reuses them
    table = align.align_filter(field, cfg, 'f087', refcat)
    by = {r['name']: r for r in table}
    assert by[names[0]]['dx'] == maps[names[0]]['dx'] and len(table) == 3
    stamp = os.stat(align.maps_path(field, 'f087')).st_mtime_ns
    again, _ = align.maps_for(field, cfg, 'f087',
                              names + [os.path.basename(c)], refcat)
    assert again[names[0]] == maps[names[0]] and len(again) == 3
    assert os.stat(align.maps_path(field, 'f087')).st_mtime_ns == stamp


def test_a_table_in_the_old_place_is_moved_unchanged(env, tmp_path):
    """An earlier version kept the map table in the field's NIRCam catalog
    directory: the first use moves it, so the field stays aligned."""
    field, ra, dec, refcat, cfg = env
    exp = _exposure(field, 'r0034201001001001001_0001_wfi01',
                    *_displace(ra, dec, shift=(6.0, 2.0), noise=2.0))
    table = align.align_filter(field, cfg, 'f087', refcat)
    new = align.maps_path(field, 'f087')
    assert new == os.path.join(str(tmp_path), 'root', 'reference', 'romanwfi',
                               field.name, 'align',
                               f'{field.name}_f087_maps.ecsv')
    old_dir = os.path.join(field.refcat_dir, 'tie')
    os.makedirs(old_dir)
    old = os.path.join(old_dir, f'{field.name}_f087_tie_maps.ecsv')
    units = os.path.join(old_dir, f'{field.name}_f087_tie_units.ecsv')
    os.replace(new, old)
    open(units, 'w').write('units')
    field = _field(tmp_path)                       # a run later
    assert set(field.tie_maps('f087')) == {os.path.basename(exp)}
    assert not os.path.exists(old) and not os.path.exists(units)
    assert open(new[:-len('_maps.ecsv')] + '_tie_units.ecsv').read() == 'units'
    assert list(align.read_table(field, 'f087')['dx']) == list(table['dx'])
    # a NIRCam tie's own files in that directory are left alone
    nircam = os.path.join(old_dir, f'{field.name}_f150w_tie_units.ecsv')
    open(nircam, 'w').close()
    align.maps_path(field, 'f150w')
    assert os.path.exists(nircam)


def test_detections_of_a_replaced_level2_file_are_not_used(env):
    """The archive reprocessed a file and the download replaced it: the
    kept detections are the old file's, so the exposure counts as not
    processed until process makes it again."""
    field, ra, dec, refcat, cfg = env
    paths = [_exposure(field, f'r0034201001001001001_0001_wfi{n:02d}',
                       *_displace(ra, dec, shift=(5.0, 0.0))) for n in (1, 2)]
    # the placeholder index says 2026-12-01 and size 0 for every file
    for p, date in zip(paths, ('2026-12-01T00:00:00', '2026-11-01T00:00:00')):
        with fits.open(p, mode='update') as h:
            h[0].header['L2DATE'] = date
            h[0].header['L2SIZE'] = 0
    table = align.align_filter(field, cfg, 'f087', refcat)
    assert list(table['name']) == [os.path.basename(paths[0])]
    kept = [sources.path_of(field, p, 'f087') for p in paths]
    assert all(os.path.exists(k) for k in kept)        # made, then judged
    for p in paths:
        os.remove(p)                                   # the purge
    found, missing = sources.of_field(field, 'f087')
    assert list(found) == [os.path.basename(paths[0])] and missing == 1
    table = align.align_filter(field, cfg, 'f087', refcat)
    assert list(table['name']) == [os.path.basename(paths[0])]
