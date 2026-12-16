"""HST ``persist`` (``hst/steps/persist.py``): WFC3/IR persistence flagged
from the archive's prediction when it is on disk, else from the pixels the
field's earlier exposures saturated."""

import io
import os
import tarfile

import numpy as np
import pytest
from astropy.io import fits

from campfire_pipeline.common import wfc3_persist
from campfire_pipeline.hst import constants
from campfire_pipeline.hst.steps import calibrate, persist
from test_hst_calibrate import _two_chip_file

SHAPE = (64, 128)


def _exposure(tmp_path, root, start, bright=None):
    """A canonical detector file standing in for a WFC3/IR exposure."""
    src = _two_chip_file(str(tmp_path / f'{root}_flt.fits'))
    path = str(tmp_path / f'{root}_ir.fits')
    calibrate.write_detectors(src, {1: path}, constants.ACS_WFC,
                              header_updates={'CFINSTR': ('wfc3ir', 'token')})
    with fits.open(path, mode='update') as hdul:
        hdul[0].header['EXPSTART'] = start
        # ACS's bits in the stand-in mean other things on WFC3/IR
        hdul[calibrate.NATIVE_DQ].data[:] = 0
        hdul['DQ'].data[:] = 0
        if bright is not None:
            y, x = bright
            # 80,000 electrons in the exposure, as surface brightness
            hdul['SCI'].data[y, x] = (80000.0 / hdul[0].header['EXPTIME']
                                      * hdul['SCI'].header['PHOTMJSR'])
    return path


def test_the_in_field_rule_flags_what_an_earlier_exposure_saturated(tmp_path):
    first = _exposure(tmp_path, 'itest01aq', 57000.000, bright=(10, 20))
    second = _exposure(tmp_path, 'itest01bq', 57000.010)
    late = _exposure(tmp_path, 'itest02aq', 57000.500)
    files = [first, second, late]
    # start to start, within the window, earlier only
    assert persist.earlier_exposures(second, files, 2500.0) == [first]
    assert persist.earlier_exposures(first, files, 2500.0) == []
    assert persist.earlier_exposures(late, files, 2500.0) == []

    sci = fits.getdata(second, 'SCI')
    source, lost = persist.persist_step(second, None, [first],
                                        step_config={'fluence': 70000.0})
    assert (source, lost) == (persist.IN_FIELD, 1)
    with fits.open(second) as hdul:
        flagged = (hdul[calibrate.NATIVE_DQ].data & persist.PERSIST_BIT) != 0
        assert flagged.sum() == 1 and flagged[10, 20]
        assert hdul['DQ'].data[10, 20] & 1
        assert (hdul['DQ'].data & 1).sum() == 1
        np.testing.assert_array_equal(hdul['SCI'].data, sci)
        assert hdul[0].header['CFP_PERS'].startswith('in-field n=1 px=1 [')
    # current while the earlier exposures are the same; due when they change
    assert persist.is_current(second, None, [first])
    assert persist.persist_step(second, None, [first]) is None
    assert not persist.is_current(second, None, [])


def test_the_archives_prediction_is_preferred_and_replaces_the_rule(tmp_path):
    first = _exposure(tmp_path, 'itest01aq', 57000.000, bright=(10, 20))
    second = _exposure(tmp_path, 'itest01bq', 57000.010)
    persist.persist_step(second, None, [first])
    model = np.zeros(SHAPE)
    model[30:32, 40:43] = 0.05          # above the 0.01 e-/s threshold
    model[5, 5] = 0.005
    product = str(tmp_path / 'itest01bq_persist.fits')
    fits.HDUList([fits.PrimaryHDU(), fits.ImageHDU(model)]).writeto(product)
    # the prediction has arrived: the in-field flags are due for replacement
    assert not persist.is_current(second, product, [first])
    source, lost = persist.persist_step(second, product, [first],
                                        step_config={'threshold': 0.01})
    assert (source, lost) == (persist.ARCHIVE, 6)
    with fits.open(second) as hdul:
        flagged = (hdul[calibrate.NATIVE_DQ].data & persist.PERSIST_BIT) != 0
        assert flagged.sum() == 6 and not flagged[10, 20]
        assert hdul['DQ'].data[10, 20] == 0
        assert hdul[0].header['CFP_PERS'] == 'archive >0.01 px=6 max=0.050'
    assert persist.is_current(second, product, [])
    # a prediction of another shape is not this exposure's
    fits.HDUList([fits.PrimaryHDU(), fits.ImageHDU(np.zeros((8, 8)))]).writeto(
        product, overwrite=True)
    with pytest.raises(ValueError, match='not a prediction'):
        persist.persist_step(second, product, [], overwrite=True)


def test_predictions_are_kept_beside_the_raw_files_of_their_program(
        tmp_path, monkeypatch):
    raw_root = tmp_path / 'raw' / 'wfc3ir'
    assert wfc3_persist.product_path(str(raw_root), 'iczgn2cbq') == str(
        raw_root / 'czg' / 'persist' / 'iczgn2cbq_persist.fits')
    assert wfc3_persist.visit_of('iczgn2cbq') == 'N2'

    blob = io.BytesIO()
    with tarfile.open(fileobj=blob, mode='w:gz') as tar:
        for name in ('14096.VisitN2/iczgn2cbq_persist.fits',
                     '14096.VisitN2/iczgn2cbq_extper.fits',
                     '../outside_persist.fits'):
            info = tarfile.TarInfo(name)
            info.size = 4
            tar.addfile(info, io.BytesIO(b'data'))
    asked = []

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def urlopen(request, timeout=None):
        asked.append(request.full_url)
        return Response(blob.getvalue())

    monkeypatch.setattr(wfc3_persist.urllib.request, 'urlopen', urlopen)
    result = wfc3_persist.fetch_predictions(
        {14096: ['iczgn2cbq', 'iczgn2cdq']}, str(raw_root))
    assert asked == ['https://archive.stsci.edu/pub/wfc3_persist/14096/'
                     'VisitN2/14096.VisitN2.tar.gz']
    assert result['fetched'] == 1 and list(result['missing']) == ['iczgn2cdq']
    kept = sorted(os.listdir(raw_root / 'czg' / 'persist'))
    # only the total prediction, and nothing written outside the directory
    assert kept == ['iczgn2cbq_persist.fits', 'outside_persist.fits']
    assert not (raw_root / 'czg' / 'outside_persist.fits').exists()
