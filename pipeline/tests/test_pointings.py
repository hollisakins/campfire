"""Pointings table: one row per MSA mask at one sky position.

MSAMETID restarts at 1 in every visit's metafile, so it only identifies a
configuration within a visit (program 8018 obs 001 merged two masks 6' apart
into one averaged row before this was fixed), and one mask observed again gets
a new MSAMETID or visit. Masks are compared by their open shutters in the
original MSA metafiles.
"""

import numpy as np
import pytest
from astropy.io import fits
from astropy.table import Table

from campfire_pipeline.metadata import pointings as P

MASK_A = [(1, 10, 20), (1, 10, 21), (1, 10, 22), (3, 40, 50)]
MASK_B = [(2, 11, 30), (2, 11, 31), (2, 11, 32)]


@pytest.fixture(autouse=True)
def _no_fov_plotter(monkeypatch):
    monkeypatch.setattr(P, '_compute_msa_footprint', lambda ra, dec, pa: np.zeros((4, 4, 2)))


def _metafile(d, visit, configs):
    """Original metafile jw{visit}_01_msa.fits with {msametid: shutters}."""
    rows = [(mid, q, r, c) for mid, shutters in configs.items() for q, r, c in shutters]
    t = Table(rows=rows, names=['msa_metadata_id', 'shutter_quadrant', 'shutter_row',
                                'shutter_column'], dtype=['i2', 'i2', 'i2', 'i2'])
    h0 = fits.Header({'VISIT_ID': visit})
    fits.HDUList([fits.PrimaryHDU(header=h0),
                  fits.BinTableHDU(t, name='SHUTTER_INFO')]).writeto(d / f'jw{visit}_01_msa.fits')


def _exposures(d, visit, expspec, msametid, ra, dec, pa=0.5):
    for n in (1, 2, 3):
        h0 = fits.Header()
        h0.update(MSAMETID=msametid, MSAMETFL=f'jw{visit}_{expspec}_{n:05d}_nrs1_msa_10.fits',
                  PROGRAM=visit[:5], OBSERVTN=visit[5:8], VISIT_ID=visit, GRATING='G140M',
                  FILTER='F070LP', EFFEXPTM=100.0, PATT_NUM=n)
        h0['DATE-OBS'] = '2026-02-24'
        h1 = fits.Header({'RA_REF': ra + n * 1e-5, 'DEC_REF': dec, 'PA_APER': pa})
        for det in ('nrs1', 'nrs2'):
            fits.HDUList([fits.PrimaryHDU(header=h0), fits.ImageHDU(np.zeros(1), header=h1)]
                         ).writeto(d / f'jw{visit}_{expspec}_{n:05d}_{det}_10.fits')


def test_same_msametid_in_two_visits_gives_two_pointings(tmp_path):
    _metafile(tmp_path, '08018001001', {1: MASK_A})
    _metafile(tmp_path, '08018001002', {1: MASK_B})
    _exposures(tmp_path, '08018001001', '04101', 1, 189.14, 62.28)
    _exposures(tmp_path, '08018001002', '03101', 1, 189.25, 62.22)
    t = P.generate_pointings_table('o', tmp_path, 'goods-n')
    assert list(t['visit_ids']) == ['08018001001', '08018001002']
    assert list(t['msametid']) == [1, 1]
    assert np.allclose(t['ra_center'], [189.14002, 189.25002])
    assert list(t['n_exposures']) == [3, 3]


def test_repeats_of_one_mask_in_a_visit_fold(tmp_path):
    _metafile(tmp_path, '08018001001', {1: MASK_A, 131: MASK_A, 132: MASK_A})
    for expspec, mid in (('04101', 1), ('04103', 131), ('04105', 132)):
        _exposures(tmp_path, '08018001001', expspec, mid, 189.14, 62.28)
    t = P.generate_pointings_table('o', tmp_path, 'goods-n')
    assert len(t) == 1
    assert t['msametid'][0] == 1 and t['n_exposures'][0] == 9
    assert t['exptime_total'][0] == pytest.approx(900.0)


def test_same_mask_in_several_visits_folds(tmp_path):
    visits = ('09645001001', '09645001002', '09645001003')
    for v in visits:
        _metafile(tmp_path, v, {1: MASK_A})
        _exposures(tmp_path, v, '03101', 1, 3.576, -30.38)
    t = P.generate_pointings_table('o', tmp_path, 'a2744')
    assert len(t) == 1 and t['visit_ids'][0] == ';'.join(visits)


def test_different_masks_at_one_position_stay_separate(tmp_path):
    _metafile(tmp_path, '06368025001', {1: MASK_A, 2: MASK_B})
    _exposures(tmp_path, '06368025001', '03101', 1, 34.44, -5.13)
    _exposures(tmp_path, '06368025001', '05101', 2, 34.44, -5.13)
    t = P.generate_pointings_table('o', tmp_path, 'uds')
    assert list(t['msametid']) == [1, 2]


def test_same_mask_at_another_pointing_stays_separate(tmp_path):
    _metafile(tmp_path, '01234001001', {1: MASK_A})
    _metafile(tmp_path, '01234001002', {1: MASK_A})
    _exposures(tmp_path, '01234001001', '03101', 1, 150.10, 2.2)
    _exposures(tmp_path, '01234001002', '03101', 1, 150.11, 2.2)
    assert len(P.generate_pointings_table('o', tmp_path, 'cosmos')) == 2


def test_missing_metafile_never_folds(tmp_path):
    for expspec, mid in (('04101', 1), ('04103', 131)):
        _exposures(tmp_path, '08018001001', expspec, mid, 189.14, 62.28)
    t = P.generate_pointings_table('o', tmp_path, 'goods-n')
    assert list(t['msametid']) == [1, 131]


def test_same_mask_either_side_of_pa_zero_folds_to_pa_zero(tmp_path):
    _metafile(tmp_path, '09645001001', {1: MASK_A})
    _metafile(tmp_path, '09645001002', {1: MASK_A})
    _exposures(tmp_path, '09645001001', '03101', 1, 3.576, -30.38, pa=359.9)
    _exposures(tmp_path, '09645001002', '03101', 1, 3.576, -30.38, pa=0.1)
    t = P.generate_pointings_table('o', tmp_path, 'a2744')
    assert len(t) == 1
    assert min(t['pa_aper'][0], 360 - t['pa_aper'][0]) == pytest.approx(0.0, abs=1e-9)


def test_mean_angle():
    assert P._mean_angle([10.0, 20.0]) == 15.0
    assert P._mean_angle([359.0, 3.0]) == pytest.approx(1.0)
    assert P._mean_angle([358.0, 0.0]) == pytest.approx(359.0)
