"""IFU extraction: aperture weights and the sum over a cube."""

import numpy as np
import pytest
from astropy.wcs import WCS

from campfire_pipeline.nirspec.ifu import extract

SCALE = 0.1  # arcsec per spaxel


def _wcs(n=41, ra=53.0, dec=-27.0):
    w = WCS(naxis=2)
    w.wcs.ctype = ['RA---TAN', 'DEC--TAN']
    w.wcs.crval = [ra, dec]
    w.wcs.crpix = [(n + 1) / 2, (n + 1) / 2]
    w.wcs.cdelt = [-SCALE / 3600, SCALE / 3600]
    return w


@pytest.mark.parametrize('dx, dy', [(0.0, 0.0), (0.37, -0.21), (-1.05, 0.5)])
def test_circle_area_is_exact_wherever_it_sits(dx, dy):
    w = _wcs()
    ra = 53.0 + dx / 3600 / np.cos(np.radians(-27.0))
    weights = extract.aperture_weights(w, (41, 41), ra, -27.0 + dy / 3600, 0.25, 0.25, 0.0)
    assert weights.sum() * SCALE ** 2 == pytest.approx(np.pi * 0.25 ** 2, rel=0.02)
    assert weights.max() == 1.0 and weights.min() == 0.0


def test_ellipse_points_along_its_position_angle():
    w = _wcs()
    north = extract.aperture_weights(w, (41, 41), 53.0, -27.0, 1.0, 0.2, 0.0)
    east = extract.aperture_weights(w, (41, 41), 53.0, -27.0, 1.0, 0.2, 90.0)
    c = 20
    assert north[c + 8, c] == 1 and north[c, c + 8] == 0 and north[c, c - 8] == 0
    # east is toward -x on a north-up grid with RA increasing to the left
    assert east[c, c - 8] == 1 and east[c + 8, c] == 0
    assert north.sum() == pytest.approx(east.sum(), rel=0.01)


def test_aperture_defaults_and_ellipse():
    assert extract.aperture({'id': 1}, 0.25) == (0.25, 0.25, 0.0)
    assert extract.aperture({'radius': 0.4}, 0.25) == (0.4, 0.4, 0.0)
    assert extract.aperture({'a': 0.5, 'b': 0.3, 'pa': 30}, 0.25) == (0.5, 0.3, 30.0)


def test_extraction_recovers_a_flat_source_and_its_units():
    """A uniform 1 MJy/sr over the aperture is 1 MJy/sr times its area."""
    w = _wcs()
    weights = extract.aperture_weights(w, (41, 41), 53.0, -27.0, 0.5, 0.5, 0.0)
    wave = np.linspace(1.0, 5.0, 7)
    sci = np.ones((7, 41, 41), np.float32)
    err = np.full((7, 41, 41), 0.1, np.float32)
    sr = (SCALE / 206264.806) ** 2
    out = extract.extract_spectrum(sci, err, wave, weights, sr)
    area = weights.sum() * sr
    assert out['fnu'] == pytest.approx(np.full(7, area * 1e12), rel=1e-6)
    assert out['fnu_err'] == pytest.approx(0.1 * np.sqrt((weights ** 2).sum()) * sr * 1e12, rel=1e-6)
    lam = wave * 1e4
    assert out['flam'] == pytest.approx(out['fnu'] * 1e-29 * 2.99792458e18 / lam ** 2, rel=1e-6)
    assert np.all(out['coverage'] == 1)


def test_missing_spaxels_are_made_up_from_the_profile_or_left_nan():
    w = _wcs()
    weights = extract.aperture_weights(w, (41, 41), 53.0, -27.0, 0.5, 0.5, 0.0)
    yy, xx = np.mgrid[:41, :41]
    profile = np.exp(-((xx - 20) ** 2 + (yy - 20) ** 2) / (2 * 1.5 ** 2))
    sci = np.repeat(profile[None], 3, axis=0).astype(np.float32)
    err = np.full_like(sci, 0.01)
    full = extract.extract_spectrum(sci, err, np.array([2.0, 3.0, 4.0]), weights, 1.0)
    sci[1, 20, 22] = np.nan          # a spaxel off the peak: corrected
    sci[2, 18:23, 18:23] = np.nan    # the core: too little left
    out = extract.extract_spectrum(sci, err, np.array([2.0, 3.0, 4.0]), weights, 1.0)
    assert out['fnu'][0] == pytest.approx(full['fnu'][0])
    assert out['coverage'][1] < 1
    assert out['fnu'][1] == pytest.approx(full['fnu'][1], rel=0.01)
    assert np.isnan(out['fnu'][2]) and out['coverage'][2] < 0.8


