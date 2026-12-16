"""HST: the detector table, the field's file selection, and the canonical
file ``calibrate`` writes per detector (``hst/steps/calibrate.py``): it maps
pixels to the sky exactly as the archive's two-detector file does, and holds
surface brightness, a JWST-convention DQ and a split variance."""

import os

import numpy as np
import pytest
from astropy.io import fits
from astropy.wcs import WCS, DistortionLookupTable

from campfire_pipeline import instruments
from campfire_pipeline.common import cfp
from campfire_pipeline.hst import constants
from campfire_pipeline.hst.steps import calibrate


EXPTIME = 400.0


def _chip_wcs(seed, crval):
    """A TAN-SIP WCS with both kinds of lookup table, as an ACS chip has."""
    rng = np.random.default_rng(seed)
    w = WCS(naxis=2)
    w.wcs.ctype = ['RA---TAN-SIP', 'DEC--TAN-SIP']
    w.wcs.crpix = [64.0, 32.0]
    w.wcs.crval = crval
    w.wcs.cd = np.array([[-1.2e-5, 6e-6], [6e-6, 1.25e-5]])
    a = np.zeros((3, 3))
    b = np.zeros((3, 3))
    a[2, 0], a[1, 1], b[0, 2] = 2e-6, -3e-6, 4e-6
    from astropy.wcs import Sip
    w.sip = Sip(a, b, None, None, w.wcs.crpix)
    table = lambda scale: DistortionLookupTable(
        (rng.normal(0, scale, (8, 16))).astype(np.float32),
        (0.0, 0.0), (0.0, 0.0), (8.0, 8.0))
    w.cpdis1, w.cpdis2 = table(0.05), table(0.05)
    w.det2im1, w.det2im2 = table(0.02), table(0.02)
    return w


def _two_chip_file(path):
    """An archive-style file: two image sets and the lookup tables of both,
    the second chip's numbered after the first's."""
    hdus = [fits.PrimaryHDU()]
    hdus[0].header['INSTRUME'] = 'ACS'
    hdus[0].header['DETECTOR'] = 'WFC'
    hdus[0].header['ROOTNAME'] = 'jtest01aq'
    hdus[0].header['EXPTIME'] = EXPTIME
    tables = []
    for extver, crval in ((1, [150.0, 2.0]), (2, [150.0, 2.03])):
        wcs = _chip_wcs(extver, crval)
        made = wcs.to_fits(relax=True)
        header = made[0].header
        offset = {}
        for hdu in made[1:]:
            n = 1 + sum(t.name == hdu.name for t in tables)
            offset[(hdu.name, hdu.ver)] = n
            tables.append(fits.ImageHDU(hdu.data, hdu.header, name=hdu.name,
                                        ver=n))
        for key, extname in (('DP', 'WCSDVARR'), ('D2IM', 'D2IMARR')):
            for axis in (1, 2):
                card = f'{key}{axis}.EXTVER'
                header[card] = float(offset[(extname, int(header[card]))])
        header['CCDCHIP'] = 3 - extver
        header['BUNIT'] = 'ELECTRONS'
        header['IDCSCALE'] = 0.05
        header['PHOTFLAM'] = 7.0e-20
        header['PHOTPLAM'] = 8045.0
        rng = np.random.default_rng(10 + extver)
        # sky of 50 e-, read noise 4 e-, and one bright source
        truth = np.full((64, 128), 50.0)
        truth[30:34, 60:64] += 5000.0 * extver
        data = rng.poisson(truth) + rng.normal(0, 4.0, truth.shape)
        err = np.sqrt(np.clip(data, 0, None) + 16.0)
        dq = np.zeros((64, 128), np.int16)
        dq[0, 0], dq[0, 1], dq[0, 2], dq[0, 3] = 64, 256, 4096, 16
        hdus.append(fits.ImageHDU(data.astype(np.float32), header, name='SCI',
                                  ver=extver))
        hdus.append(fits.ImageHDU(err.astype(np.float32), name='ERR',
                                  ver=extver))
        hdus.append(fits.ImageHDU(dq, name='DQ', ver=extver))
    hdus.append(fits.BinTableHDU.from_columns(
        [fits.Column('x', 'D', array=[0.0])], name='WCSCORR'))
    fits.HDUList(hdus + tables).writeto(path)
    return path


@pytest.fixture
def detector_files(tmp_path):
    src = _two_chip_file(str(tmp_path / 'jtest01aq_flc.fits'))
    out = {1: str(tmp_path / 'jtest01aq_wfc2.fits'),
           2: str(tmp_path / 'jtest01aq_wfc1.fits')}
    calibrate.write_detectors(
        src, out, constants.ACS_WFC,
        header_updates={'CFINSTR': ('acswfc', 'token')})
    return src, out


