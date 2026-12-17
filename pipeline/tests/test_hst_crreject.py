"""HST's tools work on a native copy of a canonical file (``hst/native.py``)
and only their flags come back; ``crreject`` (``hst/steps/crreject.py``)
compares the exposures of a visit and cleans a lone exposure from its own
pixels."""

import os
import sys
import types

import numpy as np
import pytest
from astropy.io import fits
from astropy.wcs import WCS

from campfire_pipeline.hst import constants, native, orchestrate
from campfire_pipeline.hst.steps import calibrate, crreject
from test_hst_calibrate import _two_chip_file

PARAMS = dict(
    driz_cr_snr='3.5 3.0', driz_cr_scale='1.2 0.7', combine_type='minmed',
    combine_nsigma='4 3', combine_grow=1, driz_cr_grow=1, driz_cr_ctegrow=0,
    level=False, single_sigclip=4.5, single_sigfrac=0.3, single_objlim=10.0,
    single_niter=4, single_grow=1)


def _exposure(tmp_path, root):
    """The two canonical detector files of one exposure, and its source."""
    src = _two_chip_file(str(tmp_path / f'{root}_flc.fits'))
    out = {1: str(tmp_path / f'{root}_wfc2.fits'),
           2: str(tmp_path / f'{root}_wfc1.fits')}
    calibrate.write_detectors(src, out, constants.ACS_WFC,
                              header_updates={'CFINSTR': ('acswfc', 'token')})
    return src, out


def test_the_native_copy_is_the_calibration_programs_file(tmp_path):
    src, out = _exposure(tmp_path, 'jtest01aq')
    work = tmp_path / 'work'
    work.mkdir()
    copy = native.write_native(out[1], str(work))
    assert os.path.basename(copy) == 'jtest01aq_wfc2_flc.fits'
    with fits.open(copy) as new, fits.open(src) as old:
        assert new['SCI'].header['BUNIT'] == 'ELECTRONS'
        np.testing.assert_allclose(new['SCI'].data, old['SCI', 1].data,
                                   rtol=2e-6, atol=1e-4)
        np.testing.assert_allclose(new['ERR'].data, old['ERR', 1].data,
                                   rtol=2e-6)
        np.testing.assert_array_equal(new['DQ'].data, old['DQ', 1].data)
        assert new['DQ'].data.dtype.kind == 'i'
        assert new['DQ'].data.dtype.itemsize == 2
        x, y = np.array([3.0, 100.0]), np.array([5.0, 40.0])
        np.testing.assert_array_equal(
            WCS(new['SCI'].header, new).all_pix2world(x, y, 0),
            WCS(old['SCI', 1].header, old).all_pix2world(x, y, 0))


def test_a_recorded_background_is_put_back_into_the_copy(tmp_path):
    src, out = _exposure(tmp_path, 'jtest01aq')
    with fits.open(out[1], mode='update') as hdul:
        level = 0.05
        hdul['SCI'].data = hdul['SCI'].data - np.float32(level)
        hdul['SCI'].header[native.BKG_KEY] = level
    work = tmp_path / 'work'
    work.mkdir()
    with fits.open(native.write_native(out[1], str(work))) as new, \
            fits.open(src) as old:
        np.testing.assert_allclose(new['SCI'].data, old['SCI', 1].data,
                                   rtol=1e-5, atol=1e-3)


def test_a_tools_flags_replace_the_bit_and_nothing_else(tmp_path):
    _, out = _exposure(tmp_path, 'jtest01aq')
    path = out[1]
    with fits.open(path) as hdul:
        sci = hdul['SCI'].data.copy()
        # unusable for a reason other than the bit the tool owns
        other = (hdul[calibrate.NATIVE_DQ].data.astype(int)
                 & ~(constants.ACS_WFC.tolerated_bits | 4096)) != 0
    first = np.zeros(sci.shape, bool)
    first[10:12, 20:30] = True
    assert native.set_native_bit(path, 4096, first,
                                 {'CFP_CR': 'one'}) == first.sum()
    second = np.zeros(sci.shape, bool)
    second[40, 5:9] = True
    native.set_native_bit(path, 4096, second, {'CFP_CR': 'two'})
    with fits.open(path) as hdul:
        dq, hst = hdul['DQ'].data, hdul[calibrate.NATIVE_DQ].data
        # a re-run replaces the flags
        np.testing.assert_array_equal((hst & 4096) != 0, second)
        np.testing.assert_array_equal((dq & calibrate.DQ_JUMP_DET) != 0,
                                      second)
        np.testing.assert_array_equal((dq & 1) != 0, other | second)
        np.testing.assert_array_equal(hdul['SCI'].data, sci)
        assert hdul[0].header['CFP_CR'] == 'two'
    assert not [n for n in os.listdir(tmp_path) if 'tmp' in n]