def test_aperture_correction():
    from campfire_pipeline.nirspec.ifu.apcorr import aperture_correction

    wave = np.array([0.6, 1.8, 3.0, 5.0, 5.3])
    table = np.array([aperture_correction(wave, r) for r in np.arange(0.10, 0.501, 0.02)])
    assert np.all(table > 1) and np.all(np.diff(table, axis=0) < 0)
    # measured on the stars at 1.8 and 5.0 micron
    assert 1 / aperture_correction(wave, 0.15)[[1, 3]] == pytest.approx([0.731, 0.582], abs=0.002)
    assert np.all(np.isnan(aperture_correction(wave, 0.09)))
    assert np.all(np.isnan(aperture_correction(wave, 0.51)))
    assert np.all(np.isnan(aperture_correction(wave, 0.4, 0.2)))
    assert np.isnan(aperture_correction([0.55, 5.4], 0.25)).all()


# --- the spectrum file --------------------------------------------------------

# a prism-like non-linear wavelength grid, as cube_build writes it with linear_wave=False
TABLE_WAVE = 0.6 + 0.004 * np.arange(30) ** 1.5


def _cube_file(path, n=21, nw=30, slice_pa=None, footprint=None, table=False):
    from astropy.io import fits
    w = WCS(naxis=3)
    w.wcs.ctype = ['RA---TAN', 'DEC--TAN', 'WAVE']
    w.wcs.cunit = ['deg', 'deg', 'um']
    w.wcs.crval = [53.0, -27.0, 1.0]
    w.wcs.crpix = [(n + 1) / 2, (n + 1) / 2, 1]
    w.wcs.cdelt = [-SCALE / 3600, SCALE / 3600, 0.1]
    h = w.to_header()
    h['BUNIT'] = 'MJy/sr'
    h['PIXAR_SR'] = (SCALE / 206264.806) ** 2
    extra = []
    if table:
        del h['CDELT3']
        h['CTYPE3'], h['CUNIT3'], h['CRVAL3'] = 'WAVE-TAB', 'um', 1.0
        h['PS3_0'], h['PS3_1'] = 'WCS-TABLE', 'wavelength'
        col = fits.Column('wavelength', f'{nw}E', dim=f'(1,{nw})', array=TABLE_WAVE[None, None, :nw])
        extra = [fits.BinTableHDU.from_columns([col], name='WCS-TABLE')]
    yy, xx = np.mgrid[:n, :n]
    c = (n - 1) / 2
    # a source elongated north-south: brighter along the strip of pa=0
    img = np.exp(-((xx - c) ** 2 / (2 * 1.0 ** 2) + (yy - c) ** 2 / (2 * 4.0 ** 2)))
    sci = np.repeat(img[None], nw, axis=0).astype(np.float32)
    primary = fits.Header({'PROGRAM': '01216', 'GRATING': 'PRISM', 'FILTER': 'CLEAR',
                           'EFFEXPTM': 1000.0, 'FILENAME': 'x_s3d.fits'})
    if slice_pa is not None:
        primary['CFSLCPA'] = slice_pa
    srcmask = np.zeros((n, n), np.uint8)
    if footprint is not None:
        srcmask[~footprint] = 255
    hdrtab = fits.BinTableHDU.from_columns([
        fits.Column('FILENAME', 'A40', array=['jw1_nrs1_cal.fits', 'jw2_nrs1_cal.fits']),
        fits.Column('DETECTOR', 'A4', array=['NRS1', 'NRS1']),
        fits.Column('PATT_NUM', 'K', array=[1, 2]),
        fits.Column('EFFEXPTM', 'D', array=[500.0, 500.0]),
        fits.Column('PA_V3', 'D', array=[10.0, 10.0])], name='HDRTAB')
    fits.HDUList([fits.PrimaryHDU(header=primary),
                  fits.ImageHDU(sci, header=h, name='SCI'),
                  fits.ImageHDU(np.full_like(sci, 0.01), header=h, name='ERR'),
                  fits.ImageHDU(np.zeros(sci.shape, np.int32), header=h, name='DQ'),
                  fits.ImageHDU(np.ones_like(sci), header=h, name='WMAP'),
                  hdrtab,
                  fits.ImageHDU(np.zeros_like(sci), header=h, name='BKG'),
                  fits.ImageHDU(srcmask, header=w.celestial.to_header(), name='SRCMASK'),
                  fits.ImageHDU(np.ones(nw, np.float32), name='ERRRATIO')] + extra).writeto(path)


