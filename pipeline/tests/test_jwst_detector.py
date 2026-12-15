"""The exposure adapter of a JWST datamodel file (``imaging/jwstdetector.py``).

It has to hand the outlier pass and the drizzle what the file holds as a
datamodel: the same pixels, weights and sky mapping.
"""

import numpy as np
import pytest

from _align_gwcs import HAVE_PERSISTABLE_WCS, make_persistable_wcs

pytestmark = pytest.mark.skipif(
    not HAVE_PERSISTABLE_WCS, reason="needs jwst + gwcs for a persistable WCS")

_NY, _NX = 48, 64
_SCALE = 0.031                    # arcsec / pixel
_CRVAL = (150.1163213, 2.200973097)
_BBOX = ((3.5, _NX - 0.5), (-0.5, _NY - 2.5))     # (x, y)
_NAME = 'jw01727043001_02101_00001_nrcalong.fits'


def _write(path, bad_variance=True, seed=3, shift=(0.0, 0.0), hit=None):
    from jwst.datamodels import ImageModel

    rng = np.random.default_rng(seed)
    ra = _CRVAL[0] + shift[0] * _SCALE / 3600.0
    dec = _CRVAL[1] + shift[1] * _SCALE / 3600.0
    w = make_persistable_wcs(ra_ref=ra, dec_ref=dec, crpix=(_NX / 2, _NY / 2),
                             scale=_SCALE / 3600.0)
    w.bounding_box = _BBOX
    w.array_shape = (_NY, _NX)
    xs = np.array([-0.5, _NX - 0.5, _NX - 0.5, -0.5])
    ys = np.array([-0.5, -0.5, _NY - 0.5, _NY - 0.5])
    cra, cdec = w(xs, ys, with_bounding_box=False)

    m = ImageModel((_NY, _NX))
    m.data = rng.normal(size=(_NY, _NX)).astype('f4')
    m.data[5, 7] = np.nan
    if hit is not None:
        m.data[hit] += 60.0
    m.dq = np.zeros((_NY, _NX), 'u4')
    m.dq[10, 11] = 1                                  # DO_NOT_USE
    m.dq[12, 13] = 4                                  # JUMP_DET: usable
    m.err = np.ones((_NY, _NX), 'f4')
    m.var_rnoise = np.full((_NY, _NX), 0.25 if bad_variance else 1.0, 'f4')
    m.var_poisson = np.full((_NY, _NX), 0.5, 'f4')
    m.var_flat = np.full((_NY, _NX), 0.01, 'f4')
    if bad_variance:
        m.var_rnoise[20, 21] = 0.0
        m.var_rnoise[22, 23] = np.nan
    for k, v in [('v2_ref', 120.0), ('v3_ref', 500.0), ('roll_ref', 30.0),
                 ('ra_ref', ra), ('dec_ref', dec),
                 ('v3yangle', 0.0), ('vparity', -1)]:
        setattr(m.meta.wcsinfo, k, v)
    m.meta.wcsinfo.s_region = 'POLYGON ICRS ' + ' '.join(
        f'{a:.9f} {d:.9f}' for a, d in zip(cra, cdec))
    m.meta.wcs = w
    m.meta.instrument.name = 'NIRCAM'
    m.meta.instrument.filter = 'F444W'
    m.meta.instrument.detector = 'NRCALONG'
    m.meta.exposure.exposure_time = 311.366
    m.meta.exposure.effective_exposure_time = 300.629
    m.meta.exposure.mid_time = 59946.25
    m.meta.photometry.pixelarea_arcsecsq = 0.00396
    m.meta.observation.program_number = '01727'
    m.meta.observation.visit_id = '01727043001'
    m.save(path)
    m.close()
    return path


@pytest.fixture
def exposure(tmp_path):
    return _write(str(tmp_path / _NAME))


def test_the_headers_give_what_the_datamodel_does(exposure):
    from jwst.datamodels import ImageModel

    from campfire_pipeline.imaging.exposure import is_detector, open_detectors

    assert open_detectors([exposure]) is None             # the drizzle's route
    chip, = open_detectors([exposure], jwst=True)
    assert is_detector(chip)
    with ImageModel(exposure) as m:
        assert chip.exptime == pytest.approx(m.meta.exposure.exposure_time)
        assert chip.xposure == pytest.approx(
            m.meta.exposure.effective_exposure_time)
        assert chip.mid_mjd == pytest.approx(m.meta.exposure.mid_time)
        assert chip.pixel_area_arcsec2 == pytest.approx(
            m.meta.photometry.pixelarea_arcsecsq)
        assert chip.shape == m.data.shape
        x = np.array([0.0, 10.5, _NX - 1.0])
        y = np.array([0.0, 20.25, _NY - 1.0])
        np.testing.assert_array_equal(
            chip.pixel_to_world(x, y),
            m.meta.wcs(x, y, with_bounding_box=False))
    assert (chip.instrument, chip.filter, chip.detector) == (
        'nircam', 'f444w', 'nrcalong')
    assert (chip.program, chip.visit) == ('01727', '01727043001')
    assert chip.key == _NAME.removesuffix('.fits')