def test_a_detector_file_maps_pixels_as_the_archive_file_does(detector_files):
    src, out = detector_files
    y, x = np.mgrid[0:64:7, 0:128:7].astype(float)
    with fits.open(src) as whole:
        for extver, path in out.items():
            with fits.open(path) as one:
                assert [(h.name, h.ver) for h in one[1:]] == [
                    ('SCI', 1), ('ERR', 1), ('DQ', 1), ('VAR_POISSON', 1),
                    ('VAR_RNOISE', 1), ('DQ_HST', 1), ('WCSDVARR', 1),
                    ('WCSDVARR', 2), ('D2IMARR', 1), ('D2IMARR', 2)]
                assert one[0].header['CFINSTR'] == 'acswfc'
                assert one[0].header['NEXTEND'] == 10
                assert one[0].header['XPOSURE'] == EXPTIME
                assert one['SCI'].header['S_REGION'].startswith('POLYGON ICRS')
                a = WCS(whole['SCI', extver].header, whole)
                b = WCS(one['SCI', 1].header, one)
                assert b.cpdis1 is not None and b.det2im1 is not None
                np.testing.assert_array_equal(b.all_pix2world(x, y, 0),
                                              a.all_pix2world(x, y, 0))
                # the tables matter: without them the positions differ
                bare = b.deepcopy()
                bare.cpdis1 = bare.cpdis2 = None
                bare.det2im1 = bare.det2im2 = None
                assert np.abs(np.subtract(bare.all_pix2world(x, y, 0),
                                          b.all_pix2world(x, y, 0))).max() > 1e-8
    # the second chip got its own tables, not the first's
    with fits.open(out[1]) as first, fits.open(out[2]) as second:
        assert not np.array_equal(first['WCSDVARR', 1].data,
                                  second['WCSDVARR', 1].data)


def test_a_detector_file_holds_surface_brightness_and_a_split_variance(
        detector_files):
    src, out = detector_files
    arcsec = np.pi / (180 * 3600)
    factor = 3.33564e4 * 7.0e-20 * 8045.0 ** 2 * 1e-6 / (0.05 * arcsec) ** 2
    with fits.open(src) as whole, fits.open(out[2]) as one:
        sci = one['SCI'].data
        assert one['SCI'].header['BUNIT'] == 'MJy/sr'
        assert one['SCI'].header['CFNATIVE'] == 'ELECTRONS'
        assert one['SCI'].header['PHOTMJSR'] == pytest.approx(factor)
        # the pixels are the count rate times the factor, sky still in
        np.testing.assert_allclose(
            sci[1:], whole['SCI', 2].data[1:] / EXPTIME * factor, rtol=1e-6)
        err = one['ERR'].data
        np.testing.assert_allclose(
            err[1:], whole['ERR', 2].data[1:] / EXPTIME * factor, rtol=1e-6)
        # one background level per detector weights the drizzle ...
        var_rnoise = one['VAR_RNOISE'].data
        assert np.ptp(var_rnoise) == 0
        expected = (50.0 + 16.0) / EXPTIME ** 2 * factor ** 2
        assert var_rnoise[5, 5] == pytest.approx(expected, rel=0.02)
        # ... and the source's own noise is in the other component
        var_poisson = one['VAR_POISSON'].data
        assert np.median(var_poisson[30:34, 60:64]) > 50 * var_rnoise[5, 5]
        np.testing.assert_allclose(
            (var_poisson + var_rnoise)[30:34, 60:64], err[30:34, 60:64] ** 2,
            rtol=1e-5)
        # data quality: a warm pixel (64) is tolerated on ACS/WFC, a
        # saturated one, a cosmic ray and a hot one are not
        dq = one['DQ'].data
        assert dq.dtype.kind == 'u' and dq.dtype.itemsize == 4
        assert [int(v) for v in dq[0, :5]] == [0, 1 | 2, 1 | 4, 1, 0]
        np.testing.assert_array_equal(one['DQ_HST'].data,
                                      whole['DQ', 2].data)


def test_a_rate_image_uses_its_per_pixel_time():
    rng = np.random.default_rng(3)
    time = np.full((40, 40), 500.0)
    time[:, :20] = 250.0           # ramps cut short on half the detector
    time[0, 0] = 0.0               # a pixel with no valid samples
    rate = rng.normal(2.0, 0.05, time.shape)
    err = np.sqrt(2.0 / np.where(time > 0, time, 1.0))
    sci, _, dq, var_poisson, var_rnoise = calibrate.to_canonical(
        rate, err, np.zeros(time.shape, np.int16), time, exptime=500.0,
        is_rate=True, sb_per_rate=1.0, tolerated_bits=16)
    np.testing.assert_allclose(sci, rate, rtol=1e-6)
    assert dq[0, 0] == 1 and var_rnoise[0, 0] == 0
    # half the time, twice the background variance
    assert var_rnoise[5, 5] / var_rnoise[5, 30] == pytest.approx(2.0)
    assert var_rnoise[5, 30] == pytest.approx(2.0 / 500.0, rel=0.05)