@pytest.fixture
def fake_astrodrizzle(monkeypatch):
    """AstroDrizzle stood in for: records its call and leaves the mask files
    ``driz_cr`` writes (1 where a pixel passed)."""
    calls = []

    def AstroDrizzle(names, **kwargs):
        calls.append((list(names), kwargs))
        for i, name in enumerate(names):
            mask = np.ones(fits.getdata(name, 'SCI').shape, dtype=np.uint8)
            mask[5 + i, 10:20] = 0
            stem = name.rsplit('_', 1)[0]
            fits.PrimaryHDU(mask).writeto(f'{stem}_sci1_crmask.fits')

    package = types.ModuleType('drizzlepac')
    package.astrodrizzle = types.SimpleNamespace(AstroDrizzle=AstroDrizzle)
    monkeypatch.setitem(sys.modules, 'drizzlepac', package)
    return calls


def test_a_visit_is_compared_as_one_and_only_flags_come_back(
        tmp_path, fake_astrodrizzle):
    files = []
    for root in ('jtest01aq', 'jtest01bq'):
        files += list(_exposure(tmp_path, root)[1].values())
    sci = {f: fits.getdata(f, 'SCI') for f in files}
    cwd = os.getcwd()
    result = crreject.crreject_step(files, step_config=PARAMS)
    assert os.getcwd() == cwd
    (names, kwargs), = fake_astrodrizzle
    # every detector file of the visit at once, in the native form
    assert sorted(names) == sorted(
        os.path.basename(f).replace('.fits', '_flc.fits') for f in files)
    assert kwargs['driz_combine'] is False and kwargs['updatewcs'] is False
    assert kwargs['driz_sep_bits'] == constants.ACS_WFC.tolerated_bits
    for i, f in enumerate(sorted(files)):
        assert result[f] == 10
        with fits.open(f) as hdul:
            flagged = (hdul[calibrate.NATIVE_DQ].data & 4096) != 0
            assert flagged.sum() == 10 and flagged[5 + i, 10:20].all()
            np.testing.assert_array_equal(hdul['SCI'].data, sci[f])
            assert hdul[0].header['CFP_CR'].startswith('adz n=2 ')
    # the work directory is gone
    assert not [n for n in os.listdir(tmp_path) if n.startswith('.crrej_')]


def _frame(path, crpix):
    """A detector file as far as its footprint goes: a SCI image and WCS."""
    w = WCS(naxis=2)
    w.wcs.ctype = ['RA---TAN', 'DEC--TAN']
    w.wcs.crval = [150.0, 2.0]
    w.wcs.crpix = crpix
    w.wcs.cd = np.array([[-1.4e-5, 0.0], [0.0, 1.4e-5]])
    sci = fits.ImageHDU(np.zeros((60, 100), np.float32), header=w.to_header(),
                        name='SCI')
    fits.HDUList([fits.PrimaryHDU(), sci]).writeto(path)
    return path


def test_depth_counts_the_exposures_of_the_visit_that_cover_a_pixel(tmp_path):
    # three exposures stepped by 20 pixels along x; the first has two
    # detector files side by side (a2 is a1's pixels + 100)
    a1 = _frame(str(tmp_path / 'jtest01aq_wfc1.fits'), [50.0, 30.0])
    a2 = _frame(str(tmp_path / 'jtest01aq_wfc2.fits'), [150.0, 30.0])
    b = _frame(str(tmp_path / 'jtest01bq_wfc1.fits'), [70.0, 30.0])
    c = _frame(str(tmp_path / 'jtest01cq_wfc1.fits'), [90.0, 30.0])
    depth = crreject.coverage_depth([a1, a2, b, c])
    assert depth[c].dtype == np.uint8 and depth[c].shape == (60, 100)
    # c's pixel x is b's x - 20, a1's x - 40 and a2's x + 60; a pixel counts
    # as covered two pixels inside the other detector
    row = depth[c][30]
    assert (row[:20] == 2).all()            # a (its second detector) only
    assert (row[24:36] == 3).all()          # a and b
    assert (row[39:41] == 2).all()          # b only: between a's detectors
    assert (row[44:] == 3).all()            # a (its first detector) and b
    # the two detectors of one exposure count once, and not for each other
    assert depth[c].max() == 3
    assert depth[a1][30, 95] == 1 and depth[a1][30, 5] == 3


def test_thin_coverage_adds_the_single_exposure_rules_flags(tmp_path,
                                                            monkeypatch):
    depth = np.full((6, 9), 3, dtype=np.uint8)
    depth[:, :3], depth[:, 3:6] = 1, 2
    mask = np.zeros((6, 9), dtype=bool)
    mask[0, :] = True
    own = np.zeros((6, 9), dtype=bool)
    own[2, :] = True
    monkeypatch.setattr(crreject, 'single_exposure_mask', lambda f, p: own)
    out, added = crreject.thin_coverage_flags('x', mask, depth,
                                              {'thin_depth': 2})
    assert out[0].all() and out[2, :6].all() and not out[2, 6:].any()
    assert added == 6
    out, added = crreject.thin_coverage_flags('x', mask, depth,
                                              {'thin_depth': 1})
    assert out[2, :3].all() and not out[2, 3:].any() and added == 3
    out, added = crreject.thin_coverage_flags('x', mask, depth, {})
    assert out is mask and added == 0