def test_good_pixels(exposure):
    from campfire_pipeline.imaging.exposure import open_detectors

    chip, = open_detectors([exposure], jwst=True)
    good = chip.load().good
    assert not good[5, 7]                              # not finite
    assert not good[10, 11]                            # DO_NOT_USE
    assert good[12, 13]                                # another bit
    assert not good[:, :4].any() and not good[-2:, :].any()   # off the bbox
    assert good[:-2, 4:].sum() == (_NY - 2) * (_NX - 4) - 2


def test_the_flag_file_is_applied_plane_by_plane(exposure, tmp_path):
    from campfire_pipeline.imaging import flags
    from campfire_pipeline.imaging.exposure import open_detectors

    work = str(tmp_path / 'work')
    flags.ensure(work, exposure)
    out = np.zeros((_NY, _NX), 'u4')
    out[30, 31] = 1
    flags.write_plane(work, exposure, 'OUT', out, 'test')

    chip, = open_detectors([exposure], flags_dir=work, jwst=True)
    assert not chip.load().good[30, 31]
    chip.flag_planes = tuple(p for p in flags.PLANES if p != 'OUT')
    assert chip.load().good[30, 31]                    # as the outlier pass reads


@pytest.mark.parametrize('rotation', [0.0, 20.0])
def test_the_drizzle_input_follows_the_datamodel(exposure, rotation):
    """What the drizzle takes of a JWST file, against the datamodel and the
    gwcs ``stcal`` builds for the tile."""
    from stdatamodels.jwst.datamodels import ImageModel

    from campfire_pipeline.imaging.drizzle import (
        _build_output_wcs, _prepare_detector_input)
    from campfire_pipeline.imaging.exposure import open_detectors
    from campfire_pipeline.imaging.grid import TileGrid

    crpix, shape = (99.5, 99.5), (200, 200)
    grid = TileGrid(crval=_CRVAL, crpix=crpix, shape=shape, rotation=rotation,
                    pixel_scale=0.03)
    chip, = open_detectors([exposure], jwst=True)
    mine = _prepare_detector_input(chip, grid, grid.array_shape,
                               weight_type='ivm')
    with ImageModel(exposure) as model:
        data = np.array(model.data, 'f4')
        var = np.array(model.var_rnoise, 'f4')
        wcs = model.meta.wcs
        iy, ix = np.indices(data.shape, dtype=float)
        ra, dec = wcs(ix, iy)                       # NaN off the bounding box
        tile = _build_output_wcs([exposure], crpix, _CRVAL, shape, rotation,
                                 0.03)
        x, y = tile.invert(ra, dec, with_bounding_box=False)
        exptime = float(model.meta.exposure.exposure_time)
        area = model.meta.photometry.pixelarea_arcsecsq

    np.testing.assert_array_equal(mine['data'], data)
    placed = np.isfinite(x) & np.isfinite(y)
    assert placed[:-2, 4:].all() and not placed[:, :4].any()
    assert np.isfinite(mine['pixmap']).all()
    assert np.abs(mine['pixmap'][..., 0][placed] - x[placed]).max() < 1e-6
    assert np.abs(mine['pixmap'][..., 1][placed] - y[placed]).max() < 1e-6
    # no weight off the bounding box, nor for a pixel that is not finite
    assert not mine['weight'][~placed].any()
    assert mine['weight'][5, 7] == 0
    # elsewhere the inverse read variance; zero for the flagged pixel and
    # the two without a usable variance
    weight = mine['weight'][placed]
    on = weight > 0
    np.testing.assert_array_equal(weight[on], (1 / var[placed][on]))
    assert (~on).sum() == 4
    assert mine['exptime'] == exptime
    assert mine['input_pixelarea_a2'] == area


def test_the_outlier_pass_takes_jwst_chips(tmp_path):
    """Four dithered exposures of blank sky, one with a hit: the shared pass
    (``imaging/outlier.py``) finds it through the adapter."""
    from campfire_pipeline.imaging import flags, outlier
    from campfire_pipeline.imaging.exposure import open_detectors

    work = str(tmp_path / 'work')
    shifts = [(0.0, 0.0), (3.4, 1.7), (-2.6, 4.3), (5.2, -3.1)]
    paths = []
    for n, shift in enumerate(shifts):
        name = _NAME.replace('_00001_', f'_0000{n + 1}_')
        paths.append(_write(str(tmp_path / name), bad_variance=False,
                            seed=10 + n, shift=shift,
                            hit=(20, 30) if n == 0 else None))
        flags.ensure(work, paths[-1])
    chips = open_detectors(paths, flags_dir=work, jwst=True)
    for chip in chips:
        chip.flag_planes = tuple(p for p in flags.PLANES if p != 'OUT')
    from campfire_pipeline.imaging.grid import TileGrid
    grid = TileGrid(crval=_CRVAL, crpix=(0.0, 0.0), shape=(1, 1),
                    rotation=0.0, pixel_scale=_SCALE)
    outlier.flag_detectors_block(chips, paths, work, grid, snr=(5.0, 4.0),
                             scale=(1.2, 0.7))

    found = flags.read_plane(work, paths[0], 'OUT') > 0
    assert found[20, 30]
    assert found.sum() <= 3
    for path in paths[1:]:
        assert (flags.read_plane(work, path, 'OUT') > 0).sum() <= 2
        assert flags.has_step(work, path, 'CFP_OUT')
