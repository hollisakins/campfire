"""``stage2.fix_units`` gives the same canonical however often stage 2a runs over it."""
import numpy as np
import pytest
from astropy.io import fits

from campfire_pipeline.nirspec import stage2


def _canonical(path, pthloss, photmjsr):
    sci = fits.ImageHDU(np.full((2, 3), 4.0, dtype=np.float32), name='SCI')
    sci.header['PTHLOSS'] = pthloss
    sci.header['PHOTMJSR'] = photmjsr
    hdus = [fits.PrimaryHDU(), sci]
    for name in ('ERR', 'VAR_POISSON', 'VAR_RNOISE', 'VAR_FLAT'):
        hdus.append(fits.ImageHDU(np.full((2, 3), 4.0, dtype=np.float32), name=name))
    fits.HDUList(hdus).writeto(path)
    return {'path': str(path), 'name': path.name}


@pytest.mark.parametrize('pthloss, srcflux, sci', [('UNIFORM', 'F', 2.0), ('POINT', 'T', 4.0)])
def test_second_run_changes_nothing(tmp_path, pthloss, srcflux, sci):
    file = _canonical(tmp_path / 'c.fits', pthloss, 2.0)
    for _ in range(2):
        stage2.fix_units(file)
        with fits.open(file['path']) as h:
            assert h[0].header['SRCFLUX'] == srcflux
            assert h['SCI'].header['BUNIT'] == 'MJy'
            np.testing.assert_allclose(h['SCI'].data, sci)
            np.testing.assert_allclose(h['VAR_RNOISE'].data, 4.0 if pthloss == 'POINT' else 1.0)