@pytest.mark.parametrize('table', [False, True], ids=['linear', 'table'])
def test_spectrum_file_is_the_spectrum_and_its_cube(tmp_path, table):
    """The spectrum file holds the spectrum and its cube; a prism cube's
    table wavelength axis comes with its table, so the header still parses."""
    from astropy.io import fits
    from campfire_pipeline.metadata.reader import read_fits_metadata
    from campfire_pipeline.nirspec.ifu import spectrum
    from campfire_pipeline.nirspec.redshift_fitting import _load_and_prepare_spectrum

    cube = str(tmp_path / 'obs_prism_clear_s3d.fits')
    _cube_file(cube, slice_pa=0.0, table=table)
    target = dict(id=3, ra=53.0, dec=-27.0)
    path, spec = spectrum.write_target_spectrum(
        cube, target, dict(radius=0.25, oversample=4, min_coverage=0.8))
    assert path.endswith('obs_prism_clear_3_spec.fits')
    with fits.open(path) as h:
        assert [x.name for x in h] == ['PRIMARY', 'SPEC1D', 'SCI', 'ERR', 'DQ', 'WMAP', 'BKG',
                                       'SRCMASK', 'APERTURE', 'P2D_SCI', 'P2D_ERR', 'P2D_PROF',
                                       'ERRRATIO', 'EXPOSURES'] + (['WCS-TABLE'] if table else [])
        # the pseudo-slit runs along the source (north-south here): its
        # brightest bin is the middle one, at the target
        p2d, prof = h['P2D_SCI'].data, h['P2D_PROF'].data
        assert p2d.shape == (len(prof), 30)
        assert prof['pos'][np.argmax(p2d[:, 15])] == 0.0
        assert prof['aperture'].sum() * SCALE ** 2 == pytest.approx(np.pi * 0.25 ** 2, rel=0.03)
        assert h['P2D_SCI'].header['CFP2DHW'] == pytest.approx(0.25)
        assert h['SCI'].data.shape == (30, 21, 21)
        wave = TABLE_WAVE if table else 1.0 + 0.1 * np.arange(30)
        assert np.allclose(h['SPEC1D'].data['wave'], wave)
        w3 = WCS(h['SCI'].header, h)
        assert np.allclose(w3.sub([3]).all_pix2world(np.arange(30), 0)[0] * (1 if table else 1e6),
                           wave)
        p = h[0].header
        assert p['SRCRA'] == 53.0 and p['CFTARGID'] == 3 and p['CFAPA'] == 0.25
        assert p['FILENAME'] == 'obs_prism_clear_3_spec.fits'
        assert p['EFFEXPTM'] == 1000.0
        assert h['APERTURE'].data.sum() * SCALE ** 2 == pytest.approx(np.pi * 0.25 ** 2, rel=0.03)
        assert list(h['EXPOSURES'].data['source_ra']) == [53.0, 53.0]
        assert set(h['SPEC1D'].columns.names) >= {'wave', 'fnu', 'fnu_err', 'flam', 'flam_err'}
        # the correction is offered, not applied
        assert np.allclose(h['SPEC1D'].data['fnu'], spec['fnu']) and p['CFAPCORR'] is False
        inside = h['SPEC1D'].data['wave'] < 5.3
        assert np.all(h['SPEC1D'].data['apcorr'][inside] > 1.1)
    wav, flux, err, mask = _load_and_prepare_spectrum(path)
    assert mask.sum() == 30 - 10 and np.allclose(flux, spec['fnu'])   # it drops 5 at each end
    meta = read_fits_metadata(tmp_path / 'obs_prism_clear_3_spec.fits', 'obs')
    assert meta['ra'] == 53.0 and meta['dec'] == -27.0 and meta['source_id'] == '3'
    assert meta['exposure_time'] == 1000.0


