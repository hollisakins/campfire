"""IFU stage 3: outlier rejection against a model cube, cube background."""

import numpy as np
import pytest
from astropy.io import fits
from astropy.wcs import WCS

from campfire_pipeline.config import load_config
from campfire_pipeline.nirspec.ifu import background, outlier
from campfire_pipeline.nirspec.ifu.stage3 import finish_cube, group_by_disperser, mask_on_cube

SETTINGS = load_config(None)['nirspec']['ifu']['stage3']


# --- model cube -------------------------------------------------------------

def _celestial(n=20, scale=0.1):
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ['RA---TAN', 'DEC--TAN']
    wcs.wcs.crval = [10.0, -30.0]
    wcs.wcs.crpix = [n / 2 + 0.5, n / 2 + 0.5]
    wcs.wcs.cdelt = [-scale / 3600, scale / 3600]
    return wcs


def test_blot_interpolates_the_cube():
    """A cube linear in x, y and wavelength is reproduced exactly between
    voxels; positions off the cube or next to empty voxels give NaN."""
    z, y, x = np.mgrid[:30, :20, :20].astype(float)
    data = 2 * x - 3 * y + 0.5 * z
    data[:, :3, :] = np.nan
    wcs = _celestial()
    cube = outlier.ModelCube(data, wcs, 3.0 + 0.01 * np.arange(30))
    px = np.array([7.3, 12.8, 5.0, 40.0, 9.0])
    py = np.array([8.6, 10.1, 2.4, 10.0, 9.0])
    pz = np.array([4.2, 20.7, 10.0, 10.0, np.nan])
    ra, dec = wcs.all_pix2world(px, py, 0)
    blot = cube.blot(ra, dec, 3.0 + 0.01 * pz)
    assert np.allclose(blot[:2], (2 * px - 3 * py + 0.5 * pz)[:2], atol=1e-3)
    assert np.isnan(blot[2:]).all()


def test_model_cube_reads_a_table_wavelength_axis(tmp_path):
    """A prism cube's wavelengths are a table: the model cube places a
    wavelength between two channels by interpolating the channel index."""
    wave = 0.6 + 0.01 * np.arange(12) ** 1.5
    data = np.repeat(np.arange(12, dtype=np.float32)[:, None, None], 6, axis=1).repeat(6, axis=2)
    header = _celestial(n=6).to_header()
    header['CTYPE3'], header['CUNIT3'], header['CRPIX3'], header['CRVAL3'] = 'WAVE-TAB', 'um', 1.0, 1.0
    header['PS3_0'], header['PS3_1'] = 'WCS-TABLE', 'wavelength'
    col = fits.Column('wavelength', '12E', dim='(1,12)', array=wave[None, None, :])
    path = tmp_path / 'cube.fits'
    fits.HDUList([fits.PrimaryHDU(), fits.ImageHDU(data, header=header, name='SCI'),
                  fits.BinTableHDU.from_columns([col], name='WCS-TABLE')]).writeto(path)
    cube = outlier.ModelCube.read(str(path))
    ra, dec = cube.celestial.all_pix2world([2.5, 2.5, 2.5], [2.5, 2.5, 2.5], 0)
    lam = np.array([wave[3], (wave[7] + wave[8]) / 2, wave[-1] + 0.5])
    assert np.allclose(cube.blot(ra, dec, lam)[:2], [3.0, 7.5], atol=1e-4)
    assert np.isnan(cube.blot(ra, dec, lam)[2])


# --- flags ------------------------------------------------------------------

def _exposure(seed=0, shape=(60, 80)):
    rng = np.random.default_rng(seed)
    err = np.full(shape, 0.1)
    blot = np.ones(shape)
    sci = blot + rng.normal(0, 0.1, shape)
    lam = np.tile(np.linspace(3, 5, shape[1]), (shape[0], 1))
    return sci, err, err * 0.7, blot, lam


def test_flags_a_spike_and_its_fainter_neighbor():
    sci, err, rn, blot, lam = _exposure()
    sci[30, 40] = blot[30, 40] + 2.0     # 20 sigma
    sci[30, 41] = blot[30, 41] + 0.35    # 3.5 sigma: only as a neighbor
    sci[10, 10] = blot[10, 10] + 0.35    # 3.5 sigma, isolated: kept
    flag, valid = outlier.flag_exposure(sci, err, rn, blot, lam)
    assert flag[30, 40] and flag[30, 41] and not flag[10, 10]
    assert valid.all() and flag.sum() < 6
    alone, _ = outlier.flag_exposure(sci, err, rn, blot, lam, snr_neighbor=0)
    assert alone[30, 40] and not alone[30, 41]


