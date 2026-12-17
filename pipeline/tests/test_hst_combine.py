"""HST in the shared combine (apply_mask, outlier, resample): its settings,
how its exposures are grouped, and the shared code reading a WCS that names
lookup-table extensions."""

import types

import numpy as np
from astropy.io import fits
from shapely.geometry import Polygon

from campfire_pipeline import config as _config
from campfire_pipeline.imaging import flags
from campfire_pipeline.imaging.geometry import select_overlapping_files
from campfire_pipeline.imaging.steps.apply_masks import _exposure_fits_wcs
from campfire_pipeline.imaging.steps.outlier import comparison_group
from test_hst_exposure import files  # noqa: F401  (fixture)


def _field(token):
    return types.SimpleNamespace(instrument=token, step_overrides={})


def test_hst_combines_with_nircams_settings_its_own_names_and_scale():
    config = _config._load_package_defaults()
    nircam = config['nircam']['resample']
    for token in ('acswfc', 'wfc3ir'):
        resample = _config.get_step_config('resample', config, _field(token))
        # the field's tiles: ACS/WFC at NIRCam's 30 mas, WFC3/IR (a 128 mas
        # detector pixel) at 60 mas, two by two of those pixels
        assert resample['pixel_scale'] == {'acswfc': '30mas',
                                           'wfc3ir': '60mas'}[token]
        assert nircam['pixel_scale'] == '30mas'
        assert resample['tier_dilate_size'] == nircam['tier_dilate_size']
        assert resample['mosaic_name'] == (
            f'mosaic_{token}_[filter]_[field_name]_[pixel_scale]_[tile]')
        outlier = _config.get_step_config('outlier', config, _field(token))
        assert outlier['compare'] == 'program' and outlier['maskpt'] == 0.7
        assert outlier['protect_stars'] is True      # from NIRCam's section
        # align is an HST field's only alignment: never switched off
        assert _config.align_enabled(config, _field(token))
    acs = _config.get_step_config('outlier', config, _field('acswfc'))
    ir = _config.get_step_config('outlier', config, _field('wfc3ir'))
    assert (acs['snr'], ir['snr']) == ('3.5 3.0', '8.0 5.0')


def test_hst_exposures_are_grouped_by_program_code_and_visit():
    acs = '/x/jczgn1biq_wfc1.fits'
    ir = '/x/iczgn2cbq_ir.fits'
    assert [comparison_group(acs, c) for c in
            ('all', 'program', 'observation', 'visit')] == [
        'all', 'czg', 'jczgn1', 'jczgn1']
    assert comparison_group(ir, 'program') == 'czg'
    assert comparison_group(ir, 'visit') == 'iczgn2'
    # the two detector files of an exposure are in one group
    assert (comparison_group('/x/jczgn1biq_wfc2.fits', 'visit')
            == comparison_group(acs, 'visit'))
    # an ACS rootname that begins like a JWST name is still HST's
    assert comparison_group('/x/jw1201abq_wfc1.fits', 'program') == 'w12'


def test_shared_code_reads_a_wcs_that_names_lookup_tables(files):  # noqa: F811
    path = files[0]
    with fits.open(path) as hdul:
        assert 'WCSDVARR' in hdul and 'D2IMARR' in hdul
        nx, ny = hdul['SCI'].header['NAXIS1'], hdul['SCI'].header['NAXIS2']
    wcs = _exposure_fits_wcs(path)               # apply_mask's
    ra, dec = wcs.all_pix2world([nx / 2], [ny / 2], 0)
    here = Polygon([(ra[0] - 0.01, dec[0] - 0.01), (ra[0] + 0.01, dec[0] - 0.01),
                    (ra[0] + 0.01, dec[0] + 0.01), (ra[0] - 0.01, dec[0] + 0.01)])
    away = Polygon([(ra[0] + 1, dec[0]), (ra[0] + 1.01, dec[0]),
                    (ra[0] + 1.01, dec[0] + 0.01)])
    assert select_overlapping_files([path], here) == [path]     # resample's
    assert select_overlapping_files([path], away) == []


def test_the_footprint_a_tile_is_matched_to_is_the_distorted_one(tmp_path):
    from astropy.wcs import WCS, Sip
    w = WCS(naxis=2)
    w.wcs.ctype = ['RA---TAN-SIP', 'DEC--TAN-SIP']
    w.wcs.crpix = [1.0, 1.0]
    w.wcs.crval = [150.0, 2.0]
    w.wcs.cd = np.array([[-1e-5, 0.0], [0.0, 1e-5]])
    a = np.zeros((3, 3))
    a[2, 0] = 1e-2          # 100 px of x at the far edge of 100 px
    w.sip = Sip(a, np.zeros((3, 3)), None, None, w.wcs.crpix)
    path = str(tmp_path / 'jtest01aq_wfc1.fits')
    sci = fits.ImageHDU(np.zeros((100, 100), np.float32),
                        header=w.to_header(relax=True), name='SCI')
    fits.HDUList([fits.PrimaryHDU(), sci]).writeto(path)
    # a tile past the undistorted edge (x = 100 px), inside the real one
    ra = 150.0 - np.array([130, 180]) * 1e-5 / np.cos(np.radians(2.0))
    tile = Polygon([(ra[0], 2.0002), (ra[1], 2.0002),
                    (ra[1], 2.0008), (ra[0], 2.0008)])
    assert select_overlapping_files([path], tile) == [path]


def test_a_changed_lookup_table_changes_what_the_flags_depend_on(
        files, monkeypatch):  # noqa: F811
    path = files[0]
    monkeypatch.setattr(flags, '_CONTENT_MEMO', {})
    before = flags._content_id(path)
    with fits.open(path, mode='update') as hdul:
        tables = [h for h in hdul if h.name == 'WCSDVARR']
        assert len(tables) == 2
        tables[1].data = tables[1].data + np.float32(0.01)   # the second one
    monkeypatch.setattr(flags, '_CONTENT_MEMO', {})
    assert flags._content_id(path) != before


def test_hst_has_the_expmap_command():
    from campfire_pipeline.hst import cli
    for group in (cli.acswfc, cli.wfc3ir):
        assert 'expmap' in group.commands
