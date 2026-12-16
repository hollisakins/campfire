"""The HST detector adapter (``hst/exposure.py``): shared code opens a
canonical HST file through ``imaging/exposure.py`` and reads what
``calibrate`` wrote."""

import numpy as np
import pytest
from astropy.io import fits
from astropy.wcs import WCS

from campfire_pipeline.hst import constants
from campfire_pipeline.hst.steps import calibrate
from campfire_pipeline.imaging.exposure import (
    Detector, adapter_for, open_detectors)
from test_hst_calibrate import EXPTIME, _two_chip_file


@pytest.fixture
def files(tmp_path):
    src = _two_chip_file(str(tmp_path / 'jtest01aq_flc.fits'))
    with fits.open(src, mode='update') as hdul:
        hdul[0].header['FILTER1'] = 'CLEAR1L'
        hdul[0].header['FILTER2'] = 'F814W'
        hdul[0].header['PROPOSID'] = 14096
        hdul[0].header['EXPSTART'] = 57311.40
        hdul[0].header['EXPEND'] = 57311.41
    out = {1: str(tmp_path / 'jtest01aq_wfc2.fits'),
           2: str(tmp_path / 'jtest01aq_wfc1.fits')}
    calibrate.write_detectors(
        src, out, constants.ACS_WFC,
        header_updates={'CFINSTR': ('acswfc', 'token')})
    return [out[2], out[1]]


def test_shared_code_opens_a_canonical_file_as_an_hst_detector(files):
    assert adapter_for(files[0]).__name__ == 'campfire_pipeline.hst.exposure'
    chips = open_detectors(files)
    assert all(isinstance(c, Detector) for c in chips)
    one = chips[0]
    assert (one.key, one.instrument, one.filter, one.detector) == (
        'jtest01aq_wfc1', 'acswfc', 'f814w', 'wfc1')
    # the two detectors are one exposure of one visit
    assert {c.exposure_id for c in chips} == {'jtest01aq'}
    assert one.visit == 'jtest0' and one.program == '14096'
    assert one.xposure == EXPTIME and one.shape == (64, 128)
    assert one.pixel_area_arcsec2 == pytest.approx(0.0025)
    assert one.mid_mjd == pytest.approx(57311.405)


def test_the_arrays_and_the_sky_positions_are_the_files(files):
    one = open_detectors(files)[0]
    arrays = one.load()
    with fits.open(files[0]) as hdul:
        np.testing.assert_array_equal(arrays.sci, hdul['SCI'].data)
        np.testing.assert_array_equal(arrays.var_rnoise,
                                      hdul['VAR_RNOISE'].data)
        np.testing.assert_array_equal(arrays.good, (hdul['DQ'].data & 1) == 0)
        assert not arrays.var_flat.any()
        x, y = np.array([3.0, 100.0]), np.array([5.0, 40.0])
        np.testing.assert_array_equal(
            one.pixel_to_world(x, y),
            WCS(hdul['SCI'].header, hdul).all_pix2world(x, y, 0))


def test_a_mosaic_counts_an_exposure_once(files):
    chips = open_detectors(files)
    primary, sci = type(chips[0]).mosaic_header(chips)
    cards = {k: v for k, v, _ in primary}
    assert (cards['TELESCOP'], cards['INSTRUME'], cards['DETECTOR'],
            cards['FILTER'], cards['PROPOSID']) == (
        'HST', 'ACS', 'WFC', 'F814W', '14096')
    assert cards['EXPSTART'] == 57311.40 and cards['EXPEND'] == 57311.41
    sci_cards = {k: v for k, v, _ in sci}
    assert sci_cards['PHOTMJSR'] == pytest.approx(chips[0].photmjsr)
    assert sci_cards['PHOTSPRD'] == 0
