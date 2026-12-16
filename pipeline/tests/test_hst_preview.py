"""HST ``preview`` (``hst/steps/preview.py``): the shared render, with the
pixels the calibration and ``crreject`` flagged drawn at the noise floor."""

import os

import numpy as np
from astropy.io import fits

from campfire_pipeline.hst import constants
from campfire_pipeline.hst.steps import calibrate, preview
from test_hst_calibrate import _two_chip_file


def test_flagged_pixels_are_blanked_and_the_pair_is_written(tmp_path,
                                                            monkeypatch):
    src = _two_chip_file(str(tmp_path / 'jtest01aq_flc.fits'))
    path = str(tmp_path / 'jtest01aq_wfc2.fits')
    calibrate.write_detectors(
        src, {1: path}, constants.ACS_WFC,
        header_updates={'CFINSTR': ('acswfc', 'token')})
    with fits.open(path) as hdul:
        flagged = (hdul['DQ'].data & 1) != 0
        sci = hdul['SCI'].data.copy()
    assert flagged.any()
    seen = {}
    render = preview.render

    def spy(data, err, *args):
        seen['data'] = np.array(data)
        return render(data, err, *args)

    monkeypatch.setattr(preview, 'render', spy)
    preview.preview_step(path, step_config={'max_dim': 64})
    assert not seen['data'][flagged].any()
    np.testing.assert_array_equal(seen['data'][~flagged], sci[~flagged])
    assert os.path.exists(str(tmp_path / 'jtest01aq_wfc2_preview.png'))
    assert os.path.exists(str(tmp_path / 'jtest01aq_wfc2_full.png'))
    with fits.open(path) as hdul:
        assert hdul[0].header['CFP_PREV'] == preview.PREVIEW_KIND
        np.testing.assert_array_equal(hdul['SCI'].data, sci)
    # nothing to do the second time
    seen.clear()
    preview.preview_step(path, step_config={'max_dim': 64})
    assert not seen