def test_model_structure_is_tolerated():
    """Next to a sharp edge of the model the data may differ by the size of
    the step without being flagged."""
    sci, err, rn, blot, lam = _exposure()
    blot[:, 40:] += 5.0
    sci[:, 40:] += 5.0
    sci[20, 40] -= 3.0                   # 30 sigma, but within the step
    sci[20, 60] -= 3.0                   # same deviation on flat model
    flag, _ = outlier.flag_exposure(sci, err, rn, blot, lam, guard=0)
    assert not flag[20, 40] and flag[20, 60]


def test_noisy_pixels_are_dropped_on_read_noise_only():
    sci, err, rn, blot, lam = _exposure()
    rn[25, 25] = 5 * 0.07                # read noise 5x its neighbors
    err[40, 40] = 1.0                    # high total error (photon noise): kept
    flag, _ = outlier.flag_exposure(sci, err, rn, blot, lam)
    assert flag[25, 25] and not flag[40, 40]
    off, _ = outlier.flag_exposure(sci, err, rn, blot, lam, noisy_clip=0)
    assert not off[25, 25]


def test_guard_protects_a_bright_source():
    """Where the model says there is a bright source, data twice the model
    (an undersampled core) are not flagged; without the guard they are."""
    sci, err, rn, blot, lam = _exposure()
    blot[28:33, 20:60] += 5.0            # source: 50 sigma above the model's sky
    sci[28:33, 20:60] += 10.0            # the data are twice the model there
    sci[50, 50] += 3.0                   # an outlier on blank sky
    guarded, _ = outlier.flag_exposure(sci, err, rn, blot, lam, guard=3.0)
    assert not guarded[29:32, 22:58].any() and guarded[50, 50]
    unguarded, _ = outlier.flag_exposure(sci, err, rn, blot, lam, guard=0)
    assert unguarded[29:32, 22:58].mean() > 0.9


def test_pixels_without_a_model_are_not_compared():
    sci, err, rn, blot, lam = _exposure()
    sci[5, 5] += 10
    blot[5, 5] = np.nan
    sci[6, 6] = np.nan
    flag, valid = outlier.flag_exposure(sci, err, rn, blot, lam)
    assert not flag[5, 5] and valid[5, 5] and not valid[6, 6]
    none, _ = outlier.flag_exposure(sci, err, rn, np.full(sci.shape, np.nan), lam)
    assert not none.any()


def test_persistent_pixels():
    flags = np.zeros((6, 4, 4), bool)
    valids = np.ones((6, 4, 4), bool)
    flags[:4, 0, 0] = True               # 4 of 6: persistent
    flags[:3, 1, 1] = True               # 3 of 6: not more than half
    flags[:2, 2, 2] = True               # 2 of 2 valid, but fewer than 3
    valids[2:, 2, 2] = False
    pers = outlier.persistent(flags, valids)
    assert pers[0, 0] and not pers[1, 1] and not pers[2, 2] and pers.sum() == 1


# --- cube background --------------------------------------------------------

def _cube(nz=120, n=24, seed=0):
    rng = np.random.default_rng(seed)
    z, y, x = np.mgrid[:nz, :n, :n].astype(float)
    sky_spec = 1.0 + 0.01 * np.arange(nz)
    surface = 0.05 * (x - n / 2) / (n / 2) + 0.03 * ((y - n / 2) / (n / 2)) ** 2
    noise = rng.normal(0, 0.02, z.shape)
    source = np.hypot(x - 12, y - 12) < 3
    data = sky_spec[:, None, None] + surface + noise + 2.0 * source
    return data.astype(np.float32), sky_spec, surface, source[0]


def test_polynomial_background_recovers_a_surface():
    data, sky_spec, surface, source = _cube()
    sky = ~source
    spectrum = background.sky_spectrum(data, sky)
    model = background.polynomial_background(data - spectrum[:, None, None], sky, order=2,
                                             n_blocks=6, min_spaxels=100)
    residual = data - spectrum[:, None, None] - model
    assert abs(np.median(residual[:, sky])) < 2e-3
    assert np.std(np.median(residual, axis=0)[sky]) < 4e-3
    # the source is left alone: its flux above the true background is kept
    assert np.median(residual[:, source]) == pytest.approx(2.0, abs=0.02)
    assert not background.polynomial_background(data, sky, order=-1).any()


def test_error_ratio_is_one_for_honest_errors():
    data, _, _, source = _cube()
    noise = np.random.default_rng(3).normal(0, 0.02, data.shape).astype(np.float32)
    err = np.full(data.shape, 0.02, np.float32)
    ratio = background.error_ratio(noise, err, ~source)
    assert np.nanmedian(ratio) == pytest.approx(1.0, abs=0.03)
    assert np.nanmedian(background.error_ratio(noise, err / 2, ~source)) == pytest.approx(2.0, abs=0.06)
    few = np.zeros(source.shape, bool)
    few[0, :5] = True
    assert np.isnan(background.error_ratio(noise, err, few)).all()


