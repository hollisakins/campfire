"""MSA shutter geometry is built from shutter_state, whatever the nod pattern.

GO 8317 nods across separate MSA configurations, so its exposures carry
``nod_type`` NONE; their shutter outlines must still be computed.
"""

import numpy as np
import pytest
from astropy.io import fits
from astropy.table import Table

from campfire_pipeline.nirspec.slits import compute_slit_centers


def _spec_file(path, nod_type, shutter_states):
    exp = Table({
        'filename': [f'jw08317001001_03101_0000{i + 1}_nrs2_cal.fits' for i in range(len(shutter_states))],
        'nod_type': [nod_type] * len(shutter_states),
        'shutter_state': shutter_states,
        'v3pa': np.full(len(shutter_states), 100.0),
        'source_xpos': np.zeros(len(shutter_states)),
        'source_ypos': np.zeros(len(shutter_states)),
        'source_ra': np.full(len(shutter_states), 150.1),
        'source_dec': np.full(len(shutter_states), 2.2),
    })
    hdus = [fits.PrimaryHDU()] + [fits.ImageHDU() for _ in range(6)]
    hdus.append(fits.BinTableHDU(exp, name='EXPOSURES'))
    fits.HDUList(hdus).writeto(path)
    return str(path)


@pytest.mark.parametrize('nod_type', ['NONE', '2-SHUTTER-SLITLET'])
def test_shutters_from_shutter_state(tmp_path, nod_type):
    f = _spec_file(tmp_path / 'spec.fits', nod_type, ['x1', '1x'])
    rows = compute_slit_centers([f])
    assert [(r['shutter_idx'], r['shutter_state']) for r in rows] == [
        (0, 'source'), (-1, 'open'), (1, 'open'), (0, 'source')]


def test_row_without_source_shutter_is_refused(tmp_path):
    f = _spec_file(tmp_path / 'spec.fits', 'NONE', ['x1', '11'])
    with pytest.raises(ValueError, match='source shutter'):
        compute_slit_centers([f])
