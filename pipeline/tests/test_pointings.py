"""Pointings table: one row per MSA mask at one sky position.

MSAMETID restarts at 1 in every visit's metafile, so it only identifies a
configuration within a visit (program 8018 obs 001 merged two masks 6' apart
into one averaged row before this was fixed), and one mask observed again gets
a new MSAMETID or visit.
"""

import numpy as np
import pytest
from astropy.io import fits

from campfire_pipeline.metadata import pointings as P


def _write(d, visit, expspec, expnum, src, msametid, ra, dec, pa=0.5):
    h0 = fits.Header()
    h0.update(MSAMETID=msametid, MSAMETFL=f'jw{visit}_01_msa.fits', PROGRAM='8018',
              OBSERVTN=visit[5:8], VISIT_ID=visit, GRATING='G140M', FILTER='F070LP',
              EFFEXPTM=100.0, PATT_NUM=expnum, DATE_OBS='2026-02-24')
    h0['DATE-OBS'] = '2026-02-24'
    h1 = fits.Header()
    h1.update(RA_REF=ra, DEC_REF=dec, PA_APER=pa)
    for det in ('nrs1', 'nrs2'):
        name = f'jw{visit}_{expspec}_{expnum:05d}_{det}_{src}.fits'
        fits.HDUList([fits.PrimaryHDU(header=h0),
                      fits.ImageHDU(np.zeros(1), header=h1)]).writeto(d / name)


@pytest.fixture(autouse=True)
def _no_fov_plotter(monkeypatch):
    monkeypatch.setattr(P, '_compute_msa_footprint', lambda ra, dec, pa: np.zeros((4, 4, 2)))


def _mask(d, visit, expspec, msametid, ra, dec, srcs=(10, 11)):
    for n in (1, 2, 3):
        for s in srcs:
            _write(d, visit, expspec, n, s, msametid, ra + n * 1e-5, dec)


def test_same_msametid_in_two_visits_gives_two_pointings(tmp_path):
    _mask(tmp_path, '08018001001', '04101', 1, 189.14, 62.28)
    _mask(tmp_path, '08018001002', '03101', 1, 189.25, 62.22, srcs=(20, 21))
    t = P.generate_pointings_table('o', tmp_path, 'goods-n')
    assert list(t['visit_ids']) == ['08018001001', '08018001002']
    assert list(t['msametid']) == [1, 1]
    assert np.allclose(t['ra_center'], [189.14002, 189.25002])
    assert list(t['n_exposures']) == [3, 3]


def test_repeats_of_one_mask_in_a_visit_fold(tmp_path):
    for expspec, mid in (('04101', 1), ('04103', 131), ('04105', 132)):
        _mask(tmp_path, '08018001001', expspec, mid, 189.14, 62.28)
    t = P.generate_pointings_table('o', tmp_path, 'goods-n')
    assert len(t) == 1
    assert t['msametid'][0] == 1 and t['n_exposures'][0] == 9
    assert t['exptime_total'][0] == pytest.approx(900.0)


def test_repeat_missing_one_extracted_source_still_folds(tmp_path):
    srcs = tuple(range(100, 120))
    _mask(tmp_path, '08204001001', '03101', 1, 3.557, -30.38, srcs=srcs)
    _mask(tmp_path, '08204001001', '05101', 266, 3.557, -30.38, srcs=srcs[1:])
    t = P.generate_pointings_table('o', tmp_path, 'a2744')
    assert len(t) == 1 and t['n_exposures'][0] == 6


def test_same_mask_in_several_visits_folds(tmp_path):
    for visit in ('09645001001', '09645001002', '09645001003'):
        _mask(tmp_path, visit, '03101', 1, 3.576, -30.38)
    t = P.generate_pointings_table('o', tmp_path, 'a2744')
    assert len(t) == 1
    assert t['visit_ids'][0] == '09645001001;09645001002;09645001003'


def test_different_masks_at_one_position_stay_separate(tmp_path):
    _mask(tmp_path, '06368025001', '03101', 1, 34.44, -5.13, srcs=tuple(range(10)))
    _mask(tmp_path, '06368025001', '05101', 2, 34.44, -5.13, srcs=tuple(range(7, 17)))
    t = P.generate_pointings_table('o', tmp_path, 'uds')
    assert list(t['msametid']) == [1, 2]
