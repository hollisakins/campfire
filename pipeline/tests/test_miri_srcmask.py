"""cfpipe miri srcmask: a filter's mosaic source masks as superbg's mask file."""

import os
from types import SimpleNamespace

import numpy as np
import pytest
from astropy.io import fits
from astropy.wcs import WCS

from campfire_pipeline.miri import masks, srcmask
from campfire_pipeline.miri.steps.superbg import mask_files

_align_gwcs = pytest.importorskip('_align_gwcs')
pytestmark = pytest.mark.skipif(not _align_gwcs.HAVE_PERSISTABLE_WCS,
                                reason='needs jwst')


def _tile_wcs(ra, dec, scale_deg=1e-5):
    w = WCS(naxis=2)
    w.wcs.ctype = ['RA---TAN', 'DEC--TAN']
    w.wcs.crval = [ra, dec]
    w.wcs.crpix = [30.5, 30.5]
    w.wcs.cdelt = [-scale_deg, scale_deg]
    return w


def _mosaic_mask(path, w, box):
    data = np.zeros((60, 60), np.uint8)
    data[box] = 3                                  # tier bits
    fits.PrimaryHDU(data, header=w.to_header()).writeto(path)
    return path


@pytest.fixture
def setup(tmp_path):
    from jwst.datamodels import ImageModel
    exp = str(tmp_path / 'jw01207001001_02101_00001_mirimage.fits')
    _align_gwcs.build_canonical(exp, np.ones((40, 40), np.float32))
    with ImageModel(exp) as m:
        ra, dec = m.meta.wcs(20, 20)
    prod = tmp_path / 'products' / 'f770w'
    prod.mkdir(parents=True)
    a = _mosaic_mask(str(prod / 'mosaic_miri_f770w_x_60mas_A1_srcmask.fits'),
                     _tile_wcs(ra, dec), (slice(20, 30), slice(20, 30)))
    b = _mosaic_mask(str(prod / 'mosaic_miri_f770w_x_60mas_A2_srcmask.fits'),
                     _tile_wcs(ra, dec), (slice(35, 45), slice(25, 50)))
    far = _mosaic_mask(str(prod / 'mosaic_miri_f770w_x_60mas_B1_srcmask.fits'),
                       _tile_wcs(ra + 1, dec), (slice(0, 60), slice(0, 60)))
    os.symlink(a, str(prod / 'mosaic_miri_f770w_x_60mas_e1_srcmask.fits'))
    field = SimpleNamespace(filter_dir=lambda f: str(tmp_path / 'products' / f),
                            mask_dir=str(tmp_path / 'masks'))
    return SimpleNamespace(field=field, exp=exp, tiles=[a, b, far])


def test_srcmask_writes_one_mask_per_tile_and_drops_old_ones(setup):
    old = os.path.join(setup.field.mask_dir, 'srcmask', 'f770w',
                       'mosaic_miri_f770w_x_60mas_Z9_srcmask.fits')
    os.makedirs(os.path.dirname(old))
    open(old, 'w').close()
    out, written = srcmask.build(setup.field, 'f770w')
    assert [os.path.basename(p) for p in written] == [
        os.path.basename(t) for t in setup.tiles]   # the alias is skipped
    assert not os.path.exists(old)
    with fits.open(written[0]) as h:
        assert set(np.unique(h['MASK'].data)) == {0, 1}
    assert mask_files(setup.field, {'mask_file': 'srcmask/f770w/*.fits'}) \
        == written
    with pytest.raises(FileNotFoundError):
        mask_files(setup.field, {'mask_file': 'srcmask/f1000w/*.fits'})
    with pytest.raises(FileNotFoundError):
        srcmask.build(setup.field, 'f1000w')


def test_the_tiles_mask_an_exposure_where_any_of_them_does(setup):
    _, written = srcmask.build(setup.field, 'f770w')
    both = masks.reproject_sky_mask(written, [setup.exp])[0]
    each = [masks.reproject_sky_mask(t, [setup.exp])[0] for t in setup.tiles]
    np.testing.assert_array_equal(both, each[0] | each[1] | each[2])
    assert each[0].any() and each[1].any() and not each[2].any()
