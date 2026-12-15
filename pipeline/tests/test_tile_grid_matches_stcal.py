"""A tile is the same pixel grid on both routes into the drizzle.

The JWST route turns a tile's numbers into a gwcs through ``stcal``
(``imaging/drizzle.py:_build_output_wcs``); the exposure-adapter route builds a
plain FITS tangent plane from the same numbers (``imaging/grid.py:TileGrid``).
A mosaic of one instrument lines up with a mosaic of another only if the two
give a sky position the same pixel.

Measured on every tile declared in a production ``fields.toml`` (116 cases:
nine fields, 30 and 60 mas), the two differ by at most 8e-9 pixel, which is
the round trip of the gwcs itself. The cases here are tiles of the same kinds:
rotated, far off the tangent point, and at a half-pixel ``crpix``.
"""

import numpy as np
import pytest

from _align_gwcs import HAVE_PERSISTABLE_WCS, make_persistable_wcs

pytestmark = pytest.mark.skipif(
    not HAVE_PERSISTABLE_WCS, reason="needs jwst + gwcs for a persistable WCS")

_NY = _NX = 64
_IN_SCALE = 0.031                 # arcsec / pixel
_CRVAL = (150.1163213, 2.200973097)

# (crpix 0-indexed, shape (nx, ny), rotation deg, pixel scale arcsec)
_TILES = {
    'centred':         ((9599.5, 12454.5), (19200, 24910), 0.0, 0.03),
    'rotated':         ((9599.5, 12454.5), (19200, 24910), 20.0, 0.03),
    'far, rotated':    ((-74890.0, 23090.0), (19200, 24910), 20.0, 0.03),
    'steep rotation':  ((32959.2, 5505.2), (56759, 22171), 51.5, 0.03),
    'negative angle':  ((4000.0, 9000.0), (12000, 16000), -49.7, 0.03),
    '60 mas, half px': ((-37445.25, 11544.75), (9600, 12455), 20.0, 0.06),
}


@pytest.fixture(scope='module')
def template(tmp_path_factory):
    """One synthetic calibrated exposure at the tangent point: what ``stcal``
    reads its frames and ``wcsinfo`` from."""
    from jwst.datamodels import ImageModel

    path = str(tmp_path_factory.mktemp('grid') / 'jw00001001001_02101_00001_nrcalong.fits')
    ra, dec = _CRVAL
    w = make_persistable_wcs(ra_ref=ra, dec_ref=dec, crpix=(_NX / 2, _NY / 2),
                             scale=_IN_SCALE / 3600.0)
    w.bounding_box = ((-0.5, _NX - 0.5), (-0.5, _NY - 0.5))
    w.array_shape = (_NY, _NX)
    xs = np.array([-0.5, _NX - 0.5, _NX - 0.5, -0.5])
    ys = np.array([-0.5, -0.5, _NY - 0.5, _NY - 0.5])
    cra, cdec = w(xs, ys, with_bounding_box=False)

    m = ImageModel((_NY, _NX))
    for k, v in [('v2_ref', 120.0), ('v3_ref', 500.0), ('roll_ref', 30.0),
                 ('ra_ref', ra), ('dec_ref', dec),
                 ('v3yangle', 0.0), ('vparity', -1)]:
        setattr(m.meta.wcsinfo, k, v)
    m.meta.wcsinfo.s_region = 'POLYGON ICRS ' + ' '.join(
        f'{a:.9f} {d:.9f}' for a, d in zip(cra, cdec))
    m.meta.wcs = w
    m.save(path)
    m.close()
    return path


@pytest.mark.parametrize('name', sorted(_TILES))
def test_a_sky_position_has_one_pixel_on_both_routes(template, name):
    from campfire_pipeline.imaging.drizzle import _build_output_wcs
    from campfire_pipeline.imaging.grid import TileGrid

    crpix, shape, rotation, pixel_scale = _TILES[name]
    gwcs_tile = _build_output_wcs([template], crpix, _CRVAL, shape, rotation,
                                  pixel_scale)
    grid = TileGrid(crval=_CRVAL, crpix=crpix, shape=shape, rotation=rotation,
                    pixel_scale=pixel_scale)

    # The tile, and a detector's width beyond each edge: an exposure that only
    # partly overlaps a tile is mapped outside it.
    nx, ny = shape
    margin = 2048 * _IN_SCALE / pixel_scale
    x, y = np.meshgrid(np.linspace(-margin, nx - 1 + margin, 31),
                       np.linspace(-margin, ny - 1 + margin, 31))
    ra, dec = gwcs_tile(x, y, with_bounding_box=False)
    gx, gy = gwcs_tile.invert(ra, dec, with_bounding_box=False)
    fx, fy = grid.world_to_pixel(ra, dec)

    assert np.isfinite(fx).all() and np.isfinite(gx).all()
    # 1e-6 pixel is 30 nano-arcsec at 30 mas; the measured difference is 1e-8.
    assert np.hypot(fx - gx, fy - gy).max() < 1e-6
    # and it is the same grid, not the same offset from one: pixel to sky too
    fra, fdec = grid.pixel_to_world(x, y)
    sep = np.hypot((fra - ra) * np.cos(np.radians(dec)), fdec - dec) * 3600.0
    assert sep.max() < 1e-6 * pixel_scale
