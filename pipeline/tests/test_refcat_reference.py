"""The field reference catalog (``refcat/reference.py``): the inverse-variance
stack of the reference filters' mosaics and the merge with the absolute
catalog."""

from __future__ import annotations

import numpy as np
import pytest
from astropy.io import fits
from astropy.table import Table

from campfire_pipeline.imaging.refcat import reference


def _mosaic(tmp_path, name, sci, err):
    s, e = str(tmp_path / f"{name}_sci.fits"), str(tmp_path / f"{name}_err.fits")
    hdr = fits.Header({'BUNIT': 'MJy/sr', 'EXTNAME': 'SCI'})
    fits.PrimaryHDU(np.asarray(sci, np.float32), hdr).writeto(s)
    fits.PrimaryHDU(np.asarray(err, np.float32)).writeto(e)
    return s, e


def test_stack_is_inverse_variance_weighted(tmp_path):
    nan = np.nan
    a = _mosaic(tmp_path, 'a', [[1.0, 2.0, nan, nan]], [[1.0, 1.0, nan, 1.0]])
    b = _mosaic(tmp_path, 'b', [[3.0, nan, 5.0, nan]], [[2.0, 1.0, 0.5, 0.0]])
    out = reference.stack_mosaics([a, b], str(tmp_path / 's_sci.fits'),
                                  str(tmp_path / 's_err.fits'))
    sci, err = fits.getdata(out[0]), fits.getdata(out[1])
    # both: weights 1 and 1/4
    assert sci[0, 0] == pytest.approx((1.0 + 3.0 / 4) / 1.25)
    assert err[0, 0] == pytest.approx(1.25 ** -0.5)
    # one mosaic only: that mosaic
    assert sci[0, 1] == pytest.approx(2.0) and err[0, 1] == pytest.approx(1.0)
    assert sci[0, 2] == pytest.approx(5.0) and err[0, 2] == pytest.approx(0.5)
    # neither (NaN, or an error of zero): not covered
    assert np.isnan(sci[0, 3]) and np.isnan(err[0, 3])
    hdr = fits.getheader(out[0])
    assert hdr['BUNIT'] == 'MJy/sr' and 'EXTNAME' not in hdr


def test_stack_of_one_mosaic_is_that_mosaic(tmp_path):
    a = _mosaic(tmp_path, 'a', [[1.0, 2.0]], [[0.5, 2.0]])
    out = reference.stack_mosaics([a], str(tmp_path / 's_sci.fits'),
                                  str(tmp_path / 's_err.fits'))
    assert np.allclose(fits.getdata(out[0]), [[1.0, 2.0]])
    assert np.allclose(fits.getdata(out[1]), [[0.5, 2.0]])


def test_stack_refuses_different_grids(tmp_path):
    a = _mosaic(tmp_path, 'a', np.ones((2, 3)), np.ones((2, 3)))
    b = _mosaic(tmp_path, 'b', np.ones((2, 4)), np.ones((2, 4)))
    with pytest.raises(ValueError, match='one mosaic grid'):
        reference.stack_mosaics([a, b], str(tmp_path / 's_sci.fits'),
                                str(tmp_path / 's_err.fits'))


AS = 1.0 / 3600.0


def _at(ra, value):
    return np.isclose(np.asarray(ra, float), value, rtol=0, atol=1e-7)


def _absolute():
    """A galaxy inside the mosaics, one outside, a star inside."""
    t = Table()
    t['RA'] = [10.0, 10.5, 10.0 + 20 * AS]
    t['DEC'] = [0.0, 0.0, 0.0]
    t['mag'] = [20.0, 21.0, 18.0]
    t['mag_err'] = [0.1, 0.1, 0.01]
    t['pmra'] = [np.nan, np.nan, 5.0]
    t['pmdec'] = [np.nan, np.nan, -3.0]
    t['ref_epoch'] = [np.nan, np.nan, 2016.0]
    return t


def _extracted():
    """The galaxy (0.05 arcsec from its absolute row), the star (0.2 arcsec
    off: saturated), and a faint source the absolute catalog does not have."""
    t = Table()
    t['RA'] = [10.0 + 0.05 * AS, 10.0 + 20.2 * AS, 10.0 + 60 * AS]
    t['DEC'] = [0.0, 0.0, 0.0]
    t['mag'] = [20.1, 18.5, 26.0]
    t['mag_err'] = [0.01, 0.01, 0.1]
    return t


def test_merge_keeps_stars_mosaic_inside_absolute_outside():
    merged, info = reference.merge_with_absolute(_extracted(), _absolute())
    src = list(merged['source'])
    assert sorted(src) == ['absolute', 'mosaic', 'mosaic', 'star']
    # the star keeps its catalog position and motion
    star = merged[src.index('star')]
    assert star['RA'] == pytest.approx(10.0 + 20 * AS) and star['pmra'] == 5.0
    # the galaxy is at its extracted position; its absolute row is gone
    ra = np.asarray(merged['RA'][np.array(src) == 'mosaic'])
    assert _at(ra, 10.0 + 0.05 * AS).any() and _at(ra, 10.0 + 60 * AS).any()
    # the absolute row outside the mosaics is kept
    assert merged[src.index('absolute')]['RA'] == pytest.approx(10.5)
    assert info['n_by_source'] == {'star': 1, 'mosaic': 2, 'absolute': 1}


def test_merge_without_keep_stars_lets_the_mosaic_win():
    merged, info = reference.merge_with_absolute(_extracted(), _absolute(),
                                                 keep_stars=False)
    assert info['n_by_source'] == {'mosaic': 3, 'absolute': 1}
    assert not _at(merged['RA'], 10.0 + 20 * AS).any()


def test_offset_from_absolute_is_extracted_minus_absolute():
    rng = np.random.default_rng(0)
    absolute = Table()
    absolute['RA'] = 10.0 + rng.uniform(0, 0.05, 200)
    absolute['DEC'] = rng.uniform(0, 0.05, 200)
    extracted = Table()
    extracted['RA'] = absolute['RA'] + 0.004 * AS      # 4 mas east (cos dec = 1)
    extracted['DEC'] = absolute['DEC'] - 0.002 * AS    # 2 mas south
    out = reference.offset_from_absolute(extracted, absolute)
    assert out['absolute_matches'] == 200
    assert out['absolute_offset_mas'] == pytest.approx([4.0, -2.0], abs=0.05)