def _write_cube_and_mask(tmp_path, err_scale=1.0):
    data, sky_spec, surface, source = _cube()
    wcs = _celestial(n=24)
    header = wcs.to_header()
    header['CTYPE3'], header['CRVAL3'], header['CDELT3'], header['CRPIX3'] = 'WAVE', 3.0, 0.01, 1.0
    data[:, :2, :] = np.nan              # outside the footprint
    cube_path = str(tmp_path / 'obs_g395h_f290lp_s3d.fits')
    fits.HDUList([fits.PrimaryHDU(),
                  fits.ImageHDU(data, header=header, name='SCI'),
                  fits.ImageHDU(np.full(data.shape, 0.02 * err_scale, np.float32),
                                header=header, name='ERR')]).writeto(cube_path)
    # source mask on a finer grid of the same sky
    fine = _celestial(n=96, scale=0.025)
    yy, xx = np.mgrid[:96, :96]
    ra, dec = fine.all_pix2world(xx, yy, 0)
    cx, cy = wcs.all_world2pix(ra, dec, 0)
    mask = (np.hypot(cx - 12, cy - 12) < 4).astype(np.uint8)
    mask_path = str(tmp_path / 'obs_srcmask.fits')
    fits.HDUList([fits.PrimaryHDU(), fits.ImageHDU(mask, header=fine.to_header(), name='MASK')]
                 ).writeto(mask_path)
    return cube_path, mask_path, wcs


def test_mask_on_cube(tmp_path):
    cube_path, mask_path, wcs = _write_cube_and_mask(tmp_path)
    on_cube = mask_on_cube(mask_path, wcs, (24, 24))
    yy, xx = np.mgrid[:24, :24]
    r = np.hypot(xx - 12, yy - 12)
    assert on_cube[r < 3.3].all() and not on_cube[r > 4.7].any()


def test_finish_cube_subtracts_background_and_records_it(tmp_path):
    cube_path, mask_path, _ = _write_cube_and_mask(tmp_path)
    before = fits.getdata(cube_path, 'SCI')
    settings = dict(SETTINGS, min_sky_spaxels=100, background_blocks=6)
    stats = finish_cube(cube_path, mask_path, settings,
                        {'CMPFRVER': ('1.2.3', 'version')})
    with fits.open(cube_path) as hdul:
        sci, bkg, srcmask = hdul['SCI'].data, hdul['BKG'].data, hdul['SRCMASK'].data
        assert np.allclose(sci + bkg, before, equal_nan=True, atol=1e-5)
        assert (srcmask[:2] == 255).all() and srcmask[12, 12] == 1 and srcmask[5, 5] == 0
        assert abs(np.nanmedian(sci[:, srcmask == 0])) < 2e-3
        assert np.nanmedian(sci[:, 11:14, 11:14]) == pytest.approx(2.0, abs=0.03)
        assert hdul['ERRRATIO'].data.shape == (sci.shape[0],)
        ph = hdul[0].header
        assert ph['CMPFRVER'] == '1.2.3' and ph['CFBKGORD'] == 2
        assert ph['CFERRRAT'] == pytest.approx(1.0, abs=0.05) and ph['CFERRSCL'] == 1.0
    assert stats['footprint_spaxels'] == 22 * 24


def test_finish_cube_rescales_errors_that_are_off(tmp_path):
    cube_path, mask_path, _ = _write_cube_and_mask(tmp_path, err_scale=0.5)
    settings = dict(SETTINGS, min_sky_spaxels=100, background_blocks=6)
    stats = finish_cube(cube_path, mask_path, settings, {})
    assert stats['error_scale'] == pytest.approx(2.0, abs=0.1)
    assert np.nanmedian(fits.getdata(cube_path, 'ERR')) == pytest.approx(0.02, rel=0.05)


def test_finish_cube_without_sky_subtracts_nothing(tmp_path):
    cube_path, mask_path, _ = _write_cube_and_mask(tmp_path)
    before = fits.getdata(cube_path, 'SCI')
    stats = finish_cube(cube_path, mask_path, dict(SETTINGS, min_sky_spaxels=10_000), {})
    assert np.allclose(fits.getdata(cube_path, 'SCI'), before, equal_nan=True)
    assert fits.getval(cube_path, 'CFBKGORD') == -1 and stats['error_scale'] == 1.0


def test_group_by_disperser(tmp_path):
    for name, grating, filt in (('a', 'G395H', 'F290LP'), ('b', 'PRISM', 'CLEAR'),
                                ('c', 'G395H', 'F290LP')):
        hdu = fits.PrimaryHDU()
        hdu.header['GRATING'], hdu.header['FILTER'] = grating, filt
        hdu.writeto(tmp_path / f'{name}_cal.fits')
    groups = group_by_disperser([str(tmp_path / f'{n}_cal.fits') for n in 'cba'])
    assert sorted(groups) == [('g395h', 'f290lp'), ('prism', 'clear')]
    assert [f[-10] for f in groups[('g395h', 'f290lp')]] == ['a', 'c']
