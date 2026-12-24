"""What the summary records of a spectrum's coverage and exposures
(``metadata/coverage.py``)."""

import json

import numpy as np
import pytest
from astropy.io import fits
from astropy.table import Table

from campfire_pipeline.metadata.coverage import read_coverage, wavelength_range
from campfire_pipeline.metadata.summary import generate_observation_summary, write_summary_ecsv

ROOT = 'jw07076020001_04101'


def _exposures(**columns):
    n = len(columns['filename'])
    base = {'exptime': np.full(n, 700.256), 'stuck_shutter_list': ['N/A'] * n,
            'bkg_nods': ['N/A'] * n, 'bkg_override': ['N/A'] * n}
    return Table({**base, **columns})


def _spec_file(path, wave, fnu, exposures=None, **header):
    primary = fits.PrimaryHDU()
    primary.header.update({'EFFEXPTM': 2100.0, 'CMPFRVER': '1.0.0', **header})
    spec = Table({'wave': wave, 'fnu': fnu, 'fnu_err': np.full(len(wave), 0.1)})
    hdus = [primary, fits.BinTableHDU(spec, name='SPEC1D'), fits.ImageHDU(name='SCI')]
    if exposures is not None:
        hdus.append(fits.BinTableHDU(exposures, name='EXPOSURES'))
    fits.HDUList(hdus).writeto(path)
    return path


def test_the_detector_gap_is_found_and_masked_pixels_are_not():
    wave = np.linspace(2.8, 5.2, 1400)
    valid = np.ones(1400, bool)
    valid[:20] = valid[-10:] = False
    valid[300:320] = False            # masked pixels, too few for the gap
    assert wavelength_range(wave, valid) == {
        'wave_min': round(wave[20], 5), 'wave_max': round(wave[1389], 5), 'gap_min': None, 'gap_max': None}
    valid[600:750] = False
    out = wavelength_range(wave, valid)
    assert (out['gap_min'], out['gap_max']) == (round(wave[599], 5), round(wave[750], 5))


def test_the_prisms_changing_pixel_scale_is_no_gap():
    wave = np.cumsum(np.concatenate([np.full(200, 0.004), np.linspace(0.004, 0.02, 200)])) + 0.6
    valid = np.ones(len(wave), bool)
    assert wavelength_range(wave, valid)['gap_min'] is None
    # a grid that leaves the gap's wavelengths out has it too
    kept = np.r_[0:100, 250:400]
    out = wavelength_range(wave[kept], np.ones(len(kept), bool))
    assert (out['gap_min'], out['gap_max']) == (round(wave[99], 5), round(wave[250], 5))


@pytest.mark.parametrize('valid', [np.zeros(5, bool), np.array([False, True, False, False, False])])
def test_a_spectrum_with_almost_nothing_valid(valid):
    out = wavelength_range(np.linspace(1, 2, 5), valid)
    assert out['gap_min'] is None and out['wave_min'] == (1.25 if valid.any() else None)


def test_the_exposures_carry_stuck_shutters_and_background(tmp_path):
    wave = np.linspace(1, 5, 50)
    table = _exposures(
        filename=[f'{ROOT}_0000{n}_nrs1_12345.fits' for n in (1, 2, 3)],
        stuck_shutter_list=['[1, 3]', 'N/A', '[]'],
        bkg_nods=['2,3', '1', 'excluded'],
        bkg_override=['False', 'True', 'True'])
    with fits.open(_spec_file(tmp_path / 'a.fits', wave, wave, table, CMPFROPT='boxcar-3px')) as hdul:
        out = read_coverage(hdul)
    assert out['extraction'] == 'boxcar-3px'
    assert out['exposures'] == [
        {'name': f'{ROOT}_00001_nrs1', 'exptime': 700.3, 'bkg': [2, 3], 'bkg_override': False, 'stuck': [1, 3]},
        {'name': f'{ROOT}_00002_nrs1', 'exptime': 700.3, 'bkg': [1], 'bkg_override': True, 'stuck': []},
        {'name': f'{ROOT}_00003_nrs1', 'exptime': 700.3, 'bkg': [], 'bkg_override': True, 'stuck': []}]


def test_a_file_that_does_not_say(tmp_path):
    """Files older than the background cards, and one without the table."""
    wave = np.linspace(1, 5, 50)
    old = Table({'filename': [f'{ROOT}_00001_nrs2_7.fits'], 'stuck_shutter_list': ['N/A']})
    with fits.open(_spec_file(tmp_path / 'old.fits', wave, wave, old)) as hdul:
        out = read_coverage(hdul)
    assert out['extraction'] is None
    assert out['exposures'] == [{'name': f'{ROOT}_00001_nrs2', 'exptime': None, 'bkg': None,
                                 'bkg_override': False, 'stuck': []}]
    with fits.open(_spec_file(tmp_path / 'bare.fits', wave, wave, EXP_TYPE='NRS_IFU')) as hdul:
        out = read_coverage(hdul)
    assert (out['extraction'], out['exposures']) == ('aperture', None)


def test_the_summary_file_keeps_it(tmp_path):
    wave = np.linspace(2.8, 5.2, 1400)
    fnu = np.ones(1400)
    fnu[600:750] = np.nan
    table = _exposures(filename=[f'{ROOT}_00001_nrs1_5.fits'], stuck_shutter_list=['[2]'],
                       bkg_nods=['2,3'], bkg_override=['True'])
    _spec_file(tmp_path / 'obs_p1_g395m_f290lp_5_spec.fits', wave, fnu, table, CMPFROPT='optimal')
    _spec_file(tmp_path / 'obs_p1_prism_clear_6_spec.fits', wave, np.ones(1400))
    path = write_summary_ecsv(generate_observation_summary('obs_p1', tmp_path), tmp_path, 'obs_p1')
    rows = {row['source_id']: row for row in Table.read(path)}
    assert rows['5']['gap_min'] == pytest.approx(wave[599], abs=1e-5)
    assert rows['5']['extraction'] == 'optimal'
    assert json.loads(rows['5']['exposures'])[0]['stuck'] == [2]
    assert np.isnan(rows['6']['gap_min']) and not rows['6']['exposures']
