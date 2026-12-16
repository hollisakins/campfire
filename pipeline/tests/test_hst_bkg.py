"""HST ``bkg`` (``hst/steps/bkg.py``): the shared chain per detector file,
a level per amplifier, the variance of a sky pixel fitted to the measured
scatter, and a file the next steps can still read."""

import numpy as np
import pytest
from astropy.io import fits
from astropy.wcs import WCS

from campfire_pipeline import config as cfconfig
from campfire_pipeline.hst import constants, native
from campfire_pipeline.hst.exposure import Model, open_detector
from campfire_pipeline.hst.steps import bkg, calibrate
from test_hst_calibrate import _two_chip_file


@pytest.fixture
def cfg():
    """The shipped ``[acswfc.bkg]`` with fit boxes sized for a small image."""
    c = cfconfig.deep_merge(cfconfig._load_package_defaults()['acswfc']['bkg'],
                            {})
    c['pixel_scale_factor'] = 1.0
    c['plot'] = False
    c['n_iterations'] = 2
    c['detrend'] = dict(c['detrend'], box_size=32)
    c['bkg2d'] = dict(c['bkg2d'], box_size=16, extra_dilate=2)
    c['mask'] = dict(c['mask'], ring_radius_in=8, ring_width=2,
                     ring_downsample=1, ring_clip_box_size=16,
                     tier_kernel_size=[5, 3], tier_npixels=[5, 3],
                     tier_nsigma=[1.5, 1.5], tier_dilate_size=[5, 3])
    return c


def test_amplifiers_of_a_full_frame_acs_chip_are_its_two_halves():
    full = bkg.amplifier_regions((2048, 4096), {'CCDAMP': 'ABCD'}, 'acswfc')
    assert [(r[1].start, r[1].stop) for r in full] == [(0, 2048),
                                                       (2048, 4096)]
    assert len(bkg.amplifier_regions((512, 512), {'CCDAMP': 'A'},
                                     'acswfc')) == 1
    assert len(bkg.amplifier_regions((1014, 1014), {'CCDAMP': 'ABCD'},
                                     'wfc3ir')) == 1


def test_the_level_of_each_amplifier_is_removed(cfg):
    rng = np.random.default_rng(3)
    sci = rng.normal(0.30, 0.02, (128, 256))
    sci[:, 128:] += 0.05                      # the second amplifier's offset
    sci[60:66, 40:46] += 5.0                  # a source
    err = np.full(sci.shape, 0.02)
    dq = np.zeros(sci.shape, np.uint32)
    regions = [(slice(0, 128), slice(0, 128)), (slice(0, 128),
                                                slice(128, 256))]
    res = bkg.reduce_frame(sci, err, dq, regions, cfg)
    out = sci - res['correction']
    blank = ~res['srcmask']
    assert res['srcmask'][62, 42]
    assert abs(np.median(out[:, :128][blank[:, :128]])) < 0.004
    assert abs(np.median(out[:, 128:][blank[:, 128:]])) < 0.004
    assert res['level'] == pytest.approx(0.325, abs=0.005)
    # one level for the detector leaves the step in
    one = bkg.reduce_frame(sci, err, dq, regions,
                           dict(cfg, subtract_2d=False, pedestal=dict(
                               cfg['pedestal'], scope='frame')))
    left = sci - one['correction']
    assert (np.median(left[:, 128:]) - np.median(left[:, :128])
            == pytest.approx(0.05, abs=0.006))


def test_the_step_leaves_a_file_the_next_steps_read(tmp_path, cfg):
    src = _two_chip_file(str(tmp_path / 'jtest01aq_flc.fits'))
    path = str(tmp_path / 'jtest01aq_wfc2.fits')
    calibrate.write_detectors(
        src, {1: path}, constants.ACS_WFC,
        header_updates={'CFINSTR': ('acswfc', 'token')})
    with fits.open(path) as hdul:
        sky = float(np.median(hdul['SCI'].data))
        position = WCS(hdul['SCI'].header, hdul).all_pix2world(
            [[3.0, 5.0]], 0)
        tables = [(h.name, h.ver) for h in hdul
                  if h.name in ('WCSDVARR', 'D2IMARR')]
    res = bkg.bkg_step(path, step_config=cfg)
    assert res['level'] == pytest.approx(sky, rel=0.02)
    with fits.open(path) as hdul:
        sci, dq = hdul['SCI'].data, hdul['DQ'].data
        use = ((dq & 1) == 0) & (hdul['SRCMASK'].data == 0)
        assert abs(np.median(sci[use])) < 0.05 * sky
        assert hdul['SCI'].header['BKGLEVEL'] == pytest.approx(res['level'])
        assert hdul[0].header['CFP_BKG'].startswith('n_iter=2, level=')
        # the variance of a sky pixel is the measured one
        assert np.var(sci[use]) / np.median(hdul['VAR_RNOISE'].data[use]) \
            == pytest.approx(1.0, abs=0.15)
        np.testing.assert_allclose(
            hdul['ERR'].data ** 2,
            hdul['VAR_RNOISE'].data + hdul['VAR_POISSON'].data, rtol=1e-4)
        # HST's WCS and its tables come through the save
        assert [(h.name, h.ver) for h in hdul
                if h.name in ('WCSDVARR', 'D2IMARR')] == tables
        np.testing.assert_array_equal(
            WCS(hdul['SCI'].header, hdul).all_pix2world([[3.0, 5.0]], 0),
            position)
        assert 'DQ_HST' in hdul
    # a second run does nothing, and the drizzle's adapter reads the file
    assert bkg.bkg_step(path, step_config=cfg) is None
    assert open_detector(path).load().good.any()
    # a tool's copy gets the sky back
    work = tmp_path / 'work'
    work.mkdir()
    with fits.open(native.write_native(path, str(work))) as copy, \
            fits.open(src) as old:
        assert np.median(copy['SCI'].data) == pytest.approx(
            np.median(old['SCI', 1].data), rel=0.02)


def test_the_model_refuses_an_assigned_wcs(tmp_path):
    src = _two_chip_file(str(tmp_path / 'jtest01aq_flc.fits'))
    path = str(tmp_path / 'jtest01aq_wfc2.fits')
    calibrate.write_detectors(
        src, {1: path}, constants.ACS_WFC,
        header_updates={'CFINSTR': ('acswfc', 'token')})
    with Model(path) as model:
        assert model.meta.wcs.sip is not None
        model.meta.wcs = model.meta.wcs
        with pytest.raises(NotImplementedError):
            model.save(str(tmp_path / 'out.fits'))