def test_point_source_fluxes_are_corrected(tmp_path):
    from astropy.io import fits
    from campfire_pipeline.nirspec.ifu import spectrum

    cube = str(tmp_path / 'obs_prism_clear_s3d.fits')
    _cube_file(cube, slice_pa=0.0)
    settings = dict(radius=0.25, oversample=4, min_coverage=0.8)
    target = dict(id=1, ra=53.0, dec=-27.0)
    with fits.open(spectrum.write_target_spectrum(cube, target, settings)[0]) as h:
        plain, p2d = h['SPEC1D'].data.copy(), h['P2D_SCI'].data.copy()
    path, _ = spectrum.write_target_spectrum(cube, {**target, 'point_source': True}, settings)
    with fits.open(path) as h:
        assert h[0].header['CFAPCORR'] is True
        s = h['SPEC1D'].data
        for c in ('fnu', 'fnu_err', 'flam', 'flam_err'):
            assert np.allclose(s[c], plain[c] * plain['apcorr'])
        assert np.array_equal(s['apcorr'], plain['apcorr'])
        assert np.array_equal(h['P2D_SCI'].data, p2d)
    with pytest.raises(ValueError, match='circular'):
        spectrum.write_target_spectrum(cube, {**target, 'point_source': True},
                                       {**settings, 'radius': 0.8})


def test_exposure_time_counts_each_exposure_once():
    from campfire_pipeline.nirspec.ifu.spectrum import exposure_time
    rows = {'FILENAME': np.array(['jw1_nrs1_cal.fits', 'jw1_nrs2_cal.fits', 'jw2_nrs1_cal.fits',
                                  'jw2_nrs2_cal.fits']),
            'EFFEXPTM': np.array([100.0, 100.0, 100.0, 100.0])}
    assert exposure_time(rows) == 200.0


@pytest.mark.parametrize('table', [False, True], ids=['linear', 'table'])
def test_qa_plots_are_written(tmp_path, table):
    """Each IFU QA plot runs on the files its stage writes."""
    import matplotlib
    matplotlib.use('Agg')
    from campfire_pipeline.nirspec import plots
    from campfire_pipeline.nirspec.ifu import sourcemask, spectrum

    cube = str(tmp_path / 'obs_prism_clear_s3d.fits')
    _cube_file(cube, table=table)
    target = dict(id=1, ra=53.0, dec=-27.0, a=0.4, b=0.2, pa=30.0)
    path, _ = spectrum.write_target_spectrum(cube, target,
                                             dict(radius=0.25, oversample=4, min_coverage=0.8))
    plots.plot_ifu_cube_qa(cube, str(tmp_path / 'cube.pdf'), targets=[target])
    plots.plot_ifu_spectrum_qa(path, str(tmp_path / 'spec.pdf'))
    plots.plot_ifu_slice_pattern({'PRISM CLEAR NRS1': {0: np.ones(5), 3: -np.ones(4)}},
                                 {'PRISM CLEAR NRS1': [0.01, 0.02]}, str(tmp_path / 'slicebg.pdf'))
    rng = np.random.default_rng(0)
    ra = 53.0 + rng.uniform(-1.5, 1.5, 2000) / 3600
    dec = -27.0 + rng.uniform(-1.5, 1.5, 2000) / 3600
    samples = dict(ra=ra, dec=dec, value=rng.normal(0, 1, 2000), ra_all=ra, dec_all=dec)
    settings = dict(scale=0.025, coarse=0.1, pad=1.0, smooth=0.0375, threshold=3.0, npixels=12,
                    npixels_ifu=4, grow=0.15, target_radius=0.25, detect_ifu=False, register=False)
    sourcemask.build_source_mask(samples, [], [target], settings).writeto(tmp_path / 'm.fits')
    plots.plot_ifu_source_mask(str(tmp_path / 'm.fits'), str(tmp_path / 'm.pdf'), targets=[target])
    for name in ('cube.pdf', 'spec.pdf', 'slicebg.pdf', 'm.pdf'):
        assert (tmp_path / name).stat().st_size > 1000


def test_slice_position_angle_follows_the_slices():
    from campfire_pipeline.nirspec.ifu.geometry import slice_position_angle

    # 30 slices 0.1" apart across, each 3" long, at PA 70 deg (E of N)
    pa = np.deg2rad(70.0)
    along = np.linspace(-1.5, 1.5, 60)
    k, east, north = [], [], []
    for s in range(30):
        across = (s - 14.5) * 0.1
        k.append(np.full(along.size, s))
        east.append(along * np.sin(pa) + across * np.cos(pa))
        north.append(along * np.cos(pa) - across * np.sin(pa))
    k, east, north = (np.concatenate(a) for a in (k, east, north))
    dec = -27.0 + north / 3600
    ra = 53.0 + east / 3600 / np.cos(np.deg2rad(-27.0))
    assert slice_position_angle(k, ra, dec) == pytest.approx(70.0, abs=0.05)