def test_a_visit_on_a_ccd_gets_the_thin_coverage_rule(
        tmp_path, fake_astrodrizzle, monkeypatch):
    files = []
    for root in ('jtest01aq', 'jtest01bq'):
        files += list(_exposure(tmp_path, root)[1].values())

    def own(f, params):
        found = np.zeros(fits.getdata(f, 'SCI').shape, dtype=bool)
        found[40, 10:20] = True
        return found

    monkeypatch.setattr(crreject, 'single_exposure_mask', own)
    result = crreject.crreject_step(files, step_config={**PARAMS,
                                                        'thin_depth': 2})
    for f in files:
        # two exposures at one pointing: two deep everywhere
        assert result[f] == 20
        assert fits.getval(f, 'CFP_CR').endswith(' thin=10')


def test_a_held_exposure_is_compared_with_and_not_written(
        tmp_path, fake_astrodrizzle):
    files = []
    for root in ('jtest01aq', 'jtest01bq'):
        files += list(_exposure(tmp_path, root)[1].values())
    held = [f for f in files if 'jtest01aq' in f]
    before = {f: open(f, 'rb').read() for f in held}
    result = crreject.crreject_step(files, step_config=PARAMS, hold=held)
    (names, _), = fake_astrodrizzle
    assert len(names) == 4
    assert sorted(result) == sorted(set(files) - set(held))
    assert all(open(f, 'rb').read() == before[f] for f in held)


def test_an_invalid_sample_stays_unusable_when_its_flag_is_cleared(tmp_path):
    _, out = _exposure(tmp_path, 'jtest01aq')
    path = out[1]
    with fits.open(path, mode='update') as hdul:
        # a cosmic-ray flag from the calibration, on a pixel with no error
        hdul[calibrate.NATIVE_DQ].data[20, 20] = 4096
        hdul['ERR'].data[20, 20] = 0.0
        hdul['DQ'].data[20, 20] = 5
        hdul[calibrate.NATIVE_DQ].data[21, 21] = 4096
        hdul['DQ'].data[21, 21] = 5
    native.set_native_bit(path, 4096, np.zeros((64, 128), bool))
    with fits.open(path) as hdul:
        assert hdul['DQ'].data[20, 20] & 1
        assert hdul['DQ'].data[21, 21] == 0


def test_no_cosmic_ray_on_a_ccd_is_a_failure(tmp_path, monkeypatch):
    _, out = _exposure(tmp_path, 'jtest01aq')
    monkeypatch.setattr(crreject, 'single_exposure_mask',
                        lambda path, params: np.zeros((64, 128), bool))
    with pytest.raises(RuntimeError, match='no cosmic rays'):
        crreject.crreject_step([out[1]], step_config=PARAMS)
    assert 'CFP_CR' not in fits.getheader(out[1])


def test_a_lone_exposure_is_cleaned_from_its_own_pixels(tmp_path,
                                                         monkeypatch):
    _, out = _exposure(tmp_path, 'jtest01aq')
    mask = np.zeros((64, 128), bool)
    mask[3, 3:6] = True
    monkeypatch.setattr(crreject, 'single_exposure_mask',
                        lambda path, params: mask)
    result = crreject.crreject_step(sorted(out.values()), step_config=PARAMS)
    assert set(result.values()) == {3}
    assert fits.getheader(out[1])['CFP_CR'].startswith('lacosmic n=1 ')


def test_a_lone_ramp_exposure_is_stamped_and_left_as_it_is(tmp_path):
    _, out = _exposure(tmp_path, 'jtest01aq')
    path = out[1]
    with fits.open(path, mode='update') as hdul:
        hdul[0].header['CFINSTR'] = 'wfc3ir'
        # a cosmic ray the ramp fit flagged
        hdul[calibrate.NATIVE_DQ].data[7, 7] = 4096
        hdul['DQ'].data[7, 7] = 5
    sci = fits.getdata(path, 'SCI')
    assert crreject.crreject_step([path], step_config=PARAMS) == {path: 0}
    with fits.open(path) as hdul:
        assert hdul[0].header['CFP_CR'].startswith('none n=1')
        np.testing.assert_array_equal(hdul['SCI'].data, sci)
        assert hdul[calibrate.NATIVE_DQ].data[7, 7] == 4096
        assert hdul['DQ'].data[7, 7] == 5


def test_exposures_are_grouped_by_visit():
    files = ['/a/jczgn1biq_wfc1.fits', '/a/jczgn1biq_wfc2.fits',
             '/a/jczgn1bmq_wfc1.fits', '/a/jczgn2aaq_wfc1.fits']
    assert orchestrate.visits_of(files) == {
        'jczgn1': files[:3], 'jczgn2': files[3:]}