def test_cameras_and_names():
    acs = constants.camera_for('ACS', 'wfc')
    assert acs.token == 'acswfc'
    # in an ACS file [SCI,1] is WFC2
    assert constants.canonical_names(acs, 'jczgn1biq') == [
        'jczgn1biq_wfc2.fits', 'jczgn1biq_wfc1.fits']
    ir = constants.camera_for('WFC3', 'IR')
    assert constants.canonical_names(ir, 'iczgs3ygq') == ['iczgs3ygq_ir.fits']
    # a blob (512) is usable, as in the archive's drizzled products
    dq = calibrate.dq_from_native(np.array([512, 16, 32, 0]),
                                  ir.tolerated_bits)
    assert list(dq & 1) == [0, 0, 1, 0]
    with pytest.raises(ValueError, match='Unsupported'):
        constants.camera_for('WFC3', 'UVIS')
    assert constants.rootname_of('/x/jczgn1biq_raw.fits') == 'jczgn1biq'


def test_filter_name():
    assert constants.filter_name({'FILTER': 'F160W'}) == 'f160w'
    assert constants.filter_name(
        {'FILTER1': 'CLEAR1L', 'FILTER2': 'F814W'}) == 'f814w'
    assert constants.filter_name(
        {'FILTER1': 'POL0V', 'FILTER2': 'F606W'}) == 'pol0v+f606w'
    assert constants.filter_name(
        {'FILTER1': 'CLEAR1L', 'FILTER2': 'CLEAR2L'}) == 'clear'


def test_only_an_hst_context_is_taken():
    assert calibrate.check_context('hst_1372.pmap') == 'hst_1372.pmap'
    for bad in ('jwst_1614.pmap', '', None):
        with pytest.raises(ValueError, match='not an HST CRDS context'):
            calibrate.check_context(bad)


def test_both_instruments_are_described_and_share_a_key_set():
    for name in ('acswfc', 'wfc3ir'):
        instrument = instruments.get(name)
        assert instrument.name == name
        assert instrument.process_cards[0] == ('calibrate', 'CFP_CAL')
        assert cfp.keyset_for(name) is cfp.HST


def test_the_context_is_hashed_and_the_thread_count_is_not():
    from campfire_pipeline.config import (
        _load_package_defaults, step_hash_config)
    from campfire_pipeline.hst.field import AcsWfcField

    field = AcsWfcField(name='f', filters=['f814w'], files=['jczg*'],
                        tangent_point=(0, 0), tiles={})
    config = _load_package_defaults()
    base = step_hash_config('calibrate', config, field)
    config['acswfc']['calibrate']['nthreads'] = 8
    assert step_hash_config('calibrate', config, field) == base
    config['acswfc']['calibrate']['crds_context'] = 'hst_9999.pmap'
    assert step_hash_config('calibrate', config, field) != base


FIELDS = """
config_version = 2

[abell.tiling.main]
tangent_point = [10.0, -5.0]

[abell.acswfc]
filters = ["f814w"]
files = ["jczgn1*", "jbhj*"]
skip = ["jczgn1bmq"]

[abell.wfc3ir]
filters = ["f160w"]
files = ["iczg*"]
"""


def test_a_field_selects_rootnames_by_program_code(tmp_path, monkeypatch):
    from campfire_pipeline.hst.field import AcsWfcField, Wfc3IrField

    monkeypatch.setenv('CAMPFIRE_ROOT', str(tmp_path))
    fields = tmp_path / 'fields.toml'
    fields.write_text(FIELDS)
    acs = AcsWfcField.load('abell', fields_file=str(fields))
    acs.setup_workspace(str(tmp_path))
    assert acs.pids == ['bhj', 'czg']
    raw = tmp_path / 'raw' / 'acswfc' / 'czg' / 'f814w'
    raw.mkdir(parents=True)
    for root in ('jczgn1biq', 'jczgn1bmq', 'jczgn2aaq'):
        (raw / f'{root}_raw.fits').write_bytes(b'')
    assert [os.path.basename(p) for p in acs.get_uncal_files('f814w')] == [
        'jczgn1biq_raw.fits']
    assert [os.path.basename(p) for p in acs.canonical_paths(
        str(raw / 'jczgn1biq_raw.fits'), 'f814w')] == [
        'jczgn1biq_wfc2.fits', 'jczgn1biq_wfc1.fits']
    assert acs.filter_dir('f814w').endswith('products/acswfc/abell/f814w')
    assert acs.native_pixel_scale('f814w') == 0.05

    ir = Wfc3IrField.load('abell', fields_file=str(fields))
    assert ir.instrument == 'wfc3ir' and ir.pids == ['czg']

    fields.write_text(FIELDS.replace('"iczg*"', '"jczg*"'))
    with pytest.raises(ValueError, match="'i' and the three-character"):
        Wfc3IrField.load('abell', fields_file=str(fields))