def test_sky_apertures_are_the_aperture_and_the_field(tmp_path):
    from campfire_pipeline.nirspec.ifu import spectrum

    n = 21
    footprint = np.zeros((n, n), bool)
    footprint[3:18, 5:16] = True          # 15 rows (north) x 11 columns (east)
    cube = str(tmp_path / 'obs_prism_clear_s3d.fits')
    _cube_file(cube, n=n, slice_pa=0.0, footprint=footprint)
    target = dict(id=1, ra=53.0, dec=-27.0, a=0.4, b=0.2, pa=30.0)
    path, _ = spectrum.write_target_spectrum(cube, target,
                                             dict(radius=0.25, oversample=4, min_coverage=0.8))
    src, fov = spectrum.sky_apertures(path)
    assert (src['shape'], src['aperture_name'], src['shutter_state']) == ('ellipse', 'IFU', 'source')
    assert (src['aperture_height_arcsec'], src['aperture_width_arcsec']) == pytest.approx((0.8, 0.4))
    assert src['position_angle'] == 30.0
    assert (fov['shape'], fov['aperture_name'], fov['shutter_state']) == ('rect', 'IFU_FOV', 'field')
    # along the slices (north here) 15 spaxels, across 11
    assert fov['aperture_height_arcsec'] == pytest.approx(15 * SCALE, rel=1e-3)
    assert fov['aperture_width_arcsec'] == pytest.approx(11 * SCALE, rel=1e-3)
    # the footprint's centre: row 10 (the cube's centre), column 10 (centre too)
    assert fov['center_dec'] == pytest.approx(-27.0, abs=1e-3 * SCALE / 3600)


def test_pseudo_slit_of_a_flat_cube():
    from astropy.wcs import WCS as W
    from campfire_pipeline.nirspec.ifu import extract

    n, nw = 21, 4
    w = W(naxis=2)
    w.wcs.ctype = ['RA---TAN', 'DEC--TAN']
    w.wcs.crval = [53.0, -27.0]
    w.wcs.crpix = [(n + 1) / 2, (n + 1) / 2]
    w.wcs.cdelt = [-SCALE / 3600, SCALE / 3600]
    sci = np.ones((nw, n, n))
    err = np.full((nw, n, n), 0.1)
    sci[2, 8:13, 10] = np.nan                   # a hole across the slit at the target
    pos, weights = extract.pseudo_slit_weights(w, (n, n), 53.0, -27.0, 90.0, 0.25, oversample=4)
    # each spaxel's area is shared out exactly once over the bins it touches
    assert weights.sum(axis=0).max() == pytest.approx(1.0)
    assert pos[1] - pos[0] == pytest.approx(SCALE)
    sr = (SCALE / 206264.806) ** 2
    fnu, err2 = extract.pseudo_slit_spectrum(sci, err, weights, sr, min_coverage=0.8)
    middle = np.argmin(np.abs(pos))
    # a bin one spaxel long and 0.5" wide holds 0.05 arcsec2 of 1 MJy/sr
    expect = 0.5 * SCALE / 206264.806 ** 2 * 1e12
    assert fnu[middle, 0] == pytest.approx(expect, rel=1e-6)
    # the hole covers most of the middle bin in channel 2: NaN, not low
    assert np.isnan(fnu[middle, 2])
    assert np.isfinite(fnu[middle, 1])
    assert np.all(err2[np.isfinite(err2)] > 0)


def test_summary_records_the_mode_and_the_ifu_apertures(tmp_path):
    from astropy.io import fits
    from campfire_pipeline.metadata.reader import read_fits_metadata, spectrum_mode
    from campfire_pipeline.metadata.shutters import generate_shutters_table
    from campfire_pipeline.nirspec.ifu import spectrum

    cube = str(tmp_path / 'obs_prism_clear_s3d.fits')
    _cube_file(cube, slice_pa=0.0)
    with fits.open(cube, mode='update') as h:
        h[0].header['EXP_TYPE'] = 'NRS_IFU'
    spectrum.write_target_spectrum(cube, dict(id=1, ra=53.0, dec=-27.0),
                                   dict(radius=0.25, oversample=4, min_coverage=0.8))
    path = tmp_path / 'obs_prism_clear_1_spec.fits'
    assert read_fits_metadata(path, 'obs')['mode'] == 'ifu'
    with fits.open(path) as h:
        h[0].header['EXP_TYPE'] = 'NRS_MSASPEC'
        assert spectrum_mode(h) == 'msa'
    table = generate_shutters_table('obs', tmp_path, 'f')
    assert list(table['aperture_name']) == ['IFU', 'IFU_FOV']
    assert list(table['shape']) == ['ellipse', 'rect']
    assert list(table['object_id']) == ['obs_1', 'obs_1']
